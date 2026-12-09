from django.db import migrations

# Mismo criterio que 0020_permisos_secciones_menu.py: permiso "puro" (sin add_/change_/delete_ de
# ningún modelo real) para que el frontend oculte la nueva sección Facturación del menú (ver
# usuario.models.Usuario.Meta.permissions y frontend/src/components/AppLayout.tsx) a quien no la
# tenga asignada. Lo crea de verdad la señal post_migrate de django.contrib.auth; el backfill al
# grupo "Acceso completo (staff)" lo hace usuario.permisos.sincronizar_grupo_acceso_completo.


class Migration(migrations.Migration):

    dependencies = [
        ('usuario', '0020_permisos_secciones_menu'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='usuario',
            options={
                'permissions': [
                    ('ver_seccion_dashboard', 'Puede ver la sección Dashboard del menú'),
                    ('ver_seccion_catalogo', 'Puede ver la sección Catálogo del menú'),
                    ('ver_seccion_personal', 'Puede ver la sección Personal del menú'),
                    ('ver_seccion_promociones', 'Puede ver la sección Promociones del menú'),
                    ('ver_seccion_caja', 'Puede ver la sección Caja del menú'),
                    ('ver_seccion_facturacion', 'Puede ver la sección Facturación del menú'),
                ]
            },
        ),
    ]
