import { apiFetch, apiFetchBlob } from './client'
import type { PaginatedResponse } from '../types/api'
import type { ComprobanteVenta, ComprobanteVentaDetalle } from '../types/venta'

const POR_PAGINA = 10

export { POR_PAGINA as COMPROBANTES_POR_PAGINA }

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

/** Listado paginado de comprobantes -para la pantalla de Facturación (ver
 * facturacion.api.ComprobanteVentaViewSet; viene ordenado del más nuevo al más viejo). */
export function listarComprobantes(params: { estado?: string; pagina?: number } = {}) {
  const { pagina, ...resto } = params
  return apiFetch<PaginatedResponse<ComprobanteVentaDetalle>>('api/v1/comprobanteventa/', {
    params: { page_size: POR_PAGINA, page: pagina ?? 1, ...resto },
  })
}

/** Anula un comprobante ya EMITIDO emitiendo una Nota de Crédito C por el mismo importe (ver
 * facturacion.api.ComprobanteVentaViewSet.anular; requiere facturacion.delete_comprobanteventa).
 * La Factura C original no se toca -sigue EMITIDO, con su CAE válido para siempre. */
export function anularComprobante(comprobanteId: number) {
  return apiFetch<ComprobanteVentaDetalle>(`api/v1/comprobanteventa/${comprobanteId}/anular/`, { method: 'POST' })
}

/** PDF de la Nota de Crédito que anula un comprobante, ya generado al anular (ver
 * facturacion.api.ComprobanteVentaViewSet.imprimir_nota_credito). Sólo lo sirve, no lo genera. */
export function imprimirNotaCredito(comprobanteId: number) {
  return apiFetchBlob(`api/v1/comprobanteventa/${comprobanteId}/imprimir_nota_credito/`)
}
