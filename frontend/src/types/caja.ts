import type { MedioPagoCC } from './cuentacorriente'

/** Dos cajas por sucursal: "mostrador" (la de siempre, ventas/cobros, ciclo diario de apertura/
 * cierre/arqueo) y "caja_banco" (un segundo centro de fondos aparte, que no se cierra todos los
 * días — sólo junta lo que se le traspasa desde el mostrador, ver DEC-010/DEC-011). */
export type TipoCaja = 'mostrador' | 'caja_banco'

export interface Caja {
  id: number
  tipo: TipoCaja
  sucursal: number
  sucursal_nombre: string
  usuario: number
  usuario_username: string
  fecha_inicio: string
  fecha_fin: string | null
  caja_inicial: string
  caja_final: string
  /** Arqueo de caja (conteo físico) cargado al cerrar — null mientras sigue abierta. */
  arqueo: string | null
  saldo_actual: string
}

export interface Banco {
  id: number
  nombre: string
}
export type BancoInput = Omit<Banco, 'id'>

export interface TarjetaDeCredito {
  id: number
  nombre: string
  banco: string | null
}
export type TarjetaDeCreditoInput = Omit<TarjetaDeCredito, 'id'>

export interface PlanTarjetaDeCredito {
  id: number
  tarjeta: number
  tarjeta_nombre: string
  nombre_plan: string
  interes: string
  es_vale: boolean
}
export type PlanTarjetaDeCreditoInput = Omit<PlanTarjetaDeCredito, 'id' | 'tarjeta_nombre'>

export interface PagoEfectivoInput {
  importe: string
}

export interface PagoTarjetaInput {
  plan_tarjeta: number
  numero_tarjeta?: string
  importe: string
  numero_cupon?: string
  lote?: string
  observaciones?: string
}

export interface PagoCuentaCorrienteInput {
  importe: string
  observaciones?: string
}

export interface PagoTransferenciaInput {
  importe: string
  nombre?: string
  apellido?: string
  documento_identidad: string
  banco?: number | null
  observaciones?: string
}

export interface PagoQrInput {
  importe: string
  nombre?: string
  apellido?: string
  documento_identidad: string
  banco?: number | null
  observaciones?: string
}

export interface CobrarVentaInput {
  venta: number
  pagos_efectivo: PagoEfectivoInput[]
  pagos_tarjeta: PagoTarjetaInput[]
  pagos_cuenta_corriente: PagoCuentaCorrienteInput[]
  pagos_transferencia: PagoTransferenciaInput[]
  pagos_qr: PagoQrInput[]
}

export interface TipoIngreso {
  id: number
  descripcion: string
}
export type TipoIngresoInput = Omit<TipoIngreso, 'id'>

export interface TipoGasto {
  id: number
  descripcion: string
}
export type TipoGastoInput = Omit<TipoGasto, 'id'>

/** Campos comunes a los movimientos "simples" de caja (Sueldo/Adelanto/Ingreso/RetiroEfectivo/
 * Gasto) — `usuario_username`/`cerrado`/`fecha` los pone el servidor, ver caja/serializers.py. */
interface MovimientoCajaBase {
  id: number
  importe: string
  fecha: string
  usuario_username: string
  cerrado: boolean
}

export interface Sueldo extends MovimientoCajaBase {
  descripcion: string
  empleado: number | null
  empleado_nombre: string | null
}
export type SueldoInput = Pick<Sueldo, 'descripcion' | 'importe' | 'empleado'>

export interface Adelanto extends MovimientoCajaBase {
  descripcion: string
  empleado: number | null
  empleado_nombre: string | null
}
export type AdelantoInput = Pick<Adelanto, 'descripcion' | 'importe' | 'empleado'>

export interface Ingreso extends MovimientoCajaBase {
  concepto: string
  tipo_ingreso: number | null
  tipo_ingreso_descripcion: string | null
}
export type IngresoInput = Pick<Ingreso, 'concepto' | 'importe' | 'tipo_ingreso'>

export interface RetiroEfectivo extends MovimientoCajaBase {
  concepto: string
}
export type RetiroEfectivoInput = Pick<RetiroEfectivo, 'concepto' | 'importe'>

/** Body de `POST /api/v1/caja/traspasar/` -ver caja.services.traspasar_entre_cajas. */
export interface TraspasoCajaInput {
  tipo_origen: TipoCaja
  tipo_destino: TipoCaja
  importe: string
  observaciones?: string
}
export interface TraspasoCaja {
  retiro: RetiroEfectivo
  ingreso: Ingreso
}

export interface Gasto extends MovimientoCajaBase {
  concepto: string
  tipo_gasto: number | null
  tipo_gasto_descripcion: string | null
  medio_pago: MedioPagoCC
  // Datos del comprobante del proveedor, opcionales -ver caja.models.Gasto.
  alicuota_iva: string | null
  monto_iva: string | null
  numero_factura: string | null
}
// `medio_pago` es obligatorio en el modelo (ver caja.models.Gasto), pero acá se permite `null`
// -mismo criterio que `tipo_gasto`- para el estado "todavía no elegido" del formulario antes de
// enviarlo; la validación (ver GastosPage) exige que tenga un valor antes de poder guardar.
export type GastoInput = Omit<
  Pick<Gasto, 'concepto' | 'importe' | 'tipo_gasto' | 'medio_pago' | 'alicuota_iva' | 'monto_iva' | 'numero_factura'>,
  'medio_pago'
> & { medio_pago: MedioPagoCC | null }

export interface ConceptoImporte {
  concepto: string
  importe: string
}

export interface ResumenCierreCaja extends Caja {
  ingresos: ConceptoImporte[]
  total_ingresos: ConceptoImporte
  egresos: ConceptoImporte[]
  total_egresos: ConceptoImporte
  total_cuenta_corriente: ConceptoImporte
  total_transferencia: ConceptoImporte
  total_tarjeta: ConceptoImporte
  /** Mismo total de arriba, desglosado por plan (ej. "Tarjeta - Visa — 3 cuotas"). */
  tarjeta_por_plan: ConceptoImporte[]
  total_qr: ConceptoImporte
  /** Mismo total de arriba, desglosado por banco (ej. "QR - Mercado Pago"). */
  qr_por_banco: ConceptoImporte[]
  /** Monto calculado a partir de los movimientos (mismo valor que `caja_final` una vez cerrada;
   * mientras la caja sigue abierta, `caja_final` todavía no existe y este es el único monto
   * contra el que cotejar el arqueo — ver caja.api.CajaViewSet.previsualizar_cierre). */
  caja_final_calculado: string
}
