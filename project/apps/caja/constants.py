INGRESO = 'ingreso'
EGRESO = 'egreso'

TIPOS_MOVIMIENTO_CAJA = (
    (INGRESO, 'Ingreso'),
    (EGRESO, 'Egreso'),
)

EFECTIVO = 'efectivo'
TRANSFERENCIA = 'transferencia'
QR = 'qr'
TARJETA = 'tarjeta'

# Con qué se pagó un Gasto -mismos 4 valores/etiquetas que
# cuentacorriente.constants.MEDIOS_PAGO_CTA_CTE (no se importa de ahí para no crear una
# dependencia caja -> cuentacorriente, cuando ya existe la inversa: cuentacorriente importa
# Caja de caja.models).
MEDIOS_PAGO_GASTO = (
    (EFECTIVO, 'Efectivo'),
    (TRANSFERENCIA, 'Transferencia'),
    (QR, 'QR'),
    (TARJETA, 'Tarjeta'),
)
