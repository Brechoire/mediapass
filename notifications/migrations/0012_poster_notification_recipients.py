"""Ajoute les destinataires par défaut des notifications d'affiches.

Les emails de demande et de validation d'affiches étaient créés dans
l'application mais aucun destinataire n'était configuré : ``send_notification``
s'arrêtait donc silencieusement avant l'envoi.

Les adresses restent modifiables dans /notifications/admin/ après migration.
"""

from django.db import migrations

COMMUNICATION_EMAIL = "c.labroche@cc-sudavesnois.fr"
VALIDATION_EMAIL = "numerique.ccsa@gmail.com"

COMMUNICATION_TYPES = (
    "poster_request",
    "poster_validated",
    "poster_rejected",
)
VALIDATION_TYPES = ("poster_image_uploaded",)


def add_recipients(apps, schema_editor):
    """Crée les destinataires manquants sans écraser une configuration."""
    NotificationRecipient = apps.get_model("notifications", "NotificationRecipient")
    for notification_type in COMMUNICATION_TYPES:
        NotificationRecipient.objects.get_or_create(
            email=COMMUNICATION_EMAIL,
            notification_type=notification_type,
            defaults={"is_active": True},
        )
    for notification_type in VALIDATION_TYPES:
        NotificationRecipient.objects.get_or_create(
            email=VALIDATION_EMAIL,
            notification_type=notification_type,
            defaults={"is_active": True},
        )


def remove_recipients(apps, schema_editor):
    """Retire les destinataires ajoutés par cette migration."""
    NotificationRecipient = apps.get_model("notifications", "NotificationRecipient")
    NotificationRecipient.objects.filter(
        email=COMMUNICATION_EMAIL,
        notification_type__in=COMMUNICATION_TYPES,
    ).delete()
    NotificationRecipient.objects.filter(
        email=VALIDATION_EMAIL,
        notification_type__in=VALIDATION_TYPES,
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0011_poster_request_observations"),
    ]

    operations = [
        migrations.RunPython(add_recipients, remove_recipients),
    ]
