import django.db.models.deletion
import printing.models
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name="Shop",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("uuid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("name", models.CharField(max_length=120)),
                ("slug", models.SlugField(max_length=120, unique=True)),
                ("address", models.TextField(blank=True)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.CreateModel(
            name="StaffProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("role", models.CharField(choices=[("SUPERADMIN", "Superadmin"), ("SHOP_ADMIN", "Shop admin"), ("STAFF", "Staff")], default="STAFF", max_length=20)),
                ("is_active", models.BooleanField(default=True)),
                ("shop", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="staff_profiles", to="printing.shop")),
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="staff_profile", to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name="PrintJob",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("uuid", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("request_code", models.CharField(db_index=True, max_length=4)),
                ("customer_name", models.CharField(max_length=100)),
                ("original_filename", models.CharField(max_length=255)),
                ("document", models.FileField(blank=True, max_length=500, upload_to=printing.models.print_job_upload_path)),
                ("file_type", models.CharField(max_length=20)),
                ("file_size", models.PositiveBigIntegerField()),
                ("copies", models.PositiveSmallIntegerField(default=1)),
                ("paper_size", models.CharField(choices=[("A4", "A4"), ("A3", "A3")], default="A4", max_length=8)),
                ("color_mode", models.CharField(choices=[("BW", "Black & white"), ("COLOR", "Colour")], default="BW", max_length=10)),
                ("print_side", models.CharField(choices=[("SINGLE", "Single-sided"), ("DOUBLE", "Double-sided")], default="SINGLE", max_length=10)),
                ("page_range", models.CharField(blank=True, max_length=100)),
                ("orientation", models.CharField(choices=[("AUTO", "Auto"), ("PORTRAIT", "Portrait"), ("LANDSCAPE", "Landscape")], default="AUTO", max_length=12)),
                ("status", models.CharField(choices=[("PENDING", "Pending"), ("PRINTING", "Printing"), ("COMPLETED", "Completed"), ("CANCELLED", "Cancelled"), ("EXPIRED", "Expired"), ("FAILED", "Failed")], db_index=True, default="PENDING", max_length=12)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("printed_at", models.DateTimeField(blank=True, null=True)),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("completed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="completed_print_jobs", to=settings.AUTH_USER_MODEL)),
                ("shop", models.ForeignKey(db_index=True, on_delete=django.db.models.deletion.PROTECT, related_name="print_jobs", to="printing.shop")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddIndex(model_name="printjob", index=models.Index(fields=["shop", "status", "-created_at"], name="printing_pr_shop_id_56f69c_idx")),
    ]
