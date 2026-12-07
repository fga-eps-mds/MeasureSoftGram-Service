from core.transformations import diff
from django.db import transaction
from django.db.models import OuterRef, Prefetch, Subquery
from drf_yasg.utils import swagger_auto_schema
from rest_framework import serializers, status, viewsets
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import action
from rest_framework.generics import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from characteristics.models import CalculatedCharacteristic
from entity_trees.services import resolve_release_configuration
from organizations.mixins import UserScopedMixin
from organizations.models import Product
from releases.analysis_distribution import LEVELS as DISTRIBUTION_LEVELS
from releases.analysis_distribution import TSQMI_LEVEL, EntityNotConfigured, get_analysis_distribution
from releases.analysis_window import latest_analysis_records
from releases.correlation import LEVELS as CORRELATION_LEVELS
from releases.correlation import get_correlation
from releases.dashboard import (
    get_product_tsqmi_release_history,
    get_release_repositories_tsqmi,
    get_release_summary,
)
from releases.entity_analysis import (
    LEVELS,
    MetricWithoutRepositoryValue,
    get_entity_analysis,
    get_entity_catalog,
    get_release_repositories,
)
from releases.entity_matrix import MATRIX_LEVELS, get_entity_matrix
from releases.models import Release
from releases.response_serializers import (
    AnalysisDistributionSerializer,
    CorrelationSerializer,
    EntityAnalysisSerializer,
    EntityCatalogSerializer,
    EntityMatrixSerializer,
    NextStartDateSerializer,
    ReleaseAnalysisDataSerializer,
    ReleaseRepositoriesTsqmiSerializer,
    ReleaseSummarySerializer,
    TsqmiReleaseHistorySerializer,
)
from releases.serializers import CheckReleaseSerializer, ReleaseAllSerializer, ReleaseSerializer
from releases.service import (
    calculate_diff,
    get_accomplished_values,
    get_arrays_diff,
    get_next_release_start_at,
    get_norm_diff,
    get_planned_values,
    get_process_calculated_characteristics,
    is_release_deletable,
    update_release_end_at,
)

RELEASE_ID_REQUIRED = "O parâmetro release_id é obrigatório."
RELEASE_NOT_FOUND = "Release não encontrada"


class ReleaseModelViewSet(UserScopedMixin, viewsets.ModelViewSet):
    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated,)

    queryset = Release.objects.all()
    serializer_class = ReleaseSerializer

    def get_queryset(self):
        product = self.get_product()

        # quem só vê alguns repositórios do produto não recebe os ids dos demais em `repositories_ids`
        visible = self.get_visible_repositories(product)
        return (
            Release.objects.filter(product=product)
            .annotate(
                _latest_release_id=Subquery(
                    Release.objects.filter(product_id=OuterRef("product_id"))
                    .order_by("-end_at", "-id")
                    .values("pk")[:1]
                )
            )
            .select_related("goal", "created_by")
            .prefetch_related(Prefetch("repositories", queryset=visible))
        )

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        product = self.get_product()
        # Mesmo lock da criação/edição: uma nova janela não pode aparecer
        # entre a validação de "última release" e o DELETE.
        Product.objects.select_for_update().get(pk=product.pk)
        instance = self.get_object()
        if not is_release_deletable(instance):
            raise serializers.ValidationError({"detail": "Apenas a última release do produto pode ser excluída."})
        # AQs e suas cinco camadas não possuem FK para Release: apenas a janela sai.
        self.perform_destroy(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @swagger_auto_schema(responses={200: NextStartDateSerializer})
    @action(detail=False, methods=["get"], url_path="next-start-date", pagination_class=None)
    def next_start_date(self, request, *args, **kwargs):
        product = self.get_product()
        next_start = get_next_release_start_at(product)
        return Response(
            {
                "next_start_at": next_start.isoformat() if next_start is not None else None,
                "has_previous_release": next_start is not None,
            }
        )

    @action(detail=False, methods=["get"], url_path="is-valid")
    def check_release(self, request, *args, **kwargs):
        product = self.get_product()

        name_release = request.query_params.get("nome")
        init_date = request.query_params.get("dt-inicial")
        final_date = request.query_params.get("dt-final")

        serializer = CheckReleaseSerializer(
            data={
                "nome": name_release,
                "dt_inicial": init_date,
                "dt_final": final_date,
            }  # type: ignore
        )
        serializer.is_valid(raise_exception=True)

        release = Release.objects.filter(
            product=product,
            release_name=name_release,
        ).first()

        if release:
            return Response(
                data={"detail": "Já existe uma release com este nome"},
                status=400,
            )

        release = Release.objects.filter(
            product=product,
            start_at__lte=final_date,
            end_at__gte=init_date,
        )

        if release.count() > 1:
            return Response(
                data={"detail": "Já existem múltiplas releases neste período"},
                status=400,
            )
        elif release:
            release_data = ReleaseSerializer(release.first()).data
            return Response(
                data={
                    "detail": "Já existe uma release neste período",
                    "release": release_data,
                },
                status=400,
            )

        return Response({"message": "Parametros válidos para criação de Release"})

    @action(
        detail=False,
        methods=["get"],
        url_path=r"(?P<id>\d+)/planeed-x-accomplished",
    )
    def planned_x_accomplished(self, request, id=None, *args, **kwargs):
        if id:
            id = int(id)
        else:
            return Response({"detail": "Id da release não informado"}, status=400)

        accomplished = {}
        # só releases do produto da URL, e só os repositórios que o usuário pode ver
        release = self.get_queryset().filter(id=id).first()
        if release is None:
            return Response({"detail": RELEASE_NOT_FOUND}, status=404)
        visible_ids = [
            repository.id
            for repository in get_release_repositories(release, self.get_visible_repositories(release.product))
        ]
        result_calculated = latest_analysis_records(
            CalculatedCharacteristic.objects.filter(repository_id__in=visible_ids), release, visible_ids
        )
        accomplished = get_process_calculated_characteristics(list(result_calculated))
        if len(accomplished.keys()) > 0:
            for key_repository in accomplished:
                arrays_rp_rd = get_arrays_diff(release.goal.data, accomplished[key_repository])
                result = diff(arrays_rp_rd[0], arrays_rp_rd[1])
                accomplished[key_repository] = result
        else:
            accomplished = None

        if release:
            serializer = ReleaseAllSerializer(release)
            return Response(
                {
                    "release": serializer.data,
                    "planned": {
                        "reliability": release.goal.data["reliability"] / 100,
                        "maintainability": release.goal.data["maintainability"] / 100,
                    },
                    "accomplished": accomplished,
                }
            )
        else:
            return Response({"detail": RELEASE_NOT_FOUND}, status=404)

    @swagger_auto_schema(responses={200: ReleaseAnalysisDataSerializer})
    @action(detail=True, methods=["get"])
    def analysis_data(self, request, pk=None, *args, **kwargs):
        release_id = pk

        release = self.get_queryset().filter(id=release_id).first()

        if release is None:
            return Response({"detail": RELEASE_NOT_FOUND}, status=404)

        repositories_ids = [
            repository.id
            for repository in get_release_repositories(release, self.get_visible_repositories(release.product))
        ]

        serialized_release = ReleaseAllSerializer(release).data
        planned_values = get_planned_values(release)
        accomplished_values = get_accomplished_values(release, repositories_ids)
        accomplished_with_norm_diff = get_norm_diff(planned_values, accomplished_values)
        accomplished_values_with_diff_and_norm_diff = calculate_diff(planned_values, accomplished_with_norm_diff)

        return Response(
            {
                "release": serialized_release,
                "planned": planned_values,
                "accomplished": accomplished_values_with_diff_and_norm_diff,
            }
        )

    @action(detail=True, methods=["put"], url_path="update-end-at")
    def update_end_at(self, request, pk=None, *args, **kwargs):
        # Obtendo o novo valor de end_at da requisição
        new_end_at = request.data.get("end_at")

        if not new_end_at:
            return Response({"detail": "O campo end_at é obrigatório."}, status=400)

        # só releases do produto da URL (escrita exige ser membro da organização)
        if not self.get_queryset().filter(id=pk).exists():
            return Response({"detail": RELEASE_NOT_FOUND}, status=404)

        # Utilizando o serviço para atualizar o end_at
        release = update_release_end_at(pk, new_end_at)  # type: ignore

        if release:
            serializer = self.get_serializer(release)
            return Response(serializer.data, status=200)
        else:
            return Response({"detail": RELEASE_NOT_FOUND}, status=404)


class ReleaseScopedMixin(UserScopedMixin):
    def get_release(self):
        """Release do parâmetro `release_id`, dentro do produto da URL. `None` se o parâmetro faltar."""
        release_id = self.request.query_params.get("release_id")
        if not release_id or not release_id.isdigit():
            return None
        return get_object_or_404(
            Release.objects.select_related("goal", "product"),
            id=int(release_id),
            product=self.get_product(),
        )


class EntityAnalysisViewSet(ReleaseScopedMixin, viewsets.ViewSet):
    """
    Análise por entidade (US21.02): valor de uma entidade do modelo em cada
    repositório do produto, numa release, com os filhos da entidade, e o mapa de
    calor repositório × entidades de um nível (`matrix/`).
    """

    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated,)

    @swagger_auto_schema(responses={200: EntityAnalysisSerializer})
    def list(self, request, *args, **kwargs):
        level = request.query_params.get("level")
        key = request.query_params.get("key")

        if level not in LEVELS:
            return Response({"detail": f"O parâmetro level deve ser um de: {', '.join(LEVELS)}."}, status=400)
        if not key:
            return Response({"detail": "O parâmetro key é obrigatório."}, status=400)

        release = self.get_release()
        if release is None:
            return Response({"detail": RELEASE_ID_REQUIRED}, status=400)

        configuration = resolve_release_configuration(release.product, release)
        visible = self.get_visible_repositories(release.product)
        try:
            analysis = get_entity_analysis(release, configuration, level, key, visible) if configuration else None
        except MetricWithoutRepositoryValue:
            return Response({"detail": "Esta métrica não tem valor por repositório."}, status=400)
        if analysis is None:
            return Response({"detail": "Entidade não faz parte da configuração da release."}, status=404)

        return Response(analysis)

    @swagger_auto_schema(responses={200: EntityCatalogSerializer})
    @action(detail=False, methods=["get"])
    def entities(self, request, *args, **kwargs):
        release = self.get_release()
        if release is None:
            return Response({"detail": RELEASE_ID_REQUIRED}, status=400)

        configuration = resolve_release_configuration(release.product, release)
        if configuration is None:
            return Response({level: [] for level in LEVELS})

        return Response(get_entity_catalog(release, configuration, self.get_visible_repositories(release.product)))

    @swagger_auto_schema(responses={200: EntityMatrixSerializer})
    @action(detail=False, methods=["get"])
    def matrix(self, request, *args, **kwargs):
        level = request.query_params.get("level")
        if level not in MATRIX_LEVELS:
            return Response({"detail": f"O parâmetro level deve ser um de: {', '.join(MATRIX_LEVELS)}."}, status=400)

        release = self.get_release()
        if release is None:
            return Response({"detail": RELEASE_ID_REQUIRED}, status=400)

        configuration = resolve_release_configuration(release.product, release)
        visible = self.get_visible_repositories(release.product)
        return Response(get_entity_matrix(release, configuration, level, visible))


class AnalysisDistributionViewSet(ReleaseScopedMixin, viewsets.ViewSet):
    """
    Distribuição estatística (US21.03): valores de uma entidade do modelo e dos
    filhos dela entre as análises de um repositório, dentro da release.
    """

    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated,)

    @swagger_auto_schema(responses={200: AnalysisDistributionSerializer})
    def list(self, request, *args, **kwargs):
        level = request.query_params.get("level")
        key = request.query_params.get("key")
        repository_id = request.query_params.get("repository_id")

        if level not in DISTRIBUTION_LEVELS:
            return Response(
                {"detail": f"O parâmetro level deve ser um de: {', '.join(DISTRIBUTION_LEVELS)}."}, status=400
            )
        if level != TSQMI_LEVEL and not key:
            return Response({"detail": "O parâmetro key é obrigatório abaixo do TSQMI."}, status=400)
        if not repository_id or not repository_id.isdigit():
            return Response({"detail": "O parâmetro repository_id é obrigatório."}, status=400)

        release = self.get_release()
        if release is None:
            return Response({"detail": RELEASE_ID_REQUIRED}, status=400)
        repository = get_object_or_404(self.get_visible_repositories(release.product), id=int(repository_id))

        configuration = resolve_release_configuration(release.product, release)
        try:
            distribution = get_analysis_distribution(release, repository, configuration, level, key)
        except EntityNotConfigured:
            return Response({"detail": "Entidade não faz parte da configuração da release."}, status=400)
        except MetricWithoutRepositoryValue:
            return Response({"detail": "Esta métrica não tem valor por análise."}, status=400)

        return Response(distribution)


class CorrelationViewSet(UserScopedMixin, viewsets.ViewSet):
    """
    Relações e correlações (US21.04): correlação entre as características (ou
    subcaracterísticas) de um repositório ao longo das releases.
    """

    authentication_classes = (TokenAuthentication,)
    permission_classes = (IsAuthenticated,)

    @swagger_auto_schema(responses={200: CorrelationSerializer})
    def list(self, request, *args, **kwargs):
        level = request.query_params.get("level", CORRELATION_LEVELS[0])
        repository_id = request.query_params.get("repository_id")

        if level not in CORRELATION_LEVELS:
            return Response(
                {"detail": f"O parâmetro level deve ser um de: {', '.join(CORRELATION_LEVELS)}."}, status=400
            )
        if not repository_id or not repository_id.isdigit():
            return Response({"detail": "O parâmetro repository_id é obrigatório."}, status=400)

        product = self.get_product()
        repository = get_object_or_404(self.get_visible_repositories(product), id=int(repository_id))

        return Response(get_correlation(repository, level))


class ReleaseDashboardViewSet(ReleaseScopedMixin, viewsets.ViewSet):
    """
    Visão Geral de Qualidade por release (US07.01): totais e Indicador Total da Qualidade
    (TSQMI) por repositório. O planejado × realizado e o radar usam o analysis_data da
    release. Qualquer membro da organização tem acesso.
    """

    permission_classes = (IsAuthenticated,)

    @swagger_auto_schema(responses={200: ReleaseSummarySerializer})
    @action(detail=False, methods=["get"])
    def summary(self, request, *args, **kwargs):
        release = self.get_release()
        if release is None:
            return Response({"detail": RELEASE_ID_REQUIRED}, status=400)

        configuration = resolve_release_configuration(release.product, release)
        visible = self.get_visible_repositories(release.product)
        return Response(get_release_summary(release, configuration, visible))

    @swagger_auto_schema(responses={200: ReleaseRepositoriesTsqmiSerializer})
    @action(detail=False, methods=["get"])
    def characteristics(self, request, *args, **kwargs):
        release = self.get_release()
        if release is None:
            return Response({"detail": RELEASE_ID_REQUIRED}, status=400)

        visible = self.get_visible_repositories(release.product)
        return Response(get_release_repositories_tsqmi(release, visible))


class ProductTsqmiReleaseHistoryViewSet(UserScopedMixin, viewsets.ViewSet):
    """
    Histórico do TSQMI dos repositórios do produto, com um ponto por release
    (US06.01). Sem `repository_id`, vêm todos os repositórios do produto.
    """

    permission_classes = (IsAuthenticated,)

    @swagger_auto_schema(responses={200: TsqmiReleaseHistorySerializer})
    def list(self, request, *args, **kwargs):
        product = self.get_product()
        repository_id = request.query_params.get("repository_id")
        # quem só tem acesso a alguns repositórios do produto vê o histórico só deles
        repositories = self.get_visible_repositories(product).order_by("name", "id")

        if repository_id:
            if not repository_id.isdigit():
                return Response({"detail": "O parâmetro repository_id deve ser um número."}, status=400)
            repositories = [get_object_or_404(repositories, id=int(repository_id))]

        return Response(get_product_tsqmi_release_history(product, list(repositories)))
