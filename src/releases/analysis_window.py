"""
Seleção de Análises de Qualidade (QualityAnalysis / AQ) pela janela temporal da Release.

Contrato arquitetural
---------------------
Neste serviço, uma `Release` **não possui vínculo direto por chave estrangeira** na tabela
`QualityAnalysis`. Em vez disso, a `Release` atua como uma **janela de tempo**
(`[start_at, end_at]`, ambos os extremos inclusive no fuso local `settings.TIME_ZONE`) sobre
o histórico contínuo de execuções de qualidade dos repositórios.

Por que usar `QualityAnalysis` como unidade central da janela?
1. **Atomicidade entre camadas:** cada execução da Action cria uma única `QualityAnalysis`
   que referencia todas as 5 camadas geradas naquele cálculo (`CollectedMetric`,
   `CalculatedMeasure`, `CalculatedSubCharacteristic`, `CalculatedCharacteristic` e `TSQMI`).
2. **Consistência nas consultas:** ao resolver primeiro a `QualityAnalysis` mais recente de
   cada repositório dentro da janela da release (via `get_latest_release_analyses`) e filtrar
   as camadas filhas por `analysis_id`, garantimos que nenhum endpoint misture métricas,
   medidas, subcaracterísticas, características ou TSQMI de execuções diferentes.
3. **Isolamento por repositório e janela:** cada repositório tem sua própria linha do tempo
   de AQs. Se nenhuma `QualityAnalysis` existir dentro de `[start_at, end_at]` para um
   repositório, as consultas retornam vazio (sem herdar dados fora do período).
4. **Comparação por data local (`created_at__date`):** as datas `start_at` e `end_at` da
   `Release` são gravadas à meia-noite (`00:00:00`). Comparar apenas a parte de data no fuso
   local evita descartar análises coletadas durante o último dia (`end_at`).
"""

from django.db.models import QuerySet
from django.utils import timezone

from math_model.models import QualityAnalysis
from releases.models import Release


def _release_date_bounds(release: Release):
    """Retorna `(start_date, end_date)` da release no fuso local do projeto."""
    return (
        timezone.localtime(release.start_at).date(),
        timezone.localtime(release.end_at).date(),
    )


def filter_release_window(queryset: QuerySet, release: Release) -> QuerySet:
    """
    Restringe um queryset de `QualityAnalysis` (ou qualquer model com `created_at`)
    à janela temporal `[start_at, end_at]` da release, ambos os dias inclusive no
    fuso local do projeto.
    """
    start_date, end_date = _release_date_bounds(release)
    return queryset.filter(
        created_at__date__gte=start_date,
        created_at__date__lte=end_date,
    )


def get_release_analyses(release: Release, repository_ids) -> QuerySet:
    """
    Retorna todas as `QualityAnalysis` dos repositórios informados cuja coleta
    ocorreu dentro da janela `[start_at, end_at]` da release.
    """
    return filter_release_window(
        QualityAnalysis.objects.filter(repository_id__in=repository_ids),
        release,
    )


def get_release_analyses_history(release: Release, repository_ids) -> QuerySet:
    """
    Histórico cronológico (`created_at`, `id` crescentes) de todas as
    `QualityAnalysis` dos repositórios informados dentro da janela da release.
    """
    return get_release_analyses(release, repository_ids).order_by("created_at", "id")


def get_latest_release_analyses(release: Release, repository_ids) -> QuerySet:
    """
    Retorna a `QualityAnalysis` mais recente de cada repositório dentro da janela
    da release, usando `DISTINCT ON (repository_id)` do PostgreSQL ordenado por
    `(-created_at, -id)` para desempate determinístico.
    """
    return (
        get_release_analyses(release, repository_ids)
        .order_by("repository_id", "-created_at", "-id")
        .distinct("repository_id")
    )


def filter_release_analyses(queryset: QuerySet, release: Release) -> QuerySet:
    """
    Restringe um queryset de qualquer uma das 5 camadas filhas (`CollectedMetric`,
    `CalculatedMeasure`, `CalculatedSubCharacteristic`, `CalculatedCharacteristic`
    ou `TSQMI`) apenas aos registros pertencentes a `QualityAnalysis` coletadas
    dentro da janela `[start_at, end_at]` da release.
    """
    start_date, end_date = _release_date_bounds(release)
    return queryset.filter(
        analysis__created_at__date__gte=start_date,
        analysis__created_at__date__lte=end_date,
    )


def latest_analysis_records(queryset: QuerySet, release: Release, repository_ids) -> QuerySet:
    """
    Restringe um queryset de camada filha aos registros vinculados à
    `QualityAnalysis` mais recente de cada repositório na janela da release.

    Se a `QualityAnalysis` mais recente de um repositório for parcial e não tiver
    registros na camada consultada, ela não busca valores em análises anteriores.
    """
    latest_ids = get_latest_release_analyses(release, repository_ids).values("id")
    return queryset.filter(analysis_id__in=latest_ids)
