"""Operaciones de negocio transaccionales del dominio caja, para los endpoints DRF nuevos
(caja/api.py). No tocan el flujo legacy (caja/views.py `cobrar_ticket`/`cerrar_caja`, admin
actions) — conviven (DEC-001) hasta que React reemplace esas pantallas.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone

from caja.exceptions import (
    ArqueoInsuficienteError,
    CajaCerradaError,
    CajaYaAbiertaError,
    CajaYaCerradaError,
    SinCuentaCorrienteError,
    SinSucursalError,
    TotalPagosNoCoincideError,
    TraspasoInvalidoError,
    VentaAnuladaError,
    VentaFueraDeCajaError,
    VentaYaCobradaError,
    VentasSinCobrarError,
)
from caja.constants import EGRESO, INGRESO
from caja.models import (
    Adelanto, Caja, CobroVenta, CuponPagoTarjeta, Gasto, Ingreso, PagoQr, PagoTransferencia, RetiroEfectivo, Sueldo,
    TipoIngreso,
)
from caja.utils import calcular_caja_final, calcular_saldo_caja
from cuentacorriente.constants import DEBITO
from cuentacorriente.models import CuentaCorriente
from venta.models import Venta

CENTAVO = Decimal('0.01')


def _caja_abierta_de(sucursal, *, tipo=Caja.MOSTRADOR):
    if sucursal is None:
        raise SinSucursalError('El usuario no tiene una sucursal asignada.')
    caja_abierta = Caja.objects.filter(
        sucursal=sucursal, tipo=tipo, fecha_fin__isnull=True, fecha_inicio__isnull=False
    ).last()
    if not caja_abierta:
        if tipo == Caja.CAJA_BANCO:
            raise CajaCerradaError('Todavía no hay una Caja Banco abierta para esta sucursal.')
        raise CajaCerradaError('La caja de la sucursal está cerrada.')
    return caja_abierta


@transaction.atomic
def _crear_movimiento_caja(modelo, *, usuario, tipo, tipo_caja=Caja.CAJA_BANCO, **campos):
    """Alta de un movimiento "simple" de caja (Sueldo/Adelanto/Ingreso/RetiroEfectivo/Gasto),
    para los ViewSets de `caja/api.py`. `usuario`, `sucursal`, `caja` y `tipo` los pone el
    servidor siempre — nunca se confían del cliente (mismo criterio que `cobrar_venta`).

    Van por default a la Caja Banco, no al mostrador -ver DEC-011: ninguno de estos 5 es plata
    que entra por una venta real (eso es `CobroVenta`, el único que sigue yendo al mostrador,
    ver `cobrar_venta`); son todos movimientos de "administración" (sueldos, adelantos, gastos,
    ingresos varios, retiros) que se pagan/cobran de la reserva, no del cajón de ventas del día.
    `tipo_caja` existe para el único caso borde que sí sigue yendo al mostrador a propósito:
    `cuentacorriente._registrar_cobro_en_caja` (un cliente paga su cuenta corriente en efectivo
    en el mostrador -no se tocó ese comportamiento, el usuario no lo pidió explícitamente, ver
    DEC-011).

    Antes esta regla vivía repetida en el `save_model` de cada `ModelAdmin` (Sueldo/Adelanto/
    Ingreso/RetiroEfectivo/Gasto en `caja/admin.py`); acá se centraliza una sola vez para el
    front nuevo. El admin sigue funcionando igual (conviven, DEC-001), y como no setea `caja` él
    mismo, cae en el mismo default (Caja Banco) vía `MovimientoCaja.clean()`.
    """
    sucursal = usuario.sucursal
    caja_abierta = _caja_abierta_de(sucursal, tipo=tipo_caja)
    instancia = modelo(usuario=usuario, sucursal=sucursal, caja=caja_abierta, tipo=tipo, **campos)
    try:
        instancia.save()
    except DjangoValidationError as exc:
        # Red de seguridad: si la caja se cerró entre el check de arriba y este save() (carrera
        # infrecuente), `MovimientoCaja.clean()` la vuelve a validar y rechaza acá.
        raise CajaCerradaError('; '.join(exc.messages) if exc.messages else str(exc))
    return instancia


def crear_sueldo(*, usuario, **campos):
    return _crear_movimiento_caja(Sueldo, usuario=usuario, tipo=EGRESO, **campos)


def crear_adelanto(*, usuario, **campos):
    return _crear_movimiento_caja(Adelanto, usuario=usuario, tipo=EGRESO, **campos)


def crear_ingreso(*, usuario, tipo_caja=Caja.CAJA_BANCO, **campos):
    return _crear_movimiento_caja(Ingreso, usuario=usuario, tipo=INGRESO, tipo_caja=tipo_caja, **campos)


def crear_retiro_efectivo(*, usuario, **campos):
    return _crear_movimiento_caja(RetiroEfectivo, usuario=usuario, tipo=EGRESO, **campos)


def crear_gasto(*, usuario, **campos):
    return _crear_movimiento_caja(Gasto, usuario=usuario, tipo=EGRESO, **campos)


@transaction.atomic
def abrir_caja(*, usuario, tipo=Caja.MOSTRADOR):
    """Abre una Caja nueva para la sucursal del usuario -mostrador (la de siempre, ciclo diario)
    o Caja Banco (se abre una sola vez; después sólo recibe traspasos y los movimientos de
    administración de siempre -Sueldos/Adelantos/Gastos/Ingresos Varios/Retiros-, no tiene por
    qué cerrarse todos los días, ver `traspasar_entre_cajas`). Cada `tipo` tiene su propia
    cadena de "última cerrada" independiente -abrir la Caja Banco por primera vez no debe
    heredar el `caja_final` de la última Mostrador cerrada, son fondos separados."""
    sucursal = usuario.sucursal
    if sucursal is None:
        raise SinSucursalError('El usuario no tiene una sucursal asignada.')
    if Caja.objects.filter(sucursal=sucursal, tipo=tipo, fecha_fin__isnull=True, fecha_inicio__isnull=False).exists():
        raise CajaYaAbiertaError('Ya existe una caja abierta para esta sucursal.')
    ultima_cerrada = Caja.objects.filter(sucursal=sucursal, tipo=tipo, fecha_fin__isnull=False).order_by('-fecha_fin').first()
    caja_inicial = ultima_cerrada.caja_final if ultima_cerrada else Decimal('0')
    return Caja.objects.create(sucursal=sucursal, usuario=usuario, tipo=tipo, caja_inicial=caja_inicial)


@transaction.atomic
def cerrar_caja(caja, *, arqueo):
    """Cierra la caja, pero sólo si el arqueo (conteo físico del efectivo, cargado a mano por el
    cajero) alcanza el monto calculado a partir de los movimientos — no se permite cerrar con un
    faltante. Si sobra (arqueo > calculado) sí se permite, y ese sobrante pasa a formar parte de
    `caja_final` (el arqueo ES el efectivo real que queda en la caja, no el valor teórico
    calculado) — así la próxima caja de la sucursal hereda el monto real contado, no el
    calculado (ver `abrir_caja`, que usa `caja_final` de la última cerrada como `caja_inicial`)."""
    if caja.fecha_fin:
        raise CajaYaCerradaError('Esta caja ya está cerrada.')
    # Las ventas sin cobrar sólo bloquean el cierre de la caja MOSTRADOR -es la única a la que
    # se atan (ver CobroVenta); la Caja Banco nunca recibe ventas directamente, sólo traspasos
    # desde el mostrador, así que no tiene sentido bloquear su cierre por esto.
    if caja.tipo == Caja.MOSTRADOR:
        # A diferencia del legacy (`caja.views.cerrar_caja` y `CajaAdmin.cerrar_caja`, que cuentan
        # TODAS las ventas sin cobrar del sistema sin filtrar por sucursal — SISTEMA_ACTUAL.md
        # §15.9), acá sólo se controlan las de la sucursal de esta caja.
        ventas_sin_cobrar = Venta.objects.filter(sucursal=caja.sucursal, cobrada=False, anulado=False).count()
        if ventas_sin_cobrar:
            raise VentasSinCobrarError(
                f'Hay {ventas_sin_cobrar} venta(s) sin cobrar en esta sucursal, no se puede cerrar la caja.'
            )
    # Se valida ANTES de calcular_caja_final: esa función marca `cerrado=True` en cada movimiento
    # (efecto secundario permanente) — no queremos aplicarlo si el cierre se va a rechazar acá.
    calculado = calcular_saldo_caja(caja)
    if arqueo < calculado:
        raise ArqueoInsuficienteError(
            f'El arqueo de caja (${arqueo}) es menor al monto calculado (${calculado}); no se puede '
            'cerrar la caja con un faltante.'
        )
    # calcular_caja_final() devuelve el mismo valor que `calculado` (es la misma fórmula) — se
    # sigue llamando por su efecto secundario (marcar los movimientos como cerrados), pero el
    # valor que se guarda como caja_final es el arqueo, no lo calculado (ver docstring).
    calcular_caja_final(caja)
    caja.fecha_fin = timezone.now()
    caja.caja_final = arqueo
    caja.arqueo = arqueo
    caja.save(update_fields=['fecha_fin', 'caja_final', 'arqueo'])
    caja.refresh_from_db()
    return caja


@transaction.atomic
def traspasar_entre_cajas(*, usuario, tipo_origen, tipo_destino, importe, observaciones=''):
    """Mueve `importe` de una Caja a otra de la misma sucursal (mostrador->Caja Banco o al
    revés, cualquier sentido) -el caso real es el retiro de efectivo del cajero al final de la
    jornada hacia la Caja Banco, pero también puede ir al revés (reponer cambio en el
    mostrador desde la Caja Banco).

    Se arma como un RetiroEfectivo (egreso) en origen + un Ingreso (ingreso) en destino -los
    mismos movimientos "simples" que ya existían, no un modelo nuevo-, enlazados entre sí vía
    `MovimientoCaja.movimiento_relacionado` para que el traspaso quede trazable como una sola
    operación en vez de dos movimientos sueltos que coinciden en monto de casualidad.

    Ambas cajas deben estar abiertas -se resuelven acá mismo por `(sucursal, tipo)`, nunca se
    confía un id de Caja del cliente (mismo criterio que el resto de este módulo)."""
    if tipo_origen == tipo_destino:
        raise TraspasoInvalidoError('La caja de origen y la de destino no pueden ser la misma.')
    if importe <= 0:
        raise TraspasoInvalidoError('El importe del traspaso tiene que ser mayor que cero.')
    sucursal = usuario.sucursal
    caja_origen = _caja_abierta_de(sucursal, tipo=tipo_origen)
    caja_destino = _caja_abierta_de(sucursal, tipo=tipo_destino)

    retiro = RetiroEfectivo.objects.create(
        usuario=usuario, sucursal=sucursal, caja=caja_origen, tipo=EGRESO, importe=importe,
        concepto=f'Traspaso a {caja_destino.get_tipo_display()}',
    )
    tipo_ingreso_traspaso, _creado = TipoIngreso.objects.get_or_create(descripcion='Traspaso entre cajas')
    ingreso = Ingreso.objects.create(
        usuario=usuario, sucursal=sucursal, caja=caja_destino, tipo=INGRESO, importe=importe,
        tipo_ingreso=tipo_ingreso_traspaso, concepto=observaciones or f'Traspaso desde {caja_origen.get_tipo_display()}',
        movimiento_relacionado=retiro,
    )
    retiro.movimiento_relacionado = ingreso
    retiro.save(update_fields=['movimiento_relacionado'])
    return retiro, ingreso


def _total(pagos):
    total = Decimal('0')
    for pago in pagos:
        total += pago['importe']
    return total


@transaction.atomic
def cobrar_venta(*, venta, pagos_efectivo, pagos_tarjeta, pagos_cuenta_corriente, pagos_transferencia, pagos_qr, usuario):
    """Cobro combinado de una venta (efectivo + tarjeta + cuenta corriente + transferencia + QR en
    la misma operación), reemplazando a `caja.views.cobrar_ticket` para el endpoint DRF nuevo.

    Dos correcciones deliberadas respecto al legacy, sólo en este flujo nuevo:
    1. La venta sólo se marca `cobrada=True` si TODOS los medios de pago se registraron sin
       error — el legacy la marcaba cobrada incluso si alguno fallaba a mitad de camino
       (comentario del propio equipo en el código, SISTEMA_ACTUAL.md §15.12). Acá, al estar todo
       dentro de `transaction.atomic()`, un error en cualquier pago revierte TODO (incluida la
       venta no queda marcada cobrada).
    2. La suma de los medios de pago debe cubrir EXACTAMENTE `venta.monto` — el legacy nunca
       validaba esto. El recargo de tarjeta no cuenta para este total (es un costo financiero
       aparte, no parte del precio de la venta).
    """
    sucursal = usuario.sucursal
    caja_abierta = _caja_abierta_de(sucursal)

    if venta.anulado:
        raise VentaAnuladaError('La venta está anulada, no se puede cobrar.')
    if venta.cobrada:
        raise VentaYaCobradaError('La venta ya fue cobrada.')
    if caja_abierta.fecha_inicio > venta.fecha:
        raise VentaFueraDeCajaError('La venta es anterior a la apertura de la caja actual.')

    total_pagado = (
        _total(pagos_efectivo) + _total(pagos_tarjeta) + _total(pagos_cuenta_corriente)
        + _total(pagos_transferencia) + _total(pagos_qr)
    )
    if total_pagado != venta.monto:
        raise TotalPagosNoCoincideError(
            f'La suma de los medios de pago (${total_pagado}) no coincide con el monto de la '
            f'venta (${venta.monto}).'
        )

    try:
        for pago in pagos_efectivo:
            CobroVenta.objects.create(
                usuario=usuario, importe=pago['importe'], sucursal=sucursal, caja=caja_abierta,
                tipo=INGRESO, venta=venta,
            )

        for pago in pagos_tarjeta:
            plan = pago['plan_tarjeta']
            # Recargo recalculado en servidor a partir del interés del plan — el legacy
            # aceptaba `recargo`/`importe_con_recargo` tal cual venían del frontend
            # (SISTEMA_ACTUAL.md §15.5).
            recargo = (pago['importe'] * plan.interes / 100).quantize(CENTAVO, rounding=ROUND_HALF_UP)
            importe_con_recargo = pago['importe'] + recargo
            CuponPagoTarjeta.objects.create(
                cliente=venta.cliente, plan_tarjeta=plan, numero_tarjeta=pago.get('numero_tarjeta') or None,
                importe=pago['importe'], recargo=recargo, importe_con_recargo=importe_con_recargo,
                numero_cupon=pago.get('numero_cupon'), lote=pago.get('lote'), venta=venta,
                observaciones=pago.get('observaciones'),
            )

        for pago in pagos_cuenta_corriente:
            cuenta = CuentaCorriente.objects.filter(cliente=venta.cliente, activa=True).first()
            if cuenta is None:
                raise SinCuentaCorrienteError('El cliente no tiene una cuenta corriente activa.')
            # import diferido: evita ciclo caja <-> cuentacorriente (cuentacorriente.services
            # importa caja.services.crear_ingreso para el lado Crédito).
            from cuentacorriente.services import crear_movimiento_cuenta_corriente
            crear_movimiento_cuenta_corriente(
                cuenta=cuenta, tipo=DEBITO, importe=pago['importe'], usuario=usuario, venta=venta,
                observaciones=pago.get('observaciones'),
            )

        for pago in pagos_transferencia:
            PagoTransferencia.objects.create(
                importe=pago['importe'], nombre=pago.get('nombre'), apellido=pago.get('apellido'),
                documento_identidad=pago['documento_identidad'], banco=pago.get('banco'), venta=venta,
                observaciones=pago.get('observaciones'),
            )

        for pago in pagos_qr:
            PagoQr.objects.create(
                importe=pago['importe'], nombre=pago.get('nombre'), apellido=pago.get('apellido'),
                documento_identidad=pago['documento_identidad'], banco=pago.get('banco'), venta=venta,
                observaciones=pago.get('observaciones'),
            )
    except DjangoValidationError as exc:
        # MovimientoCaja.clean() (base de CobroVenta) puede rechazar el movimiento si algo más
        # falla pese a haber una caja abierta para la sucursal (el problema de fondo —tomar la
        # caja de la sucursal equivocada— ya se corrigió a nivel modelo, SISTEMA_ACTUAL.md
        # §15.8; esto es sólo una red de seguridad por si acaso).
        raise CajaCerradaError('No se pudo registrar el cobro en caja: ' + '; '.join(exc.messages))

    venta.cobrada = True
    venta.save(update_fields=['cobrada'])
    return venta
