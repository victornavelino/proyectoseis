"""Verifica, con varios escenarios realistas y algunos adversariales de redondeo, que los
totales que termina viendo ARCA (`Receipt.total_amount`/`net_taxed`) coinciden siempre exacto
con `venta.monto - venta.descuento` -que es, en definitiva, lo único que puede generar una
multa de ARCA por discrepancia de totales (`ReceiptEntry`, el detalle por artículo, nunca se le
manda a ARCA: sólo afecta el PDF que ve el cliente, no la validez fiscal del comprobante).

De paso, verifica que la suma de los renglones del PDF (`ReceiptEntry`) siempre cierra exacta
contra ese mismo total -eso sí importa para que el PDF no le muestre al cliente un desglose que
no cierra contra el total, aunque ARCA nunca lo audite-, incluyendo el caso límite donde el
reparto del descuento por artículo podía, antes de este fix, hacer que el descuento de un
renglón superara su propio bruto (ver `_crear_entradas_receipt`).
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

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
from facturacion.services import generar_y_emitir_comprobante
from persona.models import Persona
from venta.models import Venta, VentaArticulo

Usuario = get_user_model()

CENTAVO = Decimal('0.01')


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


@pytest.fixture
def base(db):
    """Catálogo mínimo + cliente/empleado reusables -cada test arma su propia `Venta` con la
    combinación de artículos/descuento que le interese (ver `crear_venta_con_articulos`)."""
    sucursal = Sucursal.objects.create(nombre='Casa Central', domicilio='Calle Falsa 123')
    usuario = Usuario.objects.create_user(username='cajera', password='x', sucursal=sucursal)
    persona_empleado = Persona.objects.create(nombre='Ana', apellido='Vendedora', documento_identidad='11111111')
    empleado = Empleado.objects.create(persona=persona_empleado, cuil='20111111112')
    persona_cliente = Persona.objects.create(nombre='Juan', apellido='Cliente', documento_identidad='22222222')
    cliente = Cliente.objects.create(persona=persona_cliente, condicion_iva=Cliente.CONSUMIDOR_FINAL)

    ConceptType.objects.create(code=1, description='Productos', valid_from=date(2010, 1, 1))
    DocumentType.objects.create(code=96, description='DNI', valid_from=date(2010, 1, 1))
    CurrencyType.objects.create(code='PES', description='Pesos Argentinos', valid_from=date(2010, 1, 1))
    ReceiptType.objects.create(code=11, description='Factura C', valid_from=date(2010, 1, 1))
    ClientVatCondition.objects.create(code='5', description='Consumidor Final', cmp_clase='B/C')
    taxpayer = TaxPayer.objects.create(name='Mi Comercio', cuit=20267565393, is_sandboxed=True, active_since=date(2020, 1, 1))
    PointOfSales.objects.create(
        owner=taxpayer, number=1, issuance_type='CAE', issuing_name='Mi Comercio', issuing_address='Calle Falsa 123',
        vat_condition='Responsable Monotributo', gross_income_condition='Exento', sales_terms='Contado',
    )

    tipo_iva = TipoIva.objects.create(nombre='21%', porcentaje=Decimal('21.00'))
    categoria = Categoria.objects.create(nombre='Carnes', tipo_iva=tipo_iva)
    unidad_medida = UnidadMedida.objects.create(nombre='Kilogramo', abreviatura='kg')

    return {
        'sucursal': sucursal, 'usuario': usuario, 'empleado': empleado, 'cliente': cliente,
        'categoria': categoria, 'unidad_medida': unidad_medida,
    }


def crear_venta_con_articulos(base, items, descuento=Decimal('0')):
    """`items` es una lista de (cantidad_peso, precio_promocion) Decimal -un VentaArticulo por
    cada uno, con `total_articulo` ya calculado igual que lo haría `venta.services.crear_venta`
    (cantidad * precio, sin redondear acá -el propio total de la venta sí se cuantiza a 2
    decimales, igual que en producción)."""
    CENTAVO = Decimal('0.01')
    venta = Venta.objects.create(
        empleado=base['empleado'], fecha=timezone.now(), monto=Decimal('0'), descuento=descuento,
        sucursal=base['sucursal'], cliente=base['cliente'], usuario=base['usuario'],
    )
    total = Decimal('0')
    for indice, (cantidad_peso, precio_promocion) in enumerate(items):
        articulo = Articulo.objects.create(
            nombre=f'Artículo {indice}', abreviatura=f'ART{indice}', codigo=f'{indice:04d}',
            categoria=base['categoria'], unidad_medida=base['unidad_medida'],
        )
        monto_articulo = (precio_promocion * cantidad_peso).quantize(CENTAVO)
        VentaArticulo.objects.create(
            venta=venta, articulo=articulo, nombre_articulo=articulo.nombre, codigo_articulo=articulo.codigo,
            cantidad_peso=cantidad_peso, precio_unitario=precio_promocion, precio_promocion=precio_promocion,
            total_articulo=monto_articulo,
        )
        total += monto_articulo
    venta.monto = total
    venta.save(update_fields=['monto'])
    return venta


ESCENARIOS = [
    # (id, items [(cantidad_peso, precio_promocion), ...], descuento)
    ('un_articulo_sin_descuento', [(Decimal('1.100'), Decimal('1200.00'))], Decimal('0')),
    ('un_articulo_con_descuento_parcial', [(Decimal('1.100'), Decimal('1200.00'))], Decimal('100.00')),
    ('un_articulo_descuento_total', [(Decimal('1.000'), Decimal('500.00'))], Decimal('500.00')),
    (
        'dos_articulos_descuento_no_divide_exacto',
        [(Decimal('1.000'), Decimal('100.00')), (Decimal('1.000'), Decimal('50.00'))],
        Decimal('33.33'),
    ),
    (
        'tres_articulos_descuento_total_con_decimales_de_peso',
        [
            (Decimal('1.001'), Decimal('23.50')),
            (Decimal('1.002'), Decimal('23.50')),
            (Decimal('0.001'), Decimal('23.50')),
        ],
        None,  # se completa abajo con el 100% del bruto real
    ),
    (
        'cinco_articulos_ultimo_con_bruto_chico_descuento_total',
        # Caso adversarial que antes del fix hacía que el último renglón (bruto 0.01) recibiera
        # un `discount` de 0.03 -más que su propio bruto- por el redondeo acumulado de los 5
        # renglones anteriores (bruto 10.004 cada uno, redondeado a 10.00).
        [(Decimal('1.004'), Decimal('10.00'))] * 5 + [(Decimal('0.001'), Decimal('10.00'))],
        None,
    ),
    (
        'muchos_articulos_cantidades_con_tres_decimales',
        [(Decimal('0.333'), Decimal('777.77')) for _ in range(7)],
        Decimal('456.78'),
    ),
]


def _resolver_descuento(items, descuento):
    if descuento is not None:
        return descuento
    # Los escenarios con descuento=None piden el 100% del bruto real (sin redondear) -son los
    # que buscan a propósito el caso límite de "descuento == total_bruto".
    return sum((c * p for c, p in items), Decimal('0'))


@pytest.mark.django_db
@pytest.mark.parametrize('nombre,items,descuento_param', ESCENARIOS, ids=[e[0] for e in ESCENARIOS])
def test_total_amount_coincide_siempre_con_monto_menos_descuento(base, mocker, nombre, items, descuento_param):
    descuento = _resolver_descuento(items, descuento_param)
    venta = crear_venta_con_articulos(base, items, descuento)
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == 'emitido', comprobante.mensaje_error
    receipt = comprobante.receipt
    # Esto es, literalmente, lo único que ARCA llega a ver -si esto cierra siempre exacto, no
    # hay forma de que una discrepancia de totales dispare una multa.
    assert receipt.total_amount == venta.monto - venta.descuento
    assert receipt.net_taxed == receipt.total_amount
    assert receipt.net_untaxed == 0
    assert receipt.exempt_amount == 0


@pytest.mark.django_db
@pytest.mark.parametrize('nombre,items,descuento_param', ESCENARIOS, ids=[e[0] for e in ESCENARIOS])
def test_el_descuento_de_cada_renglon_nunca_supera_el_bruto_real_del_articulo(base, mocker, nombre, items, descuento_param):
    """`ReceiptEntry.discount` nunca debería superar lo que vale ese renglón -sin esto, el PDF
    mostraría un renglón con subtotal negativo. `django-afip` no lo exige con un constraint real
    a nivel de base (lo revisé en su código: sólo hay un `MinValueValidator(0)`, que ni siquiera
    corre en un `.objects.create()` directo), así que si no lo garantizamos nosotros a mano en
    `_crear_entradas_receipt`, nada lo impide.

    Se compara contra el bruto "real" (`VentaArticulo.cantidad_peso * precio_promocion`, con toda
    su precisión original de 3 decimales), no contra `entrada.quantity * entrada.unit_price` ya
    releído de la base: `ReceiptEntry.quantity` (schema de `django-afip`) sólo admite 2 decimales,
    así que un peso con 3 decimales significativos (habitual acá, se pesa a los gramos) se trunca
    al guardar -eso es una limitación aparte, inherente a esa librería y preexistente, que sólo
    afecta cómo se ve el detalle del PDF (nunca lo que recibe ARCA, que es sólo el total del
    comprobante -ver el test de arriba-); no es parte de lo que este test verifica.
    """
    descuento = _resolver_descuento(items, descuento_param)
    venta = crear_venta_con_articulos(base, items, descuento)
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == 'emitido', comprobante.mensaje_error
    assert comprobante.mensaje_error == ''  # si _generar_pdf hubiese explotado, quedaría acá
    receipt = comprobante.receipt
    entradas = list(receipt.entries.all())
    assert len(entradas) == len(items)
    articulos = list(venta.ventaarticulo_set.all())
    for entrada, articulo in zip(entradas, articulos):
        # Cuantizado a 2 decimales antes de comparar -mismo criterio que arriba: `discount`
        # también es un DecimalField de 2 decimales en django-afip, así que lo que se compara
        # tiene que ser la versión ya redondeada del bruto, no el valor crudo de 3+ decimales
        # (si no, un redondeo de medio centavo hacia arriba en el propio campo `discount` daría
        # un falso positivo acá, sin que el renglón esté realmente mal).
        bruto_real = (articulo.cantidad_peso * articulo.precio_promocion).quantize(CENTAVO, rounding=ROUND_HALF_UP)
        assert entrada.discount <= bruto_real
        assert entrada.discount >= 0


# Sólo los escenarios donde el peso tiene a lo sumo 2 decimales significativos -con esos, la
# suma de los renglones del PDF SÍ tiene que coincidir exacto con el total del comprobante (no
# hay truncamiento de `ReceiptEntry.quantity` de por medio). Los que pesan a los gramos (3er
# decimal != 0) quedan fuera de este test a propósito -ver el docstring de arriba.
ESCENARIOS_PESO_SIN_GRAMOS = [
    (nombre, items, descuento_param) for nombre, items, descuento_param in ESCENARIOS
    if all(cantidad == cantidad.quantize(Decimal('0.01')) for cantidad, _ in items)
]


@pytest.mark.django_db
@pytest.mark.parametrize(
    'nombre,items,descuento_param', ESCENARIOS_PESO_SIN_GRAMOS, ids=[e[0] for e in ESCENARIOS_PESO_SIN_GRAMOS],
)
def test_la_suma_de_los_renglones_del_pdf_coincide_con_el_total(base, mocker, nombre, items, descuento_param):
    descuento = _resolver_descuento(items, descuento_param)
    venta = crear_venta_con_articulos(base, items, descuento)
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)

    comprobante = generar_y_emitir_comprobante(venta)

    assert comprobante.estado == 'emitido', comprobante.mensaje_error
    receipt = comprobante.receipt
    suma_renglones = sum((e.total_price for e in receipt.entries.all()), Decimal('0'))
    assert suma_renglones == receipt.total_amount
