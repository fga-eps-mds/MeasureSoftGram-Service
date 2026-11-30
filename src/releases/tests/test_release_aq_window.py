from datetime import datetime, timedelta

from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from characteristics.models import CalculatedCharacteristic, SupportedCharacteristic
from goals.models import Goal
from math_model.models import QualityAnalysis
from releases.analysis_window import get_latest_release_analyses, get_release_analyses
from releases.models import Release
from releases.service import get_next_release_start_at, update_release_end_at
from utils.tests import APITestCaseExpanded


class ReleaseAnalysisWindowAndTimelineTestCase(APITestCaseExpanded):
    def setUp(self):
        self.client = APIClient()
        self.user = self.get_or_create_test_user()
        self.client.force_authenticate(self.user, token=Token.objects.create(user=self.user))

        self.org = self.get_organization()
        self.product = self.get_product(self.org)
        self.repository = self.get_repository(self.product)
        self.goal = Goal.objects.create(
            created_at=timezone.now(),
            created_by=self.user,
            product=self.product,
            data={"reliability": 70, "maintainability": 70},
        )
        self.url_default = f"/api/v1/organizations/{self.org.id}/products/{self.product.id}/release/"

    def create_release(self, name="R1", start="2026-06-01", end="2026-06-10"):
        response = self.client.post(
            self.url_default,
            {
                "release_name": name,
                "start_at": start,
                "end_at": end,
                "goal": self.goal.id,
                "repositories_ids": [self.repository.id],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.json())
        return Release.objects.get(pk=response.json()["id"])

    def test_legacy_endpoints_only_include_repositories_selected_for_release(self):
        release = self.create_release()
        other = self.get_repository(self.product, name="Excluded repository")
        at = timezone.make_aware(datetime(2026, 6, 5, 12))
        for repository in (self.repository, other):
            analysis = QualityAnalysis.objects.create(repository=repository, created_at=at)
            for key in ("reliability", "maintainability"):
                CalculatedCharacteristic.objects.create(
                    repository=repository,
                    analysis=analysis,
                    created_at=at,
                    characteristic=SupportedCharacteristic.objects.get(key=key),
                    value=0.5,
                )
        for explicit_selection in (True, False):
            if not explicit_selection:
                release.repositories.clear()
            expected = {self.repository.name} if explicit_selection else {self.repository.name, other.name}
            with self.subTest(explicit_selection=explicit_selection):
                data = self.client.get(f"{self.url_default}{release.pk}/analysis_data/")
                self.assertEqual(data.status_code, 200)
                self.assertEqual({row["repository_name"] for row in data.json()["accomplished"]}, expected)
                legacy = self.client.get(f"{self.url_default}{release.pk}/planeed-x-accomplished/")
                self.assertEqual(legacy.status_code, 200)
                self.assertEqual(set(legacy.json()["accomplished"]), expected)

    def test_end_at_update_rejects_invalid_dates_without_changing_release(self):
        release = self.create_release()
        for end in ("2026-05-31", "not-a-date", "2026-02-30"):
            with self.subTest(end=end):
                response = self.client.put(
                    f"{self.url_default}{release.pk}/update-end-at/",
                    {"end_at": end},
                    format="json",
                )
                self.assertEqual(response.status_code, 400, response.json())
                release.refresh_from_db()
                self.assertEqual(timezone.localdate(release.end_at).isoformat(), "2026-06-10")

    def test_end_at_update_cannot_overlap_or_leave_gap_before_next_release(self):
        first = self.create_release()
        self.create_release("R2", "2026-06-11", "2026-06-20")
        for end in ("2026-06-09", "2026-06-11"):
            with self.subTest(end=end):
                response = self.client.put(
                    f"{self.url_default}{first.pk}/update-end-at/",
                    {"end_at": end},
                    format="json",
                )
                self.assertEqual(response.status_code, 400, response.json())
                first.refresh_from_db()
                self.assertEqual(timezone.localdate(first.end_at).isoformat(), "2026-06-10")

    def test_last_release_can_extend_and_shrink_to_single_day(self):
        release = self.create_release()
        for end in ("2026-06-15", "2026-06-01"):
            with self.subTest(end=end):
                response = self.client.put(
                    f"{self.url_default}{release.pk}/update-end-at/",
                    {"end_at": end},
                    format="json",
                )
                self.assertEqual(response.status_code, 200, response.json())
                release.refresh_from_db()
                self.assertEqual(timezone.localdate(release.end_at).isoformat(), end)

    def test_patch_preserves_timeline_and_allows_metadata_updates(self):
        release = self.create_release()
        self.create_release("R2", "2026-06-11", "2026-06-20")
        for payload in ({"start_at": "2026-06-02"}, {"end_at": "2026-06-12"}):
            with self.subTest(payload=payload):
                response = self.client.patch(f"{self.url_default}{release.pk}/", payload, format="json")
                self.assertEqual(response.status_code, 400, response.json())
        response = self.client.patch(
            f"{self.url_default}{release.pk}/",
            {"description": "Updated description"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.json())
        release.refresh_from_db()
        self.assertEqual(release.description, "Updated description")

    def test_release_window_uses_inclusive_days_and_updates_dynamically_with_end_at(self):
        tz = timezone.get_current_timezone()
        start = timezone.make_aware(datetime(2026, 5, 1, 0, 0), tz)
        end = timezone.make_aware(datetime(2026, 5, 5, 0, 0), tz)
        release = Release.objects.create(
            release_name="R1",
            start_at=start,
            end_at=end,
            created_by=self.user,
            product=self.product,
            goal=self.goal,
        )

        before = QualityAnalysis.objects.create(
            repository=self.repository,
            created_at=timezone.make_aware(datetime(2026, 4, 30, 23, 59), tz),
        )
        inside = QualityAnalysis.objects.create(
            repository=self.repository,
            created_at=timezone.make_aware(datetime(2026, 5, 5, 22, 0), tz),
        )
        after = QualityAnalysis.objects.create(
            repository=self.repository,
            created_at=timezone.make_aware(datetime(2026, 5, 7, 10, 0), tz),
        )

        self.assertEqual(list(get_release_analyses(release, [self.repository.id])), [inside])
        self.assertEqual(list(get_latest_release_analyses(release, [self.repository.id])), [inside])
        self.assertNotIn(before, get_release_analyses(release, [self.repository.id]))

        # Estender end_at inclui dinamicamente a AQ de 07/05 sem alterar registros de QualityAnalysis
        update_release_end_at(release.id, timezone.make_aware(datetime(2026, 5, 8, 0, 0), tz))
        release.refresh_from_db()

        self.assertEqual(list(get_release_analyses(release, [self.repository.id])), [after, inside])
        self.assertEqual(list(get_latest_release_analyses(release, [self.repository.id])), [after])

    def test_first_release_requires_start_at_and_next_start_date_is_null(self):
        next_response = self.client.get(f"{self.url_default}next-start-date/")
        self.assertEqual(next_response.status_code, 200)
        self.assertEqual(next_response.json(), {"next_start_at": None, "has_previous_release": False})

        response = self.client.post(
            self.url_default,
            data={
                "release_name": "Sem inicio",
                "end_at": "2026-06-10",
                "goal": self.goal.id,
                "repositories_ids": [self.repository.id],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("start_at", response.json())

    def test_subsequent_release_autofills_and_enforces_continuous_start_at(self):
        first = self.client.post(
            self.url_default,
            data={
                "release_name": "R1",
                "start_at": "2026-06-01",
                "end_at": "2026-06-10",
                "goal": self.goal.id,
                "repositories_ids": [self.repository.id],
            },
            format="json",
        )
        self.assertEqual(first.status_code, 201, first.json())

        next_response = self.client.get(f"{self.url_default}next-start-date/")
        self.assertEqual(next_response.status_code, 200)
        self.assertTrue(next_response.json()["has_previous_release"])
        self.assertTrue(next_response.json()["next_start_at"].startswith("2026-06-11"))
        self.assertEqual(get_next_release_start_at(self.product).date().isoformat(), "2026-06-11")

        # Gap (13/06 em vez de 11/06) deve ser rejeitado
        gapped = self.client.post(
            self.url_default,
            data={
                "release_name": "R2 com lacuna",
                "start_at": "2026-06-13",
                "end_at": "2026-06-20",
                "goal": self.goal.id,
                "repositories_ids": [self.repository.id],
            },
            format="json",
        )
        self.assertEqual(gapped.status_code, 400)

        # Omitindo start_at, preenche automaticamente com 2026-06-11
        auto_filled = self.client.post(
            self.url_default,
            data={
                "release_name": "R2 continua",
                "end_at": "2026-06-20",
                "goal": self.goal.id,
                "repositories_ids": [self.repository.id],
            },
            format="json",
        )
        self.assertEqual(auto_filled.status_code, 201, auto_filled.json())
        self.assertTrue(auto_filled.json()["start_at"].startswith("2026-06-11"))

        # Enviando explicitamente o dia seguinte ao end_at da R2 (21/06) também funciona
        explicit = self.client.post(
            self.url_default,
            data={
                "release_name": "R3 explicita",
                "start_at": (Release.objects.get(id=auto_filled.json()["id"]).end_at + timedelta(days=1)).isoformat(),
                "end_at": "2026-06-30",
                "goal": self.goal.id,
                "repositories_ids": [self.repository.id],
            },
            format="json",
        )
        self.assertEqual(explicit.status_code, 201, explicit.json())
