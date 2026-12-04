from datetime import timedelta
from io import StringIO

from django.core.management import call_command, CommandError
from django.utils import timezone

from goals.models import Goal
from math_model.models import QualityAnalysis
from organizations.models import Organization, Product, Repository
from releases.models import Release
from utils.demo_payload import demo_payload, persist_demo_analysis
from utils.tests import APITestCaseExpanded


class CheckDemoAnalysesTestCase(APITestCaseExpanded):
    def setUp(self):
        self.user = self.get_or_create_test_user()
        org = self.get_organization(name="fga-eps-mds")
        self.product = self.get_product(org)
        self.repository = self.get_repository(self.product)
        self.at = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        result = persist_demo_analysis(self.repository, self.at, demo_payload())
        self.analysis = QualityAnalysis.objects.get(pk=result["analysis"])

    def audit(self):
        output = StringIO()
        call_command("check_demo_analyses", stdout=output, stderr=output)
        return output.getvalue()

    def test_validates_complete_data_inside_and_outside_release_without_writes(self):
        goal = Goal.objects.create(product=self.product, created_by=self.user, data={"reliability": 70})
        release = Release.objects.create(
            product=self.product,
            created_by=self.user,
            goal=goal,
            release_name="Demo",
            start_at=self.at,
            end_at=self.at + timedelta(days=1),
        )
        persist_demo_analysis(self.repository, self.at - timedelta(days=1), demo_payload(1))
        before = list(QualityAnalysis.objects.values())
        self.assertIn("2 AQs completas; 1 dentro de releases; 1 fora", self.audit())
        self.assertEqual(list(QualityAnalysis.objects.values()), before)
        release.refresh_from_db()
        self.assertEqual(release.start_at, self.at)

    def test_rejects_missing_layer(self):
        self.analysis.tsqmis.all().delete()
        with self.assertRaisesRegex(CommandError, "inconsistente"):
            self.audit()

    def test_rejects_missing_entity_even_when_layer_is_not_empty(self):
        self.analysis.calculated_measures.first().delete()
        self.assertTrue(self.analysis.calculated_measures.exists())
        with self.assertRaisesRegex(CommandError, "inconsistente"):
            self.audit()

    def test_rejects_inconsistent_repository_and_timestamp(self):
        other = self.get_repository(self.product, name="Other repo")
        self.analysis.collected_metrics.update(repository=other, created_at=self.at - timedelta(days=1))
        with self.assertRaisesRegex(CommandError, "inconsistente"):
            self.audit()

    def test_rejects_partial_analysis_and_missing_configuration(self):
        self.analysis.is_partial = True
        self.analysis.missing_inputs = ["coverage"]
        self.analysis.release_configuration = None
        self.analysis.save()
        with self.assertRaisesRegex(CommandError, "inconsistente"):
            self.audit()

    def test_rejects_discontinuous_release_timeline(self):
        goal = Goal.objects.create(product=self.product, created_by=self.user, data={"reliability": 70})
        for index in range(2):
            Release.objects.create(
                product=self.product,
                created_by=self.user,
                goal=goal,
                release_name=f"Demo {index}",
                start_at=self.at + timedelta(days=index * 3),
                end_at=self.at + timedelta(days=index * 3 + 1),
            )
        with self.assertRaisesRegex(CommandError, "inconsistente"):
            self.audit()

    def test_ignores_imported_organizations_even_with_demo_names(self):
        for provider_field in ("github_org_id", "gitlab_group_id", "gitlab_user_id"):
            imported = Organization.objects.create(name="fga-eps-mds", **{provider_field: 123})
            product = Product.objects.create(name="Imported product", organization=imported)
            repository = Repository.objects.create(name="Imported repo", product=product)
            QualityAnalysis.objects.create(repository=repository)
        self.assertIn("1 AQs completas", self.audit())
