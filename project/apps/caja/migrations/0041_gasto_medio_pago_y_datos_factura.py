from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('caja', '0040_banco_pagoqr'),
    ]

    operations = [
        migrations.AddField(
            model_name='gasto',
            name='medio_pago',
            # 'efectivo' sólo como default de backfill para los gastos ya cargados antes de este
            # campo (el deploy corre `migrate --noinput` sin supervisión, no puede preguntar) --
            # preserve_default=False: no queda como default real del campo, cualquier gasto nuevo
            # tiene que elegirlo explícito (ver caja.serializers.GastoSerializer).
            field=models.CharField(
                choices=[
                    ('efectivo', 'Efectivo'),
                    ('transferencia', 'Transferencia'),
                    ('qr', 'QR'),
                    ('tarjeta', 'Tarjeta'),
                ],
                default='efectivo',
                max_length=20,
                verbose_name='Medio de pago',
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='gasto',
            name='alicuota_iva',
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=6, null=True, verbose_name='Alícuota de IVA',
            ),
        ),
        migrations.AddField(
            model_name='gasto',
            name='monto_iva',
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=12, null=True, verbose_name='Monto de IVA',
            ),
        ),
        migrations.AddField(
            model_name='gasto',
            name='numero_factura',
            field=models.CharField(blank=True, max_length=20, null=True, verbose_name='Número de factura'),
        ),
    ]
