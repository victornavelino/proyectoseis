import { notifications } from '@mantine/notifications'
import { emitirComprobante, imprimirComprobante } from '../../api/facturacion'
import { mensajeDeError } from '../../api/client'
import type { ComprobanteVenta } from '../../types/venta'

/** Abre el PDF del comprobante -con el QR que exige ARCA- en una pestaña nueva, mismo patrón que
 * abrirTicketParaImprimir (ver ese archivo) pero para la factura electrónica. */
async function abrirPdfComprobante(comprobanteId: number): Promise<void> {
  const blob = await imprimirComprobante(comprobanteId)
  const url = URL.createObjectURL(blob)
  window.open(url, '_blank')
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

/** Emite (o reintenta) el comprobante fiscal de la venta y, si queda emitido con el PDF ya
 * listo, lo abre para imprimir. Devuelve el comprobante resultante (o null si falló la llamada)
 * para que la pantalla que llama pueda actualizar el estado de esa venta sin recargar todo. */
export async function facturarVenta(numeroTicket: number): Promise<ComprobanteVenta | null> {
  try {
    const comprobante = await emitirComprobante(numeroTicket)
    if (comprobante.estado === 'emitido') {
      if (comprobante.tiene_pdf) {
        await abrirPdfComprobante(comprobante.id)
      } else {
        notifications.show({
          title: 'Comprobante emitido',
          message: 'Se emitió ante ARCA, pero el PDF todavía no está listo. Probá reimprimir en un momento.',
          color: 'yellow',
        })
      }
    } else {
      notifications.show({
        title: 'No se pudo emitir el comprobante',
        message: comprobante.mensaje_error || 'ARCA rechazó la emisión.',
        color: 'red',
      })
    }
    return comprobante
  } catch (err) {
    notifications.show({ title: 'No se pudo facturar', message: mensajeDeError(err), color: 'red' })
    return null
  }
}

/** Reimprime el PDF de un comprobante ya emitido, sin volver a facturar. */
export async function reimprimirComprobante(comprobanteId: number): Promise<void> {
  try {
    await abrirPdfComprobante(comprobanteId)
  } catch (err) {
    notifications.show({ title: 'No se pudo abrir la factura', message: mensajeDeError(err), color: 'red' })
  }
}
