from django import template
from django.conf import settings

register = template.Library()


@register.simple_tag
def ticket_ancho_mm():
    """Expone `settings.TICKET_ANCHO_MM` a templates que NO se renderizan con un `request` (ej.
    el comprobante de facturacion/django-afip: `django_renderpdf.helpers.render_pdf` llama a
    `Template.render(context)` con un dict plano, sin RequestContext, así que el context
    processor `core.context_processors.nombre_negocio` -que expone esa misma variable para los
    demás tickets, los que sí se renderizan con `request`- no corre ahí)."""
    return settings.TICKET_ANCHO_MM
