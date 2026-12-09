import { useEffect, useState } from 'react'
import { ActionIcon, Badge, Button, Container, Group, Modal, Paper, Select, Table, Text, Title } from '@mantine/core'
import { notifications } from '@mantine/notifications'
import { IconBan, IconFileInvoice, IconReceiptRefund, IconRefresh } from '@tabler/icons-react'
import {
  COMPROBANTES_POR_PAGINA,
  anularComprobante,
  imprimirComprobante,
  imprimirNotaCredito,
  listarComprobantes,
} from '../../api/facturacion'
import { mensajeDeError } from '../../api/client'
import { useAuth } from '../../auth/AuthContext'
import EstadoVacio from '../../components/EstadoVacio'
import Paginador from '../../components/Paginador'
import type { ComprobanteVentaDetalle } from '../../types/venta'
import { formatearMonto } from '../ventas/dinero'
import { facturarVenta } from '../ventas/facturarVenta'

const ESTADOS = [
  { value: '', label: 'Todos los estados' },
  { value: 'pendiente', label: 'Pendiente' },
  { value: 'emitido', label: 'Emitido' },
  { value: 'error', label: 'Error' },
]

function badgeEstado(comprobante: ComprobanteVentaDetalle) {
  if (comprobante.anulado) return <Badge color="gray">Anulado (N. Créd.)</Badge>
  if (comprobante.estado === 'emitido') return <Badge color="green">Emitido</Badge>
  if (comprobante.estado === 'error') return <Badge color="red">Error</Badge>
  return <Badge color="orange">Pendiente</Badge>
}

async function abrirPdf(fetcher: () => Promise<Blob>) {
  const blob = await fetcher()
  const url = URL.createObjectURL(blob)
  window.open(url, '_blank')
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

export default function FacturacionListPage() {
  const { tienePermiso } = useAuth()
  const puedeEmitir = tienePermiso('facturacion.add_comprobanteventa')
  const puedeAnular = tienePermiso('facturacion.delete_comprobanteventa')

  const [comprobantes, setComprobantes] = useState<ComprobanteVentaDetalle[]>([])
  const [total, setTotal] = useState(0)
  const [pagina, setPagina] = useState(1)
  const [estado, setEstado] = useState<string | null>('')
  const [cargando, setCargando] = useState(true)
  const [recarga, setRecarga] = useState(0)
  const [procesando, setProcesando] = useState<number | null>(null)
  const [comprobanteAAnular, setComprobanteAAnular] = useState<ComprobanteVentaDetalle | null>(null)
  const [anulando, setAnulando] = useState(false)

  useEffect(() => {
    setPagina(1)
  }, [estado])

  useEffect(() => {
    setCargando(true)
    listarComprobantes({ estado: estado || undefined, pagina })
      .then((r) => {
        setComprobantes(r.results)
        setTotal(r.count)
      })
      .catch((err: unknown) => notifications.show({ title: 'Error', message: mensajeDeError(err), color: 'red' }))
      .finally(() => setCargando(false))
  }, [estado, pagina, recarga])

  const verFactura = async (comprobante: ComprobanteVentaDetalle) => {
    try {
      await abrirPdf(() => imprimirComprobante(comprobante.id))
    } catch (err) {
      notifications.show({ title: 'No se pudo abrir la factura', message: mensajeDeError(err), color: 'red' })
    }
  }

  const verNotaCredito = async (comprobante: ComprobanteVentaDetalle) => {
    try {
      await abrirPdf(() => imprimirNotaCredito(comprobante.id))
    } catch (err) {
      notifications.show({ title: 'No se pudo abrir la nota de crédito', message: mensajeDeError(err), color: 'red' })
    }
  }

  const reintentarEmision = async (comprobante: ComprobanteVentaDetalle) => {
    setProcesando(comprobante.id)
    await facturarVenta(comprobante.numero_ticket)
    setProcesando(null)
    setRecarga((n) => n + 1)
  }

  const confirmarAnulacion = async () => {
    if (!comprobanteAAnular) return
    setAnulando(true)
    try {
      const resultado = await anularComprobante(comprobanteAAnular.id)
      if (resultado.anulado) {
        notifications.show({
          message: `Comprobante ${resultado.numero_formateado} anulado con Nota de Crédito ${resultado.numero_nota_credito}.`,
          color: 'green',
        })
      } else {
        notifications.show({
          title: 'No se pudo anular',
          message: resultado.mensaje_error_nota_credito || 'ARCA rechazó la nota de crédito.',
          color: 'red',
        })
      }
      setComprobanteAAnular(null)
      setRecarga((n) => n + 1)
    } catch (err) {
      notifications.show({ title: 'No se pudo anular', message: mensajeDeError(err), color: 'red' })
    } finally {
      setAnulando(false)
    }
  }

  return (
    <Container size="lg" py="md">
      <Group justify="space-between" mb="md">
        <div>
          <Title order={2}>Facturación</Title>
          <Text c="dimmed" size="sm">
            Comprobantes fiscales ARCA emitidos por venta
          </Text>
        </div>
      </Group>

      <Paper withBorder p="md" mb="md">
        <Select
          label="Estado"
          data={ESTADOS}
          value={estado}
          onChange={setEstado}
          allowDeselect={false}
          w={220}
        />
      </Paper>

      <Paper withBorder p="md">
        <Text size="sm" c="dimmed" mb="sm">
          {total} registro{total === 1 ? '' : 's'}
        </Text>

        <Table striped highlightOnHover verticalSpacing="sm">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Ticket</Table.Th>
              <Table.Th>Fecha</Table.Th>
              <Table.Th>Cliente</Table.Th>
              <Table.Th>Monto</Table.Th>
              <Table.Th>Comprobante</Table.Th>
              <Table.Th>Estado</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {comprobantes.map((comprobante) => (
              <Table.Tr key={comprobante.id}>
                <Table.Td>#{comprobante.numero_ticket}</Table.Td>
                <Table.Td>{new Date(comprobante.venta_fecha).toLocaleString('es-AR')}</Table.Td>
                <Table.Td>{comprobante.cliente_nombre}</Table.Td>
                <Table.Td>{formatearMonto(comprobante.venta_monto)}</Table.Td>
                <Table.Td>
                  {comprobante.numero_formateado ?? <Text c="dimmed">—</Text>}
                  {comprobante.estado === 'error' && (
                    <Text size="xs" c="red">
                      {comprobante.mensaje_error}
                    </Text>
                  )}
                  {comprobante.mensaje_error_nota_credito && !comprobante.anulado && (
                    <Text size="xs" c="red">
                      Nota de crédito: {comprobante.mensaje_error_nota_credito}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>{badgeEstado(comprobante)}</Table.Td>
                <Table.Td>
                  <Group gap="xs" wrap="nowrap">
                    {comprobante.estado === 'emitido' && comprobante.tiene_pdf && (
                      <ActionIcon
                        color="green"
                        variant="subtle"
                        aria-label="Ver factura"
                        title="Ver factura"
                        onClick={() => void verFactura(comprobante)}
                      >
                        <IconFileInvoice size={16} />
                      </ActionIcon>
                    )}
                    {comprobante.estado === 'error' && puedeEmitir && (
                      <ActionIcon
                        color="blue"
                        variant="subtle"
                        aria-label="Reintentar emisión"
                        title="Reintentar emisión"
                        loading={procesando === comprobante.id}
                        onClick={() => void reintentarEmision(comprobante)}
                      >
                        <IconRefresh size={16} />
                      </ActionIcon>
                    )}
                    {comprobante.anulado && comprobante.tiene_pdf_nota_credito && (
                      <ActionIcon
                        color="gray"
                        variant="subtle"
                        aria-label="Ver nota de crédito"
                        title="Ver nota de crédito"
                        onClick={() => void verNotaCredito(comprobante)}
                      >
                        <IconReceiptRefund size={16} />
                      </ActionIcon>
                    )}
                    {comprobante.estado === 'emitido' && !comprobante.anulado && puedeAnular && (
                      <ActionIcon
                        color="red"
                        variant="subtle"
                        aria-label="Anular (Nota de Crédito)"
                        title={comprobante.mensaje_error_nota_credito ? 'Reintentar anulación' : 'Anular (Nota de Crédito)'}
                        onClick={() => setComprobanteAAnular(comprobante)}
                      >
                        <IconBan size={16} />
                      </ActionIcon>
                    )}
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>

        {!cargando && comprobantes.length === 0 && (
          <EstadoVacio
            titulo="Sin comprobantes"
            descripcion="Todavía no se facturó ninguna venta con este filtro."
          />
        )}

        {total > COMPROBANTES_POR_PAGINA && (
          <Paginador pagina={pagina} porPagina={COMPROBANTES_POR_PAGINA} total={total} onCambiarPagina={setPagina} />
        )}
      </Paper>

      <Modal opened={!!comprobanteAAnular} onClose={() => setComprobanteAAnular(null)} title="Anular comprobante" centered>
        <Text size="sm">
          ¿Confirmás anular el comprobante {comprobanteAAnular?.numero_formateado} (venta #
          {comprobanteAAnular?.numero_ticket}) por {comprobanteAAnular && formatearMonto(comprobanteAAnular.venta_monto)}?
          Se emite una Nota de Crédito C por el mismo importe ante ARCA — la factura original no se borra ni se
          modifica, queda compensada. Esta acción no se puede deshacer.
        </Text>
        <Group justify="flex-end" mt="lg">
          <Button variant="default" onClick={() => setComprobanteAAnular(null)} disabled={anulando}>
            Cancelar
          </Button>
          <Button color="red" onClick={() => void confirmarAnulacion()} loading={anulando}>
            Anular comprobante
          </Button>
        </Group>
      </Modal>
    </Container>
  )
}
