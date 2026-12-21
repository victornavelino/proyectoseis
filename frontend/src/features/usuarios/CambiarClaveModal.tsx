import { useState } from 'react'
import { Button, Group, Modal, PasswordInput, Stack } from '@mantine/core'
import { useForm } from '@mantine/form'
import { notifications } from '@mantine/notifications'
import { cambiarClaveSecreta } from '../../api/usuario'
import { mensajeDeError } from '../../api/client'

interface Props {
  opened: boolean
  onClose: () => void
}

interface FormValores {
  clave: string
  clave_nueva: string
  clave_nueva_2: string
}

const VACIO: FormValores = { clave: '', clave_nueva: '', clave_nueva_2: '' }

/** Cambiar la propia contraseña -cualquier usuario logueado, operativo o staff (ver
 * usuario.api.UsuarioViewSet.cambiar_clave_secreta). Antes esto no tenía ninguna pantalla en el
 * frontend nuevo: el endpoint ya existía, pero nadie lo llamaba. */
export default function CambiarClaveModal({ opened, onClose }: Props) {
  const [guardando, setGuardando] = useState(false)
  const form = useForm<FormValores>({
    initialValues: VACIO,
    validate: {
      clave: (v) => (v.trim() ? null : 'Ingresá tu contraseña actual'),
      clave_nueva: (v) => (v.trim() ? null : 'Ingresá la nueva contraseña'),
      clave_nueva_2: (v, valores) => (v !== valores.clave_nueva ? 'No coincide con la nueva contraseña' : null),
    },
  })

  const cerrar = () => {
    form.reset()
    onClose()
  }

  const guardar = form.onSubmit(async (valores) => {
    setGuardando(true)
    try {
      await cambiarClaveSecreta(valores)
      notifications.show({ message: 'Contraseña actualizada.', color: 'green' })
      cerrar()
    } catch (err) {
      notifications.show({ title: 'No se pudo cambiar la contraseña', message: mensajeDeError(err), color: 'red' })
    } finally {
      setGuardando(false)
    }
  })

  return (
    <Modal opened={opened} onClose={cerrar} title="Cambiar contraseña" centered>
      <form onSubmit={guardar}>
        <Stack gap="sm">
          <PasswordInput
            label="Contraseña actual"
            withAsterisk
            {...form.getInputProps('clave')}
          />
          <PasswordInput
            label="Nueva contraseña"
            withAsterisk
            {...form.getInputProps('clave_nueva')}
          />
          <PasswordInput
            label="Repetir nueva contraseña"
            withAsterisk
            {...form.getInputProps('clave_nueva_2')}
          />
        </Stack>
        <Group justify="flex-end" mt="lg">
          <Button variant="default" type="button" onClick={cerrar}>
            Cancelar
          </Button>
          <Button type="submit" color="red" loading={guardando}>
            Guardar
          </Button>
        </Group>
      </form>
    </Modal>
  )
}
