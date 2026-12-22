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
)

from cliente.models import Cliente
from empleado.models import Empleado, Sucursal
from facturacion.exceptions import ComprobanteNoEmitidoError, ComprobanteYaAnuladoError
from facturacion.models import ComprobanteVenta
from facturacion.services import anular_comprobante, generar_y_emitir_comprobante
from persona.models import Persona
from venta.models import Venta

Usuario = get_user_model()


def _simular_validacion_exitosa(receipt, ticket=None, raise_=False):
    # Mismo helper que test_generar_y_emitir_comprobante.py -ver ese archivo para el porqué
    # (receipt_number + ReceiptValidation, no sólo el valor de retorno).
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
def venta_cobrada(db):
    """Una venta cobrada, sin comprobante todavía, con el catálogo mínimo de django_afip que
    `anular_comprobante` necesita (incluido el ReceiptType 13 de Nota de Crédito C, que no usa
    `generar_y_emitir_comprobante` pero sí hace falta para anular). Sin artículos: a la Nota de
    Crédito no le hacen falta (no arma ReceiptEntry), y el service de emisión original tolera
    una venta sin VentaArticulo (sólo pesa en _crear_entradas_receipt, da un total_bruto 0)."""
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
    ReceiptType.objects.create(code=13, description='Nota de Crédito C', valid_from=date(2010, 1, 1))
    ClientVatCondition.objects.create(code='5', description='Consumidor Final', cmp_clase='B/C')
    taxpayer = TaxPayer.objects.create(name='Mi Comercio', cuit=20267565393, is_sandboxed=True, active_since=date(2020, 1, 1))
    PointOfSales.objects.create(
        owner=taxpayer, number=1, issuance_type='CAE', issuing_name='Mi Comercio', issuing_address='Calle Falsa 123',
        vat_condition='Responsable Monotributo', gross_income_condition='Exento', sales_terms='Contado',
    )
    return Venta.objects.create(
        empleado=empleado, fecha=timezone.now(), monto=Decimal('1000.00'), descuento=Decimal('0.00'),
        sucursal=sucursal, cliente=cliente, usuario=usuario,
    )


@pytest.fixture
def comprobante_emitido(venta_cobrada, mocker):
    """Un comprobante ya EMITIDO (Factura C con CAE simulado) sobre `venta_cobrada` -el punto
    de partida para la mayoría de los tests de `anular_comprobante`. Los tests que necesitan
    controlar `Receipt.validate()` ellos mismos (ej. el de reintento) usan `venta_cobrada`
    directo en vez de este fixture, para no terminar parcheándolo dos veces con autospec -ver
    el comentario del mismo problema en test_generar_y_emitir_comprobante.py."""
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)
    return generar_y_emitir_comprobante(venta_cobrada)


@pytest.mark.django_db
def test_anular_emite_nota_de_credito_por_el_mismo_importe(comprobante_emitido):
    resultado = anular_comprobante(comprobante_emitido)

    assert resultado.esta_anulado
    assert resultado.mensaje_error_nota_credito == ''
    nota_credito = resultado.nota_credito
    assert nota_credito.receipt_type.code == '13'
    assert nota_credito.total_amount == comprobante_emitido.receipt.total_amount
    assert nota_credito.document_type_id == comprobante_emitido.receipt.document_type_id
    assert nota_credito.document_number == comprobante_emitido.receipt.document_number
    assert list(nota_credito.related_receipts.all()) == [comprobante_emitido.receipt]
    # La factura original queda intacta -sigue EMITIDO, con su propio CAE, nunca se toca.
    comprobante_emitido.receipt.refresh_from_db()
    assert comprobante_emitido.receipt.is_validated


@pytest.mark.django_db
def test_anular_genera_el_pdf_de_la_nota_de_credito(comprobante_emitido):
    resultado = anular_comprobante(comprobante_emitido)

    nota_credito = resultado.nota_credito
    assert hasattr(nota_credito, 'receiptpdf')
    assert nota_credito.receiptpdf.pdf_file
    # Reusa el client_name/condición de IVA ya guardados en el PDF de la factura original.
    assert nota_credito.receiptpdf.client_name == comprobante_emitido.receipt.receiptpdf.client_name


@pytest.mark.django_db
def test_no_se_puede_anular_un_comprobante_no_emitido(venta_cobrada):
    comprobante = ComprobanteVenta.objects.create(venta=venta_cobrada)  # nunca se emitió, sigue "pendiente"

    with pytest.raises(ComprobanteNoEmitidoError):
        anular_comprobante(comprobante)


@pytest.mark.django_db
def test_no_se_puede_anular_dos_veces(comprobante_emitido):
    anular_comprobante(comprobante_emitido)

    with pytest.raises(ComprobanteYaAnuladoError):
        anular_comprobante(comprobante_emitido)


@pytest.mark.django_db
def test_reintento_despues_de_error_en_anular_reutiliza_la_misma_nota_credito(venta_cobrada, mocker):
    # Un solo patch con autospec para todo el test (emisión + anulación): un segundo
    # `autospec=True` sobre el mismo atributo ya mockeado revienta con InvalidSpecError -se
    # reusa el mismo mock y se le cambia el `side_effect` en el medio, mismo criterio que
    # test_generar_y_emitir_comprobante.py::test_reintento_despues_de_un_error_reutiliza_el_mismo_receipt.
    mock_validate = mocker.patch.object(
        Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa,
    )
    comprobante = generar_y_emitir_comprobante(venta_cobrada)

    mock_validate.side_effect = lambda receipt, ticket=None, raise_=False: ['Error de ARCA']
    primer_intento = anular_comprobante(comprobante)
    nota_credito_id_original = primer_intento.nota_credito_id
    assert not primer_intento.esta_anulado
    assert 'Error de ARCA' in primer_intento.mensaje_error_nota_credito

    mock_validate.side_effect = _simular_validacion_exitosa
    segundo_intento = anular_comprobante(comprobante)

    assert segundo_intento.nota_credito_id == nota_credito_id_original
    assert segundo_intento.esta_anulado
    assert Receipt.objects.filter(receipt_type__code='13').count() == 1


@pytest.mark.django_db
def test_excepcion_al_anular_no_propaga_y_queda_mensaje_error(comprobante_emitido, mocker):
    mocker.patch.object(Receipt, 'validate', side_effect=ConnectionError('ARCA no responde'))

    resultado = anular_comprobante(comprobante_emitido)

    assert not resultado.esta_anulado
    assert 'ARCA no responde' in resultado.mensaje_error_nota_credito


@pytest.mark.django_db
def test_reintento_de_nota_de_credito_interrumpida_libera_el_numero_pisado(venta_cobrada, mocker):
    # Mismo riesgo que en generar_y_emitir_comprobante (ver
    # test_generar_y_emitir_comprobante.py::test_reintento_despues_de_interrupcion_de_red_libera_el_numero_pisado):
    # una Nota de Crédito interrumpida a mitad de la llamada a ARCA, después de que django_afip
    # ya le asignó un `receipt_number`, lo dejaba pisado para siempre y bloqueaba facturar
    # cualquier comprobante nuevo del mismo punto de venta/tipo al que ARCA le tocara ese mismo
    # "próximo número". Usa `venta_cobrada` (no `comprobante_emitido`) para controlar
    # `Receipt.validate()` desde el propio test -mismo motivo que
    # `test_reintento_despues_de_error_en_anular_reutiliza_la_misma_nota_credito`: un segundo
    # `autospec=True` sobre un atributo ya mockeado revienta con `InvalidSpecError`.
    mock_validate = mocker.patch.object(
        Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa,
    )
    comprobante = generar_y_emitir_comprobante(venta_cobrada)

    def _interrumpir(receipt, ticket=None, raise_=False):
        receipt.receipt_number = 7
        receipt.save(update_fields=['receipt_number'])
        raise ConnectionError('ARCA no responde')

    mock_validate.side_effect = _interrumpir
    primer_intento = anular_comprobante(comprobante)
    assert not primer_intento.esta_anulado
    primer_intento.nota_credito.refresh_from_db()
    assert primer_intento.nota_credito.receipt_number == 7

    mocker.patch.object(Receipt, 'revalidate', autospec=True, return_value=None)

    def _confirmar_numero_liberado_y_emitir(receipt, ticket=None, raise_=False):
        assert receipt.receipt_number is None, 'el número pisado debería haberse liberado antes de reintentar'
        return _simular_validacion_exitosa(receipt, ticket, raise_)

    mock_validate.side_effect = _confirmar_numero_liberado_y_emitir

    segundo_intento = anular_comprobante(comprobante)

    assert segundo_intento.esta_anulado
