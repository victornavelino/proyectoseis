"""Emisión de comprobantes fiscales (factura electrónica) para ARCA/AFIP, vía django-afip.

Por ahora sólo cubre el caso de un emisor Monotributo: Factura C, sin discriminar IVA (el
emisor no es responsable inscripto, así que `net_taxed` es igual al total y no se adjunta
ningún `Vat`). Las 3 instancias de este sistema (carnicería, verdulería, pollería) son
comercios chicos inscriptos en Monotributo -Responsable Inscripto (Factura A/B, con IVA
discriminado) queda pendiente para si hiciera falta más adelante.

La emisión es a demanda, no automática al cobrar la venta: si ARCA está caído no tiene que
afectar el cobro -se reintenta después llamando de nuevo a `generar_y_emitir_comprobante`
sobre la misma venta, que reutiliza el Receipt ya creado en vez de duplicarlo-.

IMPORTANTE: `Receipt.validate()` (django_afip) levanta RuntimeError si se la llama dentro de
una transacción -por eso nada de esta función corre dentro de `transaction.atomic`-.
"""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django_afip.models import (
    ClientVatCondition,
    ConceptType,
    CurrencyType,
    DocumentType,
    PointOfSales,
    Receipt,
    ReceiptEntry,
    ReceiptPDF,
    ReceiptType,
)

from django.utils import timezone

from cliente.models import Cliente
from facturacion.exceptions import (
    ComprobanteNoEmitidoError, ComprobanteYaAnuladoError, ComprobanteYaEmitidoError, SinConfiguracionAfipError,
)
from facturacion.models import ComprobanteVenta

CENTAVO = Decimal('0.01')

CODIGO_CONCEPTO_PRODUCTOS = 1
CODIGO_DOCUMENTO_DNI = 96
# "Doc. (Otro)" en el nomenclador de ARCA (django_afip.fixtures.documenttype) -es el código
# estándar para "Consumidor Final sin identificar" (junto con document_number=0), no un hack
# propio. Ver _resolver_documento_comprador.
CODIGO_DOCUMENTO_SIN_IDENTIFICAR = 99
CODIGO_MONEDA_PESOS = 'PES'
CODIGO_FACTURA_C = 11
CODIGO_NOTA_CREDITO_C = 13

# ARCA rechaza (error 10016) un CbteFch fuera de N-5/N+5 días de la fecha de envío. Como la
# emisión es a demanda (no automática al cobrar, ver docstring del módulo), puede pasar más de
# 5 días entre la venta y el momento de facturarla -ahí ya no se puede declarar la fecha real
# de la venta, se cae al límite más cercano permitido (ver _resolver_fecha_comprobante).
DIAS_TOLERANCIA_FECHA_COMPROBANTE = 5

# Mapea Cliente.condicion_iva (el campo que ya se carga al alta del cliente, para otros usos)
# a los strings de ARCA (django_afip.models.CLIENT_VAT_CONDITIONS) para el PDF -no son
# coincidencia, pero tampoco son el mismo enum, así que se traducen a mano acá, no se reusan
# los choices de Cliente directamente en ReceiptPDF.
CONDICION_IVA_CLIENTE_ARCA = {
    Cliente.RESPONSABLE_INSCRIPTO: 'IVA Responsable Inscripto',
    Cliente.RESPONSABLE_NO_INSCRIPTO: 'IVA Responsable No Inscripto',
    Cliente.EXENTO: 'IVA Sujeto Exento',
    Cliente.MONOTRIBUTO: 'Responsable Monotributo',
    Cliente.CONSUMIDOR_FINAL: 'Consumidor Final',
}


def _obtener_punto_venta():
    punto_venta = PointOfSales.objects.filter(blocked=False).select_related('owner').first()
    if punto_venta is None:
        raise SinConfiguracionAfipError(
            'No hay un punto de venta de ARCA configurado. Cargá el TaxPayer (CUIT + '
            'certificado) y su punto de venta desde /admin/afip/.'
        )
    return punto_venta


def _resolver_documento_comprador(persona):
    """Determina con qué tipo/número de documento se factura a `persona`.

    `Persona.documento_identidad` es un CharField libre (único, pero no necesariamente un DNI
    válido): un cliente de carga rápida para una venta de mostrador puede tener ahí un valor
    no numérico, o un número que no es realmente un DNI (ej. "0", un placeholder de carga
    rápida). En cualquiera de los dos casos se factura como "Consumidor Final sin
    identificar" (DocTipo 99, DocNro 0), la combinación que ARCA espera para ese caso, en vez
    de tirar abajo la emisión -el propio WSFEv1 rechaza (error 10015) un DocTipo distinto de 99
    con DocNro que no sea mayor a 0, así que no alcanza con que `int(...)` no explote.
    """
    try:
        numero = int(persona.documento_identidad)
    except (TypeError, ValueError):
        return CODIGO_DOCUMENTO_SIN_IDENTIFICAR, 0
    if numero <= 0:
        return CODIGO_DOCUMENTO_SIN_IDENTIFICAR, 0
    return CODIGO_DOCUMENTO_DNI, numero


def _resolver_fecha_comprobante(venta):
    """La fecha del comprobante (`issued_date`/CbteFch) es la de la venta, salvo que ya haya
    quedado fuera del rango que ARCA acepta (ver DIAS_TOLERANCIA_FECHA_COMPROBANTE) -en ese
    caso se usa el límite más antiguo todavía permitido en vez de la fecha real de la venta,
    para poder facturarla igual (facturar más tarde con una fecha distinta a la de la venta es
    preferible a no poder facturarla nunca)."""
    fecha_venta = venta.fecha.date()
    limite_minimo = timezone.now().date() - timedelta(days=DIAS_TOLERANCIA_FECHA_COMPROBANTE)
    return max(fecha_venta, limite_minimo)


def _obtener_o_crear_receipt(comprobante, venta):
    """Devuelve el Receipt a validar para este comprobante: el que ya tenía (reintento de un
    ERROR anterior) o uno nuevo armado a partir de la venta."""
    if comprobante.receipt_id:
        return comprobante.receipt

    punto_venta = _obtener_punto_venta()
    persona = venta.cliente.persona
    tipo_documento, numero_documento = _resolver_documento_comprador(persona)
    total = venta.monto - venta.descuento
    # Obligatorio desde la RG 5616 (error 10246 si se omite) -se resuelve con el mismo mapeo
    # que ya se usaba sólo para el PDF (CONDICION_IVA_CLIENTE_ARCA), ahora también contra la
    # tabla real que carga `afipmetadata` (ClientVatCondition). Si el `condicion_iva` del
    # cliente no tiene equivalente en el nomenclador vigente de ARCA (ej. "Responsable No
    # Inscripto", dado de baja hace años), queda en None y ARCA lo va a rechazar con el mismo
    # error 10246 -mensaje_error lo deja claro, no hace falta adivinar acá qué poner.
    condicion_iva_receptor = ClientVatCondition.objects.filter(
        description=CONDICION_IVA_CLIENTE_ARCA.get(venta.cliente.condicion_iva, 'Consumidor Final'),
    ).first()

    receipt = Receipt.objects.create(
        point_of_sales=punto_venta,
        receipt_type=ReceiptType.objects.get(code=CODIGO_FACTURA_C),
        concept=ConceptType.objects.get(code=CODIGO_CONCEPTO_PRODUCTOS),
        document_type=DocumentType.objects.get(code=tipo_documento),
        document_number=numero_documento,
        issued_date=_resolver_fecha_comprobante(venta),
        total_amount=total,
        net_untaxed=0,
        net_taxed=total,
        exempt_amount=0,
        currency=CurrencyType.objects.get(code=CODIGO_MONEDA_PESOS),
        client_vat_condition=condicion_iva_receptor,
    )
    comprobante.receipt = receipt
    comprobante.save(update_fields=['receipt'])
    return receipt


def _crear_entradas_receipt(receipt, venta):
    """Renglones del comprobante, sólo para el PDF -ARCA nunca los recibe, sólo conoce los
    totales del Receipt (`total_amount`/`net_taxed`)-. Uno por artículo vendido; si la venta
    tuvo descuento a nivel total, se reparte como `discount` entre esos mismos renglones (a
    prorrata de lo que pesa cada uno en el bruto) en vez de agregar un renglón "Descuento"
    aparte con precio negativo: `ReceiptEntry` exige por constraint que
    `discount <= quantity * unit_price` en cada fila (no se puede faltar a esto armando un
    renglón ficticio), y además el bruto de un sólo artículo puede no alcanzar para "absorber"
    todo el descuento. El redondeo de cada parte se ajusta en el último renglón para que la
    suma de los `discount` dé exactamente `venta.descuento`, ni un centavo de más o de menos —
    pero el último renglón también puede tener un bruto chico: si el redondeo de los renglones
    anteriores le dejó más resto del que su propio bruto puede absorber (pasa con varios
    artículos y un descuento cercano al 100% del total), ese excedente se empuja hacia atrás, a
    renglones anteriores que todavía tengan margen, en vez de violar el constraint.
    """
    articulos = list(venta.ventaarticulo_set.all())
    total_bruto = sum((a.cantidad_peso * a.precio_promocion for a in articulos), Decimal('0'))
    descuento_total = venta.descuento or Decimal('0')

    brutos = [articulo.cantidad_peso * articulo.precio_promocion for articulo in articulos]
    descuentos = [Decimal('0')] * len(articulos)

    if descuento_total and total_bruto:
        descuento_restante = descuento_total
        for indice, bruto in enumerate(brutos):
            es_ultimo = indice == len(articulos) - 1
            if es_ultimo:
                descuento_linea = min(descuento_restante, bruto)
            else:
                descuento_linea = (descuento_total * bruto / total_bruto).quantize(CENTAVO, rounding=ROUND_HALF_UP)
                descuento_linea = min(descuento_linea, bruto, descuento_restante)
            descuentos[indice] = descuento_linea
            descuento_restante -= descuento_linea

        for indice in range(len(articulos) - 2, -1, -1):
            if descuento_restante <= 0:
                break
            margen = brutos[indice] - descuentos[indice]
            if margen <= 0:
                continue
            extra = min(margen, descuento_restante)
            descuentos[indice] += extra
            descuento_restante -= extra

    for articulo, bruto, descuento_linea in zip(articulos, brutos, descuentos):
        ReceiptEntry.objects.create(
            receipt=receipt,
            description=articulo.nombre_articulo[:128],
            quantity=articulo.cantidad_peso,
            unit_price=articulo.precio_promocion,
            discount=descuento_linea,
        )


@transaction.atomic
def _generar_pdf(receipt, venta):
    """Genera el PDF imprimible del comprobante -con el código QR que ARCA exige en todo
    comprobante electrónico (RG 4892), ya resuelto por `django_afip.pdf.PdfBuilder`, que arma
    la URL/payload del QR a partir del CAE del Receipt-. Sólo corre una vez por Receipt: un
    reintento de un comprobante que ya tiene PDF no debe duplicar renglones ni volver a
    generarlo.

    Todo esto SÍ puede ir dentro de una transacción (a diferencia de `receipt.validate()`, ver
    el docstring del módulo): no hace ninguna llamada a ARCA, sólo arma objetos locales y
    renderiza el PDF con WeasyPrint. Que sea atómico importa para que un fallo a mitad de
    camino (ej. `_crear_entradas_receipt` reventando un constraint) no deje un `ReceiptPDF` a
    medio crear -eso bloquearía el reintento más adelante: `ReceiptPDF.receipt` es
    OneToOneField, así que una segunda llamada a `create_for_receipt` sobre un Receipt que ya
    tiene (aunque sea a medias) su `ReceiptPDF` revienta con un IntegrityError en vez de
    reintentar limpio.
    """
    if hasattr(receipt, 'receiptpdf') and receipt.receiptpdf.pdf_file:
        return

    persona = venta.cliente.persona
    pdf = ReceiptPDF.objects.create_for_receipt(
        receipt,
        client_name=persona.obtener_nombre_completo(),
        client_vat_condition=CONDICION_IVA_CLIENTE_ARCA.get(venta.cliente.condicion_iva, 'Consumidor Final'),
    )
    _crear_entradas_receipt(receipt, venta)
    pdf.save_pdf()


def generar_y_emitir_comprobante(venta):
    """Genera (si no existe) el ComprobanteVenta de `venta` y lo emite contra ARCA.

    Si ya hay un comprobante EMITIDO para esta venta, no se puede volver a facturar. Si el
    intento anterior quedó en ERROR, reintenta sobre el mismo Receipt ya creado.
    """
    comprobante, _ = ComprobanteVenta.objects.get_or_create(venta=venta)
    if comprobante.estado == ComprobanteVenta.EMITIDO:
        raise ComprobanteYaEmitidoError(f'La venta #{venta.pk} ya tiene un comprobante emitido.')

    receipt = _obtener_o_crear_receipt(comprobante, venta)

    # Cualquier falla de este paso -auth, validación, red, falla de ARCA- se guarda como ERROR
    # en vez de propagar: es la llamada a un servicio de terceros (WSAA/WSFEv1), y una caída de
    # ARCA no tiene que tirar abajo el endpoint que dispara la emisión. `receipt` ya quedó
    # creado y se reintenta sobre el mismo en la próxima llamada.
    try:
        errores = receipt.validate()
    except Exception as exc:
        comprobante.estado = ComprobanteVenta.ERROR
        comprobante.mensaje_error = str(exc)
        comprobante.save(update_fields=['estado', 'mensaje_error', 'fecha_actualizacion'])
        return comprobante

    if errores:
        comprobante.estado = ComprobanteVenta.ERROR
        comprobante.mensaje_error = '; '.join(errores)
    else:
        comprobante.estado = ComprobanteVenta.EMITIDO
        comprobante.mensaje_error = ''
        # Si esto falla (ej. faltan datos del punto de venta), no debe tirar abajo la emisión
        # ya exitosa ante ARCA -el comprobante queda EMITIDO (válido, con CAE) aunque el PDF no
        # se haya podido armar. El motivo queda en `mensaje_error` para que no pase
        # desapercibido (no es un error de emisión, pero sí algo que resolver) y
        # `_generar_pdf` se puede reintentar llamando de nuevo a esta función, una vez
        # corregido lo que falte.
        try:
            _generar_pdf(receipt, venta)
        except Exception as exc:
            comprobante.mensaje_error = f'Comprobante emitido, pero no se pudo generar el PDF: {exc}'
    comprobante.save(update_fields=['estado', 'mensaje_error', 'fecha_actualizacion'])
    return comprobante


def _crear_nota_credito(comprobante):
    """Arma (sin validar todavía) la Nota de Crédito C que anula totalmente la Factura C ya
    emitida de `comprobante`. Una Factura C con CAE ya otorgado no se puede editar ni "borrar"
    ante ARCA -la Nota de Crédito es el mecanismo fiscal para compensarla por el mismo importe,
    referenciándola vía `related_receipts`; el Receipt original queda intacto, sigue EMITIDO.

    Reusa los mismos datos ya cargados en el Receipt original (tipo/número de documento,
    condición de IVA, moneda) en vez de recalcularlos desde `venta`/`persona` -tienen que
    coincidir exacto con lo que se declaró en la factura que se está anulando, sin importar si
    esos datos del cliente cambiaron después."""
    receipt_original = comprobante.receipt
    nota_credito = Receipt.objects.create(
        point_of_sales=receipt_original.point_of_sales,
        receipt_type=ReceiptType.objects.get(code=CODIGO_NOTA_CREDITO_C),
        concept=receipt_original.concept,
        document_type=receipt_original.document_type,
        document_number=receipt_original.document_number,
        issued_date=timezone.now().date(),
        total_amount=receipt_original.total_amount,
        net_untaxed=0,
        net_taxed=receipt_original.total_amount,
        exempt_amount=0,
        currency=receipt_original.currency,
        client_vat_condition=receipt_original.client_vat_condition,
    )
    nota_credito.related_receipts.add(receipt_original)
    comprobante.nota_credito = nota_credito
    comprobante.save(update_fields=['nota_credito'])
    return nota_credito


@transaction.atomic
def _generar_pdf_nota_credito(nota_credito):
    """Igual criterio que `_generar_pdf` (atómico, idempotente) pero para la Nota de Crédito.
    No arma `ReceiptEntry` -no tiene sentido repetir el detalle de artículos de una nota que
    anula la factura por el total, no por partes- y reusa el `client_name`/`client_vat_condition`
    ya guardados en el `ReceiptPDF` de la factura original en vez de volver a mirar `venta`."""
    if hasattr(nota_credito, 'receiptpdf') and nota_credito.receiptpdf.pdf_file:
        return

    receipt_original = nota_credito.related_receipts.first()
    pdf_original = receipt_original.receiptpdf
    pdf = ReceiptPDF.objects.create_for_receipt(
        nota_credito, client_name=pdf_original.client_name, client_vat_condition=pdf_original.client_vat_condition,
    )
    pdf.save_pdf()


def anular_comprobante(comprobante):
    """Anula totalmente, ante ARCA, un comprobante ya EMITIDO -emite una Nota de Crédito C por
    el mismo importe en vez de intentar revertir la Factura C original (imposible: un CAE ya
    otorgado es definitivo). Si el intento anterior de anular quedó en error, reintenta sobre
    la misma Nota de Crédito ya creada en vez de duplicarla -mismo patrón que
    `generar_y_emitir_comprobante`/`_obtener_o_crear_receipt`.

    No decide nada sobre la Venta ni sobre los movimientos de caja/cuenta corriente que haya
    generado el cobro -eso es una decisión de negocio aparte (ver DECISIONES.md PEND-J), este
    service sólo resuelve el lado fiscal: que exista una Nota de Crédito válida para compensar
    la factura, lo use quien lo use y cuando lo use.
    """
    if comprobante.estado != ComprobanteVenta.EMITIDO:
        raise ComprobanteNoEmitidoError(
            f'La venta #{comprobante.venta_id} no tiene un comprobante emitido para anular.'
        )
    if comprobante.esta_anulado:
        raise ComprobanteYaAnuladoError(
            f'La venta #{comprobante.venta_id} ya tiene una nota de crédito emitida.'
        )

    nota_credito = comprobante.nota_credito or _crear_nota_credito(comprobante)

    # Mismo criterio que en generar_y_emitir_comprobante: una falla de ARCA/red no debe
    # propagar, se guarda como mensaje de error y se reintenta después sobre la misma nota.
    try:
        errores = nota_credito.validate()
    except Exception as exc:
        comprobante.mensaje_error_nota_credito = str(exc)
        comprobante.save(update_fields=['mensaje_error_nota_credito', 'fecha_actualizacion'])
        return comprobante

    if errores:
        comprobante.mensaje_error_nota_credito = '; '.join(errores)
    else:
        comprobante.mensaje_error_nota_credito = ''
        try:
            _generar_pdf_nota_credito(nota_credito)
        except Exception as exc:
            comprobante.mensaje_error_nota_credito = f'Nota de crédito emitida, pero no se pudo generar el PDF: {exc}'
    comprobante.save(update_fields=['mensaje_error_nota_credito', 'fecha_actualizacion'])
    return comprobante
