from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from django_afip.models import (
    ClientVatCondition,
    ConceptType,
    CurrencyType,
    DocumentType,
    PointOfSales,
    Receipt,
    ReceiptType,
    ReceiptValidation,
    TaxPayer,
)

from articulo.models import Articulo, Categoria, TipoIva, UnidadMedida
from cliente.models import Cliente
from empleado.models import Empleado, Sucursal
from facturacion.exceptions import ComprobanteYaEmitidoError, SinConfiguracionAfipError
from facturacion.models import ComprobanteVenta
from facturacion.services import generar_y_emitir_comprobante
from persona.models import Persona
from venta.models import Venta, VentaArticulo

Usuario = get_user_model()


def _simular_validacion_exitosa(receipt, ticket=None, raise_=False):
    """Reemplazo de `Receipt.validate()` para los tests: a diferencia de `return_value=[]`
    (que sólo simula el valor de retorno), esto también deja al Receipt en el mismo estado que
    deja la validación real al conseguir el CAE -`receipt_number` seteado y un
    `ReceiptValidation` creado-. Sin las dos cosas, `receipt.is_validated` sigue dando False
    (ver `Receipt.is_validated`: devuelve False de entrada si no hay `receipt_number`, antes
    de mirar siquiera si existe la validación) y `ReceiptPDF.save_pdf()`
    (facturacion.services._generar_pdf) rechaza generar el PDF aunque el mock "haya salido
    bien". Se usa con `autospec=True` para que `receipt` llegue bindeado como `self`."""
    receipt.receipt_number = 1
    receipt.save(update_fields=['receipt_number'])
    ReceiptValidation.objects.create(
        receipt=receipt, processed_date=timezone.now(), cae='12345678901234', cae_expiration=date(2030, 1, 1),
    )
    return []


@pytest.fixture
def venta(db):
    """Arma una venta con todo lo que `generar_y_emitir_comprobante` necesita: un cliente con
    documento (se usa como DocumentType 96/DNI del comprobante), un artículo vendido (para el
    renglón del PDF) y el catálogo mínimo de django_afip que normalmente se puebla con
    `afipmetadata` (acá a mano, sin red)."""
    sucursal = Sucursal.objects.create(nombre='Casa Central', domicilio='Calle Falsa 123')
    usuario = Usuario.objects.create_user(username='cajera', password='x', sucursal=sucursal)
    persona_empleado = Persona.objects.create(nombre='Ana', apellido='Vendedora', documento_identidad='11111111')
    empleado = Empleado.objects.create(persona=persona_empleado, cuil='20111111112')
    persona_cliente = Persona.objects.create(nombre='Juan', apellido='Cliente', documento_identidad='22222222')
    cliente = Cliente.objects.create(persona=persona_cliente, condicion_iva=Cliente.CONSUMIDOR_FINAL)

    ConceptType.objects.create(code=1, description='Productos', valid_from=date(2010, 1, 1))
    DocumentType.objects.create(code=96, description='DNI', valid_from=date(2010, 1, 1))
    DocumentType.objects.create(code=99, description='Doc. (Otro)', valid_from=date(2010, 1, 1))
    CurrencyType.objects.create(code='PES', description='Pesos Argentinos', valid_from=date(2010, 1, 1))
    ReceiptType.objects.create(code=11, description='Factura C', valid_from=date(2010, 1, 1))
    taxpayer = TaxPayer.objects.create(name='Mi Comercio', cuit=20267565393, is_sandboxed=True, active_since=date(2020, 1, 1))
    PointOfSales.objects.create(
        owner=taxpayer, number=1, issuance_type='CAE', issuing_name='Mi Comercio', issuing_address='Calle Falsa 123',
        vat_condition='Responsable Monotributo', gross_income_condition='Exento', sales_terms='Contado',
    )

    venta = Venta.objects.create(
        empleado=empleado, fecha=timezone.now(), monto=Decimal('1210.00'), descuento=Decimal('100.00'),
        sucursal=sucursal, cliente=cliente, usuario=usuario,
    )
    tipo_iva = TipoIva.objects.create(nombre='21%', porcentaje=Decimal('21.00'))
    categoria = Categoria.objects.create(nombre='Carnes', tipo_iva=tipo_iva)
    unidad_medida = UnidadMedida.objects.create(nombre='Kilogramo', abreviatura='kg')
    articulo = Articulo.objects.create(
        nombre='Asado', abreviatura='ASADO', codigo='0001', categoria=categoria, unidad_medida=unidad_medida,
    )
    VentaArticulo.objects.create(
        venta=venta, articulo=articulo, nombre_articulo=articulo.nombre, codigo_articulo=articulo.codigo,
        cantidad_peso=Decimal('1.100'), precio_unitario=Decimal('1200.00'), precio_promocion=Decimal('1100.00'),
        total_articulo=Decimal('1210.00'),
    )
    return venta


@pytest.mark.django_db
def test_mapea_los_campos_de_la_venta_al_receipt(venta, mocker):
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == ComprobanteVenta.EMITIDO
    assert comprobante.mensaje_error == ''
    receipt = comprobante.receipt
    assert receipt.document_number == int(venta.cliente.persona.documento_identidad)
    assert receipt.document_type.code == '96'
    assert receipt.total_amount == Decimal('1110.00')  # monto - descuento
    assert receipt.net_taxed == receipt.total_amount  # Factura C: no discrimina IVA
    assert receipt.net_untaxed == 0
    assert receipt.receipt_type.code == '11'
    assert receipt.concept.code == '1'


@pytest.mark.django_db
def test_emision_exitosa_genera_el_pdf_con_los_renglones_de_la_venta(venta, mocker):
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == ComprobanteVenta.EMITIDO
    assert comprobante.mensaje_error == ''
    receipt = comprobante.receipt
    assert hasattr(receipt, 'receiptpdf')
    assert receipt.receiptpdf.pdf_file
    assert receipt.receiptpdf.client_vat_condition == 'Consumidor Final'
    entradas = list(receipt.entries.all())
    # Un único renglón (un solo artículo vendido): el descuento de la venta se le aplica como
    # `discount` a ese mismo renglón, no como una fila "Descuento" aparte con precio negativo
    # (ReceiptEntry exige discount <= quantity * unit_price, eso rompería el constraint).
    assert len(entradas) == 1
    asado = entradas[0]
    assert asado.description == 'Asado'
    assert asado.quantity == Decimal('1.100')
    assert asado.unit_price == Decimal('1100.00')
    assert asado.discount == Decimal('100.00')
    # La suma de renglones coincide con el total facturado.
    assert sum(e.total_price for e in entradas) == receipt.total_amount


@pytest.mark.django_db
def test_cliente_con_documento_no_numerico_factura_como_consumidor_final_sin_identificar(venta, mocker):
    # Un cliente de carga rápida para una venta de mostrador puede tener un "documento" que en
    # realidad no es un DNI (texto libre, no numérico) -antes esto rompía con ValueError al
    # armar el Receipt.
    venta.cliente.persona.documento_identidad = 'SIN-DATO'
    venta.cliente.persona.save()
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == ComprobanteVenta.EMITIDO
    receipt = comprobante.receipt
    assert receipt.document_type.code == '99'  # "Doc. (Otro)" -> Consumidor Final sin identificar
    assert receipt.document_number == 0


@pytest.mark.django_db
def test_cliente_con_documento_cero_factura_como_consumidor_final_sin_identificar(venta, mocker):
    # "0" pasa el int(...) sin romper, pero ARCA rechaza (error 10015) un DocTipo distinto de
    # 99 con DocNro que no sea mayor a 0 -hay que tratarlo igual que un documento no numérico.
    venta.cliente.persona.documento_identidad = '0'
    venta.cliente.persona.save()
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == ComprobanteVenta.EMITIDO
    receipt = comprobante.receipt
    assert receipt.document_type.code == '99'
    assert receipt.document_number == 0


@pytest.mark.django_db
def test_establece_la_condicion_iva_del_receptor_segun_rg_5616(venta, mocker):
    # Obligatorio desde la RG 5616 (error 10246 si se omite) -se resuelve con la misma tabla
    # que carga `afipmetadata` en los entornos reales (acá, a mano, sin red).
    ClientVatCondition.objects.create(code='5', description='Consumidor Final', cmp_clase='B/C')
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == ComprobanteVenta.EMITIDO
    assert comprobante.receipt.client_vat_condition.description == 'Consumidor Final'


@pytest.mark.django_db
def test_venta_reciente_factura_con_la_fecha_real_de_la_venta(venta, mocker):
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.receipt.issued_date == venta.fecha.date()


@pytest.mark.django_db
def test_venta_vieja_factura_con_la_fecha_limite_que_acepta_arca(venta, mocker):
    # ARCA rechaza (error 10016) un CbteFch de mas de 5 dias en el pasado -facturar una venta
    # vieja (la emision es a demanda, puede pasar mucho tiempo) tiene que caer al limite mas
    # antiguo permitido en vez de mandar la fecha real de la venta.
    venta.fecha = timezone.now() - timedelta(days=30)
    venta.save()
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.receipt.issued_date == (timezone.now() - timedelta(days=5)).date()


@pytest.mark.django_db
def test_si_falla_la_generacion_del_pdf_el_comprobante_sigue_emitido(venta, mocker):
    # Cualquier falla al armar el PDF (acá, forzada) no tiene que tirar abajo la emisión ya
    # conseguida -el CAE es válido ante ARCA aunque el PDF local no se haya podido generar.
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)
    mocker.patch(
        'facturacion.services.ReceiptPDF.objects.create_for_receipt',
        side_effect=ValueError('Required field in point of sales is null.'),
    )

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == ComprobanteVenta.EMITIDO
    assert 'no se pudo generar el PDF' in comprobante.mensaje_error


@pytest.mark.django_db
def test_validate_con_errores_marca_estado_error_con_mensaje(venta, mocker):
    mocker.patch.object(Receipt, 'validate', return_value=['Error 10015: CUIT no autorizado para emitir'])

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == ComprobanteVenta.ERROR
    assert 'CUIT no autorizado' in comprobante.mensaje_error
    assert comprobante.receipt is not None  # se reutiliza en el reintento, no se pierde


@pytest.mark.django_db
def test_excepcion_de_red_o_auth_no_propaga_y_queda_en_error(venta, mocker):
    mocker.patch.object(Receipt, 'validate', side_effect=ConnectionError('ARCA no responde'))

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == ComprobanteVenta.ERROR
    assert 'ARCA no responde' in comprobante.mensaje_error


@pytest.mark.django_db
def test_no_se_puede_reemitir_un_comprobante_ya_emitido(venta, mocker):
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)
    generar_y_emitir_comprobante(venta)

    with pytest.raises(ComprobanteYaEmitidoError):
        generar_y_emitir_comprobante(venta)


@pytest.mark.django_db
def test_reintento_despues_de_un_error_reutiliza_el_mismo_receipt(venta, mocker):
    # Un solo patch con autospec (no dos): autospec arma el spec a partir del método ORIGINAL,
    # así que un segundo `mocker.patch.object(..., autospec=True)` sobre el mismo atributo ya
    # mockeado revienta con InvalidSpecError -se reusa el mismo mock y se le cambia el
    # `side_effect` en el medio en vez de volver a parchear.
    mock_validate = mocker.patch.object(
        Receipt, 'validate', autospec=True, side_effect=lambda receipt, ticket=None, raise_=False: ['Error de ARCA'],
    )
    primer_intento = generar_y_emitir_comprobante(venta)
    receipt_id_original = primer_intento.receipt_id

    mock_validate.side_effect = _simular_validacion_exitosa
    segundo_intento = generar_y_emitir_comprobante(venta)

    assert segundo_intento.receipt_id == receipt_id_original
    assert segundo_intento.estado == ComprobanteVenta.EMITIDO
    assert Receipt.objects.count() == 1


@pytest.mark.django_db
def test_sin_punto_de_venta_configurado_levanta_error(venta):
    PointOfSales.objects.all().delete()

    with pytest.raises(SinConfiguracionAfipError):
        generar_y_emitir_comprobante(venta)
