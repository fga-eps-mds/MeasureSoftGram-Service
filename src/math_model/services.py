from collections import defaultdict
from typing import Dict, List, Tuple

from django.db import transaction
from django.utils import timezone
from resources import calculate_characteristics, calculate_measures, calculate_subcharacteristics, calculate_tsqmi

from math_model.models import QualityAnalysis
from math_model.serializer import CalculatedCharacteristicResultSerializer
from releases.analyses import resolve_active_release

from characteristics.models import CalculatedCharacteristic, SupportedCharacteristic
from measures.models import CalculatedMeasure, SupportedMeasure
from measures.serializers import CalculatedMeasureSerializer
from metrics.models import CollectedMetric, SupportedMetric
from metrics.serializers import CollectedMetricSerializer
from subcharacteristics.models import CalculatedSubCharacteristic, SupportedSubCharacteristic
from subcharacteristics.serializers import CalculatedSubCharacteristicSerializer
from tsqmi.models import TSQMI
from tsqmi.serializers import TSQMISerializer
from util.exceptions import MeasureSoftGramCoreException
import logging

from utils.exceptions import CalculateModelException
from utils.file_metrics import FILE_LEVEL_METRICS
from utils.runtime_metrics import RUNTIME_MEASURE_KEYS

# Métricas multi-valor (lista de floats por arquivo) — espelha
# SupportedMetric.get_latest_metric_value em metrics/models.py:46.

logger = logging.getLogger(__name__)

_LISTED_FIL_METRICS = FILE_LEVEL_METRICS
_UTS_METRICS = frozenset({"test_execution_time", "tests"})
_GITHUB_METRICS = frozenset(
    {
        "total_issues",
        "resolved_issues",
        "sum_ci_feedback_times",
        "total_builds",
    }
)


def _call_core(func, *args):
    """Chama o msgram-core e converte as exceções dele em
    CalculateModelException, que a view devolve como 400."""
    try:
        return func(*args)
    except MeasureSoftGramCoreException as exc:
        raise CalculateModelException(str(exc)) from exc


class MathModelServices:
    """
    Orquestra o cálculo do modelo matemático em duas fases:

    1. build_*: constrói entidades em memória a partir do payload da
       Action, sem tocar o banco. Permite que falhas matemáticas
       aconteçam antes de qualquer escrita.
    2. persist_all: dentro de transaction.atomic, persiste as 5 camadas
       em sequência. Falha em qualquer passo dispara rollback completo.

    A leitura de CollectedMetric do banco com janela de 20min
    (metrics/models.py:113) sai do fluxo — métricas vêm exclusivamente
    do payload, conforme Cenário 3 da US12.
    """

    def __init__(self, repository, product):
        self.repository = repository
        self.product = product
        # instante da coleta, definido em build_collected_metrics e repassado às
        # camadas calculadas em persist_all
        self.collected_at = None
        self.missing_inputs = set()
        self.release_configuration = None
        self.release = None

    # ---------- FASE 1: build em memória ----------

    def build_collected_metrics(self, data: dict) -> List[CollectedMetric]:
        """Constrói instâncias não-persistidas de CollectedMetric a
        partir do payload bruto da Action/CI (SonarQube + GitHub/GitLab)."""
        supported_metrics = {sm.key: sm for sm in SupportedMetric.objects.all()}
        # um único created_at por coleta, para que a análise seja identificável
        # por igualdade; persist_all repassa o mesmo instante às camadas calculadas
        collected_at = timezone.now()
        self.collected_at = collected_at

        process_metrics = (data.get("gitlab") or {}).get("metrics") or (data.get("github") or {}).get("metrics") or []
        sonar_components = (data.get("sonarqube") or {}).get("components") or []

        collected: List[CollectedMetric] = [
            CollectedMetric(
                metric=supported_metrics[metric["name"]],
                value=float(metric["value"]),
                repository=self.repository,
                qualifier="TRK",
                created_at=collected_at,
            )
            for metric in process_metrics
            if metric["name"] in supported_metrics and metric.get("value") is not None
        ]
        collected.extend(
            CollectedMetric(
                qualifier=component["qualifier"],
                path=component["path"],
                metric=supported_metrics[obj["metric"]],
                value=float(obj["value"]),
                repository=self.repository,
                created_at=collected_at,
            )
            for component in sonar_components
            for obj in component["measures"]
            if obj["metric"] in supported_metrics and obj.get("value") is not None
        )

        self.missing_inputs.update(metric["name"] for metric in process_metrics if metric.get("value") is None)
        self.missing_inputs.update(
            obj["metric"]
            for component in sonar_components
            for obj in component["measures"]
            if obj.get("value") is None
        )
        return collected

    @staticmethod
    def _collect_file_metric_keys(collected_metrics: List[CollectedMetric]) -> Dict[str, set]:
        """Agrupa chaves de métricas por caminho de arquivo não vazio."""
        empty_paths = {cm.path for cm in collected_metrics if cm.metric.key == "ncloc" and cm.value == 0}
        file_keys: Dict[str, set] = defaultdict(set)
        for metric in collected_metrics:
            if metric.qualifier == "FIL" and metric.path not in empty_paths:
                file_keys[metric.path].add(metric.metric.key)
        return file_keys

    def _build_measure_entry(self, measure, metric_index, file_keys: Dict[str, set]):
        """Valida insumos e monta a entrada da medida para o cálculo no core."""
        required_file_keys = {metric.key for metric in measure.metrics.all()} & _LISTED_FIL_METRICS
        for keys in file_keys.values():
            self.missing_inputs.update(required_file_keys - keys)

        metric_params = self._resolve_metric_params_in_memory(measure, metric_index)
        has_valid_params = bool(metric_params) and all(
            value is not None and (not isinstance(value, list) or len(value) > 0)
            for value in metric_params.values()
        )
        if not has_valid_params:
            self.missing_inputs.add(measure.key)
            self.missing_inputs.update(key for key, value in metric_params.items() if value is None or value == [])
            return None

        return {
            "key": measure.key,
            "metrics": [
                {
                    "key": key,
                    "value": [float(v) for v in value] if isinstance(value, list) else [float(value)],
                }
                for key, value in metric_params.items()
            ],
        }

    def build_calculated_measures(
        self,
        measure_keys: List[str],
        release_configuration,
        collected_metrics: List[CollectedMetric],
    ) -> Tuple[List[CalculatedMeasure], Dict[str, float]]:
        """Calcula medidas a partir das métricas em memória."""
        self.release_configuration = release_configuration
        metric_index = self._index_metrics_by_key(collected_metrics)

        skipped_keys = sorted(set(measure_keys).intersection(RUNTIME_MEASURE_KEYS))
        if skipped_keys:
            logger.warning(
                "Medidas de runtime excluídas do cálculo: %s. Este fluxo não fornece comparação entre releases.",
                ", ".join(skipped_keys),
            )

        qs = (
            SupportedMeasure.objects.filter(key__in=measure_keys)
            .exclude(key__in=RUNTIME_MEASURE_KEYS)
            .prefetch_related("metrics")
        )

        file_keys = self._collect_file_metric_keys(collected_metrics)
        core_params = {"measures": []}
        for measure in qs:
            entry = self._build_measure_entry(measure, metric_index, file_keys)
            if entry is not None:
                core_params["measures"].append(entry)

        calculated_result = _call_core(
            calculate_measures,
            core_params,
            release_configuration.data,
        )
        calculated_values = {m["key"]: m["value"] for m in calculated_result["measures"]}

        instances: List[CalculatedMeasure] = []
        for measure in qs:
            if measure.key not in calculated_values:
                self.missing_inputs.add(measure.key)
                continue
            instances.append(
                CalculatedMeasure(
                    measure=measure,
                    value=calculated_values[measure.key],
                    repository=self.repository,
                )
            )

        return instances, calculated_values

    def build_calculated_subcharacteristics(
        self,
        subcharacteristic_keys: List[str],
        release_configuration,
        measure_values: Dict[str, float],
    ) -> Tuple[List[CalculatedSubCharacteristic], Dict[str, float]]:
        """Calcula subcaracterísticas a partir das medidas em memória."""
        qs = SupportedSubCharacteristic.objects.filter(key__in=subcharacteristic_keys).prefetch_related("measures")

        core_params = {"subcharacteristics": []}
        for subchar in qs:
            measure_params = self._resolve_measure_params_in_memory(
                subchar,
                release_configuration,
                measure_values,
            )
            if not measure_params:
                continue
            core_params["subcharacteristics"].append(
                {
                    "key": subchar.key,
                    "measures": measure_params,
                }
            )

        calculated_result = _call_core(calculate_subcharacteristics, core_params)
        calculated_values = {s["key"]: s["value"] for s in calculated_result["subcharacteristics"]}

        instances: List[CalculatedSubCharacteristic] = []
        for subchar in qs:
            if subchar.key not in calculated_values:
                continue
            instances.append(
                CalculatedSubCharacteristic(
                    subcharacteristic=subchar,
                    value=calculated_values[subchar.key],
                    repository=self.repository,
                )
            )

        return instances, calculated_values

    def build_calculated_characteristics(
        self,
        characteristic_keys: List[str],
        release_configuration,
        subcharacteristic_values: Dict[str, float],
    ) -> Tuple[List[CalculatedCharacteristic], Dict[str, float]]:
        """Calcula características a partir das subcaracterísticas
        em memória."""
        qs = SupportedCharacteristic.objects.filter(key__in=characteristic_keys).prefetch_related("subcharacteristics")

        core_params = {"characteristics": []}
        for char in qs:
            subchars_params = self._resolve_subcharacteristic_params_in_memory(
                char,
                release_configuration,
                subcharacteristic_values,
            )
            if not subchars_params:
                continue
            core_params["characteristics"].append(
                {
                    "key": char.key,
                    "subcharacteristics": subchars_params,
                }
            )

        calculated_result = _call_core(calculate_characteristics, core_params)
        calculated_values = {c["key"]: c["value"] for c in calculated_result["characteristics"]}

        instances: List[CalculatedCharacteristic] = []
        for char in qs:
            if char.key not in calculated_values:
                continue
            instances.append(
                CalculatedCharacteristic(
                    characteristic=char,
                    value=calculated_values[char.key],
                    repository=self.repository,
                )
            )

        return instances, calculated_values

    def build_tsqmi(
        self,
        release_configuration,
        characteristic_values: Dict[str, float],
    ) -> TSQMI:
        """Calcula o TSQMI final a partir das características em memória.

        Retorna instância não persistida.
        """
        chars_params = []
        for char_data in release_configuration.data["characteristics"]:
            key = char_data["key"]
            weight = release_configuration.get_characteristic_weight(key)
            if weight and key in characteristic_values:
                chars_params.append(
                    {
                        "key": key,
                        "value": characteristic_values.get(key),
                        "weight": weight,
                    }
                )

        if not chars_params:
            raise CalculateModelException("Nenhuma característica calculável com as métricas fornecidas.")

        core_params = {
            "tsqmi": {"key": "tsqmi", "characteristics": chars_params},
        }
        calculated_result = _call_core(calculate_tsqmi, core_params)
        tsqmi_value = calculated_result.get("tsqmi")[0]["value"]

        return TSQMI(repository=self.repository, value=tsqmi_value)

    # ---------- FASE 2: persistência atômica ----------

    @transaction.atomic
    def persist_all(
        self,
        collected_metrics: List[CollectedMetric],
        calculated_measures: List[CalculatedMeasure],
        calculated_subchars: List[CalculatedSubCharacteristic],
        calculated_chars: List[CalculatedCharacteristic],
        tsqmi: TSQMI,
    ) -> dict:
        """Persiste as 5 camadas em uma única transação atômica.

        Falha em qualquer bulk_create dispara rollback completo via
        propagação de exceção pra fora do @transaction.atomic.

        As camadas calculadas recebem o created_at das métricas da coleta, para
        que todas as linhas de uma análise tenham o mesmo instante.
        """
        created_at = self.collected_at or timezone.now()
        # Lock do repositório serializa persistências concorrentes da Action.
        type(self.repository).objects.select_for_update().get(pk=self.repository.pk)
        release = resolve_active_release(self.repository, created_at)
        if getattr(self, "release_resolved", False) and release != self.release:
            raise CalculateModelException("A release ativa mudou durante o cálculo; envie a coleta novamente.")
        analysis = QualityAnalysis.objects.create(
            repository=self.repository,
            release=release,
            release_configuration=self.release_configuration,
            created_at=created_at,
            is_partial=bool(self.missing_inputs),
            missing_inputs=sorted(self.missing_inputs),
        )
        for instance in (*collected_metrics, *calculated_measures, *calculated_subchars, *calculated_chars, tsqmi):
            if instance.repository_id != self.repository.pk:
                raise CalculateModelException("Camada pertence a outro repositório.")
            instance.analysis = analysis
        if self.collected_at is not None:
            for instance in (*calculated_measures, *calculated_subchars, *calculated_chars, tsqmi):
                instance.created_at = self.collected_at

        saved_metrics = CollectedMetric.objects.bulk_create(collected_metrics)
        saved_measures = CalculatedMeasure.objects.bulk_create(calculated_measures)
        saved_subchars = CalculatedSubCharacteristic.objects.bulk_create(
            calculated_subchars,
        )
        saved_chars = CalculatedCharacteristic.objects.bulk_create(
            calculated_chars,
        )
        tsqmi.save()

        return {
            "analysis": analysis.pk,
            "release": analysis.release_id,
            "is_partial": analysis.is_partial,
            "missing_inputs": analysis.missing_inputs,
            **(
                {"warning": "Nenhuma release ativa; análise salva no histórico do repositório."}
                if release is None
                else {}
            ),
            "metrics": CollectedMetricSerializer(saved_metrics, many=True).data,
            "measures": CalculatedMeasureSerializer(saved_measures, many=True).data,
            "subcharacteristics": CalculatedSubCharacteristicSerializer(
                saved_subchars,
                many=True,
            ).data,
            "characteristics": CalculatedCharacteristicResultSerializer(
                saved_chars,
                many=True,
            ).data,
            "tsqmi": TSQMISerializer(tsqmi).data,
        }

    # ---------- helpers in-memory ----------

    @staticmethod
    def _index_metrics_by_key(
        collected_metrics: List[CollectedMetric],
    ) -> Dict[str, List[CollectedMetric]]:
        """Agrupa métricas por SupportedMetric.key."""
        index: Dict[str, List[CollectedMetric]] = defaultdict(list)
        for cm in collected_metrics:
            index[cm.metric.key].append(cm)
        return index

    @staticmethod
    def _align_listed_metrics_by_path(
        measure_key: str,
        listed_keys: List[str],
        metric_index: Dict[str, List[CollectedMetric]],
        empty_paths: set,
    ):
        """O msgram-core emparelha as métricas por arquivo pela posição
        (ex.: complexity[i] com functions[i]). Quando a medida usa mais
        de uma métrica por arquivo, só entram os arquivos que têm todas
        elas, na mesma ordem de caminho. Retorna None com uma métrica só."""
        if len(listed_keys) < 2:
            return None

        # chave (caminho, ocorrência): não colapsa entradas com o mesmo caminho
        values_by_path: Dict[str, Dict[Tuple[str, int], float]] = {}
        for key in listed_keys:
            occurrences: Dict[str, int] = defaultdict(int)
            values_by_path[key] = {}
            for cm in metric_index.get(key, []):
                if cm.qualifier != "FIL" or cm.path in empty_paths:
                    continue
                path = cm.path or ""
                values_by_path[key][(path, occurrences[path])] = cm.value
                occurrences[path] += 1

        all_paths = set().union(*(values_by_path[key].keys() for key in listed_keys))
        common_paths = sorted(set.intersection(*(set(values_by_path[key]) for key in listed_keys)))
        skipped = len(all_paths) - len(common_paths)
        if skipped:
            logger.info(
                "Medida %s: %d arquivo(s) sem todas as métricas (%s) ficaram de fora.",
                measure_key,
                skipped,
                ", ".join(listed_keys),
            )
        return {key: [values_by_path[key][path] for path in common_paths] for key in listed_keys}

    @staticmethod
    def _resolve_metric_params_in_memory(
        measure: SupportedMeasure,
        metric_index: Dict[str, List[CollectedMetric]],
    ) -> Dict[str, object]:
        """Substitui SupportedMeasure.get_latest_metric_params(repo)
        lendo do índice em memória.

        Replica a lógica de SupportedMetric.get_latest_metric_value
        (metrics/models.py:46) sem janela de 20min e sem ir ao banco.

        Resolve também o write/read TRK/FIL inconsistente (Service #9):
        métricas GitHub são escritas com qualifier='TRK' em
        build_collected_metrics e lidas aqui também filtrando 'TRK'
        — coerente em ambas as pontas.
        """
        # arquivos com ncloc=0 são excluídos das métricas listed FIL,
        # espelhando metrics/models.py:125-141.
        empty_paths = {cm.path for cm in metric_index.get("ncloc", []) if cm.qualifier == "FIL" and cm.value == 0}

        metric_keys = [sm.key for sm in measure.metrics.all()]

        listed_keys = [key for key in metric_keys if key in _LISTED_FIL_METRICS]
        aligned = MathModelServices._align_listed_metrics_by_path(measure.key, listed_keys, metric_index, empty_paths)

        params: Dict[str, object] = {}
        for key in metric_keys:
            cms = metric_index.get(key, [])

            if key in _LISTED_FIL_METRICS:
                # Lista de valores (1 por arquivo). Vazia se ausente —
                # msgram-core mantém como lista (não desempacota com len!=1)
                # e medidas como passed_tests retornam 0.0 nesse caso.
                if aligned is None:
                    params[key] = [cm.value for cm in cms if cm.qualifier == "FIL" and cm.path not in empty_paths]
                else:
                    params[key] = aligned[key]
            elif key in _UTS_METRICS:
                params[key] = [cm.value for cm in cms if cm.qualifier == "UTS"]
            elif key in _GITHUB_METRICS:
                value = next(
                    (cm.value for cm in cms if cm.qualifier == "TRK"),
                    None,
                )
                params[key] = value
            else:
                value = next(
                    (cm.value for cm in cms if cm.qualifier == "TRK"),
                    None,
                )
                params[key] = value

        return params

    @staticmethod
    def _resolve_measure_params_in_memory(
        subchar: SupportedSubCharacteristic,
        release_configuration,
        measure_values: Dict[str, float],
    ) -> List[dict]:
        """Substitui SupportedSubCharacteristic.get_latest_measure_params
        (subcharacteristics/models.py:50) lendo do dict em memória."""
        params = []
        for measure in subchar.measures.all():
            weight = release_configuration.get_measure_weight(measure.key)
            if weight and measure.key in measure_values:
                params.append(
                    {
                        "key": measure.key,
                        "value": measure_values.get(measure.key),
                        "weight": weight,
                    }
                )
        return params

    @staticmethod
    def _resolve_subcharacteristic_params_in_memory(
        char: SupportedCharacteristic,
        release_configuration,
        subchar_values: Dict[str, float],
    ) -> List[dict]:
        """Substitui SupportedCharacteristic.get_latest_subcharacteristics_params
        (characteristics/models.py:65) lendo do dict em memória."""
        params = []
        for subchar in char.subcharacteristics.all():
            weight = release_configuration.get_subcharacteristic_weight(
                subchar.key,
            )
            if weight and subchar.key in subchar_values:
                params.append(
                    {
                        "key": subchar.key,
                        "value": subchar_values.get(subchar.key),
                        "weight": weight,
                    }
                )
        return params
