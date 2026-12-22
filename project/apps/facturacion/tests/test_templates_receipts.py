"""Regresión de un bug real: Django NO soporta que el comentario corto `{# ... #}` abarque más
de un renglón (limitación documentada, no una falla) -si el texto entre `{#` y `#}` tiene un
salto de línea, Django deja de reconocerlo como comentario y lo imprime literal en la página
(pasó en `_desglose_iva.html`/`_transparencia_fiscal.html`, se vio texto de comentario de
verdad en un ticket real; ver DEC-018). El fix fue pasar esos comentarios a la sintaxis de
bloque `{% comment %}...{% endcomment %}`, que sí soporta varios renglones."""
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from django.template.loader import render_to_string
from django.utils import timezone
from django_afip.models import (
    ConceptType, CurrencyType, DocumentType, PointOfSales, Receipt, ReceiptPDF, ReceiptType,
    ReceiptValidation, TaxPayer, Vat, VatType,
)

RECEIPTS_DIR = Path(__file__).resolve().parent.parent.parent.parent / 'templates' / 'receipts'


def _comentarios_cortos_multilinea(contenido):
    """Cualquier `{# ... #}` cuyo contenido contenga un salto de línea -el patrón exacto que
    rompe. Un `{# ... #}` de una sola línea (sin \n adentro) es válido y no debe marcarse."""
    return [m.group(0) for m in re.finditer(r'\{#.*?#\}', contenido, re.DOTALL) if '\n' in m.group(0)]


@pytest.mark.parametrize('archivo', sorted(RECEIPTS_DIR.glob('*.html')))
def test_ningun_template_de_receipts_tiene_un_comentario_corto_multilinea(archivo):
    encontrados = _comentarios_cortos_multilinea(archivo.read_text())
    assert not encontrados, (
        f'{archivo.name} tiene un comentario `{{# ... #}}` con un salto de línea adentro -Django '
        'no lo reconoce como comentario multilínea y lo va a imprimir literal en el PDF. Usá '
        '`{% comment %}...{% endcomment %}` en su lugar.'
    )


@pytest.fixture
def receipt_pdf(db):
    """Un Receipt/ReceiptPDF real con IVA discriminado (dos alícuotas) -el contexto mínimo que
    `_desglose_iva.html`/`_transparencia_fiscal.html` necesitan para renderizar."""
    ConceptType.objects.create(code=1, description='Productos', valid_from=date(2010, 1, 1))
    DocumentType.objects.create(code=96, description='DNI', valid_from=date(2010, 1, 1))
    CurrencyType.objects.create(code='PES', description='Pesos Argentinos', valid_from=date(2010, 1, 1))
    ReceiptType.objects.create(code=6, description='Factura B', valid_from=date(2010, 1, 1))
    VatType.objects.create(code=4, description='10.5%', valid_from=date(2010, 1, 1))
    VatType.objects.create(code=5, description='21%', valid_from=date(2010, 1, 1))
    taxpayer = TaxPayer.objects.create(name='Mi Comercio', cuit=20267565393, is_sandboxed=True, active_since=date(2020, 1, 1))
    point_of_sales = PointOfSales.objects.create(
        owner=taxpayer, number=1, issuance_type='CAE', issuing_name='Mi Comercio', issuing_address='Calle Falsa 123',
        vat_condition='Responsable Inscripto', gross_income_condition='Convenio Multilateral', sales_terms='Contado',
    )
    receipt = Receipt.objects.create(
        point_of_sales=point_of_sales, receipt_type=ReceiptType.objects.get(code=6),
        concept=ConceptType.objects.get(code=1), document_type=DocumentType.objects.get(code=96),
        document_number=22222222, issued_date=timezone.now().date(), total_amount=Decimal('2315.00'),
        net_untaxed=0, net_taxed=Decimal('2000.00'), exempt_amount=0,
        currency=CurrencyType.objects.get(code='PES'), currency_quote=1, receipt_number=1,
    )
    Vat.objects.create(receipt=receipt, vat_type=VatType.objects.get(code=4), base_amount=Decimal('1000.00'), amount=Decimal('105.00'))
    Vat.objects.create(receipt=receipt, vat_type=VatType.objects.get(code=5), base_amount=Decimal('1000.00'), amount=Decimal('210.00'))
    ReceiptValidation.objects.create(
        receipt=receipt, processed_date=timezone.now(), cae='12345678901234', cae_expiration=date(2030, 1, 1),
    )
    return ReceiptPDF.objects.create_for_receipt(receipt, client_name='Juan Cliente', client_vat_condition='Consumidor Final')


@pytest.mark.django_db
def test_desglose_iva_no_filtra_texto_de_comentario(receipt_pdf):
    html = render_to_string('receipts/_desglose_iva.html', {'pdf': receipt_pdf})

    assert '{#' not in html and '{%' not in html
    assert 'DEC-017' not in html
    assert 'Neto Gravado' in html
    assert '$ 2.000,00' in html
    assert '$ 2.315,00' in html  # TOTAL


@pytest.mark.django_db
def test_transparencia_fiscal_no_filtra_texto_de_comentario(receipt_pdf):
    html = render_to_string('receipts/_transparencia_fiscal.html', {'pdf': receipt_pdf})

    assert '{#' not in html and '{%' not in html
    assert 'DEC-018' not in html
    assert 'Régimen de Transparencia Fiscal al Consumidor (Ley 27.743)' in html
    assert '$ 315,00' in html  # IVA Contenido: 2315 - 0 - 2000 - 0
