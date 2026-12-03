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

    class Meta:
        model = ComprobanteVenta
        fields = (
            'id',
            'venta',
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
