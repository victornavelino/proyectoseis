from django import template

from venta.models import Venta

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


@register.filter(name='medios_pago_venta')
def medios_pago_venta(venta):
    """Con qué medio(s) se cobró una venta, con el monto de cada uno -para el recuadro
    "Recibí(mos)" del ticket (ver `receipts/_recibimos.html`), copiando un comprobante real de
    otro comercio que lo mostraba así debajo del TOTAL. Misma lógica (y mismos 5 medios) que
    `venta.serializers.VentaSerializer.get_medios_pago`, no reusada de ahí para no acoplar
    `facturacion` a `venta.serializers` por una lista de 5 líneas -acá además con el importe de
    cada uno, que esa función no necesita.

    El cobro puede ser combinado (`venta.services.cobrar_venta` admite más de un medio en la
    misma operación), por eso devuelve una lista: puede haber más de un medio para la misma
    venta.

    `venta` puede no ser una `Venta` de verdad: si `pdf.receipt.comprobante_venta` no existe
    (un Receipt armado fuera del flujo normal, sin su ComprobanteVenta -no debería pasar en
    producción, pero sí en algún test/escenario suelto), Django resuelve toda la cadena
    `pdf.receipt.comprobante_venta.venta` al `string_if_invalid` configurado (`''` por
    default) en vez de `None` -ahí hay que devolver una lista vacía en vez de romper."""
    if not isinstance(venta, Venta):
        return []
    medios = []
    for cobro in venta.cobroventa_set.all():
        medios.append(('Efectivo', cobro.importe))
    for cupon in venta.cuponpagotarjeta_set.all():
        medios.append(('Tarjeta', cupon.importe))
    for movimiento in venta.movimientocuentacorriente_set.all():
        medios.append(('Cuenta corriente', movimiento.importe))
    for pago in venta.pagotransferencia_set.all():
        medios.append(('Transferencia', pago.importe))
    for pago in venta.pagoqr_set.all():
        medios.append(('QR', pago.importe))
    return medios
