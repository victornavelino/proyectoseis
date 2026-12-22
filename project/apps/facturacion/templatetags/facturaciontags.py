from django import template

register = template.Library()


@register.filter(name='iva_contenido')
def iva_contenido(receipt):
    """El monto de IVA que viaja "contenido" en el precio de un comprobante -lo exige mostrar,
    con esa etiqueta exacta, el Régimen de Transparencia Fiscal al Consumidor (Ley 27.743, RG
    5614/2024 ARCA), ver `receipts/_transparencia_fiscal.html`.

    Se deriva de la misma ecuación que valida ARCA en WSFEv1 (ver
    `facturacion.services._crear_vat_receipt` y `django_afip.serializers.serialize_receipt`):
    `total_amount == net_untaxed + net_taxed + exempt_amount + IVA + ImpTrib`. Acá `ImpTrib`
    (otros tributos nacionales indirectos) siempre es 0 -no están implementados-, así que el IVA
    es lo único que falta para completar el total. No se suma `receipt.vat.all()` directo porque
    para Factura C (Monotributo, sin `Vat` adjunto) da exactamente lo mismo -0-, sin un `if`
    aparte para ese caso."""
    return receipt.total_amount - receipt.net_untaxed - receipt.net_taxed - receipt.exempt_amount
