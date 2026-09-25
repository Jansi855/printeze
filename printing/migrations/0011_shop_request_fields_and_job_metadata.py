from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("printing", "0010_printjob_comment"),
    ]

    operations = [
        migrations.AlterField(
            model_name="shop",
            name="shop_type",
            field=models.CharField(
                choices=[
                    ("PRINT_SHOP", "Print shop"),
                    ("PHOTOCOPY_CENTER", "Photocopy center"),
                    ("CYBER_CAFE", "Cyber cafe"),
                    ("LIBRARY", "Library"),
                    ("COLLEGE_PRINT_CENTER", "College print center"),
                    ("COLLEGE_UNIVERSITY", "College / university"),
                    ("OTHER", "Other"),
                ],
                default="OTHER",
                max_length=24,
            ),
        ),
        migrations.AddField(
            model_name="printjob",
            name="request_metadata",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.CreateModel(
            name="ShopRequestField",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("label", models.CharField(max_length=80)),
                ("placeholder", models.CharField(blank=True, max_length=120)),
                ("sort_order", models.PositiveSmallIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "shop",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="request_fields",
                        to="printing.shop",
                    ),
                ),
            ],
            options={"ordering": ["sort_order", "pk"]},
        ),
    ]
