import { apiFetch, apiFetchBlob } from './client'
import type { ComprobanteVenta } from '../types/venta'

/** Emite (o reintenta, si el intento anterior quedó en error) el comprobante fiscal ARCA de una
 * venta cobrada (ver facturacion.api.ComprobanteVentaViewSet.emitir en el backend). Rechaza si
 * la venta ya tiene un comprobante EMITIDO -eso es un error del llamador, no se vuelve a intentar. */
export function emitirComprobante(venta: number) {
  return apiFetch<ComprobanteVenta>('api/v1/comprobanteventa/emitir/', { method: 'POST', body: { venta } })
}

/** PDF del comprobante -con el código QR que exige ARCA-, ya generado al emitir (ver
 * facturacion.api.ComprobanteVentaViewSet.imprimir). Sólo lo sirve, no lo genera. */
export function imprimirComprobante(comprobanteId: number) {
  return apiFetchBlob(`api/v1/comprobanteventa/${comprobanteId}/imprimir/`)
}
