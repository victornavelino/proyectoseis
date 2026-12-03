from django.db import models


class ComprobanteVenta(models.Model):
    """Vínculo entre una Venta y el comprobante fiscal (factura electrónica ARCA) que le
    corresponde. No duplica datos de `afip.Receipt` -ahí vive el comprobante real: numeración,
    totales, CAE- esto sólo engancha ese Receipt con la Venta y lleva el estado de la emisión.

    La emisión no es automática al cobrar la venta (ver facturacion/services.py): si ARCA está
    caído no tiene que afectar el cobro, se reintenta después sobre este mismo registro.

    `estado` describe únicamente el resultado de la emisión ORIGINAL -una Factura C con CAE ya
    otorgado no se puede "deshacer" ni editar ante ARCA, así que sigue EMITIDO para siempre,
    tenga o no una Nota de Crédito después. Que el comprobante esté anulado o no es un eje
    aparte: lo dice `nota_credito_id` (no nulo = se emitió una Nota de Crédito C que lo
    compensa), no un cuarto valor de `estado`.
    """

    PENDIENTE = 'pendiente'
    EMITIDO = 'emitido'
    ERROR = 'error'

    ESTADOS = (
        (PENDIENTE, 'Pendiente'),
        (EMITIDO, 'Emitido'),
        (ERROR, 'Error'),
    )

    venta = models.OneToOneField(
        'venta.Venta', on_delete=models.PROTECT, related_name='comprobante', verbose_name='Venta',
    )
    receipt = models.OneToOneField(
        'afip.Receipt', on_delete=models.PROTECT, null=True, blank=True,
        related_name='comprobante_venta', verbose_name='Comprobante ARCA',
    )
    estado = models.CharField(max_length=10, choices=ESTADOS, default=PENDIENTE, verbose_name='Estado')
    mensaje_error = models.TextField(blank=True, verbose_name='Mensaje de error')
    nota_credito = models.OneToOneField(
        'afip.Receipt', on_delete=models.PROTECT, null=True, blank=True,
        related_name='+', verbose_name='Nota de crédito ARCA',
    )
    mensaje_error_nota_credito = models.TextField(blank=True, verbose_name='Mensaje de error (nota de crédito)')
    fecha_creacion = models.DateTimeField(auto_now_add=True, verbose_name='Fecha de creación')
    fecha_actualizacion = models.DateTimeField(auto_now=True, verbose_name='Última actualización')

    class Meta:
        verbose_name = 'Comprobante de venta'
        verbose_name_plural = 'Comprobantes de venta'
        ordering = ['-id']

    def __str__(self):
        if self.receipt_id and self.receipt.receipt_number:
            return f'{self.receipt} (venta #{self.venta_id})'
        return f'Comprobante de venta #{self.venta_id} ({self.get_estado_display()})'

    @property
    def esta_anulado(self):
        """True si ya tiene una Nota de Crédito C validada por ARCA (no alcanza con que exista
        el registro local: una Nota de Crédito creada pero que todavía no consiguió CAE -ver
        facturacion.services.anular_comprobante- no anula nada de verdad todavía)."""
        return bool(self.nota_credito_id and self.nota_credito.is_validated)
