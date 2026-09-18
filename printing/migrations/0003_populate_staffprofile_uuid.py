import uuid

from django.db import migrations


def populate_unique_staff_uuids(apps, schema_editor):
    StaffProfile = apps.get_model("printing", "StaffProfile")
    for profile in StaffProfile.objects.all().only("pk"):
        profile.uuid = uuid.uuid4()
        profile.save(update_fields=["uuid"])


class Migration(migrations.Migration):
    dependencies = [("printing", "0002_shop_accepting_jobs_shop_alternate_contact_shop_city_and_more")]
    operations = [migrations.RunPython(populate_unique_staff_uuids, migrations.RunPython.noop)]
