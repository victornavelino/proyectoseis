from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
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
from rest_framework.test import APIClient

from cliente.models import Cliente
from empleado.models import Empleado, Sucursal
from facturacion.services import generar_y_emitir_comprobante
from persona.models import Persona
from venta.models import Venta

Usuario = get_user_model()


def _simular_validacion_exitosa(receipt, ticket=None, raise_=False):
    # Ver el mismo helper en test_generar_y_emitir_comprobante.py / test_anular_comprobante.py.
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
def comprobante_emitido(db, mocker):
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
    venta = Venta.objects.create(
        empleado=empleado, fecha=timezone.now(), monto=Decimal('1000.00'), descuento=Decimal('0.00'),
        sucursal=sucursal, cliente=cliente, usuario=usuario,
    )
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)
    return generar_y_emitir_comprobante(venta)


@pytest.mark.django_db
def test_sin_permiso_no_puede_anular(comprobante_emitido):
    client = APIClient()
    client.force_authenticate(user=comprobante_emitido.venta.usuario)

    response = client.post(f'/api/v1/comprobanteventa/{comprobante_emitido.id}/anular/')

    assert response.status_code == 403
    comprobante_emitido.refresh_from_db()
    assert not comprobante_emitido.esta_anulado


@pytest.mark.django_db
def test_con_permiso_anula_y_devuelve_la_nota_de_credito(comprobante_emitido):
    permiso = Permission.objects.get(content_type__app_label='facturacion', codename='delete_comprobanteventa')
    comprobante_emitido.venta.usuario.user_permissions.add(permiso)
    client = APIClient()
    client.force_authenticate(user=comprobante_emitido.venta.usuario)

    response = client.post(f'/api/v1/comprobanteventa/{comprobante_emitido.id}/anular/')

    assert response.status_code == 200
    assert response.data['anulado'] is True
    assert response.data['cae_nota_credito']
