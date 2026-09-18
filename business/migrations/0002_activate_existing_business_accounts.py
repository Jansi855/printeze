from django.conf import settings
from django.db import migrations


def activate_business_accounts(apps, schema_editor):
    app_label, model_name = settings.AUTH_USER_MODEL.split(".")
    User = apps.get_model(app_label, model_name)
    BusinessProfile = apps.get_model("business", "BusinessProfile")
    user_ids = BusinessProfile.objects.values_list("user_id", flat=True)
    User.objects.filter(pk__in=user_ids, is_active=False).update(is_active=True)


class Migration(migrations.Migration):
    dependencies = [("business", "0001_initial")]
    operations = [migrations.RunPython(activate_business_accounts, migrations.RunPython.noop)]
