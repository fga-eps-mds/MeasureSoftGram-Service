"""Entradas determinísticas de demonstração para o pipeline real de cálculo."""

import copy

_PAYLOAD = {
    "github": {
        "metrics": [
            {"name": "total_issues", "value": 10},
            {"name": "resolved_issues", "value": 8},
            {"name": "sum_ci_feedback_times", "value": 300},
            {"name": "total_builds", "value": 5},
        ]
    },
    "sonarqube": {
        "components": [
            {
                "qualifier": "FIL",
                "path": "src/foo.py",
                "measures": [
                    {"metric": "coverage", "value": 80.0},
                    {"metric": "complexity", "value": 5},
                    {"metric": "functions", "value": 10},
                    {"metric": "comment_lines_density", "value": 20.0},
                    {"metric": "duplicated_lines_density", "value": 0.0},
                    {"metric": "sqale_debt_ratio", "value": 2.0},
                    {"metric": "ncloc", "value": 100},
                ],
            },
            {
                "qualifier": "FIL",
                "path": "src/bar.py",
                "measures": [
                    {"metric": "coverage", "value": 60.0},
                    {"metric": "complexity", "value": 8},
                    {"metric": "functions", "value": 15},
                    {"metric": "comment_lines_density", "value": 15.0},
                    {"metric": "duplicated_lines_density", "value": 5.0},
                    {"metric": "sqale_debt_ratio", "value": 8.0},
                    {"metric": "ncloc", "value": 200},
                ],
            },
            {
                "qualifier": "UTS",
                "path": "tests/foo_test.py",
                "measures": [{"metric": "tests", "value": 5}, {"metric": "test_execution_time", "value": 100}],
            },
            {
                "qualifier": "UTS",
                "path": "tests/bar_test.py",
                "measures": [{"metric": "tests", "value": 3}, {"metric": "test_execution_time", "value": 80}],
            },
            {
                "qualifier": "TRK",
                "path": "",
                "measures": [{"metric": "test_failures", "value": 0}, {"metric": "test_errors", "value": 0}],
            },
        ]
    },
}


def demo_payload(day=0):
    payload = copy.deepcopy(_PAYLOAD)
    for component in payload["sonarqube"]["components"]:
        for measure in component["measures"]:
            if measure["metric"] == "coverage":
                measure["value"] = 50 + (day % 45)
    return payload


def badge_demo_payload(value):
    """Entradas para as faixas A–E na configuração padrão, sem inventar notas.

    Os valores invertem os thresholds das nove medidas padrão para aproximar
    a nota desejada. A nota gravada é sempre o resultado do Core; o feedback
    do CI pode diferir levemente por ser calculado em segundos inteiros.
    """
    payload = demo_payload()
    file_values = {
        "coverage": 60 + 40 * value,
        "complexity": 100 * (1 - value),
        "functions": 10,
        "comment_lines_density": 10 + 20 * (1 - value),
        "duplicated_lines_density": 5 * (1 - value),
        "sqale_debt_ratio": 20 * (1 - value),
    }
    components = payload["sonarqube"]["components"]
    for component in components:
        if component["qualifier"] == "FIL":
            for metric in component["measures"]:
                metric["value"] = file_values.get(metric["metric"], metric["value"])
    files = [component for component in components if component["qualifier"] == "FIL"]
    tests = [
        {
            "qualifier": "UTS",
            "path": f"tests/test_{index}.py",
            "measures": [
                {"metric": "tests", "value": 1},
                {"metric": "test_execution_time", "value": 300000 * (1 - value)},
            ],
        }
        for index in range(10)
    ]
    payload["sonarqube"]["components"] = (
        files
        + tests
        + [
            {
                "qualifier": "TRK",
                "path": "",
                "measures": [
                    {"metric": "test_failures", "value": round(10 * (1 - value))},
                    {"metric": "test_errors", "value": 0},
                ],
            }
        ]
    )
    github_values = (1000, round(450 + 550 * value), round(1000 * (1 + 899 * (1 - value))), 1000)
    for metric, metric_value in zip(payload["github"]["metrics"], github_values):
        metric["value"] = metric_value
    return payload


def persist_demo_analysis(repository, at, payload):
    """Calcula todas as camadas com o mesmo pipeline e configuração da Action."""
    from math_model.services import MathModelServices
    from math_model.utils import parse_release_configuration

    configuration = repository.product.release_configuration.first()
    service = MathModelServices(repository, repository.product)
    metrics = service.build_collected_metrics(payload)
    service.collected_at = at
    for metric in metrics:
        metric.created_at = at
    char_keys, subchar_keys, measure_keys = parse_release_configuration({"data": configuration.data})
    measures, values = service.build_calculated_measures(measure_keys, configuration, metrics)
    subchars, subvalues = service.build_calculated_subcharacteristics(subchar_keys, configuration, values)
    chars, charvalues = service.build_calculated_characteristics(char_keys, configuration, subvalues)
    tsqmi = service.build_tsqmi(configuration, charvalues)
    return service.persist_all(metrics, measures, subchars, chars, tsqmi)
