from accounts.utils import has_group

from .services import NO_IMAGE_Q, PENDING_POSTER_Q, REJECTED_POSTER_Q


def pending_posters_count(request):
    """Demandes sans dépôt et affiches à corriger pour la communication."""
    if not request.user.is_authenticated:
        return {"pending_posters_count": 0}
    user = request.user
    if not user.is_superuser and not has_group(user, "communication"):
        return {"pending_posters_count": 0}
    from .models import Workshop

    count = (
        Workshop.objects.filter(poster_required=True)
        .filter(NO_IMAGE_Q | REJECTED_POSTER_Q)
        .count()
    )
    return {"pending_posters_count": count}


def pending_poster_validations_count(request):
    """Affiches déposées qui attendent encore une décision."""
    if not request.user.is_authenticated:
        return {"pending_poster_validations_count": 0}
    if not request.user.is_superuser:
        return {"pending_poster_validations_count": 0}
    from .models import Workshop

    count = Workshop.objects.filter(PENDING_POSTER_Q, poster_required=True).count()
    return {"pending_poster_validations_count": count}
