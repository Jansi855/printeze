from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("business", "0003_print_shop_feedback"),
        ("printing", "0009_resumableupload_resumableuploadfile_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="QRDesign",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("qr_foreground_color", models.CharField(default="#166534", max_length=7)),
                ("poster_background_style", models.CharField(choices=[("white", "White"), ("soft_green", "Soft Green"), ("gradient", "Gradient")], default="soft_green", max_length=16)),
                ("show_center_logo", models.BooleanField(default=True)),
                ("corner_style", models.CharField(choices=[("square", "Square"), ("rounded", "Rounded"), ("circle", "Circle")], default="rounded", max_length=12)),
                ("show_shop_name", models.BooleanField(default=True)),
                ("instruction_text", models.CharField(default="Scan to upload your documents", max_length=60)),
                ("bottom_tagline", models.CharField(default="Scan. Upload. Print. Deleted.", max_length=60)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("shop", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="qr_design", to="printing.shop")),
            ],
        ),
    ]
