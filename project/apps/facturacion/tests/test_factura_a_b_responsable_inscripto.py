"""Emisor Responsable Inscripto (settings.FACTURACION_CONDICION_EMISOR='responsable_inscripto',
ver DEC-017): Factura A a clientes Responsable Inscripto (necesitan CUIT), Factura B a cualquier
otro caso, con el IVA siempre discriminado según el `tipo_iva` de cada artículo vendido."""
from datetime import date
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
    VatType,
)

from articulo.models import Articulo, Categoria, TipoIva, UnidadMedida
from cliente.models import Cliente
from empleado.models import Empleado, Sucursal
from facturacion.exceptions import ClienteSinCuitValidoError
from facturacion.services import anular_comprobante, generar_y_emitir_comprobante
from persona.models import Persona
from venta.models import Venta, VentaArticulo

Usuario = get_user_model()


def _simular_validacion_exitosa(receipt, ticket=None, raise_=False):
    receipt.receipt_number = (
        Receipt.objects.filter(point_of_sales=receipt.point_of_sales, receipt_type=receipt.receipt_type)
        .exclude(pk=receipt.pk).count() + 1
    )
    receipt.save(update_fields=['receipt_number'])
    ReceiptValidation.objects.create(
        receipt=receipt, processed_date=timezone.now(), cae='12345678901234', cae_expiration=date(2030, 1, 1),
    )
    return []


@pytest.fixture(autouse=True)
def emisor_responsable_inscripto(settings):
    settings.FACTURACION_CONDICION_EMISOR = 'responsable_inscripto'


@pytest.fixture
def base(db):
    sucursal = Sucursal.objects.create(nombre='Casa Central', domicilio='Calle Falsa 123')
    usuario = Usuario.objects.create_user(username='cajera', password='x', sucursal=sucursal)
    persona_empleado = Persona.objects.create(nombre='Ana', apellido='Vendedora', documento_identidad='11111111')
    empleado = Empleado.objects.create(persona=persona_empleado, cuil='20111111112')

    ConceptType.objects.create(code=1, description='Productos', valid_from=date(2010, 1, 1))
    DocumentType.objects.create(code=80, description='CUIT', valid_from=date(2010, 1, 1))
    DocumentType.objects.create(code=96, description='DNI', valid_from=date(2010, 1, 1))
    DocumentType.objects.create(code=99, description='Doc. (Otro)', valid_from=date(2010, 1, 1))
    CurrencyType.objects.create(code='PES', description='Pesos Argentinos', valid_from=date(2010, 1, 1))
    ReceiptType.objects.create(code=1, description='Factura A', valid_from=date(2010, 1, 1))
    ReceiptType.objects.create(code=3, description='Nota de Crédito A', valid_from=date(2010, 1, 1))
    ReceiptType.objects.create(code=6, description='Factura B', valid_from=date(2010, 1, 1))
    ReceiptType.objects.create(code=8, description='Nota de Crédito B', valid_from=date(2010, 1, 1))
    VatType.objects.create(code=4, description='10.5%', valid_from=date(2010, 1, 1))
    VatType.objects.create(code=5, description='21%', valid_from=date(2010, 1, 1))
    ClientVatCondition.objects.create(code='1', description='IVA Responsable Inscripto', cmp_clase='A')
    ClientVatCondition.objects.create(code='5', description='Consumidor Final', cmp_clase='B/C')
    taxpayer = TaxPayer.objects.create(name='Mi Comercio', cuit=20267565393, is_sandboxed=True, active_since=date(2020, 1, 1))
    PointOfSales.objects.create(
        owner=taxpayer, number=1, issuance_type='CAE', issuing_name='Mi Comercio', issuing_address='Calle Falsa 123',
        vat_condition='Responsable Inscripto', gross_income_condition='Convenio Multilateral', sales_terms='Contado',
    )

    tipo_iva_105 = TipoIva.objects.create(nombre='10.5%', porcentaje=Decimal('10.50'))
    tipo_iva_21 = TipoIva.objects.create(nombre='21%', porcentaje=Decimal('21.00'))
    categoria_carnes = Categoria.objects.create(nombre='Carnes', tipo_iva=tipo_iva_105)
    categoria_vinos = Categoria.objects.create(nombre='Vinos', tipo_iva=tipo_iva_21)
    unidad_medida = UnidadMedida.objects.create(nombre='Kilogramo', abreviatura='kg')
    articulo_carne = Articulo.objects.create(
        nombre='Asado', abreviatura='ASADO', codigo='0001', categoria=categoria_carnes, unidad_medida=unidad_medida,
    )
    articulo_vino = Articulo.objects.create(
        nombre='Malbec', abreviatura='MALBEC', codigo='0002', categoria=categoria_vinos, unidad_medida=unidad_medida,
    )

    return {
        'sucursal': sucursal, 'usuario': usuario, 'empleado': empleado,
        'articulo_carne': articulo_carne, 'articulo_vino': articulo_vino,
    }


def _crear_cliente(condicion_iva, documento):
    persona = Persona.objects.create(nombre='Juan', apellido='Cliente', documento_identidad=documento)
    return Cliente.objects.create(persona=persona, condicion_iva=condicion_iva)


def _crear_venta(base, cliente, items, descuento=Decimal('0')):
    """`items` es una lista de (articulo, cantidad_peso, precio_promocion)."""
    venta = Venta.objects.create(
        empleado=base['empleado'], fecha=timezone.now(), monto=Decimal('0'), descuento=descuento,
        sucursal=base['sucursal'], cliente=cliente, usuario=base['usuario'],
    )
    total = Decimal('0')
    for articulo, cantidad_peso, precio in items:
        monto_articulo = (precio * cantidad_peso).quantize(Decimal('0.01'))
        VentaArticulo.objects.create(
            venta=venta, articulo=articulo, nombre_articulo=articulo.nombre, codigo_articulo=articulo.codigo,
            cantidad_peso=cantidad_peso, precio_unitario=precio, precio_promocion=precio, total_articulo=monto_articulo,
        )
        total += monto_articulo
    venta.monto = total
    venta.save(update_fields=['monto'])
    return venta


@pytest.mark.django_db
def test_cliente_responsable_inscripto_con_cuit_factura_a(base, mocker):
    cliente = _crear_cliente(Cliente.RESPONSABLE_INSCRIPTO, '20267565393')  # CUIT válido, 11 dígitos
    venta = _crear_venta(base, cliente, [(base['articulo_carne'], Decimal('1.000'), Decimal('1000.00'))])
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == 'emitido', comprobante.mensaje_error
    receipt = comprobante.receipt
    assert receipt.receipt_type.code == '1'
    assert receipt.document_type.code == '80'
    assert receipt.document_number == 20267565393


@pytest.mark.django_db
def test_cliente_consumidor_final_factura_b(base, mocker):
    cliente = _crear_cliente(Cliente.CONSUMIDOR_FINAL, '30111222')
    venta = _crear_venta(base, cliente, [(base['articulo_carne'], Decimal('1.000'), Decimal('1000.00'))])
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == 'emitido', comprobante.mensaje_error
    receipt = comprobante.receipt
    assert receipt.receipt_type.code == '6'
    assert receipt.document_type.code == '96'


@pytest.mark.django_db
def test_responsable_inscripto_sin_cuit_valido_rechaza(base):
    # Documento de 8 dígitos -no es un CUIT (11 dígitos), aunque sea numérico.
    cliente = _crear_cliente(Cliente.RESPONSABLE_INSCRIPTO, '30111222')
    venta = _crear_venta(base, cliente, [(base['articulo_carne'], Decimal('1.000'), Decimal('1000.00'))])

    with pytest.raises(ClienteSinCuitValidoError):
        generar_y_emitir_comprobante(venta)


@pytest.mark.django_db
def test_iva_discriminado_con_una_sola_alicuota(base, mocker):
    cliente = _crear_cliente(Cliente.CONSUMIDOR_FINAL, '30111222')
    venta = _crear_venta(base, cliente, [(base['articulo_carne'], Decimal('1.000'), Decimal('1105.00'))])
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == 'emitido', comprobante.mensaje_error
    receipt = comprobante.receipt
    vats = list(receipt.vat.all())
    assert len(vats) == 1
    vat = vats[0]
    assert vat.vat_type.code == '4'  # 10.5%
    # 1105 = 1000 (neto) + 105 (10.5% de IVA) -redondea exacto, sin resto.
    assert vat.base_amount == Decimal('1000.00')
    assert vat.amount == Decimal('105.00')
    assert receipt.net_taxed == Decimal('1000.00')
    assert receipt.net_taxed + sum(v.amount for v in vats) == receipt.total_amount


@pytest.mark.django_db
def test_iva_discriminado_con_dos_alicuotas_mezcladas(base, mocker):
    cliente = _crear_cliente(Cliente.CONSUMIDOR_FINAL, '30111222')
    venta = _crear_venta(base, cliente, [
        (base['articulo_carne'], Decimal('1.000'), Decimal('1105.00')),  # 10.5%: neto 1000, iva 105
        (base['articulo_vino'], Decimal('1.000'), Decimal('1210.00')),  # 21%: neto 1000, iva 210
    ])
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == 'emitido', comprobante.mensaje_error
    receipt = comprobante.receipt
    vats = {v.vat_type.code: v for v in receipt.vat.all()}
    assert set(vats.keys()) == {'4', '5'}
    assert vats['4'].base_amount == Decimal('1000.00')
    assert vats['4'].amount == Decimal('105.00')
    assert vats['5'].base_amount == Decimal('1000.00')
    assert vats['5'].amount == Decimal('210.00')
    assert receipt.net_taxed == Decimal('2000.00')
    assert receipt.net_taxed + sum(v.amount for v in vats.values()) == receipt.total_amount
    assert receipt.total_amount == venta.monto - venta.descuento


@pytest.mark.django_db
def test_iva_discriminado_con_descuento_coincide_siempre_con_el_total(base, mocker):
    # Descuento que no divide exacto entre las dos alícuotas -ejercita _prorratear al nivel de
    # grupos de tasa, no sólo de artículos (ver test_totales_coinciden_con_arca.py, mismo
    # principio: lo único que importa para ARCA es que la cuenta cierre exacta).
    cliente = _crear_cliente(Cliente.CONSUMIDOR_FINAL, '30111222')
    venta = _crear_venta(
        base, cliente,
        [
            (base['articulo_carne'], Decimal('1.000'), Decimal('1105.00')),
            (base['articulo_vino'], Decimal('1.000'), Decimal('1210.00')),
        ],
        descuento=Decimal('333.33'),
    )
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == 'emitido', comprobante.mensaje_error
    receipt = comprobante.receipt
    vats = list(receipt.vat.all())
    assert receipt.net_taxed + sum(v.amount for v in vats) == receipt.total_amount
    assert receipt.total_amount == venta.monto - venta.descuento


@pytest.mark.django_db
def test_anular_factura_a_emite_nota_de_credito_a_con_el_mismo_iva(base, mocker):
    cliente = _crear_cliente(Cliente.RESPONSABLE_INSCRIPTO, '20267565393')
    venta = _crear_venta(base, cliente, [(base['articulo_carne'], Decimal('1.000'), Decimal('1105.00'))])
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)
    comprobante = generar_y_emitir_comprobante(venta)

    resultado = anular_comprobante(comprobante)

    assert resultado.esta_anulado, resultado.mensaje_error_nota_credito
    nota_credito = resultado.nota_credito
    assert nota_credito.receipt_type.code == '3'  # Nota de Crédito A
    vats_nc = list(nota_credito.vat.all())
    assert len(vats_nc) == 1
    assert vats_nc[0].vat_type.code == '4'
    assert vats_nc[0].base_amount == Decimal('1000.00')
    assert vats_nc[0].amount == Decimal('105.00')
    assert nota_credito.net_taxed == comprobante.receipt.net_taxed
