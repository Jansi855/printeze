from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("printing", "0007_shop_location")]

    operations = [
        migrations.AddField(
            model_name="printjob",
            name="upload_batch",
            field=models.UUIDField(blank=True, db_index=True, editable=False, null=True),
        ),
    ]
