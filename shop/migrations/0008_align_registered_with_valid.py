from django.db import migrations


def align_registered_with_valid(apps, schema_editor):
    """Aligne les structures actives déjà validées sur l'inscription."""
    Structure = apps.get_model("shop", "Structure")
    Structure.objects.filter(valid=True, is_registered=False).update(
        is_registered=True
    )


class Migration(migrations.Migration):

    dependencies = [
        ("shop", "0007_reservation_arrival_reminder_sent_and_more"),
    ]

    operations = [
        migrations.RunPython(
            align_registered_with_valid, migrations.RunPython.noop
        ),
    ]
