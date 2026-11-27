from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from django_afip.models import (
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
    # Ver el mismo helper en test_generar_y_emitir_comprobante.py: `receipt_number` también hay
    # que simularlo, no sólo el ReceiptValidation -`Receipt.is_validated` depende de los dos.
    receipt.receipt_number = 1
    receipt.save(update_fields=['receipt_number'])
    ReceiptValidation.objects.create(
        receipt=receipt, processed_date=timezone.now(), cae='12345678901234', cae_expiration=date(2030, 1, 1),
    )
    return []


@pytest.fixture
def venta(db):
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
    taxpayer = TaxPayer.objects.create(name='Mi Comercio', cuit=20267565393, is_sandboxed=True, active_since=date(2020, 1, 1))
    PointOfSales.objects.create(
        owner=taxpayer, number=1, issuance_type='CAE', issuing_name='Mi Comercio', issuing_address='Calle Falsa 123',
        vat_condition='Responsable Monotributo', gross_income_condition='Exento', sales_terms='Contado',
    )

    return Venta.objects.create(
        empleado=empleado, fecha=timezone.now(), monto=Decimal('1000.00'), descuento=Decimal('0.00'),
        sucursal=sucursal, cliente=cliente, usuario=usuario,
    )


@pytest.mark.django_db
def test_imprimir_sin_pdf_generado_rechaza(venta, mocker):
    # Un comprobante que quedó en ERROR (ARCA rechazó la validación) nunca llega a generar PDF.
    mocker.patch.object(Receipt, 'validate', return_value=['Error de ARCA'])
    comprobante = generar_y_emitir_comprobante(venta)
    client = APIClient()
    client.force_authenticate(user=venta.usuario)

    response = client.get(f'/api/v1/comprobanteventa/{comprobante.id}/imprimir/')

    assert response.status_code == 400
    assert 'Todavía no se generó el PDF' in str(response.data)


@pytest.mark.django_db
def test_imprimir_con_pdf_generado_devuelve_el_archivo(venta, mocker):
    mocker.patch.object(Receipt, 'validate', autospec=True, side_effect=_simular_validacion_exitosa)
    comprobante = generar_y_emitir_comprobante(venta)
    client = APIClient()
    client.force_authenticate(user=venta.usuario)

    response = client.get(f'/api/v1/comprobanteventa/{comprobante.id}/imprimir/')

    assert response.status_code == 200
    assert response['Content-Type'] == 'application/pdf'
    contenido = b''.join(response.streaming_content)
    assert contenido.startswith(b'%PDF')
