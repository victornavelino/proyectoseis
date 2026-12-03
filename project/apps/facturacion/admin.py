from django.contrib import admin, messages
from django.utils.html import format_html

from facturacion.exceptions import FacturacionError
from facturacion.models import ComprobanteVenta
from facturacion.services import anular_comprobante, generar_y_emitir_comprobante


@admin.register(ComprobanteVenta)
class ComprobanteVentaAdmin(admin.ModelAdmin):
    list_display = ('venta', 'estado', 'receipt', 'esta_anulado', 'fecha_actualizacion')
    list_filter = ('estado',)
    search_fields = ('venta__numero_ticket',)
    readonly_fields = (
        'venta', 'receipt', 'estado', 'mensaje_error', 'pdf', 'nota_credito',
        'mensaje_error_nota_credito', 'pdf_nota_credito', 'fecha_creacion', 'fecha_actualizacion',
    )
    list_per_page = 30
    actions = ['emitir_comprobantes', 'anular_comprobantes']

    @admin.display(description='PDF')
    def pdf(self, obj):
        receipt = obj.receipt
        if receipt is None or not hasattr(receipt, 'receiptpdf') or not receipt.receiptpdf.pdf_file:
            return '—'
        return format_html('<a href="{}" target="_blank">Descargar</a>', receipt.receiptpdf.pdf_file.url)

    @admin.display(description='PDF nota de crédito')
    def pdf_nota_credito(self, obj):
        nota_credito = obj.nota_credito
        if nota_credito is None or not hasattr(nota_credito, 'receiptpdf') or not nota_credito.receiptpdf.pdf_file:
            return '—'
        return format_html('<a href="{}" target="_blank">Descargar</a>', nota_credito.receiptpdf.pdf_file.url)

    @admin.action(description='Emitir (o reintentar) comprobante ARCA')
    def emitir_comprobantes(self, request, queryset):
        emitidos, errores = 0, 0
        for comprobante in queryset:
            try:
                resultado = generar_y_emitir_comprobante(comprobante.venta)
            except FacturacionError as exc:
                self.message_user(request, f'Venta #{comprobante.venta_id}: {exc}', level=messages.ERROR)
                continue
            if resultado.estado == ComprobanteVenta.EMITIDO:
                emitidos += 1
            else:
                errores += 1
                self.message_user(
                    request, f'Venta #{comprobante.venta_id}: {resultado.mensaje_error}', level=messages.WARNING,
                )
        if emitidos:
            self.message_user(request, f'Se emitieron {emitidos} comprobante(s).')
        if errores:
            self.message_user(request, f'{errores} comprobante(s) quedaron en error (revisá el detalle arriba).', level=messages.WARNING)

    @admin.action(description='Anular (Nota de Crédito ARCA)')
    def anular_comprobantes(self, request, queryset):
        anulados, errores = 0, 0
        for comprobante in queryset:
            try:
                resultado = anular_comprobante(comprobante)
            except FacturacionError as exc:
                self.message_user(request, f'Venta #{comprobante.venta_id}: {exc}', level=messages.ERROR)
                continue
            if resultado.esta_anulado:
                anulados += 1
            else:
                errores += 1
                self.message_user(
                    request, f'Venta #{comprobante.venta_id}: {resultado.mensaje_error_nota_credito}',
                    level=messages.WARNING,
                )
        if anulados:
            self.message_user(request, f'Se anularon {anulados} comprobante(s) con Nota de Crédito.')
        if errores:
            self.message_user(request, f'{errores} nota(s) de crédito quedaron en error (revisá el detalle arriba).', level=messages.WARNING)

    def has_add_permission(self, request):
        # Se crean sólo desde el service (generar_y_emitir_comprobante), nunca a mano.
        return False
