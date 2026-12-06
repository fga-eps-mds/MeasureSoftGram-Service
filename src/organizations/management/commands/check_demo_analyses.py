"""Audita a massa local de demonstração, sem alterar registros (Task 36.05)."""

from collections import defaultdict
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import F, Q
from django.utils import timezone

from characteristics.models import CalculatedCharacteristic
from math_model.models import QualityAnalysis
from measures.models import CalculatedMeasure, SupportedMeasure
from metrics.models import CollectedMetric
from organizations.management.commands.load_initial_data import Command as LoadInitialData
from release_configuration.models import ReleaseConfiguration
from releases.analysis_window import get_release_analyses
from releases.entity_analysis import get_release_repositories
from releases.models import Release
from subcharacteristics.models import CalculatedSubCharacteristic
from tsqmi.models import TSQMI

LAYERS = (CollectedMetric, CalculatedMeasure, CalculatedSubCharacteristic, CalculatedCharacteristic, TSQMI)


class Command(BaseCommand):
    help = "Valida configuração, cinco camadas, timestamps e janelas da massa de demonstração (sem escrita)."

    def handle(self, *args, **options):
        scope = LoadInitialData()
        analyses = QualityAnalysis.objects.filter(repository__in=scope.demo_repositories())
        if not analyses.exists():
            raise CommandError("Nenhuma AQ de demonstração encontrada.")

        errors = self.check_configuration(analyses) + self.check_layers(analyses)
        errors.extend(self.check_configured_entities(analyses))
        covered, timeline_errors = self.check_timeline(scope)
        errors.extend(timeline_errors)
        if errors:
            for error in errors:
                self.stderr.write(error)
            raise CommandError("Massa de demonstração inconsistente.")
        self.stdout.write(
            self.style.SUCCESS(
                f"{analyses.count()} AQs completas; {len(covered)} dentro de releases; "
                f"{analyses.exclude(pk__in=covered).count()} fora das janelas/seleções. Nenhum registro alterado."
            )
        )

    def check_configuration(self, analyses):
        errors = []
        invalid_config = analyses.filter(
            Q(release_configuration__isnull=True) | ~Q(release_configuration__product_id=F("repository__product_id"))
        ).count()
        if invalid_config:
            errors.append(f"AQs sem configuração válida do produto: {invalid_config}")
        partial = analyses.filter(Q(is_partial=True) | ~Q(missing_inputs=[])).count()
        if partial:
            errors.append(f"AQs parciais ou com entradas ausentes: {partial}")
        return errors

    def check_layers(self, analyses):
        errors = []
        for model in LAYERS:
            rows = model.objects.filter(analysis__in=analyses)
            missing = analyses.exclude(pk__in=rows.values("analysis_id")).count()
            mismatched = rows.exclude(
                repository_id=F("analysis__repository_id"), created_at=F("analysis__created_at")
            ).count()
            if missing or mismatched:
                errors.append(f"{model.__name__}: {missing} AQs sem camada; {mismatched} registros inconsistentes")
            if model is not CollectedMetric and rows.exclude(value__gte=0, value__lte=1).exists():
                errors.append(f"{model.__name__}: valores calculados fora de [0, 1]")
        return errors

    def check_timeline(self, scope):
        errors = []
        previous = {}
        covered = set()
        for release in Release.objects.filter(product__in=scope.demo_products()).order_by("product_id", "start_at"):
            start, end = timezone.localdate(release.start_at), timezone.localdate(release.end_at)
            if end < start or (
                release.product_id in previous and start != previous[release.product_id] + timedelta(days=1)
            ):
                errors.append(f"Release {release.pk}: janela inválida ou timeline descontínua")
            previous[release.product_id] = end
            repositories = [repository.pk for repository in get_release_repositories(release)]
            covered.update(get_release_analyses(release, repositories).values_list("pk", flat=True))
        return covered, errors

    def check_configured_entities(self, analyses):
        """Também detecta a remoção de uma entidade de uma camada ainda não vazia."""
        errors = []
        configs = ReleaseConfiguration.objects.filter(quality_analyses__in=analyses).distinct()
        for config in configs:
            chars = config.data.get("characteristics", [])
            subchars = [item for char in chars for item in char.get("subcharacteristics", [])]
            measures = [item for subchar in subchars for item in subchar.get("measures", [])]
            expected = (
                (CalculatedCharacteristic, "characteristic", {item["key"] for item in chars}),
                (CalculatedSubCharacteristic, "subcharacteristic", {item["key"] for item in subchars}),
                (CalculatedMeasure, "measure", {item["key"] for item in measures}),
            )
            ids = list(analyses.filter(release_configuration=config).values_list("pk", flat=True))
            for model, field, keys in expected:
                actual = self.entity_keys(model, field, ids)
                invalid = sum(actual[analysis_id] != keys for analysis_id in ids)
                if invalid:
                    errors.append(f"{model.__name__}: {invalid} AQs com entidades diferentes da configuração")
            metric_keys = set(
                SupportedMeasure.objects.filter(key__in={item["key"] for item in measures}).values_list(
                    "metrics__key", flat=True
                )
            )
            actual = self.entity_keys(CollectedMetric, "metric", ids)
            if any(not metric_keys.issubset(actual[analysis_id]) for analysis_id in ids):
                errors.append("CollectedMetric: métricas da configuração ausentes")
        return errors

    def entity_keys(self, model, field, ids):
        actual = defaultdict(set)
        for analysis_id, key in model.objects.filter(analysis_id__in=ids).values_list("analysis_id", f"{field}__key"):
            actual[analysis_id].add(key)
        return actual
