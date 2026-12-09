from rest_framework import serializers

from facturacion.models import ComprobanteVenta


class ComprobanteVentaSerializer(serializers.ModelSerializer):
    numero_formateado = serializers.CharField(source='receipt.formatted_number', read_only=True, default=None)
    cae = serializers.CharField(source='receipt.validation.cae', read_only=True, default=None)
    tiene_pdf = serializers.SerializerMethodField()
    anulado = serializers.BooleanField(source='esta_anulado', read_only=True)
    numero_nota_credito = serializers.CharField(source='nota_credito.formatted_number', read_only=True, default=None)
    cae_nota_credito = serializers.CharField(source='nota_credito.validation.cae', read_only=True, default=None)
    tiene_pdf_nota_credito = serializers.SerializerMethodField()
    # Resumen de la venta -evita que el frontend tenga que pedir cada Venta aparte sólo para
    # mostrar el listado de comprobantes (ticket/cliente/monto).
    numero_ticket = serializers.IntegerField(source='venta.numero_ticket', read_only=True)
    venta_fecha = serializers.DateTimeField(source='venta.fecha', read_only=True)
    venta_monto = serializers.DecimalField(source='venta.monto', max_digits=12, decimal_places=2, read_only=True)
    cliente_nombre = serializers.CharField(source='venta.cliente.persona.obtener_nombre_completo', read_only=True)

    class Meta:
        model = ComprobanteVenta
        fields = (
            'id',
            'venta',
            'numero_ticket',
            'venta_fecha',
            'venta_monto',
            'cliente_nombre',
            'estado',
            'mensaje_error',
            'numero_formateado',
            'cae',
            'tiene_pdf',
            'anulado',
            'numero_nota_credito',
            'cae_nota_credito',
            'tiene_pdf_nota_credito',
            'mensaje_error_nota_credito',
            'fecha_creacion',
            'fecha_actualizacion',
        )
        read_only_fields = fields

    def get_tiene_pdf(self, obj):
        # Un EMITIDO puede no tener PDF todavía si _generar_pdf falló (ver mensaje_error) -el
        # frontend usa esto para saber si mostrar "Descargar PDF" o no (ver
        # ComprobanteVentaViewSet.imprimir, que sirve el archivo acá referenciado).
        receipt = obj.receipt
        return bool(receipt and hasattr(receipt, 'receiptpdf') and receipt.receiptpdf.pdf_file)

    def get_tiene_pdf_nota_credito(self, obj):
        nota_credito = obj.nota_credito
        return bool(nota_credito and hasattr(nota_credito, 'receiptpdf') and nota_credito.receiptpdf.pdf_file)
