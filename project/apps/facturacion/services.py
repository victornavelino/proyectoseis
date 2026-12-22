"""Emisión de comprobantes fiscales (factura electrónica) para ARCA/AFIP, vía django-afip.

El tipo de comprobante depende de la condición frente al IVA del NEGOCIO emisor
(`settings.FACTURACION_CONDICION_EMISOR`, configurable por instancia -no las 3 que usan este
sistema son necesariamente la misma, ver DEC-017):

- **Monotributo** (default): siempre Factura C, sin discriminar IVA -`net_taxed` es igual al
  total, no se adjunta ningún `Vat`.
- **Responsable Inscripto**: Factura A (a otro Responsable Inscripto, que tiene que tener CUIT
  cargado -ver `ClienteSinCuitValidoError`) o Factura B (cualquier otro caso: consumidor final,
  exento, Estado, etc.), con el IVA discriminado según el `tipo_iva` de la categoría de cada
  artículo vendido (ver `_crear_vat_receipt`).

La emisión es a demanda, no automática al cobrar la venta: si ARCA está caído no tiene que
afectar el cobro -se reintenta después llamando de nuevo a `generar_y_emitir_comprobante`
sobre la misma venta, que reutiliza el Receipt ya creado en vez de duplicarlo-.

IMPORTANTE: `Receipt.validate()` (django_afip) levanta RuntimeError si se la llama dentro de
una transacción -por eso nada de esta función corre dentro de `transaction.atomic`-.
"""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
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
    Vat,
    VatType,
)

from django.utils import timezone

from cliente.models import Cliente
from facturacion.exceptions import (
    ClienteSinCuitValidoError, ComprobanteNoEmitidoError, ComprobanteYaAnuladoError, ComprobanteYaEmitidoError,
    FacturacionError, SinConfiguracionAfipError,
)
from facturacion.models import ComprobanteVenta

CENTAVO = Decimal('0.01')

CODIGO_CONCEPTO_PRODUCTOS = 1
CODIGO_DOCUMENTO_CUIT = 80
CODIGO_DOCUMENTO_DNI = 96
# "Doc. (Otro)" en el nomenclador de ARCA (django_afip.fixtures.documenttype) -es el código
# estándar para "Consumidor Final sin identificar" (junto con document_number=0), no un hack
# propio. Ver _resolver_documento_comprador.
CODIGO_DOCUMENTO_SIN_IDENTIFICAR = 99
CODIGO_MONEDA_PESOS = 'PES'

CODIGO_FACTURA_A = 1
CODIGO_NOTA_CREDITO_A = 3
CODIGO_FACTURA_B = 6
CODIGO_NOTA_CREDITO_B = 8
CODIGO_FACTURA_C = 11
CODIGO_NOTA_CREDITO_C = 13
NOTA_CREDITO_POR_FACTURA = {
    CODIGO_FACTURA_A: CODIGO_NOTA_CREDITO_A,
    CODIGO_FACTURA_B: CODIGO_NOTA_CREDITO_B,
    CODIGO_FACTURA_C: CODIGO_NOTA_CREDITO_C,
}

CONDICION_EMISOR_RESPONSABLE_INSCRIPTO = 'responsable_inscripto'

# ARCA rechaza (error 10016) un CbteFch fuera de N-5/N+5 días de la fecha de envío. Como la
# emisión es a demanda (no automática al cobrar, ver docstring del módulo), puede pasar más de
# 5 días entre la venta y el momento de facturarla -ahí ya no se puede declarar la fecha real
# de la venta, se cae al límite más cercano permitido (ver _resolver_fecha_comprobante).
DIAS_TOLERANCIA_FECHA_COMPROBANTE = 5

# Códigos reales de ARCA para cada alícuota de IVA (catálogo FEParamGetTiposIva, los carga
# `afipmetadata`) -3=0%, 4=10.5%, 5=21%, 6=27%, 8=5%, 9=2.5%. Carnicería Virgen del Valle sólo
# usa 10.5/21 hoy (ver `TipoIva` del catálogo de artículos), pero se listan todas las que ARCA
# reconoce para no tener que tocar esto si el catálogo de productos suma otra alícuota.
CODIGO_VAT_POR_PORCENTAJE = {
    Decimal('0.00'): 3,
    Decimal('10.50'): 4,
    Decimal('21.00'): 5,
    Decimal('27.00'): 6,
    Decimal('5.00'): 8,
    Decimal('2.50'): 9,
}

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


def _tipo_comprobante_para_cliente(cliente):
    """Devuelve el código de Factura (A/B/C) que corresponde emitirle a `cliente`, según la
    condición frente al IVA del negocio emisor (ver docstring del módulo):

    - Emisor Monotributo: siempre Factura C, sin importar quién sea el cliente.
    - Emisor Responsable Inscripto: Factura A si el cliente también es Responsable Inscripto
      (necesita su CUIT, ver `_resolver_documento_comprador`), Factura B en cualquier otro caso
      (consumidor final, exento, Estado, monotributo, etc.)."""
    if settings.FACTURACION_CONDICION_EMISOR != CONDICION_EMISOR_RESPONSABLE_INSCRIPTO:
        return CODIGO_FACTURA_C
    if cliente.condicion_iva == Cliente.RESPONSABLE_INSCRIPTO:
        return CODIGO_FACTURA_A
    return CODIGO_FACTURA_B


def _resolver_documento_comprador(persona, es_factura_a):
    """Determina con qué tipo/número de documento se factura a `persona`.

    `Persona.documento_identidad` es un CharField libre (único, pero no necesariamente un DNI
    válido): un cliente de carga rápida para una venta de mostrador puede tener ahí un valor
    no numérico, o un número que no es realmente un DNI (ej. "0", un placeholder de carga
    rápida). En Factura B/C eso se resuelve facturando como "Consumidor Final sin identificar"
    (DocTipo 99, DocNro 0), la combinación que ARCA espera para ese caso, en vez de tirar abajo
    la emisión -el propio WSFEv1 rechaza (error 10015) un DocTipo distinto de 99 con DocNro que
    no sea mayor a 0, así que no alcanza con que `int(...)` no explote.

    Una Factura A es distinta: SIEMPRE exige el CUIT real del receptor (DocTipo 80) -ARCA la
    rechaza sin esto, no existe un "sin identificar" para A. Si el cliente es Responsable
    Inscripto (la única condición que dispara Factura A, ver `_tipo_comprobante_para_cliente`)
    pero su documento cargado no es un CUIT válido de 11 dígitos, se levanta
    `ClienteSinCuitValidoError` en vez de facturar mal.
    """
    try:
        numero = int(persona.documento_identidad)
    except (TypeError, ValueError):
        numero = None
    if numero is not None and numero <= 0:
        numero = None

    if es_factura_a:
        if numero is None or len(str(numero)) != 11:
            raise ClienteSinCuitValidoError(
                f'{persona.obtener_nombre_completo()} es Responsable Inscripto, pero su '
                f'documento cargado ("{persona.documento_identidad}") no es un CUIT válido de '
                '11 dígitos -no se puede emitir una Factura A sin eso.'
            )
        return CODIGO_DOCUMENTO_CUIT, numero

    if numero is None:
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


def _prorratear(brutos, total_a_prorratear):
    """Reparte `total_a_prorratear` entre los importes de `brutos` (misma posición, mismo
    largo), a prorrata de lo que pesa cada uno, sin que ninguna parte supere su propio bruto.

    Se usa tanto para repartir el descuento de una venta entre sus artículos (ver
    `_crear_entradas_receipt`, sólo afecta el PDF) como entre las alícuotas de IVA presentes en
    la venta (ver `_crear_vat_receipt`, esto sí lo ve ARCA). El redondeo de cada parte se ajusta
    en la última para que la suma dé exacto `total_a_prorratear`, ni un centavo de más o de
    menos -pero la última posición también puede tener un bruto chico: si el redondeo de las
    anteriores le dejó más resto del que su propio bruto puede absorber (pasa con varias
    posiciones y un total a prorratear cercano al 100% de la suma de brutos), ese excedente se
    empuja hacia atrás, a posiciones anteriores que todavía tengan margen, en vez de devolver
    una parte mayor que su propio bruto.
    """
    n = len(brutos)
    partes = [Decimal('0')] * n
    total_bruto = sum(brutos, Decimal('0'))
    if not total_a_prorratear or not total_bruto:
        return partes

    restante = total_a_prorratear
    for indice, bruto in enumerate(brutos):
        es_ultimo = indice == n - 1
        if es_ultimo:
            parte = min(restante, bruto)
        else:
            parte = (total_a_prorratear * bruto / total_bruto).quantize(CENTAVO, rounding=ROUND_HALF_UP)
            parte = min(parte, bruto, restante)
        partes[indice] = parte
        restante -= parte

    for indice in range(n - 2, -1, -1):
        if restante <= 0:
            break
        margen = brutos[indice] - partes[indice]
        if margen <= 0:
            continue
        extra = min(margen, restante)
        partes[indice] += extra
        restante -= extra

    return partes


def _vat_type_para_porcentaje(porcentaje):
    codigo = CODIGO_VAT_POR_PORCENTAJE.get(porcentaje)
    if codigo is None:
        return None
    return VatType.objects.filter(code=codigo).first()


def _crear_vat_receipt(receipt, venta):
    """Arma los renglones de IVA que ARCA exige para una Factura A/B (uno por alícuota
    presente en la venta, agregado a nivel comprobante -no por renglón), a partir del
    `tipo_iva` de la categoría de cada artículo vendido. El descuento de la venta se reparte
    antes, a prorrata, entre las alícuotas (`_prorratear`) -así el bruto después de descuento de
    cada alícuota ya es exacto, y "neto + IVA" de esa alícuota suman ese mismo bruto sin resto:
    el IVA de cada alícuota se calcula como la diferencia (bruto - neto), nunca por separado, así
    que no hace falta ningún ajuste de redondeo aparte para que `net_taxed` + la suma de los
    `Vat.amount` den exacto `venta.monto - venta.descuento` (lo que realmente valida ARCA).

    Devuelve `net_taxed` (la suma de las bases imponibles) para que `_obtener_o_crear_receipt`
    lo guarde en el Receipt -`net_untaxed`/`exempt_amount` quedan en 0: este comercio no vende
    nada "no gravado" ni exento.
    """
    articulos = list(venta.ventaarticulo_set.all())
    brutos = [a.cantidad_peso * a.precio_promocion for a in articulos]
    tasas = [a.articulo.categoria.tipo_iva.porcentaje for a in articulos]
    descuentos = _prorratear(brutos, venta.descuento or Decimal('0'))

    bruto_por_tasa = {}
    for bruto, descuento, tasa in zip(brutos, descuentos, tasas):
        bruto_por_tasa[tasa] = bruto_por_tasa.get(tasa, Decimal('0')) + (bruto - descuento)

    net_taxed = Decimal('0')
    for tasa, bruto_neto_de_descuento in bruto_por_tasa.items():
        vat_type = _vat_type_para_porcentaje(tasa)
        if vat_type is None:
            raise FacturacionError(
                f'No hay un tipo de IVA de ARCA cargado para la alícuota {tasa}% -correspondería '
                f'el código {CODIGO_VAT_POR_PORCENTAJE.get(tasa, "desconocido")}, pero no está en '
                'la tabla (correr "python manage.py afipmetadata").'
            )
        base = (bruto_neto_de_descuento / (1 + tasa / 100)).quantize(CENTAVO, rounding=ROUND_HALF_UP)
        monto_iva = bruto_neto_de_descuento - base
        Vat.objects.create(receipt=receipt, vat_type=vat_type, base_amount=base, amount=monto_iva)
        net_taxed += base
    return net_taxed


def _obtener_o_crear_receipt(comprobante, venta):
    """Devuelve el Receipt a validar para este comprobante: el que ya tenía (reintento de un
    ERROR anterior) o uno nuevo armado a partir de la venta."""
    if comprobante.receipt_id:
        return comprobante.receipt

    punto_venta = _obtener_punto_venta()
    cliente = venta.cliente
    persona = cliente.persona
    codigo_factura = _tipo_comprobante_para_cliente(cliente)
    discrimina_iva = codigo_factura in (CODIGO_FACTURA_A, CODIGO_FACTURA_B)
    tipo_documento, numero_documento = _resolver_documento_comprador(persona, codigo_factura == CODIGO_FACTURA_A)
    total = venta.monto - venta.descuento
    # Obligatorio desde la RG 5616 (error 10246 si se omite) -se resuelve con el mismo mapeo
    # que ya se usaba sólo para el PDF (CONDICION_IVA_CLIENTE_ARCA), ahora también contra la
    # tabla real que carga `afipmetadata` (ClientVatCondition). Si el `condicion_iva` del
    # cliente no tiene equivalente en el nomenclador vigente de ARCA (ej. "Responsable No
    # Inscripto", dado de baja hace años), queda en None y ARCA lo va a rechazar con el mismo
    # error 10246 -mensaje_error lo deja claro, no hace falta adivinar acá qué poner.
    condicion_iva_receptor = ClientVatCondition.objects.filter(
        description=CONDICION_IVA_CLIENTE_ARCA.get(cliente.condicion_iva, 'Consumidor Final'),
    ).first()

    receipt = Receipt.objects.create(
        point_of_sales=punto_venta,
        receipt_type=ReceiptType.objects.get(code=codigo_factura),
        concept=ConceptType.objects.get(code=CODIGO_CONCEPTO_PRODUCTOS),
        document_type=DocumentType.objects.get(code=tipo_documento),
        document_number=numero_documento,
        issued_date=_resolver_fecha_comprobante(venta),
        total_amount=total,
        net_untaxed=0,
        # Factura A/B: arranca en 0, se completa después de crear el Receipt (los Vat necesitan
        # su pk) -ver más abajo. Factura C: el total entero es "neto", no se discrimina IVA.
        net_taxed=0 if discrimina_iva else total,
        exempt_amount=0,
        currency=CurrencyType.objects.get(code=CODIGO_MONEDA_PESOS),
        client_vat_condition=condicion_iva_receptor,
    )

    if discrimina_iva:
        receipt.net_taxed = _crear_vat_receipt(receipt, venta)
        receipt.save(update_fields=['net_taxed'])

    comprobante.receipt = receipt
    comprobante.save(update_fields=['receipt'])
    return receipt


def _crear_entradas_receipt(receipt, venta):
    """Renglones del comprobante, sólo para el PDF -ARCA nunca los recibe, sólo conoce los
    totales del Receipt (`total_amount`/`net_taxed`/los `Vat`)-. Uno por artículo vendido; si
    la venta tuvo descuento a nivel total, se reparte como `discount` entre esos mismos
    renglones (`_prorratear`) en vez de agregar un renglón "Descuento" aparte con precio
    negativo: `ReceiptEntry` exige por constraint que `discount <= quantity * unit_price` en
    cada fila (no se puede faltar a esto armando un renglón ficticio), y además el bruto de un
    sólo artículo puede no alcanzar para "absorber" todo el descuento.
    """
    articulos = list(venta.ventaarticulo_set.all())
    brutos = [articulo.cantidad_peso * articulo.precio_promocion for articulo in articulos]
    descuentos = _prorratear(brutos, venta.descuento or Decimal('0'))

    for articulo, bruto, descuento_linea in zip(articulos, brutos, descuentos):
        ReceiptEntry.objects.create(
            receipt=receipt,
            description=articulo.nombre_articulo[:128],
            quantity=articulo.cantidad_peso,
            unit_price=articulo.precio_promocion,
            discount=descuento_linea,
            # Sólo para mostrar la alícuota en el renglón del PDF -si no hay un VatType cargado
            # para esa alícuota (no debería pasar si _crear_vat_receipt ya corrió sin error para
            # este mismo Receipt), el renglón simplemente no la muestra.
            vat=_vat_type_para_porcentaje(articulo.articulo.categoria.tipo_iva.porcentaje),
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


def _recuperar_numero_interrumpido(receipt):
    """Si un intento anterior de `receipt.validate()` (django_afip) se interrumpió DESPUÉS de
    asignarle un número de comprobante pero ANTES de terminar (ej. una caída de red a mitad de
    la llamada SOAP a ARCA, no una respuesta de error de ARCA en sí -ver el docstring de
    `ReceiptQuerySet.validate`), el `receipt_number` local queda asignado sin haberse autorizado
    nunca: django_afip sólo lo limpia (`.update(receipt_number=None)`) cuando `validate()`
    termina de correr, y una interrupción a mitad de camino salta ese paso.

    Reintentar `validate()` tal cual en ese estado no reasigna un número nuevo
    (`_assign_numbers` sólo toca receipts con `receipt_number` nulo) -lo mantiene "pisado", y
    una venta nueva cualquiera cuyo Receipt le toque ese mismo próximo número (porque ARCA nunca
    llegó a ver el anterior, su "último autorizado" no avanzó) revienta con un
    `IntegrityError` de clave duplicada al querer asignárselo -exactamente lo que bloqueaba
    facturar cualquier venta nueva hasta reintentar manualmente la vieja.

    `revalidate()` (django_afip) primero chequea si ARCA en realidad sí lo procesó (la
    interrupción pudo haber pasado sólo de nuestro lado, después de que el pedido ya había
    llegado) -si encuentra un CAE real, no toca nada (`validate()` de abajo lo va a saltear por
    `validation__isnull=True`); si no encuentra nada, limpia el número local para que la
    próxima `validate()` le asigne uno nuevo, como si el intento interrumpido nunca hubiera
    pasado."""
    if not receipt.receipt_number or receipt.is_validated:
        return
    if receipt.revalidate() is not None:
        return
    receipt.receipt_number = None
    receipt.save(update_fields=['receipt_number'])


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
        _recuperar_numero_interrumpido(receipt)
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
    """Arma (sin validar todavía) la Nota de Crédito (A/B/C, la que corresponda) que anula
    totalmente la Factura ya emitida de `comprobante`. Una Factura con CAE ya otorgado no se
    puede editar ni "borrar" ante ARCA -la Nota de Crédito es el mecanismo fiscal para
    compensarla por el mismo importe, referenciándola vía `related_receipts`; el Receipt
    original queda intacto, sigue EMITIDO.

    Reusa los mismos datos ya cargados en el Receipt original (tipo/número de documento,
    condición de IVA, moneda, IVA discriminado si lo tiene) en vez de recalcularlos desde
    `venta`/`persona`/el catálogo actual -tienen que coincidir exacto con lo que se declaró en
    la factura que se está anulando, sin importar si esos datos (o los tipo_iva del catálogo)
    cambiaron después. El tipo de Nota de Crédito sale del tipo de Factura que tiene el Receipt
    original (`NOTA_CREDITO_POR_FACTURA`), no de la condición de IVA actual del cliente -por si
    cambió entre la emisión y la anulación."""
    receipt_original = comprobante.receipt
    codigo_nota_credito = NOTA_CREDITO_POR_FACTURA[int(receipt_original.receipt_type.code)]
    nota_credito = Receipt.objects.create(
        point_of_sales=receipt_original.point_of_sales,
        receipt_type=ReceiptType.objects.get(code=codigo_nota_credito),
        concept=receipt_original.concept,
        document_type=receipt_original.document_type,
        document_number=receipt_original.document_number,
        issued_date=timezone.now().date(),
        total_amount=receipt_original.total_amount,
        net_untaxed=0,
        net_taxed=receipt_original.net_taxed,
        exempt_amount=0,
        currency=receipt_original.currency,
        client_vat_condition=receipt_original.client_vat_condition,
    )
    for vat in receipt_original.vat.all():
        Vat.objects.create(
            receipt=nota_credito, vat_type=vat.vat_type, base_amount=vat.base_amount, amount=vat.amount,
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
    """Anula totalmente, ante ARCA, un comprobante ya EMITIDO -emite una Nota de Crédito (A/B/C,
    la que corresponda según la Factura original) por el mismo importe en vez de intentar
    revertir la Factura original (imposible: un CAE ya otorgado es definitivo). Si el intento
    anterior de anular quedó en error, reintenta sobre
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
    # Mismo riesgo de número "pisado" también -ver _recuperar_numero_interrumpido-: una nota
    # de crédito interrumpida a mitad de la llamada a ARCA bloquearía después cualquier otra
    # emisión nueva contra el mismo punto de venta/tipo de comprobante.
    try:
        _recuperar_numero_interrumpido(nota_credito)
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
