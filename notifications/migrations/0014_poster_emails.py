"""Actualise les mails d’affiche sans changer les destinataires ni les sujets."""

from django.db import migrations


OLD = {
    "poster_request": """<h2>Demande d'affiche pour un atelier</h2>
<p><strong>Atelier :</strong> {{ workshop.name }}</p>
<p><strong>Date :</strong> {{ workshop.date }}</p>
<p><strong>Lieu :</strong> {{ workshop.location.name }}</p>
<p><strong>Horaire :</strong> {{ workshop.start_time }} — {{ workshop.end_time }}</p>
{% if workshop.observations %}<p><strong>Observations :</strong><br>{{ workshop.observations|linebreaksbr }}</p>{% endif %}
<p>Une affiche est requise pour cet atelier. Merci de la préparer.</p>""",
    "poster_rejected": """<h2>Affiche refusée</h2>
<p>L'affiche de l'atelier <strong>{{ workshop.name }}</strong> a été refusée.</p>
{% if comment %}<p><strong>Motif :</strong> {{ comment }}</p>{% endif %}""",
    "poster_image_uploaded": """<h2>Image d'affiche ajoutée</h2>
<p>Une nouvelle image d'affiche a été ajoutée pour l'atelier <strong>{{ workshop.name }}</strong>.</p>
<p>Connectez-vous pour la valider.</p>
<p>Ouvrir la fiche de validation : <a href="{{ poster_validation_url }}">{{ poster_validation_url }}</a></p>""",
}

NEW = {
    "poster_request": """<p>Bonjour,</p>
<p>Une affiche est à réaliser pour l’atelier « <strong>{{ workshop.name }}</strong> ».</p>
<p><strong>Atelier :</strong> {{ workshop.name }}</p>
<p><strong>Date :</strong> {{ workshop.date }}</p>
<p><strong>Lieu :</strong> {{ workshop.location.name }}</p>
<p><strong>Horaire :</strong> {{ workshop.start_time }} — {{ workshop.end_time }}</p>
{% if workshop.observations %}<p><strong>Observations :</strong><br>{{ workshop.observations|linebreaksbr }}</p>{% endif %}
{% if reference_url %}<p>Visuel de référence <a href="{{ reference_url }}">{{ reference_url }}</a></p>{% endif %}
<p>Merci de déposer l’affiche une fois réalisée.</p>
<p><a style="display:inline-block;background:#315780;color:white;padding:12px 18px;border-radius:6px" href="{{ poster_upload_url }}">Déposer l’affiche</a></p>
<p>{{ poster_upload_url }}</p>""",
    "poster_rejected": """<h2>Affiche refusée</h2>
<p>L'affiche de l'atelier <strong>{{ workshop.name }}</strong> a été refusée.</p>
<p><strong>Motif du refus</strong><br>{{ comment|linebreaksbr }}</p>
<p>Merci d’effectuer les corrections et de déposer la nouvelle version.</p>
<p><a style="display:inline-block;background:#315780;color:white;padding:12px 18px;border-radius:6px" href="{{ poster_upload_url }}">Déposer l’affiche corrigée</a></p>
<p>{{ poster_upload_url }}</p>""",
    "poster_image_uploaded": """<p>Bonjour,</p>
<p>Une affiche a été déposée pour l’atelier « <strong>{{ workshop.name }}</strong> ».</p>
<p>Merci de la consulter et de la valider ou de la refuser.</p>
<p><a style="display:inline-block;background:#315780;color:white;padding:12px 18px;border-radius:6px" href="{{ poster_validation_url }}">Examiner l’affiche</a></p>
<p>{{ poster_validation_url }}</p>""",
}


def update_templates(apps, schema_editor):
    templates = apps.get_model("notifications", "EmailTemplate").objects.using(
        schema_editor.connection.alias
    )
    for template in templates.filter(notification_type__in=NEW):
        kind = template.notification_type
        body = template.body_html.strip()
        if body == OLD[kind]:
            template.body_html = NEW[kind]
        elif body != NEW[kind]:
            # Garder le texte personnalisé, compléter uniquement les liens absents.
            additions = []
            for line in NEW[kind].splitlines():
                if any(key in line and key not in body for key in (
                    "reference_url", "poster_upload_url", "poster_validation_url", "comment"
                )):
                    additions.append(line)
            if not additions:
                continue
            end = body.lower().rfind("</body>")
            if end == -1:
                end = len(body)
            template.body_html = body[:end] + "\n".join(additions) + body[end:]
        else:
            continue
        template.save(using=schema_editor.connection.alias, update_fields=["body_html", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0013_poster_validation"),
        ("workshop", "0012_poster_reference"),
    ]
    operations = [migrations.RunPython(update_templates, migrations.RunPython.noop)]
