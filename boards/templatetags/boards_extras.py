from django import template

from ..models import mask_name

register = template.Library()


@register.filter
def hide_name(name, hidden):
    """Ukryj imię na widokach publicznych wydarzeń z archiwum."""
    return mask_name(name) if hidden else name
