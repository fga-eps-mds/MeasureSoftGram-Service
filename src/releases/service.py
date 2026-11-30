"""Regras de ciclo de vida da Release e fachada de compatibilidade.

Arquitetura da associação Release <-> QualityAnalysis (AQ):
- `QualityAnalysis` NÃO possui chave estrangeira (`release`) para `Release`.
- Uma `Release` atua como janela temporal (`[start_at, end_at]`) sobre as AQs
  do repositório, avaliada em tempo de leitura pelo campo `QualityAnalysis.created_at`.
- Todas as consultas que selecionam ou filtram AQs por janela temporal ficam
  centralizadas em `releases.analysis_window`.
- Os cálculos de Planejado vs. Realizado (`analysis_data`, `planeed-x-accomplished`)
  ficam em `releases.planned_accomplished` (re-exportados aqui por compatibilidade).
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from organizations.models import Product
from releases.models import Release
from releases.planned_accomplished import (  # noqa: F401
    _accomplished_vector,
    calculate_diff,
    calculate_norm_diff,
    get_accomplished_values,
    get_arrays_diff,
    get_latest_analysis_values,
    get_norm_diff,
    get_planned_values,
    get_process_calculated_characteristics,
    get_process_calculated_characteristics_to_list,
)


def get_next_release_start_at(product):
    """
    Retorna a data de início esperada para a próxima Release do produto.

    Quando já existe ao menos uma release cadastrada, a próxima deve iniciar
    exatamente no dia seguinte ao término (`end_at + 1 dia`) da release mais
    recente (ordenada por `-end_at`, `-id`), mantendo uma linha do tempo
    contínua sem lacunas.

    :param product: Instância de `Product`.
    :return: `datetime` com o `start_at` esperado ou `None` se não houver releases.
    """
    last_release = Release.objects.filter(product=product).order_by("-end_at", "-id").first()
    if last_release is None:
        return None
    return last_release.end_at + timedelta(days=1)


def validate_release_end_at(release: Release, new_end_at):
    """Valida a data local sem deslocar o início das releases seguintes.

    A última release pode ser encurtada ou estendida até seu próprio início.
    Havendo uma sucessora, o fim deve continuar na véspera do início dela:
    sobreposição faria uma AQ aparecer em duas releases, e lacuna a excluiria
    da linha do tempo. Quem grava deve manter o lock do produto até o commit.
    """
    end_at = serializers.DateTimeField().run_validation(new_end_at)
    end_day = timezone.localdate(end_at)
    if end_day < timezone.localdate(release.start_at):
        raise serializers.ValidationError({"end_at": ["The end date must not be before the start date."]})
    successor = (
        Release.objects.filter(product_id=release.product_id, start_at__gt=release.start_at)
        .exclude(pk=release.pk)
        .order_by("start_at", "id")
        .first()
    )
    if successor is not None and end_day != timezone.localdate(successor.start_at) - timedelta(days=1):
        raise serializers.ValidationError(
            {"end_at": ["The end date must be the day before the next release start date."]}
        )
    return end_at


@transaction.atomic
def update_release_end_at(release_id: int, new_end_at):
    """
    Atualiza o campo `end_at` de uma Release.

    Como a associação entre Release e `QualityAnalysis` é definida pela janela
    temporal `[start_at, end_at]`, alterar `end_at` redefine dinamicamente quais
    AQs pertencem à release sem necessidade de atualizar registros de análise.

    :param release_id: ID da Release a ser atualizada.
    :param new_end_at: Novo valor para o campo `end_at`.
    :return: A Release atualizada.
    """
    product_id = Release.objects.values_list("product_id", flat=True).get(id=release_id)
    # Mesmo lock da criação: duas escritas não podem validar a mesma timeline
    # antiga e persistir janelas conflitantes.
    Product.objects.select_for_update().get(pk=product_id)
    release = Release.objects.get(id=release_id)
    release.end_at = validate_release_end_at(release, new_end_at)
    release.save(update_fields=["end_at"])

    return release
