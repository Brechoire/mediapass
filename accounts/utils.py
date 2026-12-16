from django.contrib.auth.decorators import user_passes_test


def is_staff_or_superuser(user):
    """Vérifie si l'utilisateur est staff ou superuser."""
    return user.is_staff or user.is_superuser


def is_superuser(user):
    """Vérifie si l'utilisateur est superuser."""
    return user.is_superuser


def group_required(*group_names):
    """Décorateur qui vérifie l'appartenance aux groupes spécifiés.

    Args:
        *group_names: Liste des noms de groupes à vérifier.
    """
    def in_groups(user):
        if user.is_authenticated:
            if bool(user.groups.filter(name__in=group_names)) or user.is_superuser:
                return True
        return False
    return user_passes_test(in_groups)


def is_staff_or_superuser_or_in_comm_group(user):
    """Vérifie si l'utilisateur est staff, superuser ou dans le groupe communication."""
    is_comm = user.groups.filter(name="communication").exists()
    return user.is_staff or user.is_superuser or is_comm


def has_group(user, group_name, *, refresh=False):
    """Partage les groupes du compte courant entre la vue et le menu."""
    if not user.is_authenticated:
        return False
    cache = getattr(user, "_group_names_cache", None)
    if refresh or cache is None:
        cache = frozenset(user.groups.values_list("name", flat=True))
        user._group_names_cache = cache
    return group_name in cache
