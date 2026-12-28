"""Caja Banco: un segundo centro de fondos por sucursal, independiente de la caja mostrador
(ventas/cobros de siempre) -no tiene el ciclo diario de apertura/cierre/arqueo del mostrador, se
abre una vez y junta la plata que se le traspasa (ver DEC-010 en
docs/modernizacion/DECISIONES.md y caja/services.py `traspasar_entre_cajas`; renombrada de
"caja pozo" a "Caja Banco" en DEC-011).

DEC-011: además, todo movimiento que NO sea un CobroVenta (Sueldos, Adelantos, Ingresos Varios,
Retiros de Efectivo, Gastos) se imputa por default a la Caja Banco, no al mostrador -sólo la
plata que entra por una venta real sigue yendo al mostrador."""
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from caja.exceptions import CajaCerradaError, CajaYaAbiertaError, TraspasoInvalidoError
from caja.models import Caja, Ingreso, RetiroEfectivo, TipoIngreso
from caja.services import abrir_caja, cerrar_caja, crear_ingreso, crear_retiro_efectivo, traspasar_entre_cajas
from caja.utils import calcular_saldo_caja
from cliente.models import Cliente
from empleado.models import Empleado, Sucursal
from persona.models import Persona
from venta.models import Venta

Usuario = get_user_model()


@pytest.fixture
def sucursal():
    return Sucursal.objects.create(nombre='Casa Central', domicilio='Calle Falsa 123')


@pytest.fixture
def usuario(sucursal):
    usuario = Usuario.objects.create_user(username='cajera', password='password', sucursal=sucursal)
    usuario.groups.add(Group.objects.get(name='Acceso operativo (ventas y caja)'))
    return usuario


@pytest.fixture
def api_client(usuario):
    client = APIClient()
    client.force_authenticate(user=usuario)
    return client


@pytest.mark.django_db
def test_abrir_caja_banco_no_pisa_ni_depende_del_mostrador(sucursal, usuario):
    mostrador = abrir_caja(usuario=usuario)
    caja_banco = abrir_caja(usuario=usuario, tipo=Caja.CAJA_BANCO)

    assert mostrador.tipo == Caja.MOSTRADOR
    assert caja_banco.tipo == Caja.CAJA_BANCO
    assert mostrador.id != caja_banco.id
    # Las dos quedan abiertas a la vez, sin pisarse -antes sólo podía haber una Caja abierta
    # por sucursal en total, ahora es una por (sucursal, tipo).
    assert Caja.objects.filter(sucursal=sucursal, fecha_fin__isnull=True).count() == 2


@pytest.mark.django_db
def test_no_se_puede_abrir_dos_mostrador_pero_si_mostrador_y_caja_banco(usuario):
    abrir_caja(usuario=usuario)
    with pytest.raises(CajaYaAbiertaError):
        abrir_caja(usuario=usuario)
    # La Caja Banco es un tipo distinto -no choca con la restricción de arriba.
    abrir_caja(usuario=usuario, tipo=Caja.CAJA_BANCO)
    with pytest.raises(CajaYaAbiertaError):
        abrir_caja(usuario=usuario, tipo=Caja.CAJA_BANCO)


@pytest.mark.django_db
def test_caja_banco_no_hereda_el_saldo_del_mostrador(usuario):
    # abrir_caja hereda caja_inicial de la ÚLTIMA CERRADA DEL MISMO TIPO -abrir la Caja Banco
    # por primera vez no tiene por qué arrancar con el saldo de un mostrador ya cerrado con plata.
    mostrador = abrir_caja(usuario=usuario)
    cerrar_caja(mostrador, arqueo=Decimal('50000.00'))

    caja_banco = abrir_caja(usuario=usuario, tipo=Caja.CAJA_BANCO)

    assert caja_banco.caja_inicial == Decimal('0')


@pytest.mark.django_db
def test_traspaso_de_mostrador_a_caja_banco_mueve_el_saldo_de_una_a_otra(usuario):
    abrir_caja(usuario=usuario)
    abrir_caja(usuario=usuario, tipo=Caja.CAJA_BANCO)
    # El importe tiene que poder "salir" del mostrador -ahí entra como un ingreso cualquiera.
    tipo_ingreso = TipoIngreso.objects.create(descripcion='Ventas')
    Ingreso.objects.create(
        usuario=usuario, sucursal=usuario.sucursal,
        caja=Caja.objects.get(sucursal=usuario.sucursal, tipo=Caja.MOSTRADOR, fecha_fin__isnull=True),
        tipo='ingreso', importe=Decimal('10000.00'), concepto='Venta del día', tipo_ingreso=tipo_ingreso,
    )

    retiro, ingreso = traspasar_entre_cajas(
        usuario=usuario, tipo_origen=Caja.MOSTRADOR, tipo_destino=Caja.CAJA_BANCO, importe=Decimal('7000.00'),
    )

    mostrador = Caja.objects.get(sucursal=usuario.sucursal, tipo=Caja.MOSTRADOR, fecha_fin__isnull=True)
    caja_banco = Caja.objects.get(sucursal=usuario.sucursal, tipo=Caja.CAJA_BANCO, fecha_fin__isnull=True)
    assert calcular_saldo_caja(mostrador) == Decimal('3000.00')  # 10000 ingresado - 7000 traspasado
    assert calcular_saldo_caja(caja_banco) == Decimal('7000.00')
    assert isinstance(retiro, RetiroEfectivo)
    assert isinstance(ingreso, Ingreso)
    # Quedan enlazados -se puede reconstruir el traspaso como una sola operación, no dos
    # movimientos sueltos que coinciden en monto de casualidad.
    assert retiro.movimiento_relacionado_id == ingreso.id
    assert ingreso.movimiento_relacionado_id == retiro.id


@pytest.mark.django_db
def test_traspaso_de_caja_banco_a_mostrador_tambien_funciona(usuario):
    abrir_caja(usuario=usuario)
    abrir_caja(usuario=usuario, tipo=Caja.CAJA_BANCO)
    caja_banco = Caja.objects.get(sucursal=usuario.sucursal, tipo=Caja.CAJA_BANCO, fecha_fin__isnull=True)
    tipo_ingreso = TipoIngreso.objects.create(descripcion='Ventas')
    Ingreso.objects.create(
        usuario=usuario, sucursal=usuario.sucursal, caja=caja_banco,
        tipo='ingreso', importe=Decimal('20000.00'), concepto='Acumulado', tipo_ingreso=tipo_ingreso,
    )

    traspasar_entre_cajas(
        usuario=usuario, tipo_origen=Caja.CAJA_BANCO, tipo_destino=Caja.MOSTRADOR, importe=Decimal('5000.00'),
    )

    mostrador = Caja.objects.get(sucursal=usuario.sucursal, tipo=Caja.MOSTRADOR, fecha_fin__isnull=True)
    assert calcular_saldo_caja(caja_banco) == Decimal('15000.00')
    assert calcular_saldo_caja(mostrador) == Decimal('5000.00')


@pytest.mark.django_db
def test_traspaso_falla_si_el_destino_no_esta_abierto(usuario):
    abrir_caja(usuario=usuario)

    with pytest.raises(CajaCerradaError):
        traspasar_entre_cajas(
            usuario=usuario, tipo_origen=Caja.MOSTRADOR, tipo_destino=Caja.CAJA_BANCO, importe=Decimal('100.00'),
        )


@pytest.mark.django_db
def test_traspaso_rechaza_origen_igual_a_destino(usuario):
    abrir_caja(usuario=usuario)

    with pytest.raises(TraspasoInvalidoError):
        traspasar_entre_cajas(
            usuario=usuario, tipo_origen=Caja.MOSTRADOR, tipo_destino=Caja.MOSTRADOR, importe=Decimal('100.00'),
        )


@pytest.mark.django_db
def test_traspaso_rechaza_importe_no_positivo(usuario):
    abrir_caja(usuario=usuario)
    abrir_caja(usuario=usuario, tipo=Caja.CAJA_BANCO)

    with pytest.raises(TraspasoInvalidoError):
        traspasar_entre_cajas(
            usuario=usuario, tipo_origen=Caja.MOSTRADOR, tipo_destino=Caja.CAJA_BANCO, importe=Decimal('0'),
        )


@pytest.mark.django_db
def test_cerrar_caja_banco_no_exige_ventas_cobradas(usuario):
    # Las ventas sin cobrar sólo bloquean el cierre del MOSTRADOR -la Caja Banco no tiene nada
    # que ver con las ventas, no debería importarle.
    persona = Persona.objects.create(nombre='Juan', apellido='Cliente', documento_identidad='22222222')
    cliente = Cliente.objects.create(persona=persona, condicion_iva=Cliente.CONSUMIDOR_FINAL)
    persona_emp = Persona.objects.create(nombre='Ana', apellido='Vendedora', documento_identidad='11111111')
    empleado = Empleado.objects.create(persona=persona_emp, cuil='20111111112')
    Venta.objects.create(
        empleado=empleado, fecha=timezone.now(), monto=Decimal('100.00'), descuento=Decimal('0'),
        sucursal=usuario.sucursal, cliente=cliente, usuario=usuario, cobrada=False, anulado=False,
    )
    caja_banco = abrir_caja(usuario=usuario, tipo=Caja.CAJA_BANCO)

    cerrada = cerrar_caja(caja_banco, arqueo=Decimal('0'))

    assert cerrada.fecha_fin is not None


@pytest.mark.django_db
def test_movimiento_sin_ninguna_caja_abierta_rechaza_el_alta(usuario):
    # Un Ingreso/RetiroEfectivo/Gasto directo (admin, o cualquier caller viejo) -sin ninguna
    # Caja abierta de ningún tipo, rechaza igual que siempre (ver el próximo test para A QUÉ
    # tipo de Caja apunta por default cuando sí hay una abierta).
    with pytest.raises(Exception):
        Ingreso.objects.create(
            usuario=usuario, sucursal=usuario.sucursal, tipo='ingreso', importe=Decimal('100.00'),
            concepto='Test',
        )


@pytest.mark.django_db
def test_ingreso_sin_caja_explicita_va_a_caja_banco_no_a_mostrador(usuario):
    # DEC-011: Ingreso (como Sueldo/Adelanto/RetiroEfectivo/Gasto) no es un CobroVenta -su
    # default, tanto por `_crear_movimiento_caja` (API/frontend) como por el fallback de
    # `MovimientoCaja.clean()` (alta directa/admin), es la Caja Banco, no el mostrador.
    abrir_caja(usuario=usuario, tipo=Caja.CAJA_BANCO)
    # A propósito, el mostrador NO se abre acá: si el default fuera "mostrador" por error, este
    # alta fallaría con CajaCerradaError en vez de guardar bien.
    tipo_ingreso = TipoIngreso.objects.create(descripcion='Varios')

    ingreso = Ingreso.objects.create(
        usuario=usuario, sucursal=usuario.sucursal, tipo='ingreso', importe=Decimal('100.00'),
        concepto='Test', tipo_ingreso=tipo_ingreso,
    )

    assert ingreso.caja.tipo == Caja.CAJA_BANCO


@pytest.mark.django_db
def test_servicios_de_administracion_necesitan_caja_banco_abierta_no_mostrador(usuario):
    # Mismo punto que el test de arriba, pero por el camino real del frontend nuevo
    # (crear_ingreso/crear_retiro_efectivo, via _crear_movimiento_caja) -con sólo el mostrador
    # abierto (sin Caja Banco), deberían rechazar en vez de caer de rebote en el mostrador.
    abrir_caja(usuario=usuario)
    tipo_ingreso = TipoIngreso.objects.create(descripcion='Varios')

    with pytest.raises(CajaCerradaError):
        crear_ingreso(usuario=usuario, concepto='Test', importe=Decimal('100.00'), tipo_ingreso=tipo_ingreso)
    with pytest.raises(CajaCerradaError):
        crear_retiro_efectivo(usuario=usuario, concepto='Test', importe=Decimal('100.00'))


@pytest.mark.django_db
def test_servicios_de_administracion_van_a_caja_banco_cuando_esta_abierta(usuario):
    abrir_caja(usuario=usuario)
    abrir_caja(usuario=usuario, tipo=Caja.CAJA_BANCO)
    tipo_ingreso = TipoIngreso.objects.create(descripcion='Varios')

    ingreso = crear_ingreso(usuario=usuario, concepto='Test', importe=Decimal('100.00'), tipo_ingreso=tipo_ingreso)
    retiro = crear_retiro_efectivo(usuario=usuario, concepto='Test', importe=Decimal('50.00'))

    assert ingreso.caja.tipo == Caja.CAJA_BANCO
    assert retiro.caja.tipo == Caja.CAJA_BANCO


@pytest.mark.django_db
def test_api_abrir_caja_banco_y_traspasar(api_client, usuario):
    r_mostrador = api_client.post('/api/v1/caja/abrir/')
    assert r_mostrador.status_code == 201
    r_caja_banco = api_client.post('/api/v1/caja/abrir/', {'tipo': Caja.CAJA_BANCO})
    assert r_caja_banco.status_code == 201
    assert r_caja_banco.json()['tipo'] == Caja.CAJA_BANCO

    tipo_ingreso = TipoIngreso.objects.create(descripcion='Ventas')
    Ingreso.objects.create(
        usuario=usuario, sucursal=usuario.sucursal,
        caja=Caja.objects.get(id=r_mostrador.json()['id']),
        tipo='ingreso', importe=Decimal('10000.00'), concepto='Venta del día', tipo_ingreso=tipo_ingreso,
    )

    r_traspaso = api_client.post('/api/v1/caja/traspasar/', {
        'tipo_origen': Caja.MOSTRADOR, 'tipo_destino': Caja.CAJA_BANCO, 'importe': '4000.00',
    })

    assert r_traspaso.status_code == 201
    assert r_traspaso.json()['retiro']['importe'] == '4000.00'
    assert r_traspaso.json()['ingreso']['importe'] == '4000.00'


@pytest.mark.django_db
def test_api_abrir_sin_tipo_sigue_abriendo_mostrador(api_client):
    # Compat: el frontend que todavía no manda `tipo` en el body sigue abriendo mostrador.
    response = api_client.post('/api/v1/caja/abrir/')

    assert response.status_code == 201
    assert response.json()['tipo'] == Caja.MOSTRADOR
