"""Upgrade de banco populado: preservação de dados, consolidação e visibilidade nos dashboards."""

from datetime import timedelta

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from characteristics.models import CalculatedCharacteristic
from math_model.models import QualityAnalysis
from measures.models import CalculatedMeasure
from metrics.models import CollectedMetric
from releases.analysis_window import latest_analysis_records
from releases.dashboard import get_latest_tsqmis
from releases.models import Release
from subcharacteristics.models import CalculatedSubCharacteristic
from tsqmi.models import TSQMI

LIVE_LAYER_MODELS = (
    CollectedMetric,
    CalculatedMeasure,
    CalculatedSubCharacteristic,
    CalculatedCharacteristic,
    TSQMI,
)


class LegacyAnalysisMigrationTest(TransactionTestCase):
    def _assert_dashboard_visibility(self, release_pk, repo_pk, expected_value=0.6):
        live_release = Release.objects.get(pk=release_pk)
        latest_tsqmis = get_latest_tsqmis(live_release, [repo_pk])
        self.assertIn(repo_pk, latest_tsqmis)
        self.assertEqual(latest_tsqmis[repo_pk].value, expected_value)

        for model in LIVE_LAYER_MODELS:
            records = list(latest_analysis_records(model.objects.all(), live_release, [repo_pk]))
            self.assertEqual(len(records), 1, f"{model.__name__} ausente em latest_analysis_records")
            self.assertEqual(records[0].value, expected_value)

    def test_upgrade_preserves_every_layer_and_known_release(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        before = {
            "math_model": "0001_initial",
            "metrics": "0004_collectedmetric_analysis",
            "measures": "0003_calculatedmeasure_analysis",
            "subcharacteristics": "0003_calculatedsubcharacteristic_analysis",
            "characteristics": "0007_alter_calculatedcharacteristic_unique_together_and_more",
            "tsqmi": "0004_tsqmi_analysis",
        }
        targets = [(app, before.get(app, name)) for app, name in latest]
        executor.migrate(targets)
        try:
            apps = executor.loader.project_state(targets).apps
            user = apps.get_model("accounts", "CustomUser").objects.create(username="legacy")
            org = apps.get_model("organizations", "Organization").objects.create(name="Legacy")
            product = apps.get_model("organizations", "Product").objects.create(name="Legacy", organization=org)
            repo = apps.get_model("organizations", "Repository").objects.create(name="Legacy", product=product)
            goal = apps.get_model("goals", "Goal").objects.create(product=product, created_by=user, data={})
            at = timezone.now()
            release = apps.get_model("releases", "Release").objects.create(
                product=product,
                created_by=user,
                goal=goal,
                release_name="Legacy",
                start_at=at - timedelta(days=1),
                end_at=at + timedelta(days=1),
            )
            layers = []
            for app, supported, layer, fk in (
                ("metrics", "SupportedMetric", "CollectedMetric", "metric"),
                ("measures", "SupportedMeasure", "CalculatedMeasure", "measure"),
                (
                    "subcharacteristics",
                    "SupportedSubCharacteristic",
                    "CalculatedSubCharacteristic",
                    "subcharacteristic",
                ),
                ("characteristics", "SupportedCharacteristic", "CalculatedCharacteristic", "characteristic"),
            ):
                entity = apps.get_model(app, supported).objects.create(key="legacy", name="Legacy")
                kwargs = {fk: entity, "repository": repo, "value": 0.6, "created_at": at}
                if app == "characteristics":
                    kwargs["release"] = release
                row = apps.get_model(app, layer).objects.create(**kwargs)
                layers.append((app, layer, row.pk))
            row = apps.get_model("tsqmi", "TSQMI").objects.create(repository=repo, value=0.6, created_at=at)
            layers.append(("tsqmi", "TSQMI", row.pk))
            executor = MigrationExecutor(connection)
            executor.migrate(latest)
            final = executor.loader.project_state(latest).apps
            analysis_ids = set()
            for app, name, pk in layers:
                row = final.get_model(app, name).objects.get(pk=pk)
                self.assertEqual(row.value, 0.6)
                self.assertEqual(row.analysis.repository_id, repo.pk)
                self.assertTrue(row.analysis.is_partial)
                self.assertIn("legacy:execution_identity_unverified", row.analysis.missing_inputs)
                self.assertFalse(row._meta.get_field("analysis").null)
                analysis_ids.add(row.analysis_id)
            self.assertEqual(len(analysis_ids), 1)
            self.assertEqual(QualityAnalysis.objects.filter(repository_id=repo.pk).count(), 1)
            self._assert_dashboard_visibility(release.pk, repo.pk, expected_value=0.6)
        finally:
            MigrationExecutor(connection).migrate(latest)

    def test_0004_consolidates_already_split_legacy_analyses(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        before = {
            "math_model": "0003_remove_qualityanalysis_math_model__release_3bd778_idx_and_more",
        }
        targets = [(app, before.get(app, name)) for app, name in latest]
        executor.migrate(targets)
        try:
            apps = executor.loader.project_state(targets).apps
            user = apps.get_model("accounts", "CustomUser").objects.create(username="split_legacy")
            org = apps.get_model("organizations", "Organization").objects.create(name="SplitLegacy")
            product = apps.get_model("organizations", "Product").objects.create(
                name="SplitLegacy", organization=org
            )
            repo = apps.get_model("organizations", "Repository").objects.create(
                name="SplitLegacy", product=product
            )
            goal = apps.get_model("goals", "Goal").objects.create(product=product, created_by=user, data={})
            at = timezone.now()
            release = apps.get_model("releases", "Release").objects.create(
                product=product,
                created_by=user,
                goal=goal,
                release_name="SplitLegacy",
                start_at=at - timedelta(days=1),
                end_at=at + timedelta(days=1),
            )
            Analysis = apps.get_model("math_model", "QualityAnalysis")
            tsqmi_analysis = Analysis.objects.create(
                repository=repo,
                created_at=at,
                is_partial=True,
                missing_inputs=["legacy:execution_identity_unverified"],
            )
            char_analysis = Analysis.objects.create(
                repository=repo,
                created_at=at,
                is_partial=True,
                missing_inputs=["legacy:execution_identity_unverified"],
            )
            tsqmi_row = apps.get_model("tsqmi", "TSQMI").objects.create(
                repository=repo, value=0.6, created_at=at, analysis=tsqmi_analysis
            )
            sup_char = apps.get_model("characteristics", "SupportedCharacteristic").objects.create(
                key="split_legacy", name="SplitLegacy"
            )
            char_row = apps.get_model("characteristics", "CalculatedCharacteristic").objects.create(
                characteristic=sup_char, repository=repo, value=0.6, created_at=at, analysis=char_analysis
            )

            executor = MigrationExecutor(connection)
            executor.migrate(latest)

            self.assertEqual(QualityAnalysis.objects.filter(repository_id=repo.pk).count(), 1)
            reloaded_tsqmi = TSQMI.objects.get(pk=tsqmi_row.pk)
            reloaded_char = CalculatedCharacteristic.objects.get(pk=char_row.pk)
            self.assertEqual(reloaded_tsqmi.analysis_id, reloaded_char.analysis_id)

            live_release = Release.objects.get(pk=release.pk)
            latest_tsqmis = get_latest_tsqmis(live_release, [repo.pk])
            self.assertIn(repo.pk, latest_tsqmis)
            self.assertEqual(latest_tsqmis[repo.pk].value, 0.6)
        finally:
            MigrationExecutor(connection).migrate(latest)
