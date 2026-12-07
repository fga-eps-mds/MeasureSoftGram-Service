"""Consolida QualityAnalysis legadas divididas no mesmo (repository_id, created_at)."""
from django.db import migrations

LEGACY_MARKER = "legacy:execution_identity_unverified"
LAYERS = (
    ("metrics", "CollectedMetric"),
    ("measures", "CalculatedMeasure"),
    ("subcharacteristics", "CalculatedSubCharacteristic"),
    ("characteristics", "CalculatedCharacteristic"),
    ("tsqmi", "TSQMI"),
)


def consolidate(apps, schema_editor):
    alias = schema_editor.connection.alias
    Analysis = apps.get_model("math_model", "QualityAnalysis")

    groups = {}
    for analysis in (
        Analysis.objects.using(alias)
        .filter(is_partial=True)
        .order_by("pk")
        .iterator(chunk_size=1000)
    ):
        missing = analysis.missing_inputs or []
        if LEGACY_MARKER not in missing:
            continue
        key = (analysis.repository_id, analysis.created_at)
        groups.setdefault(key, []).append(analysis.pk)

    layer_models = [apps.get_model(app, name) for app, name in LAYERS]
    for analysis_ids in groups.values():
        if len(analysis_ids) < 2:
            continue
        canonical_id = analysis_ids[0]
        duplicate_ids = analysis_ids[1:]
        for Model in layer_models:
            Model.objects.using(alias).filter(analysis_id__in=duplicate_ids).update(
                analysis_id=canonical_id
            )
        Analysis.objects.using(alias).filter(pk__in=duplicate_ids).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("math_model", "0003_remove_qualityanalysis_math_model__release_3bd778_idx_and_more"),
        ("metrics", "0005_alter_collectedmetric_analysis"),
        ("measures", "0004_alter_calculatedmeasure_analysis"),
        ("subcharacteristics", "0004_alter_calculatedsubcharacteristic_analysis"),
        ("characteristics", "0008_remove_calculatedcharacteristic_release_and_more"),
        ("tsqmi", "0005_alter_tsqmi_analysis"),
    ]
    operations = [migrations.RunPython(consolidate, migrations.RunPython.noop)]
