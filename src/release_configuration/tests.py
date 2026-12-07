from core.ahp import CR_THRESHOLD, SAATY_PHRASES, SAATY_SCALE, calculate_group
from django.test import SimpleTestCase
from rest_framework.authtoken.models import Token
from rest_framework.mixins import status
from rest_framework.test import APIClient
from rest_framework.viewsets import reverse

from release_configuration.models import ReleaseConfiguration, ReleaseConfigurationComparison
from utils import staticfiles
from utils.exceptions import InvalidReleaseConfigurationException
from utils.tests import APITestCaseExpanded

# Create your tests here.


def _get_product_detail(*args):
    return reverse("product-detail", args=args)


class TestUnauthenticatedConfigEndpoints(APITestCaseExpanded):
    def setUp(self):
        self.request = APIClient()
        self.org = self.get_organization()
        self.prod = self.get_product(self.org)

    def test_that_unauthorized_is_prohibited(self):
        response = self.request.get(_get_product_detail(self.org.id, self.prod.id))
        self.assertIsNotNone(self.org.id)
        self.assertIsNotNone(self.prod.id)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class TestConfigEnpoints(APITestCaseExpanded):
    def setUp(self):
        self.request = APIClient()
        self.user = self.get_or_create_test_user()
        self.token = Token.objects.create(user=self.user)
        self.request.force_authenticate(user=self.user, token=self.token)
        self.org = self.get_organization()
        self.prod = self.get_product(self.org)

    def test_user_not_created_configs(self):
        detail_items = self.request.get(_get_product_detail(self.org.id, self.prod.id))
        pre_config_uri = detail_items.json()["actions"]
        self.assertIsNotNone(pre_config_uri)

        configs_resp = self.request.get(pre_config_uri["get current release-config"])

        self.assertEqual(configs_resp.status_code, status.HTTP_200_OK)
        self.assertFalse(configs_resp.json()["created_config"])

    def test_user_created_configs(self):
        detail_items = self.request.get(_get_product_detail(self.org.id, self.prod.id))
        pre_config_uri = detail_items.json()["actions"]

        measures = [
            {
                "key": "passed_tests",
                "weight": 100,
                "min_threshold": 0,
                "max_threshold": 1,
            }
        ]
        subcharacteristics = [{"key": "testing_status", "weight": 100, "measures": measures}]
        characteristics = [
            {
                "key": "reliability",
                "weight": 100,
                "subcharacteristics": subcharacteristics,
            }
        ]

        data = {
            "name": "Test release-config",
            "data": {"characteristics": characteristics},
        }
        response = self.request.post(pre_config_uri["create a new release-config"], data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        configs_resp = self.request.get(pre_config_uri["get current release-config"])

        self.assertIn(
            dict(
                filter(
                    lambda item_tuple: item_tuple[0] == "id",
                    configs_resp.json().items(),
                )
            ),
            ReleaseConfiguration.objects.values("id").filter(id=configs_resp.json()["id"]),
        )
        self.assertEqual(configs_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(configs_resp.json()["created_config"])

    def test_default_pre_config_returns_the_default_characteristics(self):
        url = reverse(
            "default-pre-config-list",
            kwargs={"organization_pk": self.org.id, "product_pk": self.prod.id},
        )

        response = self.request.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), staticfiles.DEFAULT_PRE_CONFIG)


class TestReleaseConfigurationImmutability(APITestCaseExpanded):
    def setUp(self):
        self.user = self.get_or_create_test_user()
        self.org = self.get_organization()
        self.prod = self.get_product(self.org)
        # Product.save() cria automaticamente uma release-config default
        self.config = self.prod.release_configuration.first()

    def test_that_queryset_update_is_prohibited(self):
        self.assertIsNotNone(self.config)
        with self.assertRaises(ValueError):
            ReleaseConfiguration.objects.filter(pk=self.config.pk).update(data={"hacked": True})

    def test_that_reverse_manager_update_is_prohibited(self):
        with self.assertRaises(ValueError):
            self.prod.release_configuration.filter(pk=self.config.pk).update(data={"hacked": True})

    def test_that_bulk_update_is_prohibited(self):
        self.config.data = {"hacked": True}
        with self.assertRaises(ValueError):
            ReleaseConfiguration.objects.bulk_update([self.config], ["data"])


class TestAHPScaleAndCalculateEndpoints(APITestCaseExpanded):
    def setUp(self):
        self.request = APIClient()
        self.user = self.get_or_create_test_user()
        self.token = Token.objects.create(user=self.user)
        self.request.force_authenticate(user=self.user, token=self.token)
        self.org = self.get_organization()
        self.prod = self.get_product(self.org)
        self.scale_url = reverse(
            "ahp-scale-list",
            kwargs={"organization_pk": self.org.id, "product_pk": self.prod.id},
        )
        self.calculate_url = reverse(
            "ahp-calculate-list",
            kwargs={"organization_pk": self.org.id, "product_pk": self.prod.id},
        )

    def test_ahp_scale_endpoint_returns_core_saaty_scale_and_threshold(self):
        response = self.request.get(self.scale_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.json()
        self.assertEqual(body["scale"], SAATY_SCALE)
        self.assertEqual(body["phrases"], SAATY_PHRASES)
        self.assertEqual(body["cr_threshold"], CR_THRESHOLD)

    def test_ahp_scale_requires_authentication(self):
        unauth_client = APIClient()
        response = unauth_client.get(self.scale_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_ahp_calculate_reference_vectors_and_cli_parity(self):
        initial_configs = ReleaseConfiguration.objects.count()
        initial_comparisons = ReleaseConfigurationComparison.objects.count()

        vectors = [
            (
                ["a", "b"],
                [{"a": "a", "b": "b", "preferred": "a", "intensity": "muito_fortemente"}],
                {"a": 88, "b": 12},
                None,
                True,
            ),
            (
                ["a", "b"],
                [{"a": "a", "b": "b", "preferred": "a", "intensity": "fortemente"}],
                {"a": 83, "b": 17},
                None,
                True,
            ),
            (
                ["reliability", "maintainability", "functional_suitability"],
                [
                    {
                        "a": "reliability",
                        "b": "maintainability",
                        "preferred": None,
                        "intensity": "igual",
                    },
                    {
                        "a": "reliability",
                        "b": "functional_suitability",
                        "preferred": "reliability",
                        "intensity": "moderadamente",
                    },
                    {
                        "a": "maintainability",
                        "b": "functional_suitability",
                        "preferred": "maintainability",
                        "intensity": "moderadamente",
                    },
                ],
                {"reliability": 43, "maintainability": 43, "functional_suitability": 14},
                0.0,
                True,
            ),
            (
                ["passed_tests", "test_builds", "test_coverage"],
                [
                    {
                        "a": "passed_tests",
                        "b": "test_builds",
                        "preferred": "passed_tests",
                        "intensity": "muito_fortemente",
                    },
                    {
                        "a": "passed_tests",
                        "b": "test_coverage",
                        "preferred": "passed_tests",
                        "intensity": "moderadamente",
                    },
                    {
                        "a": "test_builds",
                        "b": "test_coverage",
                        "preferred": "test_coverage",
                        "intensity": "fortemente",
                    },
                ],
                {"passed_tests": 65, "test_builds": 7, "test_coverage": 28},
                0.0624,
                True,
            ),
            (
                ["a", "b", "c"],
                [
                    {"a": "a", "b": "b", "preferred": "a", "intensity": "muito_fortemente"},
                    {"a": "a", "b": "c", "preferred": "c", "intensity": "muito_fortemente"},
                    {"a": "b", "b": "c", "preferred": "b", "intensity": "muito_fortemente"},
                ],
                {"a": 34, "b": 33, "c": 33},
                4.9451,
                False,
            ),
        ]

        for entities, answers, expected_weights, expected_cr, expected_consistent in vectors:
            with self.subTest(entities=entities, expected_weights=expected_weights):
                response = self.request.post(
                    self.calculate_url,
                    {"entities": entities, "answers": answers},
                    format="json",
                )
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                body = response.json()
                self.assertEqual(body["weights"], expected_weights)
                self.assertEqual(list(body["weights"].keys()), entities)
                self.assertEqual(body["consistent"], expected_consistent)
                self.assertEqual(body["cr_threshold"], CR_THRESHOLD)

                if expected_cr is None:
                    self.assertIsNone(body["consistency_ratio"])
                else:
                    self.assertAlmostEqual(body["consistency_ratio"], expected_cr, places=3)

                core_result = calculate_group(
                    entities,
                    [(item["a"], item["b"], item["preferred"], item["intensity"]) for item in answers],
                )
                self.assertEqual(body["weights"], core_result.weights)
                self.assertEqual(body["priorities"], core_result.priorities)

        self.assertEqual(ReleaseConfiguration.objects.count(), initial_configs)
        self.assertEqual(ReleaseConfigurationComparison.objects.count(), initial_comparisons)

    def test_ahp_calculate_single_entity_group_returns_100_without_answers(self):
        response = self.request.post(
            self.calculate_url,
            {"entities": ["modifiability"], "answers": []},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.json()
        self.assertEqual(body["weights"], {"modifiability": 100})
        self.assertEqual(body["priorities"], {"modifiability": 1.0})
        self.assertIsNone(body["consistency_ratio"])
        self.assertTrue(body["consistent"])
        self.assertIsNone(body["conflict"])

    def test_ahp_calculate_four_entities_with_conflict_returns_conflict_diagnosis(self):
        entities = ["m1", "m2", "m3", "m4"]
        answers = [
            {"a": "m1", "b": "m2", "preferred": "m1", "intensity": "moderadamente"},
            {"a": "m1", "b": "m3", "preferred": "m1", "intensity": "moderadamente"},
            {"a": "m1", "b": "m4", "preferred": "m4", "intensity": "extremamente"},
            {"a": "m2", "b": "m3", "preferred": None, "intensity": "igual"},
            {"a": "m2", "b": "m4", "preferred": "m2", "intensity": "moderadamente"},
            {"a": "m3", "b": "m4", "preferred": "m3", "intensity": "moderadamente"},
        ]
        response = self.request.post(
            self.calculate_url,
            {"entities": entities, "answers": answers},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.json()
        self.assertFalse(body["consistent"])
        self.assertIsNotNone(body["conflict"])
        self.assertEqual(body["conflict"]["a"], "m1")
        self.assertEqual(body["conflict"]["b"], "m4")

    def test_ahp_calculate_rejects_missing_pairs_or_invalid_intensity(self):
        missing_pair_resp = self.request.post(
            self.calculate_url,
            {
                "entities": ["a", "b", "c"],
                "answers": [{"a": "a", "b": "b", "preferred": None, "intensity": "igual"}],
            },
            format="json",
        )
        self.assertEqual(missing_pair_resp.status_code, status.HTTP_400_BAD_REQUEST)

        invalid_intensity_resp = self.request.post(
            self.calculate_url,
            {
                "entities": ["a", "b"],
                "answers": [{"a": "a", "b": "b", "preferred": "a", "intensity": "invalida"}],
            },
            format="json",
        )
        self.assertEqual(invalid_intensity_resp.status_code, status.HTTP_400_BAD_REQUEST)


class TestCreateReleaseConfigWithAHPComparisons(APITestCaseExpanded):
    def setUp(self):
        self.request = APIClient()
        self.user = self.get_or_create_test_user()
        self.token = Token.objects.create(user=self.user)
        self.request.force_authenticate(user=self.user, token=self.token)
        self.org = self.get_organization()
        self.prod = self.get_product(self.org)
        self.create_url = reverse(
            "create-release-config-list",
            kwargs={"organization_pk": self.org.id, "product_pk": self.prod.id},
        )

    def _build_three_characteristics_data(self, char_weights, sub_weights=None, measure_weights=None):
        sub_weights = sub_weights or {"testing_status": 17, "maturity": 83}
        measure_weights = measure_weights or {
            "passed_tests": 65,
            "test_builds": 7,
            "test_coverage": 28,
        }
        return {
            "characteristics": [
                {
                    "key": "reliability",
                    "weight": char_weights["reliability"],
                    "subcharacteristics": [
                        {
                            "key": "testing_status",
                            "weight": sub_weights["testing_status"],
                            "measures": [
                                {
                                    "key": "passed_tests",
                                    "weight": measure_weights["passed_tests"],
                                    "min_threshold": 0,
                                    "max_threshold": 1,
                                },
                                {
                                    "key": "test_builds",
                                    "weight": measure_weights["test_builds"],
                                    "min_threshold": 0,
                                    "max_threshold": 300,
                                },
                                {
                                    "key": "test_coverage",
                                    "weight": measure_weights["test_coverage"],
                                    "min_threshold": 0,
                                    "max_threshold": 100,
                                },
                            ],
                        },
                        {
                            "key": "maturity",
                            "weight": sub_weights["maturity"],
                            "measures": [
                                {
                                    "key": "ci_feedback_time",
                                    "weight": 100,
                                    "min_threshold": 1,
                                    "max_threshold": 900,
                                }
                            ],
                        },
                    ],
                },
                {
                    "key": "maintainability",
                    "weight": char_weights["maintainability"],
                    "subcharacteristics": [
                        {
                            "key": "modifiability",
                            "weight": 100,
                            "measures": [
                                {
                                    "key": "non_complex_file_density",
                                    "weight": 100,
                                    "min_threshold": 0,
                                    "max_threshold": 1,
                                }
                            ],
                        }
                    ],
                },
                {
                    "key": "functional_suitability",
                    "weight": char_weights["functional_suitability"],
                    "subcharacteristics": [
                        {
                            "key": "functional_completeness",
                            "weight": 100,
                            "measures": [
                                {
                                    "key": "team_throughput",
                                    "weight": 100,
                                    "min_threshold": 45,
                                    "max_threshold": 100,
                                }
                            ],
                        }
                    ],
                },
            ]
        }

    def _valid_comparisons_payload(self):
        return [
            {
                "group_path": "characteristics",
                "entities": ["reliability", "maintainability", "functional_suitability"],
                "answers": [
                    {
                        "a": "reliability",
                        "b": "maintainability",
                        "preferred": None,
                        "intensity": "igual",
                    },
                    {
                        "a": "reliability",
                        "b": "functional_suitability",
                        "preferred": "reliability",
                        "intensity": "moderadamente",
                    },
                    {
                        "a": "maintainability",
                        "b": "functional_suitability",
                        "preferred": "maintainability",
                        "intensity": "moderadamente",
                    },
                ],
            },
            {
                "group_path": "reliability/subcharacteristics",
                "entities": ["testing_status", "maturity"],
                "answers": [
                    {
                        "a": "testing_status",
                        "b": "maturity",
                        "preferred": "maturity",
                        "intensity": "fortemente",
                    }
                ],
            },
            {
                "group_path": "reliability/testing_status/measures",
                "entities": ["passed_tests", "test_builds", "test_coverage"],
                "answers": [
                    {
                        "a": "passed_tests",
                        "b": "test_builds",
                        "preferred": "passed_tests",
                        "intensity": "muito_fortemente",
                    },
                    {
                        "a": "passed_tests",
                        "b": "test_coverage",
                        "preferred": "passed_tests",
                        "intensity": "moderadamente",
                    },
                    {
                        "a": "test_builds",
                        "b": "test_coverage",
                        "preferred": "test_coverage",
                        "intensity": "fortemente",
                    },
                ],
            },
        ]

    def test_create_release_config_with_valid_ahp_comparisons_persists_clean_data_and_record(self):
        payload = {
            "name": "AHP Release Config",
            "data": self._build_three_characteristics_data(
                {"reliability": 43, "maintainability": 43, "functional_suitability": 14}
            ),
            "comparisons": self._valid_comparisons_payload(),
        }
        response = self.request.post(self.create_url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        created_config = ReleaseConfiguration.objects.get(id=response.json()["id"])
        self.assertNotIn("comparisons", created_config.data)
        self.assertTrue(hasattr(created_config, "ahp_comparison"))

        comparison = created_config.ahp_comparison
        self.assertEqual(comparison.created_by, self.user)
        self.assertIn(f"ReleaseConfiguration: {created_config.id}", str(comparison))
        self.assertEqual(len(comparison.groups), 3)
        self.assertEqual(comparison.groups[0]["group_path"], "characteristics")
        self.assertEqual(
            comparison.groups[0]["weights"],
            {"reliability": 43, "maintainability": 43, "functional_suitability": 14},
        )
        self.assertTrue(comparison.groups[0]["consistent"])
        self.assertFalse(comparison.groups[0]["accepted_inconsistent"])

    def test_create_release_config_rejects_mismatched_weights_against_ahp(self):
        initial_count = ReleaseConfiguration.objects.count()
        payload = {
            "name": "Tampered AHP Config",
            "data": self._build_three_characteristics_data(
                {"reliability": 50, "maintainability": 30, "functional_suitability": 20}
            ),
            "comparisons": [self._valid_comparisons_payload()[0]],
        }
        response = self.request.post(self.create_url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(ReleaseConfiguration.objects.count(), initial_count)
        self.assertEqual(ReleaseConfigurationComparison.objects.count(), 0)

    def test_create_release_config_handles_inconsistent_group_rejection_and_explicit_acceptance(self):
        circular_comparison = {
            "group_path": "characteristics",
            "entities": ["reliability", "maintainability", "functional_suitability"],
            "answers": [
                {
                    "a": "reliability",
                    "b": "maintainability",
                    "preferred": "reliability",
                    "intensity": "muito_fortemente",
                },
                {
                    "a": "reliability",
                    "b": "functional_suitability",
                    "preferred": "functional_suitability",
                    "intensity": "muito_fortemente",
                },
                {
                    "a": "maintainability",
                    "b": "functional_suitability",
                    "preferred": "maintainability",
                    "intensity": "muito_fortemente",
                },
            ],
            "accepted_inconsistent": False,
        }
        data = self._build_three_characteristics_data(
            {"reliability": 34, "maintainability": 33, "functional_suitability": 33}
        )

        rejected_resp = self.request.post(
            self.create_url,
            {"name": "Rejected Circular", "data": data, "comparisons": [circular_comparison]},
            format="json",
        )
        self.assertEqual(rejected_resp.status_code, status.HTTP_400_BAD_REQUEST)

        circular_comparison["accepted_inconsistent"] = True
        accepted_resp = self.request.post(
            self.create_url,
            {"name": "Accepted Circular", "data": data, "comparisons": [circular_comparison]},
            format="json",
        )
        self.assertEqual(accepted_resp.status_code, status.HTTP_201_CREATED)
        created_config = ReleaseConfiguration.objects.get(id=accepted_resp.json()["id"])
        group_record = created_config.ahp_comparison.groups[0]
        self.assertFalse(group_record["consistent"])
        self.assertTrue(group_record["accepted_inconsistent"])
        self.assertAlmostEqual(group_record["consistency_ratio"], 4.9451, places=3)

    def test_create_release_config_rejects_invalid_group_paths_duplicates_and_wrong_entity_order(self):
        base_data = self._build_three_characteristics_data(
            {"reliability": 43, "maintainability": 43, "functional_suitability": 14}
        )
        valid_char_comp = self._valid_comparisons_payload()[0]

        invalid_cases = [
            ("duplicate_path", [valid_char_comp, valid_char_comp]),
            (
                "unknown_char",
                [{**valid_char_comp, "group_path": "unknown/subcharacteristics"}],
            ),
            (
                "unknown_subchar",
                [{**valid_char_comp, "group_path": "reliability/unknown/measures"}],
            ),
            (
                "unknown_char_in_measures",
                [{**valid_char_comp, "group_path": "unknown/testing_status/measures"}],
            ),
            (
                "invalid_path_format",
                [{**valid_char_comp, "group_path": "invalid/path/too/deep"}],
            ),
            (
                "wrong_entity_order",
                [
                    {
                        **valid_char_comp,
                        "entities": ["maintainability", "reliability", "functional_suitability"],
                    }
                ],
            ),
        ]

        for label, comparisons in invalid_cases:
            with self.subTest(case=label):
                resp = self.request.post(
                    self.create_url,
                    {"name": f"Invalid {label}", "data": base_data, "comparisons": comparisons},
                    format="json",
                )
                self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_release_configuration_comparison_is_immutable(self):
        default_config = self.prod.release_configuration.first()
        self.assertFalse(hasattr(default_config, "ahp_comparison"))

        comparison = ReleaseConfigurationComparison.objects.create(
            release_configuration=default_config,
            created_by=self.user,
            groups=[],
        )
        with self.assertRaises(ValueError):
            comparison.save()
        with self.assertRaises(ValueError):
            ReleaseConfigurationComparison.objects.filter(pk=comparison.pk).update(groups=[{"x": 1}])
        with self.assertRaises(ValueError):
            ReleaseConfigurationComparison.objects.bulk_update([comparison], ["groups"])

    def test_create_release_config_rejects_characteristics_that_do_not_sum_100(self):
        initial_count = ReleaseConfiguration.objects.count()
        payload = {
            "name": "Soma 90",
            "data": self._build_three_characteristics_data(
                {"reliability": 40, "maintainability": 30, "functional_suitability": 20}
            ),
        }
        response = self.request.post(self.create_url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("The sum of weights of characteristics is not 100", str(response.json()))
        self.assertEqual(ReleaseConfiguration.objects.count(), initial_count)

    def test_create_release_config_rejects_non_numeric_weight_with_400(self):
        data = self._build_three_characteristics_data(
            {"reliability": 40, "maintainability": 30, "functional_suitability": 30}
        )
        data["characteristics"][0]["weight"] = "abc"
        response = self.request.post(self.create_url, {"name": "Peso texto", "data": data}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("The weight of `reliability` in `characteristics`", str(response.json()))


def _weights_data(char_weights=(60, 40), sub_weights=(100,), measure_weights=(100,)):
    return {
        "characteristics": [
            {
                "key": f"c{i}",
                "weight": char_weight,
                "subcharacteristics": [
                    {
                        "key": f"c{i}_s{j}",
                        "weight": sub_weight,
                        "measures": [{"key": f"c{i}_s{j}_m{k}", "weight": w} for k, w in enumerate(measure_weights)],
                    }
                    for j, sub_weight in enumerate(sub_weights)
                ],
            }
            for i, char_weight in enumerate(char_weights)
        ]
    }


class TestReleaseConfigurationWeightValidation(SimpleTestCase):
    def test_valid_weights_pass_every_level(self):
        data = _weights_data()
        ReleaseConfiguration.validate_measures_weights(data)
        ReleaseConfiguration.validate_subcharacteristics_weights(data)
        ReleaseConfiguration.validate_characteristics_weights(data)

    def test_decimal_weights_that_sum_100_are_accepted(self):
        ReleaseConfiguration.validate_characteristics_weights(_weights_data(char_weights=(33.3, 33.3, 33.4)))

    def test_characteristics_that_do_not_sum_100(self):
        with self.assertRaisesMessage(
            InvalidReleaseConfigurationException, "The sum of weights of characteristics is not 100"
        ):
            ReleaseConfiguration.validate_characteristics_weights(_weights_data(char_weights=(60, 30)))

    def test_subcharacteristics_that_do_not_sum_100_name_the_characteristic(self):
        with self.assertRaisesMessage(
            InvalidReleaseConfigurationException,
            "The sum of weights of subcharacteristics of characteristic `c0` is not 100",
        ):
            ReleaseConfiguration.validate_subcharacteristics_weights(_weights_data(sub_weights=(50, 40)))

    def test_measures_that_do_not_sum_100_name_the_subcharacteristic(self):
        with self.assertRaisesMessage(
            InvalidReleaseConfigurationException,
            "The sum of weights of measures of subcharacteristic `c0_s0` is not 100",
        ):
            ReleaseConfiguration.validate_measures_weights(_weights_data(measure_weights=(50, 40)))

    def test_each_validator_only_checks_its_level(self):
        data = _weights_data(char_weights=(60, 30), measure_weights=(50, 40))
        ReleaseConfiguration.validate_subcharacteristics_weights(data)

    def test_empty_group_is_rejected(self):
        with self.assertRaisesMessage(
            InvalidReleaseConfigurationException,
            "The sum of weights of measures of subcharacteristic `c0_s0` is not 100",
        ):
            ReleaseConfiguration.validate_measures_weights(_weights_data(measure_weights=()))

    def test_invalid_weight_names_entity_group_and_value(self):
        with self.assertRaisesMessage(
            InvalidReleaseConfigurationException,
            "The weight of `c0_s0_m0` in `c0/c0_s0/measures` is None (expected a number between 0 and 100)",
        ):
            ReleaseConfiguration.validate_measures_weights(_weights_data(measure_weights=(None,)))
