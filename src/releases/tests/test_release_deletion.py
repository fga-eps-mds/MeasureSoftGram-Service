from datetime import datetime, timedelta
from threading import Event, Thread

from django.contrib.auth import get_user_model
from django.db import connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from freezegun import freeze_time
from rest_framework.test import APIRequestFactory, force_authenticate

from goals.models import Goal
from math_model.models import QualityAnalysis
from math_model.tests import test_quality_analysis_model as fixtures
from organizations.models import Organization, Product
from releases.analysis_window import get_release_analyses
from releases.models import Release
from releases.serializers import ReleaseSerializer
from releases.service import get_active_release_for_repository, get_latest_release, is_release_deletable
from releases.views import ReleaseModelViewSet
from utils.tests import APITestCaseExpanded


@freeze_time("2026-12-06T15:00:00Z")
class ReleaseDeletionTest(fixtures.QualityAnalysisModelTest):
    def setUp(self):
        super().setUp()
        self.client.force_authenticate(user=self.user)
        self.url = f"/api/v1/organizations/{self.org.pk}/products/{self.product.pk}/release/"

    def older_release(self):
        return Release.objects.create(
            product=self.product,
            created_by=self.user,
            goal=self.goal,
            release_name="Older (created later)",
            start_at=self.release.start_at - timedelta(days=10),
            end_at=self.release.start_at - timedelta(days=1),
        )

    def test_list_flags_use_timeline_order_and_do_not_trust_input(self):
        older = self.older_release()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        flags = {row["id"]: (row["is_active"], row["can_delete"]) for row in response.data["results"]}
        self.assertEqual(flags, {self.release.pk: (True, True), older.pk: (False, False)})
        response = self.client.patch(f"{self.url}{older.pk}/", {"is_active": True, "can_delete": True}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["can_delete"])
        self.assertFalse(response.data["is_active"])

    def test_delete_older_release_is_rejected_without_changes(self):
        older = self.older_release()
        response = self.client.delete(f"{self.url}{older.pk}/")
        self.assertEqual(response.status_code, 400)
        self.assertIn("última release", response.data["detail"])
        self.assertTrue(Release.objects.filter(pk=older.pk).exists())
        self.assertTrue(Release.objects.filter(pk=self.release.pk).exists())

    def test_delete_active_latest_preserves_aqs_and_all_five_layers(self):
        analysis = QualityAnalysis.objects.create(repository=self.repository, created_at=timezone.now())
        children = self._create_five_layers(analysis)
        models = [QualityAnalysis, *(type(child) for child in children)]
        snapshots = [list(model.objects.order_by("pk").values()) for model in models]
        start_at, end_at = self.release.start_at, self.release.end_at
        response = self.client.delete(f"{self.url}{self.release.pk}/")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.assertFalse(Release.objects.filter(pk=self.release.pk).exists())
        for model, snapshot in zip(models, snapshots):
            self.assertEqual(list(model.objects.order_by("pk").values()), snapshot)
        replacement = Release.objects.create(
            product=self.product,
            created_by=self.user,
            goal=self.goal,
            release_name="Replacement",
            start_at=start_at,
            end_at=end_at,
        )
        self.assertEqual(list(get_release_analyses(replacement, [self.repository.pk])), [analysis])

    def test_latest_expired_release_can_be_deleted(self):
        self.release.start_at = timezone.now() - timedelta(days=4)
        self.release.end_at = timezone.now() - timedelta(days=1)
        self.release.save()
        flags = ReleaseSerializer(self.release).data
        self.assertFalse(flags["is_active"])
        self.assertTrue(flags["can_delete"])
        self.assertIsNone(get_active_release_for_repository(self.repository))
        self.assertEqual(self.client.delete(f"{self.url}{self.release.pk}/").status_code, 204)

    def test_future_release_is_deletable_but_not_active(self):
        self.release.start_at = timezone.now() + timedelta(days=1)
        self.release.save()
        data = self.client.get(self.url).data["results"][0]
        self.assertFalse(data["is_active"])
        self.assertTrue(data["can_delete"])
        self.assertIsNone(get_active_release_for_repository(self.repository))

    def test_end_day_is_active_until_local_midnight(self):
        self.release.end_at = timezone.make_aware(datetime(2026, 12, 6))
        self.release.save()
        self.assertTrue(ReleaseSerializer(self.release).data["is_active"])
        with freeze_time("2026-12-07T02:59:59Z"):
            self.assertTrue(ReleaseSerializer(self.release).data["is_active"])
        with freeze_time("2026-12-07T03:00:00Z"):
            self.assertFalse(ReleaseSerializer(self.release).data["is_active"])

    def test_helpers_break_ties_by_id_and_respect_repository_selection(self):
        self.assertEqual(get_latest_release(self.product), self.release)
        self.assertTrue(is_release_deletable(self.release))
        self.assertEqual(get_active_release_for_repository(self.repository), self.release)
        other = self.get_repository(self.product, name="Excluded")
        self.release.repositories.add(other)
        self.assertIsNone(get_active_release_for_repository(self.repository))
        self.assertEqual(get_active_release_for_repository(other), self.release)
        newer = Release.objects.create(
            product=self.product,
            created_by=self.user,
            goal=self.goal,
            release_name="Tie",
            start_at=self.release.start_at,
            end_at=self.release.end_at,
        )
        self.assertEqual(get_latest_release(self.product), newer)
        self.assertFalse(is_release_deletable(self.release))

    def test_deleting_latest_promotes_previous_and_is_scoped_to_product(self):
        older = self.older_release()
        self.assertEqual(self.client.delete(f"{self.url}{self.release.pk}/").status_code, 204)
        results = self.client.get(self.url).data["results"]
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["can_delete"])
        other = self.get_product(self.org, name="Other product")
        wrong_url = f"/api/v1/organizations/{self.org.pk}/products/{other.pk}/release/{older.pk}/"
        self.assertEqual(self.client.delete(wrong_url).status_code, 404)
        self.assertTrue(Release.objects.filter(pk=older.pk).exists())

    def test_nonmember_and_anonymous_cannot_delete(self):
        other_user = type(self.user).objects.create_user(username="outsider")
        self.client.force_authenticate(user=other_user)
        self.assertEqual(self.client.delete(f"{self.url}{self.release.pk}/").status_code, 404)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.delete(f"{self.url}{self.release.pk}/").status_code, 401)
        self.assertTrue(Release.objects.filter(pk=self.release.pk).exists())

    def test_list_serialization_does_not_query_latest_per_row(self):
        self.older_release()
        view = ReleaseModelViewSet()
        view.get_product = lambda: self.product
        view.get_visible_repositories = lambda product: product.repositories.all()
        releases = list(view.get_queryset())
        with self.assertNumQueries(0):
            data = ReleaseSerializer(releases, many=True).data
        self.assertEqual(sum(item["can_delete"] for item in data), 1)


class ConcurrentReleaseDeletionTest(TransactionTestCase):
    def test_delete_waits_for_creation_and_rechecks_latest(self):
        APITestCaseExpanded.setUpTestData()
        user = get_user_model().objects.create_user(username="concurrent-release-user")
        org = Organization.objects.create(name="Concurrency")
        org.members.add(user)
        product = Product.objects.create(name="Concurrency", organization=org)
        goal = Goal.objects.create(product=product, created_by=user, data={"reliability": 100})
        now = timezone.now()
        release = Release.objects.create(
            product=product,
            created_by=user,
            goal=goal,
            release_name="R1",
            start_at=now - timedelta(days=10),
            end_at=now - timedelta(days=1),
        )
        attempting_lock = Event()
        results, errors = [], []

        def observe_lock(execute, sql, params, many, context):
            if "FOR UPDATE" in sql and '"organizations_product"' in sql:
                attempting_lock.set()
            return execute(sql, params, many, context)

        def delete_from_another_connection():
            try:
                request = APIRequestFactory().delete("/")
                force_authenticate(request, user=user)
                with connection.execute_wrapper(observe_lock):
                    response = ReleaseModelViewSet.as_view({"delete": "destroy"})(
                        request,
                        organization_pk=org.pk,
                        product_pk=product.pk,
                        pk=release.pk,
                    )
                results.append(response.status_code)
            except Exception as error:
                errors.append(error)
            finally:
                connections.close_all()

        with transaction.atomic():
            Product.objects.select_for_update().get(pk=product.pk)
            thread = Thread(target=delete_from_another_connection, daemon=True)
            thread.start()
            acquired = attempting_lock.wait(timeout=10)
            Release.objects.create(
                product=product,
                created_by=user,
                goal=goal,
                release_name="R2",
                start_at=now,
                end_at=now + timedelta(days=5),
            )
        thread.join(timeout=10)
        self.assertTrue(acquired, "DELETE não chegou ao lock do produto")
        self.assertFalse(thread.is_alive(), "DELETE não terminou após liberar o lock")
        self.assertEqual(errors, [])
        self.assertEqual(results, [400])
        self.assertEqual(Release.objects.filter(product=product).count(), 2)
