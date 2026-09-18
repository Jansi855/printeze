from django.db import migrations


def migrate_owners(apps, schema_editor):
    Shop = apps.get_model("printing", "Shop")
    Membership = apps.get_model("business", "ShopMembership")
    for membership in Membership.objects.filter(role="OWNER", is_active=True).order_by("pk"):
        shop = Shop.objects.get(pk=membership.shop_id)
        if shop.owner_id and shop.owner_id != membership.user_id:
            raise RuntimeError("Multiple owners found for a store; resolve ownership before migrating.")
        if Shop.objects.filter(owner_id=membership.user_id).exclude(pk=shop.pk).exists():
            raise RuntimeError("An owner has multiple stores; resolve ownership before migrating.")
        shop.owner_id = membership.user_id
        shop.save(update_fields=["owner"])


class Migration(migrations.Migration):
    dependencies = [
        ("printing", "0005_shop_owner"),
        ("business", "0002_activate_existing_business_accounts"),
    ]
    operations = [migrations.RunPython(migrate_owners, migrations.RunPython.noop)]
