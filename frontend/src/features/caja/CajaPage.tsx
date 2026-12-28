import { useEffect, useState } from 'react'
import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  Container,
  Divider,
  Group,
  Modal,
  NumberInput,
  Paper,
  SegmentedControl,
  Table,
  Text,
  Title,
} from '@mantine/core'
import { notifications } from '@mantine/notifications'
import { IconEye, IconPrinter } from '@tabler/icons-react'
import {
  CAJAS_POR_PAGINA,
  abrirCaja,
  cajaAbiertaActual,
  cerrarCaja,
  listarCajas,
  obtenerResumenCaja,
  previsualizarCierre,
  traspasarCaja,
} from '../../api/caja'
import { mensajeDeError } from '../../api/client'
import { listarVentas } from '../../api/venta'
import { useAuth } from '../../auth/AuthContext'
import EstadoVacio from '../../components/EstadoVacio'
import Paginador from '../../components/Paginador'
import type { Caja, ResumenCierreCaja, TipoCaja } from '../../types/caja'
import { formatearMonto } from '../ventas/dinero'
import { abrirResumenCajaParaImprimir } from './imprimirTicketCaja'

// Ver DEC-010/DEC-011: dos cajas por sucursal, mostrador (la de siempre) y Caja Banco (segundo
// centro de fondos, no se cierra todos los días). `otroTipo` resuelve el destino/origen
// implícito del traspaso: siempre entre estas dos, nunca hace falta elegirlo aparte.
const ETIQUETAS_TIPO_CAJA: Record<TipoCaja, string> = { mostrador: 'Mostrador', caja_banco: 'Caja Banco' }
// Versión corta, sólo para el botón/modal de traspaso ("Mover Saldo a Banco", no "...a Caja Banco").
const ETIQUETAS_TIPO_CAJA_CORTA: Record<TipoCaja, string> = { mostrador: 'Mostrador', caja_banco: 'Banco' }
const otroTipo = (tipo: TipoCaja): TipoCaja => (tipo === 'mostrador' ? 'caja_banco' : 'mostrador')

export default function CajaPage() {
  const { perfil, tienePermiso } = useAuth()
  const puedeAbrir = tienePermiso('caja.add_caja')
  const puedeCerrar = tienePermiso('caja.change_caja')
  const [tipoSeleccionado, setTipoSeleccionado] = useState<TipoCaja>('mostrador')
  const [cajaAbierta, setCajaAbierta] = useState<Caja | null>(null)
  const [historial, setHistorial] = useState<Caja[]>([])
  const [paginaHistorial, setPaginaHistorial] = useState(1)
  const [totalHistorial, setTotalHistorial] = useState(0)
  const [cargando, setCargando] = useState(true)
  const [procesando, setProcesando] = useState(false)
  const [resumen, setResumen] = useState<ResumenCierreCaja | null>(null)
  // Sólo se completa mientras `resumen` es una previsualización (fecha_fin todavía null) — el
  // arqueo de caja (conteo físico) que el cajero carga a mano antes de confirmar el cierre.
  const [arqueo, setArqueo] = useState<number | ''>('')
  // Mismo chequeo que hace cerrar_caja() en el backend (no se puede cerrar con ventas sin
  // cobrar) — se muestra de entrada acá para que el cajero lo sepa antes de intentar cerrar, en
  // vez de enterarse recién con el error al apretar el botón. Sólo aplica al mostrador (la Caja
  // Banco nunca se liga a ventas, ver caja.services.cerrar_caja).
  const [ventasSinCobrar, setVentasSinCobrar] = useState(0)
  const [traspasoAbierto, setTraspasoAbierto] = useState(false)
  const [montoTraspaso, setMontoTraspaso] = useState<number | ''>('')

  const cargar = () => {
    if (!perfil?.sucursal) return
    setCargando(true)
    Promise.all([
      cajaAbiertaActual(perfil.sucursal, tipoSeleccionado),
      listarCajas({ sucursal: perfil.sucursal, pagina: paginaHistorial, tipo: tipoSeleccionado }),
      listarVentas({ sucursal: perfil.sucursal, cobrada: false, anulado: false, pagina: 1 }),
    ])
      .then(([abierta, todas, pendientes]) => {
        setCajaAbierta(abierta.results[0] ?? null)
        setHistorial(todas.results)
        setTotalHistorial(todas.count)
        setVentasSinCobrar(tipoSeleccionado === 'mostrador' ? pendientes.count : 0)
      })
      .catch((err: unknown) => notifications.show({ title: 'Error', message: mensajeDeError(err), color: 'red' }))
      .finally(() => setCargando(false))
  }

  useEffect(cargar, [perfil?.sucursal, tipoSeleccionado, paginaHistorial])

  const handleCambiarTipo = (valor: string) => {
    setPaginaHistorial(1)
    setTipoSeleccionado(valor as TipoCaja)
  }

  const handleAbrir = async () => {
    setProcesando(true)
    try {
      await abrirCaja(tipoSeleccionado)
      notifications.show({ message: 'Caja abierta.', color: 'green' })
      cargar()
    } catch (err) {
      const detalle = mensajeDeError(err)
      notifications.show({ title: 'No se pudo abrir la caja', message: detalle, color: 'red' })
    } finally {
      setProcesando(false)
    }
  }

  const handleTraspasar = async () => {
    if (montoTraspaso === '') return
    setProcesando(true)
    try {
      await traspasarCaja({
        tipo_origen: tipoSeleccionado,
        tipo_destino: otroTipo(tipoSeleccionado),
        importe: String(montoTraspaso),
      })
      notifications.show({ message: 'Traspaso realizado.', color: 'green' })
      setTraspasoAbierto(false)
      setMontoTraspaso('')
      cargar()
    } catch (err) {
      const detalle = mensajeDeError(err)
      notifications.show({ title: 'No se pudo traspasar', message: detalle, color: 'red' })
    } finally {
      setProcesando(false)
    }
  }

  // Abre el diálogo "Resumen de cierre" en modo previsualización (todavía no cierra la caja):
  // ahí el cajero carga el arqueo de caja y sólo si alcanza confirma el cierre real.
  const handleAbrirCierre = async () => {
    if (!cajaAbierta) return
    setProcesando(true)
    try {
      const r = await previsualizarCierre(cajaAbierta.id)
      setResumen(r)
      setArqueo('')
    } catch (err) {
      const detalle = mensajeDeError(err)
      notifications.show({ title: 'No se pudo previsualizar el cierre', message: detalle, color: 'red' })
    } finally {
      setProcesando(false)
    }
  }

  // Confirma el cierre real (con el arqueo cargado) y, recién ahí, genera el PDF del resumen.
  const handleConfirmarCierre = async () => {
    if (!resumen || arqueo === '') return
    setProcesando(true)
    try {
      const cerrada = await cerrarCaja(resumen.id, String(arqueo))
      notifications.show({ message: 'Caja cerrada.', color: 'green' })
      cargar()
      await abrirResumenCajaParaImprimir(cerrada.id)
      setResumen(null)
    } catch (err) {
      const detalle = mensajeDeError(err)
      notifications.show({ title: 'No se pudo cerrar la caja', message: detalle, color: 'red' })
    } finally {
      setProcesando(false)
    }
  }

  // Reabre el mismo diálogo "Resumen de cierre" para una caja ya cerrada del historial — antes
  // el ícono de la fila abría directo el PDF (imprimirCaja); ahora primero se ve el resumen acá
  // (formato más ordenado) y de ahí, si hace falta, se imprime (ver botón dentro del Modal).
  const handleVerResumen = async (id: number) => {
    try {
      const r = await obtenerResumenCaja(id)
      setResumen(r)
    } catch (err) {
      const detalle = mensajeDeError(err)
      notifications.show({ title: 'No se pudo obtener el resumen', message: detalle, color: 'red' })
    }
  }

  if (!perfil?.sucursal) {
    return (
      <Container size="md" py="md">
        <Alert color="yellow">Tu usuario no tiene una sucursal asignada — no se puede operar la caja.</Alert>
      </Container>
    )
  }

  return (
    <Container size="md" py="md">
      <Title order={2}>Caja</Title>
      <Text c="dimmed" size="sm" mb="md">
        {perfil.sucursal_nombre}
      </Text>

      <SegmentedControl
        mb="lg"
        value={tipoSeleccionado}
        onChange={handleCambiarTipo}
        data={[
          { label: ETIQUETAS_TIPO_CAJA.mostrador, value: 'mostrador' },
          { label: ETIQUETAS_TIPO_CAJA.caja_banco, value: 'caja_banco' },
        ]}
      />

      {!cargando && cajaAbierta && ventasSinCobrar > 0 && (
        <Alert color="yellow" mb="lg" title="Hay ventas sin cobrar">
          Hay {ventasSinCobrar} venta{ventasSinCobrar === 1 ? '' : 's'} sin cobrar en esta sucursal — hay que
          cobrarla{ventasSinCobrar === 1 ? '' : 's'} antes de poder cerrar la caja.
        </Alert>
      )}

      <Paper withBorder p="lg" mb="lg">
        {cargando ? (
          <Text>Cargando…</Text>
        ) : cajaAbierta ? (
          <Group justify="space-between" align="flex-end">
            <div>
              <Badge color="green" variant="light" mb={6}>
                Caja abierta
              </Badge>
              <Text size="sm" c="dimmed">
                Desde {new Date(cajaAbierta.fecha_inicio).toLocaleString('es-AR')}
              </Text>
              <Text size="sm" c="dimmed" mt={4}>
                Saldo actual
              </Text>
              <Text fz={32} fw={800}>
                {formatearMonto(cajaAbierta.saldo_actual)}
              </Text>
            </div>
            <Group>
              {puedeAbrir && (
                <Button
                  size="lg"
                  variant="default"
                  loading={procesando}
                  onClick={() => setTraspasoAbierto(true)}
                >
                  Mover Saldo a {ETIQUETAS_TIPO_CAJA_CORTA[otroTipo(tipoSeleccionado)]}
                </Button>
              )}
              {puedeCerrar && (
                <Button size="lg" color="red" loading={procesando} onClick={() => void handleAbrirCierre()}>
                  Cerrar caja
                </Button>
              )}
            </Group>
          </Group>
        ) : (
          <Group justify="space-between" align="center">
            <Text>No hay una caja {ETIQUETAS_TIPO_CAJA[tipoSeleccionado]} abierta en esta sucursal.</Text>
            {puedeAbrir && (
              <Button size="lg" color="red" loading={procesando} onClick={() => void handleAbrir()}>
                Abrir caja
              </Button>
            )}
          </Group>
        )}
      </Paper>

      <Paper withBorder p={0}>
        <Text size="sm" c="dimmed" p="md" pb={0}>
          Historial
        </Text>
        <Table striped verticalSpacing="sm">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Apertura</Table.Th>
              <Table.Th>Cierre</Table.Th>
              <Table.Th>Caja inicial</Table.Th>
              <Table.Th>Caja final</Table.Th>
              <Table.Th>Usuario</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {historial.map((c) => (
              <Table.Tr key={c.id}>
                <Table.Td>{new Date(c.fecha_inicio).toLocaleString('es-AR')}</Table.Td>
                <Table.Td>{c.fecha_fin ? new Date(c.fecha_fin).toLocaleString('es-AR') : '—'}</Table.Td>
                <Table.Td>{formatearMonto(c.caja_inicial)}</Table.Td>
                <Table.Td>{c.fecha_fin ? formatearMonto(c.caja_final) : '—'}</Table.Td>
                <Table.Td>{c.usuario_username}</Table.Td>
                <Table.Td>
                  {c.fecha_fin && (
                    <ActionIcon
                      variant="subtle"
                      aria-label="Ver resumen de cierre"
                      onClick={() => void handleVerResumen(c.id)}
                    >
                      <IconEye size={16} />
                    </ActionIcon>
                  )}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
        {!cargando && historial.length === 0 && (
          <div style={{ padding: 'var(--mantine-spacing-md)' }}>
            <EstadoVacio titulo="Sin cajas todavía" />
          </div>
        )}
        {totalHistorial > CAJAS_POR_PAGINA && (
          <div style={{ padding: 'var(--mantine-spacing-md)' }}>
            <Paginador
              pagina={paginaHistorial}
              porPagina={CAJAS_POR_PAGINA}
              total={totalHistorial}
              onCambiarPagina={setPaginaHistorial}
            />
          </div>
        )}
      </Paper>

      <Modal
        opened={!!resumen}
        onClose={() => setResumen(null)}
        title="Resumen de cierre"
        size="md"
        closeOnClickOutside={!procesando}
        withCloseButton={!procesando}
      >
        {resumen && (
          <>
            <Text size="sm" c="dimmed">
              {resumen.sucursal_nombre} · {resumen.fecha_fin ? new Date(resumen.fecha_fin).toLocaleString('es-AR') : '—'}
            </Text>

            <Group align="flex-end" mt={4} mb="md">
              <div>
                <Text size="sm" c="dimmed">
                  Monto calculado
                </Text>
                <Text fz={28} fw={800}>
                  {formatearMonto(resumen.caja_final_calculado)}
                </Text>
              </div>
              {resumen.fecha_fin ? (
                <div>
                  <Text size="sm" c="dimmed">
                    Arqueo de caja
                  </Text>
                  <Text fz={28} fw={800}>
                    {resumen.arqueo ? formatearMonto(resumen.arqueo) : '—'}
                  </Text>
                </div>
              ) : (
                <NumberInput
                  label="Arqueo de caja"
                  description="Total real contado en caja"
                  placeholder="0,00"
                  min={0}
                  decimalScale={2}
                  value={arqueo}
                  onChange={(v) => setArqueo(typeof v === 'number' ? v : '')}
                  disabled={procesando}
                  error={arqueo !== '' && Number(arqueo) < Number(resumen.caja_final_calculado) ? 'Falta efectivo' : null}
                  style={{ flex: 1 }}
                />
              )}
            </Group>

            <Group justify="space-between">
              <Text size="sm" c="dimmed">
                Saldo inicial Caja
              </Text>
              <Text size="sm" c="dimmed">
                {formatearMonto(resumen.caja_inicial)}
              </Text>
            </Group>

            <Divider my="sm" label="Ingresos" labelPosition="center" />
            {resumen.ingresos.map((i) => (
              <Group justify="space-between" key={i.concepto}>
                <Text size="sm" c="dimmed">
                  {i.concepto}
                </Text>
                <Text size="sm" c="green.8">
                  {formatearMonto(i.importe)}
                </Text>
              </Group>
            ))}
            <Group justify="space-between" fw={600} mt={4}>
              <Text size="sm">{resumen.total_ingresos.concepto}</Text>
              <Text size="sm" c="green.8">
                {formatearMonto(resumen.total_ingresos.importe)}
              </Text>
            </Group>

            <Divider my="sm" label="Egresos" labelPosition="center" />
            {resumen.egresos.map((e) => (
              <Group justify="space-between" key={e.concepto}>
                <Text size="sm" c="dimmed">
                  {e.concepto}
                </Text>
                <Text size="sm" c="red.8">
                  {formatearMonto(e.importe)}
                </Text>
              </Group>
            ))}
            <Group justify="space-between" fw={600} mt={4}>
              <Text size="sm">{resumen.total_egresos.concepto}</Text>
              <Text size="sm" c="red.8">
                {formatearMonto(resumen.total_egresos.importe)}
              </Text>
            </Group>

            <Divider my="sm" />
            <Group justify="space-between" fw={600}>
              <Text size="sm">{resumen.total_cuenta_corriente.concepto}</Text>
              <Text size="sm">{formatearMonto(resumen.total_cuenta_corriente.importe)}</Text>
            </Group>
            <Group justify="space-between" fw={600}>
              <Text size="sm">{resumen.total_transferencia.concepto}</Text>
              <Text size="sm">{formatearMonto(resumen.total_transferencia.importe)}</Text>
            </Group>
            {resumen.tarjeta_por_plan.map((fila) => (
              <Group justify="space-between" key={fila.concepto}>
                <Text size="sm" c="dimmed">
                  {fila.concepto}
                </Text>
                <Text size="sm" c="dimmed">
                  {formatearMonto(fila.importe)}
                </Text>
              </Group>
            ))}
            <Group justify="space-between" fw={600}>
              <Text size="sm">{resumen.total_tarjeta.concepto}</Text>
              <Text size="sm">{formatearMonto(resumen.total_tarjeta.importe)}</Text>
            </Group>
            {resumen.qr_por_banco.map((fila) => (
              <Group justify="space-between" key={fila.concepto}>
                <Text size="sm" c="dimmed">
                  {fila.concepto}
                </Text>
                <Text size="sm" c="dimmed">
                  {formatearMonto(fila.importe)}
                </Text>
              </Group>
            ))}
            <Group justify="space-between" fw={600}>
              <Text size="sm">{resumen.total_qr.concepto}</Text>
              <Text size="sm">{formatearMonto(resumen.total_qr.importe)}</Text>
            </Group>

            <Group justify="flex-end" mt="lg">
              {resumen.fecha_fin ? (
                <>
                  <Button variant="default" onClick={() => setResumen(null)}>
                    Cerrar
                  </Button>
                  <Button
                    color="red"
                    leftSection={<IconPrinter size={16} />}
                    onClick={() => void abrirResumenCajaParaImprimir(resumen.id)}
                  >
                    Imprimir
                  </Button>
                </>
              ) : (
                <>
                  <Button variant="default" onClick={() => setResumen(null)} disabled={procesando}>
                    Cancelar
                  </Button>
                  <Button
                    color="red"
                    loading={procesando}
                    disabled={arqueo === '' || Number(arqueo) < Number(resumen.caja_final_calculado)}
                    onClick={() => void handleConfirmarCierre()}
                  >
                    Cerrar
                  </Button>
                </>
              )}
            </Group>
          </>
        )}
      </Modal>

      <Modal
        opened={traspasoAbierto}
        onClose={() => setTraspasoAbierto(false)}
        title={`Mover Saldo a ${ETIQUETAS_TIPO_CAJA_CORTA[otroTipo(tipoSeleccionado)]}`}
        closeOnClickOutside={!procesando}
        withCloseButton={!procesando}
      >
        <Text size="sm" c="dimmed" mb="md">
          Mueve el importe de {ETIQUETAS_TIPO_CAJA[tipoSeleccionado]} a {ETIQUETAS_TIPO_CAJA[otroTipo(tipoSeleccionado)]}.
        </Text>
        <NumberInput
          label="Importe"
          placeholder="0,00"
          min={0}
          decimalScale={2}
          value={montoTraspaso}
          onChange={(v) => setMontoTraspaso(typeof v === 'number' ? v : '')}
          disabled={procesando}
          autoFocus
        />
        <Group justify="flex-end" mt="lg">
          <Button variant="default" onClick={() => setTraspasoAbierto(false)} disabled={procesando}>
            Cancelar
          </Button>
          <Button
            color="red"
            loading={procesando}
            disabled={montoTraspaso === '' || montoTraspaso <= 0}
            onClick={() => void handleTraspasar()}
          >
            Traspasar
          </Button>
        </Group>
      </Modal>
    </Container>
  )
}
