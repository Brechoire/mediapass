"""Vues pour la gestion des ateliers.

Ce module contient l'ensemble des vues pour gérer les ateliers,
leurs lieux, et leurs affiches.
"""

import calendar
import csv
import json
import logging
from collections import defaultdict
from datetime import date
from urllib.parse import urlencode

from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.mail import EmailMultiAlternatives, send_mail
from django.core.paginator import Paginator
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, transaction
from django.db.models import (
    Avg,
    Count,
    ExpressionWrapper,
    F,
    Max,
    Min,
    Q,
    Sum,
    Value,
    Case,
    IntegerField,
    When,
)
from django.db.models.functions import Coalesce, ExtractMonth
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.text import slugify

from django.core.cache import cache
from accounts.utils import (
    is_staff_or_superuser,
    group_required,
    is_staff_or_superuser_or_in_comm_group,
)
from .forms import (
    LocationForm,
    WorkshopForm,
    WorkshopFilterForm,
    WorkshopPosterForm,
    WorkshopPosterValidationForm,
    WorkshopStatsFilterForm,
)
from .models import Location, Workshop, WorkshopName
from .reporting import build_animation_report
from .docx_report import build_workshop_report_docx
from .services import (
    CACHE_TIMEOUT,
    HAS_IMAGE_Q,
    NO_IMAGE_Q,
    apply_stats_filters,
    attendance_rate_value,
    get_presence_by_group,
    get_distribution_stats,
    get_poster_and_channel_stats,
    get_top_flop_communes,
    get_stats_cache_key,
    get_channel_cross_stats,
    get_month_type_cross,
    get_commune_month_matrix,
    get_fill_tranches,
    get_noshow_top,
    get_zero_registered,
    get_pareto,
    get_recurrence_by_name,
    get_weekday_stats,
    get_slot_stats,
    get_duration_stats,
    get_coverage_gaps,
    get_location_load,
    build_synthese,
    notify_poster_image_uploaded,
    notify_poster_validated,
    notify_poster_rejected,
    PENDING_POSTER_Q,
    REJECTED_POSTER_Q,
    WEEKDAY_LABELS,
    SLOT_LABELS,
)
from .utils.html_to_word import save_stats_to_word

"""
Liste des fonctions et leur utilité:

1. group_required(*group_names):
    - Vérifie si l'utilisateur appartient à au moins un des groupes spécifiés
    ou s'il est superutilisateur.
    - Retourne un décorateur qui applique ce test.

2. is_staff_or_superuser_or_in_comm_group(user):
    - Vérifie si l'utilisateur est membre du personnel, superutilisateur ou
    appartient au groupe 'communication'.
    - Retourne True si l'une des conditions est remplie, False sinon.

3. is_staff_or_superuser(user):
    - Vérifie si l'utilisateur est membre du personnel ou superutilisateur.
    - Retourne True si l'une des conditions est remplie, False sinon.

4. send_custom_email(subject, recipient_list, template_name, context,
from_email=settings.DEFAULT_FROM_EMAIL):
    - Envoie un email personnalisé avec un template HTML.
    - Prend en paramètres le sujet, la liste des destinataires, le nom du
    template, le contexte et l'email de l'expéditeur.

5. location_update(request, pk):
    - Décorateur vérifiant si l'utilisateur passe le test
    is_staff_or_superuser.
    - Met à jour la localisation avec la clé primaire donnée.
    - Retourne la page HTML rendue avec le formulaire de mise à jour de la
    localisation.

6. location_delete(request, pk):
    - Supprime une localisation basée sur la clé primaire fournie.
    - Retourne une redirection vers la liste des localisations.

7. workshop_list_validate_poster_admin(request):
    - Affiche les ateliers nécessitant une validation d'affiche.
    - Permet à l'administrateur de valider ou rejeter les affiches soumises,
    avec la possibilité d'ajouter un commentaire.

8. approve_poster_valide(request, pk):
    - Permet de valider ou rejeter une affiche d'atelier.
    - Envoie un email pour avertir de la validation ou du refus de l'affiche.
    - Retourne la page HTML rendue avec le formulaire de validation de
    l'affiche.
"""


def send_custom_email(
    subject,
    recipient_list,
    template_name,
    context,
    from_email=settings.DEFAULT_FROM_EMAIL,
):
    """
    Envoie un email personnalisé avec un template HTML.

    Args:
        subject (str): Le sujet de l'email.
        recipient_list (list): Liste des destinataires de l'email.
        template_name (str): Chemin vers le template HTML de l'email.
        context (dict): Contexte à passer au template.
        from_email (str): L'adresse email de l'expéditeur.
    """
    html_message = render_to_string(template_name, context)
    plain_message = strip_tags(html_message)
    send_mail(
        subject,
        plain_message,
        from_email,
        recipient_list,
        html_message=html_message,
        fail_silently=False,
    )


def _build_report_charts(context, animation_report):
    """Prépare les séries JSON utilisées par les graphiques de la page rapport."""
    monthly = context.get("workshops_by_month") or []
    month_types = (
        context.get("report_month_type_cross") or context.get("month_type_cross") or []
    )
    communes = (context.get("commune_table_data") or [])[:12]
    groups = (animation_report.get("groups") or [])[:10]

    monthly_labels = []
    monthly_classics = []
    monthly_accueils = []
    for index, month in enumerate(monthly):
        month_type = month_types[index] if index < len(month_types) else {}
        monthly_labels.append(month.get("label", ""))
        monthly_classics.append(int(month_type.get("classic_count") or 0))
        monthly_accueils.append(int(month_type.get("class_count") or 0))

    return {
        "monthly": {
            "labels": monthly_labels,
            "classiques": monthly_classics,
            "accueils": monthly_accueils,
        },
        "communes": {
            "labels": [row.get("commune", "") for row in communes],
            "classiques": [
                int(row.get("ateliers_classiques") or 0) for row in communes
            ],
            "accueils": [int(row.get("accueils_classe") or 0) for row in communes],
        },
        "types": {
            "labels": ["Classiques", "Accueils de classe"],
            "values": [
                int(context.get("total_workshops_except_class") or 0),
                int(context.get("total_accueil_classe") or 0),
            ],
        },
        "animations": {
            "labels": [group.get("label", "") for group in groups],
            "values": [int(group.get("sessions") or 0) for group in groups],
        },
    }


def _workshop_stats(request):
    """Affiche les statistiques des ateliers.

    Args:
        request: La requête HTTP.

    Returns:
        HttpResponse: La page des statistiques rendue ou le fichier Word.
    """
    current_year = timezone.now().year
    raw_year = request.GET.get("year", current_year)
    try:
        selected_year = int(raw_year)
    except (ValueError, TypeError):
        selected_year = current_year
        messages.warning(request, "Année invalide, affichage de l'année en cours.")

    # Récupérer les années disponibles pour le filtre
    available_years = (
        Workshop.objects.dates("date", "year")
        .values_list("date__year", flat=True)
        .distinct()
    )
    available_years = sorted(list(available_years), reverse=True)
    if available_years and selected_year not in available_years:
        # Reste sur l'année demandée même sans données ; les années
        # valides restent proposées dans le filtre.
        pass
    export_mode = request.GET.get("export", "")
    export_word = export_mode == "1"
    export_report = export_mode == "full"
    is_report = request.GET.get("report") == "1"
    is_htmx_partial = request.GET.get("partial") == "1"

    stats_filter_form = WorkshopStatsFilterForm(
        request.GET, available_years=available_years
    )
    stats_filter_form.is_valid()
    filter_data = stats_filter_form.cleaned_data if stats_filter_form.is_valid() else {}
    location_filter = filter_data.get("location")
    location_id = location_filter.pk if location_filter else None
    city_filter = filter_data.get("city") or ""
    class_welcome_filter = filter_data.get("class_welcome") or ""
    month_filter = filter_data.get("month") or ""
    channel_filter = filter_data.get("channel") or ""
    weekday_filter = filter_data.get("weekday") or ""
    slot_filter = filter_data.get("slot") or ""
    # La sélection d'année du formulaire ne remplace pas le parsing durci ci-dessus
    # pour garder la compatibilité ?year= et le message d'avertissement.

    # Requête de base pour les ateliers de l'année sélectionnée + filtres
    base_workshops = Workshop.objects.filter(date__year=selected_year)
    workshops = apply_stats_filters(
        base_workshops,
        location_id=location_id,
        city=city_filter,
        class_welcome=class_welcome_filter,
        month=month_filter,
        channel=channel_filter,
        weekday=weekday_filter,
        slot=slot_filter,
    )
    has_active_filters = bool(
        location_id
        or city_filter
        or class_welcome_filter
        or month_filter
        or channel_filter
        or weekday_filter
        or slot_filter
    )
    # Base sans les axes de croisement (mois/canal/jour/créneau) : sert aux
    # matrices croisées pour garder du contexte en drill-down.
    cross_base_workshops = apply_stats_filters(
        base_workshops,
        location_id=location_id,
        city=city_filter,
        class_welcome=class_welcome_filter,
    )

    # Toutes les stats en 1 seule requête (au lieu de 14)
    stats = workshops.aggregate(
        total=Count("id"),
        total_class_welcome=Count("id", filter=Q(class_welcome=True)),
        total_registered=Coalesce(Sum("number_registered"), 0),
        total_registered_class_welcome=Coalesce(
            Sum("number_registered", filter=Q(class_welcome=True)), 0
        ),
        total_attendees=Coalesce(Sum("number_attendees"), 0),
        no_class_avg_registered=Coalesce(
            Avg("number_registered", filter=Q(class_welcome=False)),
            0.0,
            output_field=models.FloatField(),
        ),
        no_class_avg_attendees=Coalesce(
            Avg("number_attendees", filter=Q(class_welcome=False)),
            0.0,
            output_field=models.FloatField(),
        ),
        no_class_max_registered=Coalesce(
            Max("number_registered", filter=Q(class_welcome=False)),
            0,
            output_field=models.IntegerField(),
        ),
        no_class_min_registered=Coalesce(
            Min("number_registered", filter=Q(class_welcome=False)),
            0,
            output_field=models.IntegerField(),
        ),
        instagram=Count("id", filter=Q(instagram=True)),
        facebook=Count("id", filter=Q(facebook=True)),
        mail=Count("id", filter=Q(mail=True)),
        portail=Count("id", filter=Q(portail=True)),
        vdn=Count("id", filter=Q(vdn=True)),
    )

    total_workshops = stats["total"]
    total_accueil_classe = stats["total_class_welcome"]
    total_workshops_except_class = total_workshops - total_accueil_classe
    total_registered = stats["total_registered"]
    total_registered_only_class_welcome = stats["total_registered_class_welcome"]
    total_registered_except_class = (
        total_registered - total_registered_only_class_welcome
    )
    total_attendees = stats["total_attendees"]

    attendance_rate = (
        round((total_attendees / total_registered * 100), 1)
        if total_registered > 0
        else 0
    )
    avg_registered = stats["no_class_avg_registered"]
    avg_attendees = stats["no_class_avg_attendees"]
    max_registered = stats["no_class_max_registered"]
    min_registered = stats["no_class_min_registered"]

    # Statistiques par lieu
    workshops_by_location = (
        workshops.values("location__name")
        .annotate(
            count=Count("id"),
            total_registered=Coalesce(Sum("number_registered"), 0),
        )
        .order_by("-count")
    )

    # Statistiques par commune (séparant accueils de classe et ateliers classiques)
    workshops_by_commune = (
        workshops.values("location__city")
        .annotate(
            total_count=Count("id"),
            class_welcome_count=Count("id", filter=Q(class_welcome=True)),
            standard_count=Count("id", filter=Q(class_welcome=False)),
            total_registered=Coalesce(Sum("number_registered"), 0),
            class_welcome_registered=Coalesce(
                Sum("number_registered", filter=Q(class_welcome=True)), 0
            ),
            standard_registered=Coalesce(
                Sum("number_registered", filter=Q(class_welcome=False)), 0
            ),
            total_attendees=Coalesce(Sum("number_attendees"), 0),
        )
        .order_by("-total_count")
    )

    # Données détaillées pour le tableau par commune
    # + détails des ateliers par commune pour l'expansion inline
    commune_workshops = defaultdict(list)
    workshop_details = workshops.values(
        "id", "name", "date", "class_welcome", "location__city"
    ).order_by("location__city", "date")
    for w in workshop_details:
        city = w["location__city"] or "Non défini"
        commune_workshops[city].append(w)

    commune_table_data = []
    for commune in workshops_by_commune:
        city = commune["location__city"] or "Non défini"
        commune_table_data.append(
            {
                "commune": city,
                "total_ateliers": commune["total_count"],
                "ateliers_classiques": commune["standard_count"],
                "accueils_classe": commune["class_welcome_count"],
                "total_participants": commune["total_registered"],
                "participants_classiques": commune["standard_registered"],
                "participants_accueils": commune["class_welcome_registered"],
                "total_presents": commune.get("total_attendees", 0),
                "attendance_rate": attendance_rate_value(
                    commune.get("total_attendees", 0), commune["total_registered"]
                ),
                "workshops": commune_workshops.get(city, []),
            }
        )

    # Top 5 des ateliers les plus fréquentés
    most_registered = (
        workshops.select_related("location")
        .exclude(class_welcome=True)
        .order_by("-number_registered")[:5]
    )

    # Top 5 des ateliers avec le meilleur taux de présence
    best_attendance = (
        workshops.select_related("location")
        .exclude(class_welcome=True)
        .exclude(number_registered=0)
        .exclude(number_registered__isnull=True)
        .annotate(
            attendance_rate=ExpressionWrapper(
                100.0 * F("number_attendees") / F("number_registered"),
                output_field=models.FloatField(),
            )
        )
        .order_by("-attendance_rate")[:5]
    )

    # Statistiques mensuelles
    monthly_stats = (
        workshops.annotate(month=ExtractMonth("date"))
        .values("month")
        .annotate(
            count=Count("id"),
            total_registered=Coalesce(Sum("number_registered"), 0),
            total_attendees=Coalesce(Sum("number_attendees"), 0),
        )
        .order_by("month")
    )

    # Créer un dictionnaire avec tous les mois
    month_labels = [
        "Jan",
        "Fév",
        "Mar",
        "Avr",
        "Mai",
        "Juin",
        "Juil",
        "Août",
        "Sep",
        "Oct",
        "Nov",
        "Déc",
    ]
    workshops_by_month = []
    for month in range(1, 13):
        month_data = next((x for x in monthly_stats if x["month"] == month), None)
        if month_data:
            workshops_by_month.append(
                {
                    "month": month,
                    "label": month_labels[month - 1],
                    "count": month_data["count"],
                    "total_registered": month_data["total_registered"],
                    "total_attendees": month_data["total_attendees"],
                    "attendance_rate": attendance_rate_value(
                        month_data["total_attendees"], month_data["total_registered"]
                    ),
                }
            )
        else:
            workshops_by_month.append(
                {
                    "month": month,
                    "label": month_labels[month - 1],
                    "count": 0,
                    "total_registered": 0,
                    "total_attendees": 0,
                    "attendance_rate": 0.0,
                }
            )

    # Comparaison avec l'année précédente si ce n'est pas l'export Word et si l'année précédente existe
    # Mais uniquement sur la même période (du 1er janvier à la date actuelle)
    previous_year_data = None
    previous_year_data_class = None
    previous_year_data_no_class = None

    if not export_word and selected_year > 0:
        previous_year = selected_year - 1

        # Obtenir la date actuelle
        current_date = timezone.now().date()

        # Créer la même date pour l'année sélectionnée et l'année précédente
        end_date_current_year = date(
            selected_year, current_date.month, current_date.day
        )
        start_date_current_year = date(selected_year, 1, 1)

        end_date_previous_year = date(
            previous_year, current_date.month, current_date.day
        )
        start_date_previous_year = date(previous_year, 1, 1)

        period_str = (
            f"(1 jan - {current_date.day} {calendar.month_name[current_date.month]})"
        )

        # 1. TOUS LES ATELIERS
        # Filtrer les ateliers de l'année en cours jusqu'à la date actuelle
        current_year_workshops_to_date = workshops.filter(
            date__gte=start_date_current_year, date__lte=end_date_current_year
        )

        # Filtrer les ateliers de l'année précédente sur la même période
        # (avec les mêmes filtres pour une comparaison cohérente)
        previous_workshops = apply_stats_filters(
            Workshop.objects.filter(
                date__year=previous_year,
                date__gte=start_date_previous_year,
                date__lte=end_date_previous_year,
            ),
            location_id=location_id,
            city=city_filter,
            class_welcome=class_welcome_filter,
            month=month_filter,
            channel=channel_filter,
            weekday=weekday_filter,
            slot=slot_filter,
        )

        if previous_workshops.exists():
            # 1 seule requête pour les stats de l'année en cours à date
            cy_stats = current_year_workshops_to_date.aggregate(
                total=Count("id"),
                registered=Coalesce(Sum("number_registered"), 0),
                attendees=Coalesce(Sum("number_attendees"), 0),
            )
            total_workshops_to_date = cy_stats["total"]
            total_registered_to_date = cy_stats["registered"]
            total_attendees_to_date = cy_stats["attendees"]

            # 1 seule requête pour les stats de l'année précédente
            py_stats = previous_workshops.aggregate(
                total=Count("id"),
                registered=Coalesce(Sum("number_registered"), 0),
                attendees=Coalesce(Sum("number_attendees"), 0),
            )

            previous_year_data = {
                "year": previous_year,
                "total_workshops": py_stats["total"],
                "total_registered": py_stats["registered"],
                "total_attendees": py_stats["attendees"],
                "attendance_rate": attendance_rate_value(
                    py_stats["attendees"], py_stats["registered"]
                ),
                "attendance_rate_to_date": attendance_rate_value(
                    total_attendees_to_date, total_registered_to_date
                ),
                "period": period_str,
                "type": "all",
            }

            # Calcul des variations en pourcentage en utilisant les totaux sur la même période
            if previous_year_data["total_workshops"] > 0:
                previous_year_data["workshops_variation"] = (
                    (total_workshops_to_date - previous_year_data["total_workshops"])
                    / previous_year_data["total_workshops"]
                ) * 100
            else:
                previous_year_data["workshops_variation"] = 100

            if previous_year_data["total_registered"] > 0:
                previous_year_data["registered_variation"] = (
                    (total_registered_to_date - previous_year_data["total_registered"])
                    / previous_year_data["total_registered"]
                ) * 100
            else:
                previous_year_data["registered_variation"] = 100

            # Ajouter les totaux à date dans les données de l'année précédente pour le contexte
            previous_year_data["total_workshops_to_date"] = total_workshops_to_date
            previous_year_data["total_registered_to_date"] = total_registered_to_date

        # 2. ATELIERS CLASSIQUES (HORS ACCUEIL CLASSE)
        # Filtrer les ateliers classiques de l'année en cours jusqu'à la date actuelle
        current_year_no_class_to_date = current_year_workshops_to_date.filter(
            class_welcome=False
        )

        # Filtrer les ateliers classiques de l'année précédente sur la même période
        previous_no_class = previous_workshops.filter(class_welcome=False)

        if previous_no_class.exists():
            # 1 seule requête pour les 2 stats de l'année en cours
            nc_stats = current_year_no_class_to_date.aggregate(
                total=Count("id"),
                registered=Coalesce(Sum("number_registered"), 0),
            )
            total_no_class_to_date = nc_stats["total"]
            total_registered_no_class_to_date = nc_stats["registered"]

            # 1 seule requête pour les 2 stats de l'année précédente
            pnc_stats = previous_no_class.aggregate(
                total=Count("id"),
                registered=Coalesce(Sum("number_registered"), 0),
            )

            previous_year_data_no_class = {
                "year": previous_year,
                "total_workshops": pnc_stats["total"],
                "total_registered": pnc_stats["registered"],
                "period": period_str,
                "type": "no_class",
            }

            # Calcul des variations en pourcentage en utilisant les totaux sur la même période
            if previous_year_data_no_class["total_workshops"] > 0:
                previous_year_data_no_class["workshops_variation"] = (
                    (
                        total_no_class_to_date
                        - previous_year_data_no_class["total_workshops"]
                    )
                    / previous_year_data_no_class["total_workshops"]
                ) * 100
            else:
                previous_year_data_no_class["workshops_variation"] = 100

            if previous_year_data_no_class["total_registered"] > 0:
                previous_year_data_no_class["registered_variation"] = (
                    (
                        total_registered_no_class_to_date
                        - previous_year_data_no_class["total_registered"]
                    )
                    / previous_year_data_no_class["total_registered"]
                ) * 100
            else:
                previous_year_data_no_class["registered_variation"] = 100

            # Ajouter les totaux à date dans les données de l'année précédente pour le contexte
            previous_year_data_no_class["total_workshops_to_date"] = (
                total_no_class_to_date
            )
            previous_year_data_no_class["total_registered_to_date"] = (
                total_registered_no_class_to_date
            )

        # 3. ACCUEILS DE CLASSE
        # Filtrer les accueils de classe de l'année en cours jusqu'à la date actuelle
        current_year_class_to_date = current_year_workshops_to_date.filter(
            class_welcome=True
        )

        # Filtrer les accueils de classe de l'année précédente sur la même période
        previous_class = previous_workshops.filter(class_welcome=True)

        if previous_class.exists():
            # 1 seule requête pour les 2 stats de l'année en cours
            c_stats = current_year_class_to_date.aggregate(
                total=Count("id"),
                registered=Coalesce(Sum("number_registered"), 0),
            )
            total_class_to_date = c_stats["total"]
            total_registered_class_to_date = c_stats["registered"]

            # 1 seule requête pour les 2 stats de l'année précédente
            pc_stats = previous_class.aggregate(
                total=Count("id"),
                registered=Coalesce(Sum("number_registered"), 0),
            )

            previous_year_data_class = {
                "year": previous_year,
                "total_workshops": pc_stats["total"],
                "total_registered": pc_stats["registered"],
                "period": period_str,
                "type": "class",
            }

            # Calcul des variations en pourcentage en utilisant les totaux sur la même période
            if previous_year_data_class["total_workshops"] > 0:
                previous_year_data_class["workshops_variation"] = (
                    (total_class_to_date - previous_year_data_class["total_workshops"])
                    / previous_year_data_class["total_workshops"]
                ) * 100
            else:
                previous_year_data_class["workshops_variation"] = 100

            if previous_year_data_class["total_registered"] > 0:
                previous_year_data_class["registered_variation"] = (
                    (
                        total_registered_class_to_date
                        - previous_year_data_class["total_registered"]
                    )
                    / previous_year_data_class["total_registered"]
                ) * 100
            else:
                previous_year_data_class["registered_variation"] = 100

            # Ajouter les totaux à date dans les données de l'année précédente pour le contexte
            previous_year_data_class["total_workshops_to_date"] = total_class_to_date
            previous_year_data_class["total_registered_to_date"] = (
                total_registered_class_to_date
            )

    # Préparation des données de contexte
    cache_key = get_stats_cache_key(
        selected_year,
        location_id,
        city_filter,
        class_welcome_filter,
        month_filter,
        channel_filter,
        weekday_filter,
        slot_filter,
    )
    cached_extra = cache.get(cache_key) if not export_word else None
    if cached_extra is None:
        presence = get_presence_by_group(workshops)
        distribution = get_distribution_stats(workshops)
        poster_channels = get_poster_and_channel_stats(workshops, total_workshops)
        top_flop = get_top_flop_communes(commune_table_data)
        # Croisements calculés sur la base sans mois/canal/jour/créneau pour
        # garder du contexte quand ces axes sont filtrés (drill-down).
        channel_cross = get_channel_cross_stats(cross_base_workshops)
        month_type_cross = get_month_type_cross(cross_base_workshops)
        commune_month_matrix = get_commune_month_matrix(cross_base_workshops)
        fill_tranches = get_fill_tranches(cross_base_workshops)
        noshow_top = get_noshow_top(cross_base_workshops)
        zero_registered = get_zero_registered(cross_base_workshops)
        pareto = get_pareto(cross_base_workshops)
        recurrence = get_recurrence_by_name(cross_base_workshops)
        weekday_stats = get_weekday_stats(cross_base_workshops)
        slot_stats = get_slot_stats(cross_base_workshops)
        duration_stats = get_duration_stats(cross_base_workshops)
        coverage_gaps = get_coverage_gaps(cross_base_workshops, commune_table_data)
        location_load = get_location_load(cross_base_workshops)
        cached_extra = {
            "presence_by_location": presence["by_location"],
            "presence_by_commune": presence["by_commune"],
            "distribution_stats": distribution,
            "poster_stats": poster_channels["poster"],
            "channel_coverage": poster_channels["channels"],
            "top_flop_communes": top_flop,
            "channel_cross": channel_cross,
            "month_type_cross": month_type_cross,
            "commune_month_matrix": commune_month_matrix,
            "fill_tranches": fill_tranches,
            "noshow_top": noshow_top,
            "zero_registered": zero_registered,
            "pareto": pareto,
            "recurrence": recurrence,
            "weekday_stats": weekday_stats,
            "slot_stats": slot_stats,
            "duration_stats": duration_stats,
            "coverage_gaps": coverage_gaps,
            "location_load": location_load,
        }
        if not export_word:
            cache.set(cache_key, cached_extra, CACHE_TIMEOUT)

    context = {
        "current_year": current_year,
        "selected_year": selected_year,
        "available_years": available_years,
        "stats_filter_form": stats_filter_form,
        "has_active_filters": has_active_filters,
        "active_location_id": location_id,
        "active_location_name": location_filter.name if location_filter else "",
        "active_city": city_filter,
        "active_class_welcome": class_welcome_filter,
        "active_month": month_filter,
        "active_channel": channel_filter,
        "active_weekday": weekday_filter,
        "active_weekday_label": (
            WEEKDAY_LABELS.get(int(weekday_filter), "") if weekday_filter else ""
        ),
        "active_slot": slot_filter,
        "active_slot_label": SLOT_LABELS.get(slot_filter, "") if slot_filter else "",
        "is_htmx_partial": is_htmx_partial,
        "chart_type": {
            "labels": ["Classiques", "Accueils de classe"],
            "data": [total_workshops_except_class, total_accueil_classe],
        },
        "chart_locations": {
            "labels": [r["location__name"] or "Inconnu" for r in workshops_by_location],
            "ateliers": [r["count"] for r in workshops_by_location],
            "inscrits": [r["total_registered"] for r in workshops_by_location],
        },
        "chart_communes": {
            "labels": [r["location__city"] or "Inconnu" for r in workshops_by_commune],
            "accueils": [r["class_welcome_count"] for r in workshops_by_commune],
            "classiques": [r["standard_count"] for r in workshops_by_commune],
        },
        "total_workshops": total_workshops,
        "total_accueil_classe": total_accueil_classe,
        "total_workshops_except_class": total_workshops_except_class,
        "total_registered": total_registered,
        "total_registered_only_class_welcome": (total_registered_only_class_welcome),
        "total_registered_except_class": total_registered_except_class,
        "total_attendees": total_attendees,
        "attendance_rate": attendance_rate,
        "avg_registered": avg_registered,
        "avg_attendees": avg_attendees,
        "workshops_by_location": workshops_by_location,
        "workshops_by_commune": workshops_by_commune,
        "commune_table_data": commune_table_data,
        "workshops_by_month": list(workshops_by_month),
        "presence_by_location": cached_extra["presence_by_location"],
        "presence_by_commune": cached_extra["presence_by_commune"],
        "distribution_stats": cached_extra["distribution_stats"],
        "poster_stats": cached_extra["poster_stats"],
        "channel_coverage": cached_extra["channel_coverage"],
        "top_flop_communes": cached_extra["top_flop_communes"],
        "channel_cross": cached_extra.get("channel_cross", []),
        "month_type_cross": cached_extra.get("month_type_cross", []),
        "commune_month_matrix": cached_extra.get(
            "commune_month_matrix",
            {"cities": [], "matrix": [], "months": list(range(1, 13))},
        ),
        "fill_tranches": cached_extra.get(
            "fill_tranches", {"tranches": {}, "total": 0}
        ),
        "noshow_top": cached_extra.get("noshow_top", []),
        "zero_registered": cached_extra.get(
            "zero_registered", {"total": 0, "sample": []}
        ),
        "pareto": cached_extra.get(
            "pareto",
            {"top_count": 0, "total_count": 0, "top_share": 0.0, "total_registered": 0},
        ),
        "recurrence": cached_extra.get("recurrence", []),
        "weekday_stats": cached_extra.get("weekday_stats", []),
        "slot_stats": cached_extra.get("slot_stats", []),
        "duration_stats": cached_extra.get(
            "duration_stats", {"count": 0, "avg": 0.0, "median": 0.0}
        ),
        "coverage_gaps": cached_extra.get(
            "coverage_gaps", {"gaps": [], "shares": [], "total_registered": 0}
        ),
        "location_load": cached_extra.get("location_load", []),
        "communication_stats": {
            "instagram": stats["instagram"],
            "facebook": stats["facebook"],
            "mail": stats["mail"],
            "portail": stats["portail"],
            "vdn": stats["vdn"],
        },
        "participation_stats": {
            "moyenne": float(avg_registered),
            "maximum": int(max_registered),
            "minimum": int(min_registered),
            "total_participants": total_registered,
            "total_ateliers": total_workshops,
            "total_accueil_classe": total_accueil_classe,
            "total_hors_accueil_classe": total_workshops_except_class,
            "total_presents": total_attendees,
        },
        "most_registered": most_registered,
        "best_attendance": best_attendance,
        "previous_year_data": previous_year_data,
    }

    # Filtres à reprendre dans les liens du rapport (sans les paramètres
    # de rendu et sans l'année, déjà présente dans l'URL du rapport).
    report_params = request.GET.copy()
    for key in ("report", "export", "partial", "year", "_"):
        report_params.pop(key, None)
    context["report_query"] = report_params.urlencode()

    if is_report or export_report:
        animation_report = build_animation_report(workshops)
        context["animation_report"] = animation_report
        context["report_generated_at"] = timezone.localtime()
        context["report_title"] = f"Rapport complet des ateliers {selected_year}"
        # Pour le rapport, les croisements mensuels doivent refléter
        # exactement les filtres actifs (contrairement aux matrices de
        # drill-down de la page de statistiques).
        context["report_month_type_cross"] = get_month_type_cross(workshops)
        context["report_charts"] = _build_report_charts(context, animation_report)
        monthly_rows = []
        month_types = context["report_month_type_cross"]
        for index, month in enumerate(context.get("workshops_by_month") or []):
            month_type = month_types[index] if index < len(month_types) else {}
            monthly_rows.append(
                {
                    **month,
                    "classic_count": int(month_type.get("classic_count") or 0),
                    "class_count": int(month_type.get("class_count") or 0),
                }
            )
        context["report_monthly_rows"] = monthly_rows

    # Ajouter les totaux à date au contexte si disponibles
    if previous_year_data and "total_workshops_to_date" in previous_year_data:
        context["total_workshops_to_date"] = previous_year_data[
            "total_workshops_to_date"
        ]
        context["total_registered_to_date"] = previous_year_data[
            "total_registered_to_date"
        ]

    # Ajouter les données de comparaison pour les ateliers classiques et accueils de classe
    context["previous_year_data_no_class"] = previous_year_data_no_class
    context["previous_year_data_class"] = previous_year_data_class

    # Données pour le bilan détaillé
    bilan_data = {
        "current_year": selected_year,
        "previous_year": selected_year - 1 if selected_year > 0 else None,
        "total_communes": len(commune_table_data),
        "top_communes": sorted(
            commune_table_data, key=lambda x: x["total_ateliers"], reverse=True
        )[:5],
        "communes_with_most_classics": sorted(
            commune_table_data, key=lambda x: x["ateliers_classiques"], reverse=True
        )[:3],
        "communes_with_most_accueils": sorted(
            commune_table_data, key=lambda x: x["accueils_classe"], reverse=True
        )[:3],
        "communes_with_most_participants": sorted(
            commune_table_data, key=lambda x: x["total_participants"], reverse=True
        )[:3],
        "communes_without_activities": [
            c for c in commune_table_data if c["total_ateliers"] == 0
        ],
        "new_animations_this_year": [],  # À implémenter si on a des données sur les nouveaux types d'ateliers
        "mediatheque_36_impact": {
            "was_closed": selected_year
            >= 2024,  # Supposons que la médiathèque du 36 a fermé en 2024
            "impact_description": (
                "Fermeture de la médiathèque du 36"
                if selected_year >= 2024
                else "Médiathèque du 36 opérationnelle"
            ),
        },
    }

    # Calculer les variations par commune si on a des données de l'année précédente
    if previous_year_data:
        # Récupérer les données de l'année précédente par commune
        previous_commune_data = {}
        if selected_year > 0:
            previous_workshops_full_year = apply_stats_filters(
                Workshop.objects.filter(date__year=selected_year - 1),
                location_id=location_id,
                city=city_filter,
                class_welcome=class_welcome_filter,
                month=month_filter,
                channel=channel_filter,
                weekday=weekday_filter,
                slot=slot_filter,
            )
            previous_commune_stats = (
                previous_workshops_full_year.values("location__city")
                .annotate(
                    total_count=Count("id"),
                    class_welcome_count=Count("id", filter=Q(class_welcome=True)),
                    standard_count=Count("id", filter=Q(class_welcome=False)),
                    total_registered=Coalesce(Sum("number_registered"), 0),
                )
                .order_by("-total_count")
            )

            for commune in previous_commune_stats:
                previous_commune_data[commune["location__city"] or "Non défini"] = (
                    commune
                )

        # Calculer les variations pour chaque commune
        for commune in commune_table_data:
            commune_name = commune["commune"]
            if commune_name in previous_commune_data:
                prev_data = previous_commune_data[commune_name]
                commune["variation_ateliers"] = (
                    commune["total_ateliers"] - prev_data["total_count"]
                )
                commune["variation_participants"] = (
                    commune["total_participants"] - prev_data["total_registered"]
                )
                commune["variation_percentage"] = (
                    (
                        (commune["total_ateliers"] - prev_data["total_count"])
                        / prev_data["total_count"]
                        * 100
                    )
                    if prev_data["total_count"] > 0
                    else 100
                )
            else:
                commune["variation_ateliers"] = commune["total_ateliers"]
                commune["variation_participants"] = commune["total_participants"]
                commune["variation_percentage"] = 100  # Nouvelle commune

    context["bilan_data"] = bilan_data

    # Libellés mois (utilisés par la synthèse et les filtres).
    month_names = [
        "Jan",
        "Fév",
        "Mar",
        "Avr",
        "Mai",
        "Juin",
        "Juil",
        "Août",
        "Sep",
        "Oct",
        "Nov",
        "Déc",
    ]
    context["month_names"] = month_names

    # Synthèse narrative (~10 lignes, ton naturel) : remplace le bilan.
    # Construite après les variations par commune, avant l'export Word.
    progress_communes = sorted(
        [
            (c["commune"], c.get("variation_ateliers", 0))
            for c in commune_table_data
            if c.get("variation_ateliers", 0) > 0
        ],
        key=lambda x: x[1],
        reverse=True,
    )
    decline_communes = sorted(
        [
            (c["commune"], c.get("variation_ateliers", 0))
            for c in commune_table_data
            if c.get("variation_ateliers", 0) < 0
        ],
        key=lambda x: x[1],
    )
    perimetre_parts = []
    if location_filter:
        perimetre_parts.append(f"lieu {location_filter.name}")
    if city_filter:
        perimetre_parts.append(f"commune {city_filter}")
    if class_welcome_filter == "yes":
        perimetre_parts.append("accueils de classe uniquement")
    elif class_welcome_filter == "no":
        perimetre_parts.append("ateliers classiques uniquement")
    if month_filter:
        try:
            perimetre_parts.append(
                f"mois de {month_names[int(month_filter) - 1].lower()}"
            )
        except (ValueError, IndexError):
            pass
    if channel_filter:
        perimetre_parts.append(f"canal {channel_filter}")
    if weekday_filter:
        try:
            perimetre_parts.append(
                f"{WEEKDAY_LABELS.get(int(weekday_filter), '').lower()}s"
            )
        except ValueError:
            pass
    if slot_filter:
        perimetre_parts.append(
            f"créneau {SLOT_LABELS.get(slot_filter, slot_filter).lower()}"
        )
    context["synthese"] = build_synthese(
        {
            "year": selected_year,
            "total_workshops": total_workshops,
            "total_classics": total_workshops_except_class,
            "total_accueils": total_accueil_classe,
            "total_registered": total_registered,
            "total_attendees": total_attendees,
            "attendance_rate": attendance_rate,
            "total_communes": len(commune_table_data),
            "previous": previous_year_data,
            "top_communes": sorted(
                commune_table_data,
                key=lambda x: x["total_ateliers"],
                reverse=True,
            ),
            "months": [
                {"label": m["label"], "count": m["count"]} for m in workshops_by_month
            ],
            "weekdays": cached_extra.get("weekday_stats", []),
            "slots": cached_extra.get("slot_stats", []),
            "channels": cached_extra.get("channel_cross", []),
            "gaps": cached_extra.get("coverage_gaps", {}).get("gaps", []),
            "low_count": cached_extra.get("fill_tranches", {})
            .get("tranches", {})
            .get("low", 0),
            "progress": progress_communes,
            "decline": decline_communes,
            "perimetre": ", ".join(perimetre_parts) or None,
        }
    )

    # Plages de dates par mois pour lier vers la liste des ateliers.
    import calendar as _calendar

    month_ranges = {}
    for m in range(1, 13):
        last_day = _calendar.monthrange(selected_year, m)[1]
        month_ranges[m] = {
            "from": f"{selected_year}-{m:02d}-01",
            "to": f"{selected_year}-{m:02d}-{last_day}",
        }
    context["month_ranges"] = month_ranges

    if export_report:
        doc = build_workshop_report_docx(context)
        filename = f"rapport_ateliers_{selected_year}.docx"
        if city_filter:
            filename = f"rapport_ateliers_{slugify(city_filter)}_{selected_year}.docx"
        response = HttpResponse(
            content_type=(
                "application/vnd.openxmlformats-officedocument"
                ".wordprocessingml.document"
            )
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        doc.save(response)
        return response

    if is_report:
        return render(request, "workshop/workshop_report.html", context)

    if export_word:
        # Générer le fichier Word (nom basé sur l'année sélectionnée)
        doc = save_stats_to_word(context, f"statistiques_ateliers_{selected_year}.docx")

        # Préparer la réponse HTTP
        response = HttpResponse(
            content_type=(
                "application/vnd.openxmlformats-officedocument"
                ".wordprocessingml.document"
            )
        )
        response["Content-Disposition"] = (
            f'attachment; filename="statistiques_ateliers_{selected_year}.docx"'
        )
        doc.save(response)
        return response

    if is_htmx_partial:
        return render(request, "workshop/partials/stats_content.html", context)

    return render(request, "workshop/workshop_stats.html", context)


def _stats_request_with(request, **overrides):
    """Retourne une requête dont les paramètres GET sont surchargés."""
    get_data = request.GET.copy()
    for key, value in overrides.items():
        get_data[key] = value
    request.GET = get_data
    return request


@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser_or_in_comm_group)
def workshop_stats(request):
    """Page des statistiques des ateliers."""
    return _workshop_stats(request)


@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser_or_in_comm_group)
def workshop_report(request, year):
    """Rapport complet des ateliers, affiché dans une page dédiée."""
    request = _stats_request_with(request, year=str(year), report="1")
    request.GET.pop("export", None)
    request.GET.pop("partial", None)
    return _workshop_stats(request)


@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser_or_in_comm_group)
def workshop_report_export(request, year):
    """Export DOCX du rapport complet des ateliers."""
    request = _stats_request_with(request, year=str(year), export="full")
    request.GET.pop("report", None)
    request.GET.pop("partial", None)
    return _workshop_stats(request)


@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser_or_in_comm_group)
def workshop_stats_partial(request):
    """Endpoint HTMX : ne rend que le contenu des stats (sans layout)."""
    get_data = request.GET.copy()
    get_data["partial"] = "1"
    request.GET = get_data
    return _workshop_stats(request)


# Liste des ateliers
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser_or_in_comm_group)
def workshop_list(request):
    """Affiche la liste des ateliers avec filtres et pagination.

    Args:
        request: La requête HTTP.

    Returns:
        HttpResponse: La page de liste des ateliers.
    """
    current_year = timezone.now().year
    selected_year = request.GET.get("year", current_year)
    try:
        selected_year = int(selected_year)
    except (ValueError, TypeError):
        selected_year = current_year
        messages.warning(request, "Année invalide, affichage de l'année en cours.")

    # Récupérer toutes les années disponibles
    all_years = Workshop.objects.dates("date", "year", order="DESC")
    years_list = [date.year for date in all_years]

    # Requête de base avec select_related pour éviter les N+1
    workshops = Workshop.objects.filter(date__year=selected_year).select_related(
        "location"
    )

    # Appliquer les filtres supplémentaires
    filter_form = WorkshopFilterForm(request.GET)
    if filter_form.is_valid():
        cd = filter_form.cleaned_data

        if cd.get("q"):
            workshops = workshops.filter(name__icontains=cd["q"])

        if cd.get("location"):
            workshops = workshops.filter(location=cd["location"])

        if cd.get("city"):
            workshops = workshops.filter(location__city=cd["city"])

        if cd.get("date_from"):
            workshops = workshops.filter(date__gte=cd["date_from"])

        if cd.get("date_to"):
            workshops = workshops.filter(date__lte=cd["date_to"])

        if cd.get("class_welcome") == "yes":
            workshops = workshops.filter(class_welcome=True)
        elif cd.get("class_welcome") == "no":
            workshops = workshops.filter(class_welcome=False)

        if cd.get("poster_required") == "yes":
            workshops = workshops.filter(poster_required=True)
        elif cd.get("poster_required") == "no":
            workshops = workshops.filter(poster_required=False)

        if cd.get("has_image") == "yes":
            workshops = workshops.filter(HAS_IMAGE_Q)
        elif cd.get("has_image") == "no":
            workshops = workshops.filter(NO_IMAGE_Q)

        if cd.get("poster_valide") == "yes":
            workshops = workshops.filter(poster_valide=True)
        elif cd.get("poster_valide") == "no":
            workshops = workshops.filter(poster_valide=False)

        if cd.get("number_registered_min") is not None:
            workshops = workshops.filter(
                number_registered__gte=cd["number_registered_min"]
            )

        if cd.get("number_registered_max") is not None:
            workshops = workshops.filter(
                number_registered__lte=cd["number_registered_max"]
            )

        if cd.get("number_attendees_min") is not None:
            workshops = workshops.filter(
                number_attendees__gte=cd["number_attendees_min"]
            )

        if cd.get("number_attendees_max") is not None:
            workshops = workshops.filter(
                number_attendees__lte=cd["number_attendees_max"]
            )

    # Annotation pour le tri de la colonne Affiche
    workshops = workshops.annotate(
        poster_sort=Case(
            When(class_welcome=True, then=Value(0)),
            When(HAS_IMAGE_Q, then=Value(1)),
            When(poster_required=True, then=Value(2)),
            default=Value(3),
            output_field=IntegerField(),
        )
    )

    # Tri
    sort_field = request.GET.get("sort", "-date")
    sortable_fields = {
        "name": "name",
        "poster_sort": "poster_sort",
        "location__name": "location__name",
        "date": "date",
        "number_registered": "number_registered",
        "number_attendees": "number_attendees",
    }
    if sort_field.lstrip("-") not in sortable_fields:
        sort_field = "-date"
    workshops = workshops.order_by(sort_field)

    # Pagination (20 par page)
    paginator = Paginator(workshops, 20)
    page_number = request.GET.get("page", 1)
    workshops_page = paginator.get_page(page_number)

    # URL de base sans le paramètre page (pour les liens de pagination,
    # qui conservent tri + filtres).
    filter_params = request.GET.copy()
    if "page" in filter_params:
        del filter_params["page"]
    filter_params = filter_params.urlencode()

    # Bases d'URL sans tri (liens de tri, évite les ?sort=..&sort=..)
    # et sans année (pastilles d'années, qui conservent les autres filtres).
    sort_base_qs = request.GET.copy()
    sort_base_qs.pop("page", None)
    sort_base_qs.pop("sort", None)
    sort_base = sort_base_qs.urlencode()

    year_base_qs = request.GET.copy()
    year_base_qs.pop("page", None)
    year_base_qs.pop("year", None)
    year_base = year_base_qs.urlencode()

    # Chips de filtres actifs : libellés lisibles (nom du lieu, pas son id),
    # URLs de retrait construites côté serveur (urlencode correct).
    # Le tri n'est pas un filtre : exclu des chips.
    def _chip_remove_url(drop_key):
        q = request.GET.copy()
        q.pop(drop_key, None)
        q.pop("page", None)
        base = q.urlencode()
        return f"?{base}" if base else "?"

    filter_chips = []
    if filter_form.is_valid():
        cd = filter_form.cleaned_data
        if cd.get("q"):
            filter_chips.append(
                {
                    "icon": "bx-search",
                    "text": f'"{cd["q"]}"',
                    "remove_url": _chip_remove_url("q"),
                }
            )
        loc = cd.get("location")
        if loc:
            filter_chips.append(
                {
                    "icon": "bx-map-pin",
                    "text": loc.name,
                    "remove_url": _chip_remove_url("location"),
                }
            )
        if cd.get("city"):
            filter_chips.append(
                {
                    "icon": "bx-map",
                    "text": cd["city"],
                    "remove_url": _chip_remove_url("city"),
                }
            )
        if cd.get("date_from"):
            filter_chips.append(
                {
                    "icon": "bx-calendar",
                    "text": f'Du {cd["date_from"]:%d/%m/%Y}',
                    "remove_url": _chip_remove_url("date_from"),
                }
            )
        if cd.get("date_to"):
            filter_chips.append(
                {
                    "icon": "bx-calendar",
                    "text": f'Au {cd["date_to"]:%d/%m/%Y}',
                    "remove_url": _chip_remove_url("date_to"),
                }
            )
        yes_no_labels = {
            "class_welcome": ("bx-chalkboard", "Accueil classe", "Sans accueil classe"),
            "poster_required": ("bx-image", "Affiche requise", "Sans affiche requise"),
            "has_image": ("bx-check-circle", "Avec affiche", "Sans affiche"),
            "poster_valide": (
                "bx-check-shield",
                "Affiche validée",
                "Affiche non validée",
            ),
        }
        for key, (icon, label_yes, label_no) in yes_no_labels.items():
            if cd.get(key) == "yes":
                filter_chips.append(
                    {
                        "icon": icon,
                        "text": label_yes,
                        "remove_url": _chip_remove_url(key),
                    }
                )
            elif cd.get(key) == "no":
                filter_chips.append(
                    {
                        "icon": icon,
                        "text": label_no,
                        "remove_url": _chip_remove_url(key),
                    }
                )
        range_labels = [
            ("number_registered_min", "Inscrits ≥"),
            ("number_registered_max", "Inscrits ≤"),
            ("number_attendees_min", "Présents ≥"),
            ("number_attendees_max", "Présents ≤"),
        ]
        for key, prefix in range_labels:
            if cd.get(key) is not None:
                filter_chips.append(
                    {
                        "icon": "bx-user" if "registered" in key else "bx-user-check",
                        "text": f"{prefix} {cd[key]}",
                        "remove_url": _chip_remove_url(key),
                    }
                )

    context = {
        "workshops": workshops_page,
        "filter_form": filter_form,
        "current_year": current_year,
        "selected_year": selected_year,
        "years_list": years_list,
        "page_obj": workshops_page,
        "paginator": paginator,
        "filter_params": filter_params,
        "sort_base": sort_base,
        "year_base": year_base,
        "filter_chips": filter_chips,
        "sort_field": sort_field,
    }
    return render(request, "workshop/workshop_list.html", context)


def _workshop_create_initial(request):
    """Valeurs initiales d'un formulaire de création.

    Gère le préremplissage après « Enregistrer et ajouter un autre »
    (lieu/date) et la duplication d'un atelier existant (`?from=<pk>`).
    """
    initial = {}

    location_id = request.GET.get("location")
    if location_id:
        try:
            location = Location.objects.filter(pk=int(location_id)).first()
        except (TypeError, ValueError):
            location = None
        if location:
            initial["location"] = location

    date_value = request.GET.get("date")
    if date_value:
        try:
            initial["date"] = date.fromisoformat(date_value)
        except (TypeError, ValueError):
            pass

    source_id = request.GET.get("from")
    if source_id:
        try:
            source = (
                Workshop.objects.select_related("location")
                .filter(pk=int(source_id))
                .first()
            )
        except (TypeError, ValueError):
            source = None
        if source:
            initial.update(
                {
                    "name": source.name,
                    "start_time": source.start_time,
                    "end_time": source.end_time,
                    "poster_required": source.poster_required,
                    "class_welcome": source.class_welcome,
                    "is_all_ages": source.is_all_ages,
                    "min_age": source.min_age,
                    "max_age": source.max_age,
                    "event_type": source.event_type,
                    "summary": source.summary,
                    "booking_info": source.booking_info,
                    "observations": source.observations,
                    "number_registered": 0,
                    "number_attendees": 0,
                }
            )
            if source.location_id:
                initial["location"] = source.location

    return initial


def _notify_after_commit(request, workshop, notify, **kwargs):
    """L'atelier reste enregistré même si le serveur de messagerie échoue."""
    logger = logging.getLogger(__name__)

    def send():
        try:
            if notify(workshop, **kwargs):
                return
        except Exception:
            logger.exception("Erreur de notification pour l'atelier %s", workshop.pk)
        else:
            logger.warning("Échec d’envoi pour l’atelier %s", workshop.pk)
        messages.warning(request, "Enregistrement effectué, mais le mail n’a pas pu être envoyé.")

    transaction.on_commit(send)


def _request_poster(request, workshop):
    from .services import notify_poster_request

    _notify_after_commit(request, workshop, notify_poster_request)


# Ajout d'un atelier
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def workshop_create(request):
    """Crée un nouvel atelier.

    Args:
        request: La requête HTTP.

    Returns:
        HttpResponse: La page de création d'atelier ou redirection.
    """
    locations_count = Location.objects.count()

    if request.method == "POST":
        form = WorkshopForm(request.POST, request.FILES)
        if form.is_valid():
            submitted_name = form.cleaned_data.get("name", "")
            if form.has_recurrence():
                workshops = form.save_series(user=request.user)
                workshop = workshops[0]
                messages.success(
                    request,
                    f"{len(workshops)} ateliers ont été créés avec succès "
                    f"(série du {workshops[0].date:%d/%m/%Y} au "
                    f"{workshops[-1].date:%d/%m/%Y}).",
                )
                if submitted_name != workshop.name:
                    messages.info(
                        request,
                        f"Nom existant réutilisé : « {workshop.name} ».",
                    )
                if workshop.poster_required:
                    _request_poster(request, workshop)
                return redirect("workshop_list")

            workshop = form.save(user=request.user)
            messages.success(request, "L'atelier a été créé avec succès.")
            if submitted_name != workshop.name:
                messages.info(
                    request,
                    f"Nom existant réutilisé : « {workshop.name} ».",
                )

            if workshop.poster_required:
                _request_poster(request, workshop)

            if request.POST.get("save_and_add"):
                query = urlencode(
                    {
                        "location": workshop.location_id,
                        "date": workshop.date.isoformat(),
                    }
                )
                return redirect(f"{reverse('workshop_create')}?{query}")
            return redirect("workshop_list")
    else:
        form = WorkshopForm(initial=_workshop_create_initial(request) or None)
    return render(
        request,
        "workshop/workshop_form.html",
        {
            "form": form,
            "locations_count": locations_count,
            "workshop_names": WorkshopName.objects.order_by("name").values_list(
                "name", flat=True
            ),
            "is_edit": False,
            "page_title": "Ajouter un atelier",
            "cancel_url": reverse("workshop_list"),
        },
    )


# Détail d'un atelier
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def workshop_detail(request, pk):
    """Affiche les détails d'un atelier.

    Args:
        request: La requête HTTP.
        pk: Clé primaire de l'atelier.

    Returns:
        HttpResponse: La page de détails de l'atelier.
    """
    workshop = get_object_or_404(
        Workshop.objects.select_related("location", "created_by", "updated_by"),
        pk=pk,
    )
    series_count = 0
    if workshop.series:
        series_count = Workshop.objects.filter(series=workshop.series).count()
    return render(
        request,
        "workshop/workshop_detail.html",
        {
            "workshop": workshop,
            "series_count": series_count,
        },
    )


# Modification d'un atelier
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def workshop_update(request, pk):
    """Mettre à jour un atelier existant.

    Args:
        request: La requête HTTP.
        pk: Clé primaire de l'atelier.

    Returns:
        HttpResponse: La page de modification ou redirection.
    """
    workshop = get_object_or_404(Workshop.objects.select_related("location"), pk=pk)
    locations_count = Location.objects.count()
    if request.method == "POST":
        was_poster_required = workshop.poster_required
        form = WorkshopForm(request.POST, request.FILES, instance=workshop)
        if form.is_valid():
            submitted_name = form.cleaned_data.get("name", "")
            workshop = form.save(user=request.user)
            messages.success(request, "L'atelier a été mis à jour avec succès.")
            if submitted_name != workshop.name:
                messages.info(
                    request,
                    f"Nom existant réutilisé : « {workshop.name} ».",
                )

            if workshop.poster_required and not was_poster_required:
                _request_poster(request, workshop)

            return redirect("workshop_list")
    else:
        form = WorkshopForm(
            instance=workshop,
            initial={"date": workshop.date.isoformat()},
        )
    return render(
        request,
        "workshop/workshop_form.html",
        {
            "form": form,
            "locations_count": locations_count,
            "workshop_names": WorkshopName.objects.order_by("name").values_list(
                "name", flat=True
            ),
            "is_edit": True,
            "page_title": f"Modifier {workshop.name}",
            "cancel_url": reverse("workshop_list"),
        },
    )


@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def workshop_duplicate(request, pk):
    """Préremplit la création à partir d'un atelier existant."""
    workshop = get_object_or_404(Workshop, pk=pk)
    return redirect(f"{reverse('workshop_create')}?from={workshop.pk}")


@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def workshop_location_options(request):
    """Retourne les options de lieux pour rafraîchir le select sans reload."""
    return render(
        request,
        "workshop/partials/location_options.html",
        {
            "locations": Location.objects.order_by("name"),
            "selected": request.GET.get("location", ""),
        },
    )


# Suppression d'un atelier
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
@require_POST
def workshop_delete(request, pk):
    """Supprime un atelier.

    Args:
        request: La requête HTTP.
        pk: Clé primaire de l'atelier.

    Returns:
        HttpResponse: Redirection vers la liste des ateliers.
    """
    workshop = get_object_or_404(Workshop, pk=pk)
    workshop.delete()
    return redirect("workshop_list")


# Validation de l'affiche
@login_required(login_url="login")
@group_required("communication")
def workshop_valide_poster(request, pk):
    """Traiter la validation de l'affiche d'un atelier.

    Args:
        request: La requête HTTP.
        pk: Clé primaire de l'atelier.

    Returns:
        HttpResponse: Redirection vers la liste des ateliers.
    """
    workshop = get_object_or_404(Workshop, pk=pk)
    form = WorkshopPosterForm(instance=workshop, request=request)

    if request.method == "POST":
        form = WorkshopPosterForm(
            request.POST, request.FILES, instance=workshop, request=request
        )
        if form.is_valid():
            form.instance.updated_by = request.user
            new_image = request.FILES.get("image")
            if new_image or form.cleaned_data.get("DELETE"):
                form.instance.poster_valide = False
                form.instance.description_poster_valide = None
                form.instance.poster_required = True
            workshop = form.save()
            if new_image:
                messages.success(request, "L’affiche a été déposée.")
                _notify_after_commit(request, workshop, notify_poster_image_uploaded)
            elif form.cleaned_data.get("DELETE"):
                messages.success(request, "L’affiche a été supprimée.")

    context = {
        "form": form,
        "workshop": workshop,
    }
    return render(request, "workshop/workshop_valide_poster.html", context)


# Liste des ateliers par mois
@login_required(login_url="login")
@group_required("communication")
def workshop_month(request):
    """Lister les ateliers du mois en cours.

    Args:
        request: La requête HTTP.

    Returns:
        HttpResponse: La page des ateliers du mois.
    """
    today = date.today()
    month = calendar.month_name[today.month]
    start_date = today.replace(day=1)
    end_date = start_date + relativedelta(months=1)

    # Filtrer les ateliers du mois en cours
    workshops = (
        Workshop.objects.filter(
            Q(date__gte=start_date),
            Q(date__lt=end_date),
        )
        .select_related("location")
        .order_by("date")
    )

    # Pagination
    paginator = Paginator(workshops, 8)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    context = {
        "workshops": page_obj,
        "month": month,
        "is_paginated": page_obj.has_other_pages,
        "page_obj": page_obj,
        "paginator": paginator,
    }

    return render(request, "workshop/workshop_month.html", context)


# Liste des ateliers avec une affiche
@login_required(login_url="login")
@group_required("communication")
def workshops_with_poster(request):
    """Lister les ateliers avec affiches.

    La recherche, le filtre par statut et le tri sont gérés côté serveur
    (paramètres GET `q`, `statut`, `tri`) pour rester accessibles sans
    JavaScript et compatibles avec la pagination. Alpine.js ne sert qu'à
    basculer l'affichage grille / liste.

    Args:
        request: La requête HTTP.

    Returns:
        HttpResponse: La page des ateliers avec affiches.
    """
    q = request.GET.get("q", "").strip()
    statut = request.GET.get("statut", "all")
    tri = request.GET.get("tri", "date-desc")
    if statut not in {
        "all",
        "with-poster",
        "without-poster",
        "required",
        "validated",
        "toreview",
        "rejected",
    }:
        statut = "all"
    if tri not in {"date", "date-desc", "name", "lieu"}:
        tri = "date-desc"

    base_qs = Workshop.objects.filter(Q(poster_required=True)).select_related(
        "location"
    )

    # Compteurs globaux (hors filtres) pour la barre de progression.
    counts = base_qs.aggregate(
        total_required=Count("pk"),
        total_requested=Count("pk", filter=NO_IMAGE_Q),
        total_pending=Count("pk", filter=PENDING_POSTER_Q),
        total_rejected=Count("pk", filter=REJECTED_POSTER_Q),
        total_validated=Count("pk", filter=HAS_IMAGE_Q & Q(poster_valide=True)),
    )
    total_required = counts["total_required"]
    total_deposees = total_required - counts["total_requested"]
    total_validees = counts["total_validated"]
    progress_percent = (
        round(total_deposees / total_required * 100) if total_required else 0
    )

    demandes_qs = base_qs.filter(NO_IMAGE_Q)
    workshops_qs = base_qs.filter(HAS_IMAGE_Q)

    if q:
        search_q = Q(name__icontains=q) | Q(location__name__icontains=q)
        demandes_qs = demandes_qs.filter(search_q)
        workshops_qs = workshops_qs.filter(search_q)

    # Filtre par statut : agit sur les deux listes.
    if statut == "with-poster":
        demandes_qs = demandes_qs.none()
    elif statut in {"without-poster", "required"}:
        workshops_qs = workshops_qs.none()
    elif statut == "validated":
        demandes_qs = demandes_qs.none()
        workshops_qs = workshops_qs.filter(poster_valide=True)
    elif statut == "toreview":
        demandes_qs = demandes_qs.none()
        workshops_qs = workshops_qs.filter(PENDING_POSTER_Q)
    elif statut == "rejected":
        demandes_qs = demandes_qs.none()
        workshops_qs = workshops_qs.filter(REJECTED_POSTER_Q)

    if tri == "date-desc":
        ordering = ("-date", "start_time")
    elif tri == "name":
        ordering = ("name", "date")
    elif tri == "lieu":
        ordering = ("location__name", "date")
    else:
        ordering = ("date", "start_time")

    # Les deux listes suivent le tri choisi (date décroissante par défaut).
    demandes = list(demandes_qs.order_by(*ordering))
    workshops_ordered = workshops_qs.order_by(*ordering)

    paginator = Paginator(workshops_ordered, 20)
    page_number = request.GET.get("page")
    workshops_page = paginator.get_page(page_number)

    today = date.today()
    for workshop in list(demandes) + list(workshops_page.object_list):
        workshop = _enrich_poster_workshop(workshop, today)

    # Conserver les paramètres de filtre dans la pagination.
    query_params = request.GET.copy()
    query_params.pop("page", None)
    querystring = query_params.urlencode()

    context = {
        "demandes": demandes,
        "workshops": workshops_page,
        "page_obj": workshops_page,
        "paginator": paginator,
        "q": q,
        "statut": statut,
        "tri": tri,
        "querystring": querystring,
        **counts,
        "total_deposees": total_deposees,
        "total_validees": total_validees,
        "progress_percent": progress_percent,
        "today": today,
    }

    return render(request, "workshop/workshops_with_poster.html", context)


def _enrich_poster_workshop(workshop, today):
    """Ajoute les indicateurs d'urgence à un atelier."""
    if workshop.date:
        delta = (workshop.date - today).days
    else:
        delta = None
    workshop.days_until = delta
    if delta is None:
        workshop.urgency = "ok"
        workshop.urgency_label = "Date à confirmer"
    elif delta < 0:
        workshop.urgency = "overdue"
        workshop.urgency_label = "Atelier passé"
    elif delta == 0:
        workshop.urgency = "urgent"
        workshop.urgency_label = "Aujourd'hui"
    elif delta == 1:
        workshop.urgency = "urgent"
        workshop.urgency_label = "Demain"
    elif delta <= 7:
        workshop.urgency = "urgent"
        workshop.urgency_label = f"J-{delta}"
    elif delta <= 21:
        workshop.urgency = "soon"
        workshop.urgency_label = f"J-{delta}"
    else:
        workshop.urgency = "ok"
        workshop.urgency_label = f"J-{delta}"
    return workshop


# Suppression de l'image d'un atelier
@login_required(login_url="login")
@group_required("communication")
def workshop_delete_image(request, pk):
    """Supprime l'image d'un atelier.

    Args:
        request: La requête HTTP.
        pk: Clé primaire de l'atelier.

    Returns:
        HttpResponse: Redirection vers la liste des ateliers.
    """
    workshop = get_object_or_404(Workshop, pk=pk)

    if request.method == "POST":
        if workshop.image:
            workshop.image.delete(save=False)
            workshop.poster_valide = False
            workshop.description_poster_valide = None
        workshop.updated_by = request.user
        workshop.save()
        messages.success(request, "L'image de l'atelier a été supprimée.")
        return redirect("workshop_valide_poster", pk)
    else:
        return redirect("workshops_with_poster")


# Liste des lieux
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def location_list(request):
    """Affiche la liste des lieux.

    Args:
        request: La requête HTTP.

    Returns:
        HttpResponse: La page de liste des lieux.
    """
    locations = Location.objects.all()
    return render(request, "workshop/location_list.html", {"locations": locations})


# Ajout d'un lieu
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def location_create(request):
    """Crée un nouveau lieu.

    Args:
        request: La requête HTTP.

    Returns:
        HttpResponse: La page de création de lieu ou redirection.
    """
    if request.method == "POST":
        form = LocationForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "La localisation a été créée avec succès.")
            return redirect("location_list")
    else:
        form = LocationForm()
    return render(request, "workshop/location_create.html", {"form": form})


# Détail d'un lieu
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def location_detail(request, pk):
    """Affiche les détails d'un lieu avec statistiques complètes.

    Args:
        request: La requête HTTP.
        pk: Clé primaire du lieu.

    Returns:
        HttpResponse: La page de détails du lieu avec statistiques.
    """
    location = get_object_or_404(Location, pk=pk)

    # Récupérer les ateliers de l'année en cours
    current_year = timezone.now().year
    selected_year = int(request.GET.get("year", current_year))
    workshops_qs = Workshop.objects.filter(location=location, date__year=selected_year)

    # Agrégations en une seule requête
    stats = workshops_qs.aggregate(
        total=Count("id"),
        registered=Coalesce(Sum("number_registered"), 0),
        attendees=Coalesce(Sum("number_attendees"), 0),
        classic=Count("id", filter=Q(class_welcome=False)),
        class_welcome_count=Count("id", filter=Q(class_welcome=True)),
        poster_required=Count("id", filter=Q(poster_required=True)),
        classic_registered=Coalesce(
            Sum("number_registered", filter=Q(class_welcome=False)), 0
        ),
        class_welcome_registered=Coalesce(
            Sum("number_registered", filter=Q(class_welcome=True)), 0
        ),
        instagram=Count("id", filter=Q(instagram=True)),
        facebook=Count("id", filter=Q(facebook=True)),
        mail=Count("id", filter=Q(mail=True)),
        portail=Count("id", filter=Q(portail=True)),
        vdn=Count("id", filter=Q(vdn=True)),
    )

    total_workshops = stats["total"]
    total_registered = stats["registered"]
    total_attendees = stats["attendees"]
    attendance_rate = (
        round((total_attendees / total_registered * 100), 1)
        if total_registered > 0
        else 0
    )
    classic_count = stats["classic"]
    class_welcome_count = stats["class_welcome_count"]
    poster_required_count = stats["poster_required"]
    classic_registered = stats["classic_registered"]
    class_welcome_registered = stats["class_welcome_registered"]

    communication_stats = {
        k: stats[k] for k in ("instagram", "facebook", "mail", "portail", "vdn")
    }

    # Top 5 des ateliers par nombre d'inscrits
    top_workshops = workshops_qs.order_by("-number_registered")[:5]

    # Années disponibles
    available_years = list(
        workshops_qs.values_list("date__year", flat=True)
        .distinct()
        .order_by("-date__year")
    ) or [current_year]

    # Statistiques mensuelles (1 requête au lieu de 12 filtres)
    monthly_stats = (
        workshops_qs.annotate(month=ExtractMonth("date"))
        .values("month")
        .annotate(
            count=Count("id"),
            total_registered=Coalesce(Sum("number_registered"), 0),
            total_attendees=Coalesce(Sum("number_attendees"), 0),
        )
        .order_by("month")
    )
    monthly_map = {m["month"]: m for m in monthly_stats if m["month"]}
    workshops_by_month = [
        monthly_map.get(
            m, {"month": m, "count": 0, "total_registered": 0, "total_attendees": 0}
        )
        for m in range(1, 13)
    ]

    # Comparaison année précédente
    prev_workshops_qs = Workshop.objects.filter(
        location=location, date__year=selected_year - 1
    )
    prev_stats = prev_workshops_qs.aggregate(
        total=Count("id"),
        registered=Coalesce(Sum("number_registered"), 0),
        attendees=Coalesce(Sum("number_attendees"), 0),
    )

    previous_year_stats = {
        "total_workshops": prev_stats["total"],
        "total_registered": prev_stats["registered"],
        "total_attendees": prev_stats["attendees"],
    }

    variations = {}
    if prev_stats["total"] > 0:
        variations["workshops"] = round(
            (total_workshops - prev_stats["total"]) / prev_stats["total"] * 100, 1
        )
    else:
        variations["workshops"] = 100 if total_workshops > 0 else 0

    if prev_stats["registered"] > 0:
        variations["registered"] = round(
            (total_registered - prev_stats["registered"])
            / prev_stats["registered"]
            * 100,
            1,
        )
    else:
        variations["registered"] = 100 if total_registered > 0 else 0

    # Données pour les graphiques (limité à 50 ateliers)
    workshops_for_graph = workshops_qs.order_by("-date")[:50]
    workshops_data = [
        {
            "id": w.id,
            "name": w.name,
            "date": w.date.isoformat(),
            "date_end": w.date_end.isoformat() if w.date_end else None,
            "number_registered": w.number_registered or 0,
            "number_attendees": w.number_attendees or 0,
            "class_welcome": w.class_welcome,
            "poster_required": w.poster_required,
            "image": w.image.url if w.image else None,
            "instagram": w.instagram,
            "facebook": w.facebook,
            "mail": w.mail,
            "portail": w.portail,
            "vdn": w.vdn,
        }
        for w in workshops_for_graph
    ]

    # Pagination pour la liste des ateliers
    workshops = workshops_qs.order_by("-date")
    paginator = Paginator(workshops, 20)
    page_number = request.GET.get("page")
    workshops = paginator.get_page(page_number)

    context = {
        "location": location,
        "workshops": workshops,
        "workshops_data": workshops_data,
        "total_workshops": total_workshops,
        "total_registered": total_registered,
        "total_attendees": total_attendees,
        "attendance_rate": attendance_rate,
        "classic_count": classic_count,
        "class_welcome_count": class_welcome_count,
        "poster_required_count": poster_required_count,
        "classic_registered": classic_registered,
        "class_welcome_registered": class_welcome_registered,
        "top_workshops": top_workshops,
        "workshops_by_month": workshops_by_month,
        "communication_stats": communication_stats,
        "previous_year_stats": previous_year_stats,
        "variations": variations,
        "current_year": current_year,
    }

    return render(request, "workshop/location_detail.html", context)


# Modification d'un lieu
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def location_update(request, pk):
    """Mettre à jour un lieu existant.

    Args:
        request: La requête HTTP.
        pk: Clé primaire du lieu.

    Returns:
        HttpResponse: La page de modification ou redirection.
    """
    location = get_object_or_404(Location, pk=pk)
    if request.method == "POST":
        form = LocationForm(request.POST, instance=location)
        if form.is_valid():
            form.save()
            messages.success(request, "La localisation a été mis à jour avec succès.")
            return redirect("location_list")
    else:
        form = LocationForm(instance=location)
    return render(request, "workshop/location_update.html", {"form": form})


# Suppression d'un lieu
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def location_delete(request, pk):
    """Supprime un lieu.

    Args:
        request: La requête HTTP.
        pk: Clé primaire du lieu.

    Returns:
        HttpResponse: Redirection vers la liste des lieux.
    """
    location = get_object_or_404(Location, pk=pk)
    location.delete()
    messages.success(request, "La localisation a été supprimée avec succès.")
    return redirect("location_list")


# Liste des ateliers nécessitant une validation d'affiche
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def workshop_list_validate_poster_admin(request):
    """Lister les ateliers nécessitant une validation d'affiche.

    La recherche (``q``) et le tri (``tri``) sont gérés côté serveur via
    les paramètres GET, sur le modèle de ``workshops_with_poster``. Les
    indicateurs (KPI) sont calculés sur le périmètre complet (hors filtres).

    Args:
        request: La requête HTTP.

    Returns:
        HttpResponse: La page de validation des affiches.
    """
    q = request.GET.get("q", "").strip()
    tri = request.GET.get("tri", "date")
    if tri not in {"date", "date-desc", "name", "lieu"}:
        tri = "date"

    base_qs = (
        Workshop.objects.filter(PENDING_POSTER_Q, poster_required=True)
        .select_related("location")
    )

    # Indicateurs globaux (hors filtres) pour les cartes KPI.
    total = base_qs.count()
    oldest = base_qs.order_by("date").first()
    locations_count = base_qs.values("location").distinct().count()

    workshops_qs = base_qs
    if q:
        workshops_qs = workshops_qs.filter(
            Q(name__icontains=q) | Q(location__name__icontains=q)
        )

    ordering = {
        "date": ("date", "start_time"),
        "date-desc": ("-date", "-start_time"),
        "name": ("name", "date"),
        "lieu": ("location__name", "date"),
    }[tri]
    workshops = list(workshops_qs.order_by(*ordering))

    return render(
        request,
        "workshop/workshop_validate_poster_admin.html",
        {
            "workshops": workshops,
            "q": q,
            "tri": tri,
            "total": total,
            "oldest": oldest,
            "locations_count": locations_count,
        },
    )


# Validation de l'affiche
@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def approve_poster_valide(request, pk):
    """Approuver l'affiche d'un atelier.

    Args:
        request: La requête HTTP.
        pk: Clé primaire de l'atelier.

    Returns:
        HttpResponse: Redirection vers la liste des validations.
    """
    pending = Workshop.objects.filter(PENDING_POSTER_Q, poster_required=True)
    workshop = get_object_or_404(pending, pk=pk)
    if request.method == "POST":
        form = WorkshopPosterValidationForm(request.POST, instance=workshop)
        if form.is_valid():
            comment = form.cleaned_data.get("description_poster_valide") or ""
            approved = "approve" in request.POST
            rejected = "reject" in request.POST
            if approved:
                workshop.poster_valide = True
                workshop.description_poster_valide = None
            elif rejected:
                workshop.poster_valide = False
                workshop.description_poster_valide = comment
            # Une décision concurrente ou un remplacement invalide ce dépôt.
            changed = pending.filter(
                pk=pk, image=request.POST.get("poster_version", workshop.image.name)
            ).update(
                poster_valide=workshop.poster_valide,
                description_poster_valide=workshop.description_poster_valide,
                updated_by=request.user,
                updated_at=timezone.now(),
            )
            if not changed:
                messages.warning(request, "Cette affiche a déjà été traitée ou remplacée.")
                return redirect("workshop_validate_poster_admin")
            if approved:
                messages.success(request, "L’affiche a été validée.")
                _notify_after_commit(request, workshop, notify_poster_validated)
            else:
                messages.info(request, "L’affiche a été refusée.")
                _notify_after_commit(request, workshop, notify_poster_rejected, comment=comment)

            return redirect("workshop_validate_poster_admin")
    else:
        form = WorkshopPosterValidationForm(instance=workshop)

    # Position dans la file de validation (même périmètre que la liste),
    # pour naviguer de proche en proche sans repasser par la liste.
    queue_ids = list(
        Workshop.objects.filter(PENDING_POSTER_Q, poster_required=True)
        .order_by("date", "start_time", "pk")
        .values_list("pk", flat=True)
    )
    try:
        queue_position = queue_ids.index(workshop.pk) + 1
    except ValueError:
        queue_position = None
    previous_pk = (
        queue_ids[queue_position - 2]
        if queue_position and queue_position > 1
        else None
    )
    next_pk = (
        queue_ids[queue_position]
        if queue_position and queue_position < len(queue_ids)
        else None
    )
    return render(
        request,
        "workshop/approve_poster_valide.html",
        {
            "workshop": workshop,
            "form": form,
            "queue_position": queue_position,
            "queue_total": len(queue_ids),
            "previous_pk": previous_pk,
            "next_pk": next_pk,
        },
    )


@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser)
def export_workshops_csv(request):
    """Générer un export CSV des ateliers.

    Args:
        request: La requête HTTP.

    Returns:
        HttpResponse: Fichier CSV des ateliers.
    """
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="workshops.csv"'

    writer = csv.writer(response)
    writer.writerow(
        [
            "Nom",
            "Affiche",
            "Lieu",
            "Date",
            "Heure début",
            "Heure fin",
            "Participant(s)",
            "Inscrit(s)",
        ]
    )

    current_year = date.today().year
    workshops = Workshop.objects.filter(date__year=current_year).select_related(
        "location"
    )
    for workshop in workshops:
        writer.writerow(
            [
                workshop.name,
                (
                    workshop.class_welcome
                    if workshop.class_welcome
                    else (
                        workshop.image.url
                        if workshop.image
                        else (
                            "Affiche requise"
                            if workshop.poster_required
                            else "Aucune affiche requise"
                        )
                    )
                ),
                workshop.location.name,
                workshop.date.strftime("%d/%m/%Y")
                + (
                    " au " + workshop.date_end.strftime("%d/%m/%Y")
                    if workshop.date_end
                    else ""
                ),
                workshop.start_time.strftime("%H:%M"),
                workshop.end_time.strftime("%H:%M"),
                workshop.number_registered,
                workshop.number_attendees,
            ]
        )

    return response


QUARTER_MONTH_NAMES = [
    "Janvier",
    "Février",
    "Mars",
    "Avril",
    "Mai",
    "Juin",
    "Juillet",
    "Août",
    "Septembre",
    "Octobre",
    "Novembre",
    "Décembre",
]

QUARTER_WEEKDAY_NAMES = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]

QUARTER_WEEKDAY_FULL_NAMES = [
    "Lundi",
    "Mardi",
    "Mercredi",
    "Jeudi",
    "Vendredi",
    "Samedi",
    "Dimanche",
]

QUARTER_TYPE_CLASSIQUES = "classiques"
QUARTER_TYPE_ACCUEILS = "accueils"
QUARTER_TYPE_TOUS = "tous"

QUARTER_TYPE_CHOICES = [
    (QUARTER_TYPE_CLASSIQUES, "Classiques"),
    (QUARTER_TYPE_ACCUEILS, "Accueils de classe"),
    (QUARTER_TYPE_TOUS, "Tous"),
]

QUARTER_TYPE_SCOPE_LABELS = {
    QUARTER_TYPE_CLASSIQUES: "Ateliers classiques",
    QUARTER_TYPE_ACCUEILS: "Accueils de classe",
    QUARTER_TYPE_TOUS: "Tous les ateliers",
}

QUARTER_TYPE_SCOPE_DESCRIPTIONS = {
    QUARTER_TYPE_CLASSIQUES: (
        "Ateliers classiques uniquement (hors accueils de classe)"
    ),
    QUARTER_TYPE_ACCUEILS: "Accueils de classe uniquement",
    QUARTER_TYPE_TOUS: "Ateliers classiques et accueils de classe",
}


def _format_time_fr(value):
    """Formate une heure à la française : 14h ou 14h30."""
    if value.minute:
        return f"{value.hour}h{value.minute:02d}"
    return f"{value.hour}h"


def _format_workshop_date_fr(workshop):
    """Formate la date d'un atelier pour la vue trimestrielle.

    Atelier simple : « Mercredi 16 décembre ».
    Atelier multi-jours : « Du 2 au 6 décembre ».
    """
    start = workshop.date
    end = workshop.date_end
    if end and end != start:
        start_month = QUARTER_MONTH_NAMES[start.month - 1].lower()
        end_month = QUARTER_MONTH_NAMES[end.month - 1].lower()
        if start.year == end.year and start.month == end.month:
            return f"Du {start.day} au {end.day} {end_month}"
        if start.year == end.year:
            return f"Du {start.day} {start_month} au {end.day} {end_month}"
        return (
            f"Du {start.day} {start_month} {start.year} "
            f"au {end.day} {end_month} {end.year}"
        )
    return (
        f"{QUARTER_WEEKDAY_FULL_NAMES[start.weekday()]} {start.day} "
        f"{QUARTER_MONTH_NAMES[start.month - 1].lower()}"
    )


def _format_workshop_time_fr(workshop):
    """Formate le créneau d'un atelier : « 14h à 16h »."""
    return (
        f"{_format_time_fr(workshop.start_time)} à "
        f"{_format_time_fr(workshop.end_time)}"
    )


def _text_color_for_bg(hex_color):
    """Retourne #ffffff ou #1e293b selon la luminance du fond."""
    try:
        value = (hex_color or "#4a6fa5").lstrip("#")
        red = int(value[0:2], 16)
        green = int(value[2:4], 16)
        blue = int(value[4:6], 16)
    except (ValueError, IndexError):
        return "#ffffff"
    luminance = (0.299 * red + 0.587 * green + 0.114 * blue) / 255
    return "#1e293b" if luminance > 0.6 else "#ffffff"


def _parse_quarter_params(request):
    """Lit ?annee=&trimestre= (alias ?year=&quarter=), défaut trimestre courant."""
    today = timezone.now().date()
    default_quarter = (today.month - 1) // 3 + 1
    raw_year = request.GET.get("annee") or request.GET.get("year") or today.year
    raw_quarter = (
        request.GET.get("trimestre") or request.GET.get("quarter") or default_quarter
    )
    try:
        year = int(raw_year)
    except (ValueError, TypeError):
        messages.warning(request, "Année invalide, affichage du trimestre en cours.")
        return today.year, default_quarter
    try:
        quarter = int(raw_quarter)
    except (ValueError, TypeError):
        messages.warning(
            request, "Trimestre invalide, affichage du trimestre en cours."
        )
        return today.year if isinstance(year, int) else today.year, default_quarter
    if quarter not in (1, 2, 3, 4) or year < 2000 or year > 2100:
        messages.warning(
            request, "Trimestre invalide, affichage du trimestre en cours."
        )
        return today.year, default_quarter
    return year, quarter


def _parse_quarter_type(request):
    """Lit ?type=classiques|accueils|tous (défaut : classiques)."""
    raw = (request.GET.get("type") or "").strip().lower()
    if raw in (
        QUARTER_TYPE_CLASSIQUES,
        QUARTER_TYPE_ACCUEILS,
        QUARTER_TYPE_TOUS,
    ):
        return raw
    return QUARTER_TYPE_CLASSIQUES


def _quarter_bounds(year, quarter):
    """Retourne (premier jour, dernier jour) du trimestre."""
    first_month = (quarter - 1) * 3 + 1
    first_day = date(year, first_month, 1)
    last_month = first_month + 2
    last_day_number = calendar.monthrange(year, last_month)[1]
    return first_day, date(year, last_month, last_day_number)


@login_required(login_url="login")
@user_passes_test(is_staff_or_superuser_or_in_comm_group)
def workshop_quarter(request):
    """Vue trimestrielle : 3 calendriers mensuels, filtre par lieu et type."""
    year, quarter = _parse_quarter_params(request)
    type_filter = _parse_quarter_type(request)
    first_day, last_day = _quarter_bounds(year, quarter)

    workshops_qs = Workshop.objects.filter(date__lte=last_day)
    if type_filter == QUARTER_TYPE_CLASSIQUES:
        workshops_qs = workshops_qs.filter(class_welcome=False)
    elif type_filter == QUARTER_TYPE_ACCUEILS:
        workshops_qs = workshops_qs.filter(class_welcome=True)
    workshops = (
        workshops_qs.filter(Q(date_end__isnull=True) | Q(date_end__gte=first_day))
        .select_related("location")
        .order_by("date", "start_time")
    )
    # Ne garde que les ateliers qui chevauchent vraiment le trimestre
    # (date de début avant la fin ET date de fin après le début).
    workshops = [
        w
        for w in workshops
        if (w.date_end or w.date) >= first_day and w.date <= last_day
    ]

    by_day = defaultdict(list)
    locations_in_quarter = {}
    for workshop in workshops:
        start = max(workshop.date, first_day)
        end = min(workshop.date_end or workshop.date, last_day)
        if end < start:
            continue
        color = getattr(workshop.location, "color", None) or "#4a6fa5"
        entry = {
            "id": workshop.pk,
            "name": workshop.name,
            "start_time": workshop.start_time,
            "end_time": workshop.end_time,
            "location_name": (
                workshop.location.name if workshop.location else "Non défini"
            ),
            "location_city": (workshop.location.city if workshop.location else ""),
            "location_id": (workshop.location.pk if workshop.location else 0),
            "color": color,
            "text_color": _text_color_for_bg(color),
            "is_class_welcome": workshop.class_welcome,
        }
        if workshop.location:
            locations_in_quarter[workshop.location.pk] = {
                "id": workshop.location.pk,
                "name": workshop.location.name,
                "city": workshop.location.city,
                "color": color,
                "text_color": _text_color_for_bg(color),
                "count": locations_in_quarter.get(workshop.location.pk, {}).get(
                    "count", 0
                ),
            }
        day = start
        seen_locations_days = set()
        while day <= end:
            by_day[day].append(entry)
            if workshop.location:
                key = (workshop.location.pk, day)
                if key not in seen_locations_days:
                    seen_locations_days.add(key)
                    locations_in_quarter[workshop.location.pk]["count"] += 1
            day += relativedelta(days=1)

    today = timezone.now().date()
    cal = calendar.Calendar(firstweekday=0)
    quarter_months = []
    for month_offset in range(3):
        month = (quarter - 1) * 3 + 1 + month_offset
        weeks = []
        for week in cal.monthdatescalendar(year, month):
            cells = []
            for day in week:
                day_workshops = sorted(
                    by_day.get(day, []),
                    key=lambda e: (
                        (
                            e["start_time"].strftime("%H:%M")
                            if hasattr(e["start_time"], "strftime")
                            else str(e["start_time"])
                        ),
                        e["name"].lower(),
                    ),
                )
                cells.append(
                    {
                        "date": day,
                        "day_number": day.day,
                        "in_month": day.month == month,
                        "is_today": day == today,
                        "workshops": day_workshops,
                    }
                )
            weeks.append(cells)
        month_workshops = sum(
            len(by_day.get(date(year, month, day), []))
            for day in range(1, calendar.monthrange(year, month)[1] + 1)
        )
        quarter_months.append(
            {
                "month": month,
                "label": QUARTER_MONTH_NAMES[month - 1],
                "weeks": weeks,
                "count": month_workshops,
            }
        )

    legend = sorted(
        locations_in_quarter.values(), key=lambda item: item["name"].lower()
    )

    # Programme copiable : lieux > mois > animations (chaque atelier est
    # placé dans le premier mois du trimestre qu'il occupe).
    programme_by_location = {}
    for workshop in workshops:
        month_start = max(workshop.date, first_day)
        month_key = (month_start.year, month_start.month)
        location = workshop.location
        if location is None:
            continue
        location_color = getattr(location, "color", None) or "#4a6fa5"
        loc_entry = programme_by_location.setdefault(
            location.pk,
            {
                "id": location.pk,
                "name": location.name,
                "city": location.city,
                "color": location_color,
                "text_color": _text_color_for_bg(location_color),
                "months": {},
                "count": 0,
            },
        )
        month_entry = loc_entry["months"].setdefault(
            month_key,
            {
                "month": month_start.month,
                "year": month_start.year,
                "label": QUARTER_MONTH_NAMES[month_start.month - 1],
                "workshops": [],
            },
        )
        month_entry["workshops"].append(
            {
                "id": workshop.pk,
                "name": workshop.name,
                "date_display": _format_workshop_date_fr(workshop),
                "time_display": _format_workshop_time_fr(workshop),
                "type_display": workshop.get_event_type_display(),
                "show_type_badge": workshop.event_type != "atelier",
                "is_class_welcome": workshop.class_welcome,
                "age_display": workshop.age_range_display,
                "summary": workshop.summary,
                "booking_info": workshop.booking_info,
                "detail_url": reverse("workshop_detail", args=[workshop.pk]),
            }
        )
        loc_entry["count"] += 1

    quarter_program = []
    for loc_entry in sorted(
        programme_by_location.values(), key=lambda item: item["name"].lower()
    ):
        loc_entry["months"] = [
            loc_entry["months"][key] for key in sorted(loc_entry["months"])
        ]
        quarter_program.append(loc_entry)
    program_total = sum(item["count"] for item in quarter_program)

    # Vue mois par mois, toutes communes confondues (filtre + copie globale).
    months_map = {}
    for loc_entry in quarter_program:
        for month_entry in loc_entry["months"]:
            key = (month_entry["year"], month_entry["month"])
            global_month = months_map.setdefault(
                key,
                {
                    "month": month_entry["month"],
                    "year": month_entry["year"],
                    "label": month_entry["label"],
                    "locations": [],
                    "count": 0,
                },
            )
            global_month["locations"].append(
                {
                    "id": loc_entry["id"],
                    "name": loc_entry["name"],
                    "city": loc_entry["city"],
                    "color": loc_entry["color"],
                    "workshops": month_entry["workshops"],
                }
            )
            global_month["count"] += len(month_entry["workshops"])
    program_months = [months_map[key] for key in sorted(months_map)]
    program_month_counts = {
        item["month"]: item["count"] for item in program_months
    }
    program_month_filters = [
        {
            "month": month_data["month"],
            "year": year,
            "label": month_data["label"],
            "count": program_month_counts.get(month_data["month"], 0),
        }
        for month_data in quarter_months
    ]

    if quarter == 1:
        prev_year, prev_quarter = year - 1, 4
    else:
        prev_year, prev_quarter = year, quarter - 1
    if quarter == 4:
        next_year, next_quarter = year + 1, 1
    else:
        next_year, next_quarter = year, quarter + 1

    all_years = list(
        Workshop.objects.dates("date", "year", order="DESC").values_list(
            "date__year", flat=True
        )
    )
    if year not in all_years:
        all_years.append(year)
    available_years = sorted(set(all_years), reverse=True)

    total_displayed = sum(len(items) for items in by_day.values())

    type_options = [
        {
            "value": value,
            "label": label,
            "active": value == type_filter,
        }
        for value, label in QUARTER_TYPE_CHOICES
    ]

    context = {
        "year": year,
        "quarter": quarter,
        "quarter_label": f"T{quarter} {year}",
        "type_filter": type_filter,
        "type_options": type_options,
        "scope_label": QUARTER_TYPE_SCOPE_LABELS[type_filter],
        "scope_description": QUARTER_TYPE_SCOPE_DESCRIPTIONS[type_filter],
        "quarter_months": quarter_months,
        "weekday_names": QUARTER_WEEKDAY_NAMES,
        "legend": legend,
        "quarter_program": quarter_program,
        "program_total": program_total,
        "program_months": program_months,
        "program_month_filters": program_month_filters,
        "total_displayed": total_displayed,
        "available_years": available_years,
        "prev_year": prev_year,
        "prev_quarter": prev_quarter,
        "next_year": next_year,
        "next_quarter": next_quarter,
    }
    return render(request, "workshop/workshop_quarter.html", context)
