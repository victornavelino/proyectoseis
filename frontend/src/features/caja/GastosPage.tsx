import { useEffect, useState } from 'react'
import { ActionIcon, Badge, Button, Group, Modal, NumberInput, Select, TextInput } from '@mantine/core'
import { useForm } from '@mantine/form'
import { notifications } from '@mantine/notifications'
import { IconEdit, IconTrash } from '@tabler/icons-react'
import { actualizarGasto, crearGasto, eliminarGasto, listarGastos, listarTodosLosTiposGasto } from '../../api/caja'
import { mensajeDeError } from '../../api/client'
import { useAuth } from '../../auth/AuthContext'
import ListaCrud from '../../components/ListaCrud'
import type { Gasto, GastoInput, TipoGasto } from '../../types/caja'
import type { MedioPagoCC } from '../../types/cuentacorriente'
import { formatearMonto } from '../ventas/dinero'
import { MEDIOS_PAGO_INFO } from '../ventas/mediosPago'

// Mismas 4 opciones/etiquetas que CuentaCorrienteDetalleModal (no aplica "cuenta corriente": un
// gasto no se paga contra la cuenta corriente de un cliente).
const OPCIONES_MEDIO_PAGO: { value: MedioPagoCC; label: string }[] = [
  { value: 'efectivo', label: MEDIOS_PAGO_INFO.efectivo.etiqueta },
  { value: 'transferencia', label: MEDIOS_PAGO_INFO.transferencia.etiqueta },
  { value: 'qr', label: MEDIOS_PAGO_INFO.qr.etiqueta },
  { value: 'tarjeta', label: MEDIOS_PAGO_INFO.tarjeta.etiqueta },
]

const VACIO: GastoInput = {
  concepto: '', importe: '', tipo_gasto: null, medio_pago: null,
  alicuota_iva: null, monto_iva: null, numero_factura: null,
}

function GastoFormModal({
  opened,
  onClose,
  onGuardado,
  gasto,
  tiposGasto,
}: {
  opened: boolean
  onClose: () => void
  onGuardado: () => void
  gasto: Gasto | null
  tiposGasto: TipoGasto[]
}) {
  const form = useForm<GastoInput>({
    initialValues: VACIO,
    validate: {
      concepto: (v) => (v.trim() ? null : 'Ingresá un concepto'),
      tipo_gasto: (v) => (v ? null : 'Elegí un tipo de gasto'),
      importe: (v) => (Number(v) > 0 ? null : 'El importe tiene que ser mayor que cero'),
      medio_pago: (v) => (v ? null : 'Elegí un medio de pago'),
    },
  })

  useEffect(() => {
    if (opened) {
      form.setValues(
        gasto
          ? {
              concepto: gasto.concepto, importe: gasto.importe, tipo_gasto: gasto.tipo_gasto,
              medio_pago: gasto.medio_pago, alicuota_iva: gasto.alicuota_iva, monto_iva: gasto.monto_iva,
              numero_factura: gasto.numero_factura,
            }
          : VACIO,
      )
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened, gasto])

  const guardar = form.onSubmit(async (valores) => {
    try {
      if (gasto) await actualizarGasto(gasto.id, valores)
      else await crearGasto(valores)
      notifications.show({ message: 'Guardado.', color: 'green' })
      onGuardado()
      onClose()
    } catch (err) {
      const detalle = mensajeDeError(err)
      notifications.show({ title: 'No se pudo guardar', message: detalle, color: 'red' })
    }
  })

  return (
    <Modal opened={opened} onClose={onClose} title={gasto ? 'Editar gasto' : 'Nuevo gasto'}>
      <form onSubmit={guardar}>
        <TextInput label="Concepto" withAsterisk placeholder="Ej: Papelería" {...form.getInputProps('concepto')} />
        <Select
          label="Tipo de gasto"
          withAsterisk
          mt="sm"
          data={tiposGasto.map((t) => ({ value: String(t.id), label: t.descripcion }))}
          value={form.values.tipo_gasto ? String(form.values.tipo_gasto) : null}
          onChange={(v) => form.setFieldValue('tipo_gasto', v ? Number(v) : null)}
          error={form.errors.tipo_gasto}
        />
        <Select
          label="Medio de pago"
          withAsterisk
          mt="sm"
          data={OPCIONES_MEDIO_PAGO}
          value={form.values.medio_pago}
          onChange={(v) => form.setFieldValue('medio_pago', v as MedioPagoCC | null)}
          error={form.errors.medio_pago}
        />
        <NumberInput
          label="Importe"
          withAsterisk
          mt="sm"
          min={0}
          decimalScale={2}
          value={form.values.importe}
          onChange={(v) => form.setFieldValue('importe', String(v))}
          error={form.errors.importe}
        />
        <TextInput
          label="Número de factura"
          description="Opcional"
          mt="sm"
          placeholder="Ej: 0001-00012345"
          value={form.values.numero_factura ?? ''}
          onChange={(e) => form.setFieldValue('numero_factura', e.currentTarget.value || null)}
        />
        <Group grow mt="sm">
          <NumberInput
            label="Alícuota de IVA"
            description="Opcional, en %"
            min={0}
            max={100}
            decimalScale={2}
            suffix="%"
            value={form.values.alicuota_iva ?? ''}
            onChange={(v) => form.setFieldValue('alicuota_iva', v === '' ? null : String(v))}
          />
          <NumberInput
            label="Monto de IVA"
            description="Opcional"
            min={0}
            decimalScale={2}
            prefix="$ "
            value={form.values.monto_iva ?? ''}
            onChange={(v) => form.setFieldValue('monto_iva', v === '' ? null : String(v))}
          />
        </Group>
        <Group justify="flex-end" mt="lg">
          <Button variant="default" type="button" onClick={onClose}>
            Cancelar
          </Button>
          <Button type="submit" color="red">
            Guardar
          </Button>
        </Group>
      </form>
    </Modal>
  )
}

export default function GastosPage() {
  const { perfil, tienePermiso, puedeBorrar } = useAuth()
  const puedeCargar = !!perfil?.sucursal
  const puedeEditar = tienePermiso('caja.change_gasto')
  const puedeEliminar = puedeBorrar('caja.gasto')
  const [modalAbierto, setModalAbierto] = useState(false)
  const [editando, setEditando] = useState<Gasto | null>(null)
  const [recarga, setRecarga] = useState(0)
  const [tiposGasto, setTiposGasto] = useState<TipoGasto[]>([])

  useEffect(() => {
    listarTodosLosTiposGasto()
      .then((r) => setTiposGasto(r.results))
      .catch(() => notifications.show({ message: 'No se pudieron cargar los tipos de gasto.', color: 'red' }))
  }, [])

  const eliminar = async (g: Gasto) => {
    try {
      await eliminarGasto(g.id)
      notifications.show({ message: 'Gasto eliminado.', color: 'green' })
      setRecarga((n) => n + 1)
    } catch (err) {
      const detalle = mensajeDeError(err)
      notifications.show({ title: 'No se pudo eliminar', message: detalle, color: 'red' })
    }
  }

  return (
    <>
      <ListaCrud<Gasto>
        titulo="Gastos"
        subtitulo="Egresos de caja por gastos varios"
        listar={listarGastos}
        clave={(g) => g.id}
        porPagina={10}
        buscarPlaceholder="Buscar por concepto…"
        puedeCrear={puedeCargar}
        nuevoLabel="Nuevo gasto"
        onNuevo={() => {
          setEditando(null)
          setModalAbierto(true)
        }}
        disparadorRecarga={recarga}
        columnas={[
          { header: 'Concepto', render: (g) => g.concepto },
          { header: 'Tipo', render: (g) => g.tipo_gasto_descripcion ?? '—' },
          { header: 'Importe', render: (g) => formatearMonto(g.importe) },
          { header: 'Fecha', render: (g) => new Date(g.fecha).toLocaleString('es-AR') },
          { header: 'Usuario', render: (g) => g.usuario_username },
          {
            header: 'Estado',
            render: (g) => (
              <Badge color={g.cerrado ? 'gray' : 'green'} variant="light">
                {g.cerrado ? 'Cerrado' : 'Abierto'}
              </Badge>
            ),
          },
        ]}
        accionesHeader={
          puedeEditar || puedeEliminar
            ? (g) =>
                g.cerrado ? null : (
                  <Group gap={4} wrap="nowrap">
                    {puedeEditar && (
                      <ActionIcon
                        variant="subtle"
                        aria-label="Editar"
                        onClick={() => {
                          setEditando(g)
                          setModalAbierto(true)
                        }}
                      >
                        <IconEdit size={16} />
                      </ActionIcon>
                    )}
                    {puedeEliminar && (
                      <ActionIcon color="red" variant="subtle" aria-label="Eliminar" onClick={() => void eliminar(g)}>
                        <IconTrash size={16} />
                      </ActionIcon>
                    )}
                  </Group>
                )
            : undefined
        }
      />
      <GastoFormModal
        opened={modalAbierto}
        onClose={() => setModalAbierto(false)}
        onGuardado={() => setRecarga((n) => n + 1)}
        gasto={editando}
        tiposGasto={tiposGasto}
      />
    </>
  )
}
