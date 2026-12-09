from django.http import FileResponse
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import permissions, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from facturacion.exceptions import FacturacionError
from facturacion.models import ComprobanteVenta
from facturacion.serializers import ComprobanteVentaSerializer
from facturacion.services import anular_comprobante, generar_y_emitir_comprobante
from util.permissions import TienePermiso
from venta.models import Venta


class ComprobanteVentaViewSet(viewsets.ReadOnlyModelViewSet):
    # Nunca se crea/edita por CRUD genérico: sólo se genera (y reintenta) vía la acción
    # 'emitir', que delega en facturacion.services.generar_y_emitir_comprobante; ídem 'anular'
    # con facturacion.services.anular_comprobante.
    queryset = ComprobanteVenta.objects.select_related(
        'venta', 'venta__cliente__persona', 'receipt', 'receipt__validation', 'receipt__receiptpdf',
        'nota_credito', 'nota_credito__validation', 'nota_credito__receiptpdf',
    ).order_by('-fecha_creacion')
    serializer_class = ComprobanteVentaSerializer
    permission_classes = (permissions.IsAuthenticated,)
    filter_backends = (DjangoFilterBackend,)
    filterset_fields = ('venta', 'estado')

    def get_permissions(self):
        # Emitir un comprobante fiscal es más sensible que ver el listado -> permiso puntual
        # propio, no cualquier autenticado (ver CajaViewSet.get_permissions, mismo criterio).
        # Anular (emite una Nota de Crédito real ante ARCA) exige un permiso más restrictivo
        # todavía -reusa el 'delete' del modelo, es la acción más parecida que ya existe, en vez
        # de inventar un permiso nuevo sólo para esto.
        if self.action == 'emitir':
            return [TienePermiso('facturacion.add_comprobanteventa')]
        if self.action == 'anular':
            return [TienePermiso('facturacion.delete_comprobanteventa')]
        return super().get_permissions()

    @action(detail=False, methods=['post'], url_path='emitir')
    def emitir(self, request):
        venta_id = request.data.get('venta')
        if not venta_id:
            raise DRFValidationError({'venta': 'Este campo es obligatorio.'})
        try:
            venta = Venta.objects.get(pk=venta_id)
        except Venta.DoesNotExist:
            raise DRFValidationError({'venta': 'No existe esa venta.'})

        try:
            comprobante = generar_y_emitir_comprobante(venta)
        except FacturacionError as exc:
            raise DRFValidationError({'venta': str(exc)})

        return Response(ComprobanteVentaSerializer(comprobante).data)

    @action(detail=True, methods=['get'])
    def imprimir(self, request, pk=None):
        """Devuelve el PDF del comprobante -con el código QR que exige ARCA (RG 4892)-, ya
        generado al emitir (ver facturacion.services._generar_pdf). Sólo sirve el archivo, no
        lo genera: si por algo no se pudo armar en su momento (ver `mensaje_error` del
        comprobante), no hay nada que devolver acá todavía -hay que reintentar la emisión."""
        comprobante = self.get_object()
        receipt = comprobante.receipt
        if receipt is None or not hasattr(receipt, 'receiptpdf') or not receipt.receiptpdf.pdf_file:
            raise DRFValidationError({'comprobante': 'Todavía no se generó el PDF de este comprobante.'})
        return FileResponse(
            receipt.receiptpdf.pdf_file.open('rb'),
            content_type='application/pdf',
            filename=f'factura-{receipt.formatted_number}.pdf',
        )

    @action(detail=True, methods=['post'])
    def anular(self, request, pk=None):
        """Anula el comprobante emitiendo una Nota de Crédito C por el mismo importe (ver
        facturacion.services.anular_comprobante) -la Factura C original no se toca, sigue
        EMITIDO con su CAE válido para siempre; lo que cambia es que ahora tiene una Nota de
        Crédito asociada que la compensa."""
        comprobante = self.get_object()
        try:
            comprobante = anular_comprobante(comprobante)
        except FacturacionError as exc:
            raise DRFValidationError({'comprobante': str(exc)})
        return Response(ComprobanteVentaSerializer(comprobante).data)

    @action(detail=True, methods=['get'])
    def imprimir_nota_credito(self, request, pk=None):
        """Devuelve el PDF de la Nota de Crédito que anula este comprobante, ya generado al
        anular (ver facturacion.services._generar_pdf_nota_credito). Mismo criterio que
        `imprimir`: sólo sirve el archivo, no lo genera."""
        comprobante = self.get_object()
        nota_credito = comprobante.nota_credito
        if nota_credito is None or not hasattr(nota_credito, 'receiptpdf') or not nota_credito.receiptpdf.pdf_file:
            raise DRFValidationError({'comprobante': 'Todavía no se generó el PDF de la nota de crédito.'})
        return FileResponse(
            nota_credito.receiptpdf.pdf_file.open('rb'),
            content_type='application/pdf',
            filename=f'nota-credito-{nota_credito.formatted_number}.pdf',
        )
