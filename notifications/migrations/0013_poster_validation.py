"""Oriente les demandes et les validations vers leurs destinataires respectifs."""

from django.db import migrations


VALIDATION_LINK = (
    '\n<p>Ouvrir la fiche de validation : '
    '<a href="{{ poster_validation_url }}">{{ poster_validation_url }}</a></p>'
)


def configure_posters(apps, schema_editor):
    database = schema_editor.connection.alias
    recipients = apps.get_model("notifications", "NotificationRecipient").objects.using(database)
    templates = apps.get_model("notifications", "EmailTemplate").objects.using(database)

    recipients.filter(
        notification_type="poster_image_uploaded",
        email__iexact="numerique.ccsa@gmail.com",
    ).delete()
    for kind, email in (
        ("poster_request", "c.labroche@cc-sudavesnois.fr"),
        ("poster_image_uploaded", "q.simon@cc-sudavesnois.fr"),
    ):
        # SQLite peut conserver plusieurs variantes de casse pour une adresse.
        matches = recipients.filter(notification_type=kind, email__iexact=email)
        recipient = matches.filter(email=email).first() or matches.first()
        if recipient is None:
            recipients.create(notification_type=kind, email=email, is_active=True)
        else:
            matches.exclude(pk=recipient.pk).delete()
            recipients.filter(pk=recipient.pk).update(email=email, is_active=True)

    template = templates.filter(notification_type="poster_image_uploaded").first()
    if template and "poster_validation_url" not in template.body_html:
        body = template.body_html
        end = body.lower().rfind("</body>")
        if end == -1:
            end = len(body)
        template.body_html = body[:end] + VALIDATION_LINK + body[end:]
        template.save(using=database, update_fields=["body_html", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [("notifications", "0012_poster_notification_recipients")]

    # Un retour arrière ne doit pas écraser les réglages ultérieurs de l'équipe.
    operations = [migrations.RunPython(configure_posters, migrations.RunPython.noop)]
