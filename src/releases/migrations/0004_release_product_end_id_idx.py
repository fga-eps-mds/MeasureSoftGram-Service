from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("releases", "0003_release_repositories")]

    operations = [
        migrations.AddIndex(
            model_name="release",
            index=models.Index(fields=["product", "-end_at", "-id"], name="release_product_end_id_idx"),
        ),
    ]
