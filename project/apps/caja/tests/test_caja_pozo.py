"""Caja pozo: un segundo centro de fondos por sucursal, independiente de la caja mostrador
(ventas/cobros de siempre) -no tiene el ciclo diario de apertura/cierre/arqueo del mostrador, se
abre una vez y junta la plata que se le traspasa (ver DEC-010 en docs/modernizacion/DECISIONES.md
y caja/services.py `traspasar_entre_cajas`)."""
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from caja.exceptions import CajaCerradaError, CajaYaAbiertaError, TraspasoInvalidoError
from caja.models import Caja, Ingreso, RetiroEfectivo, TipoIngreso
from caja.services import abrir_caja, cerrar_caja, traspasar_entre_cajas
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
def test_abrir_pozo_no_pisa_ni_depende_del_mostrador(sucursal, usuario):
    mostrador = abrir_caja(usuario=usuario)
    pozo = abrir_caja(usuario=usuario, tipo=Caja.POZO)

    assert mostrador.tipo == Caja.MOSTRADOR
    assert pozo.tipo == Caja.POZO
    assert mostrador.id != pozo.id
    # Las dos quedan abiertas a la vez, sin pisarse -antes sólo podía haber una Caja abierta
    # por sucursal en total, ahora es una por (sucursal, tipo).
    assert Caja.objects.filter(sucursal=sucursal, fecha_fin__isnull=True).count() == 2


@pytest.mark.django_db
def test_no_se_puede_abrir_dos_mostrador_pero_si_mostrador_y_pozo(usuario):
    abrir_caja(usuario=usuario)
    with pytest.raises(CajaYaAbiertaError):
        abrir_caja(usuario=usuario)
    # El pozo es un tipo distinto -no choca con la restricción de arriba.
    abrir_caja(usuario=usuario, tipo=Caja.POZO)
    with pytest.raises(CajaYaAbiertaError):
        abrir_caja(usuario=usuario, tipo=Caja.POZO)


@pytest.mark.django_db
def test_pozo_no_hereda_el_saldo_del_mostrador(usuario):
    # abrir_caja hereda caja_inicial de la ÚLTIMA CERRADA DEL MISMO TIPO -abrir la pozo por
    # primera vez no tiene por qué arrancar con el saldo de un mostrador ya cerrado con plata.
    mostrador = abrir_caja(usuario=usuario)
    cerrar_caja(mostrador, arqueo=Decimal('50000.00'))

    pozo = abrir_caja(usuario=usuario, tipo=Caja.POZO)

    assert pozo.caja_inicial == Decimal('0')


@pytest.mark.django_db
def test_traspaso_de_mostrador_a_pozo_mueve_el_saldo_de_una_a_otra(usuario):
    abrir_caja(usuario=usuario)
    abrir_caja(usuario=usuario, tipo=Caja.POZO)
    # El importe tiene que poder "salir" del mostrador -ahí entra como un ingreso cualquiera.
    tipo_ingreso = TipoIngreso.objects.create(descripcion='Ventas')
    Ingreso.objects.create(
        usuario=usuario, sucursal=usuario.sucursal,
        caja=Caja.objects.get(sucursal=usuario.sucursal, tipo=Caja.MOSTRADOR, fecha_fin__isnull=True),
        tipo='ingreso', importe=Decimal('10000.00'), concepto='Venta del día', tipo_ingreso=tipo_ingreso,
    )

    retiro, ingreso = traspasar_entre_cajas(
        usuario=usuario, tipo_origen=Caja.MOSTRADOR, tipo_destino=Caja.POZO, importe=Decimal('7000.00'),
    )

    mostrador = Caja.objects.get(sucursal=usuario.sucursal, tipo=Caja.MOSTRADOR, fecha_fin__isnull=True)
    pozo = Caja.objects.get(sucursal=usuario.sucursal, tipo=Caja.POZO, fecha_fin__isnull=True)
    assert calcular_saldo_caja(mostrador) == Decimal('3000.00')  # 10000 ingresado - 7000 traspasado
    assert calcular_saldo_caja(pozo) == Decimal('7000.00')
    assert isinstance(retiro, RetiroEfectivo)
    assert isinstance(ingreso, Ingreso)
    # Quedan enlazados -se puede reconstruir el traspaso como una sola operación, no dos
    # movimientos sueltos que coinciden en monto de casualidad.
    assert retiro.movimiento_relacionado_id == ingreso.id
    assert ingreso.movimiento_relacionado_id == retiro.id


@pytest.mark.django_db
def test_traspaso_de_pozo_a_mostrador_tambien_funciona(usuario):
    abrir_caja(usuario=usuario)
    abrir_caja(usuario=usuario, tipo=Caja.POZO)
    pozo = Caja.objects.get(sucursal=usuario.sucursal, tipo=Caja.POZO, fecha_fin__isnull=True)
    tipo_ingreso = TipoIngreso.objects.create(descripcion='Ventas')
    Ingreso.objects.create(
        usuario=usuario, sucursal=usuario.sucursal, caja=pozo,
        tipo='ingreso', importe=Decimal('20000.00'), concepto='Acumulado', tipo_ingreso=tipo_ingreso,
    )

    traspasar_entre_cajas(
        usuario=usuario, tipo_origen=Caja.POZO, tipo_destino=Caja.MOSTRADOR, importe=Decimal('5000.00'),
    )

    mostrador = Caja.objects.get(sucursal=usuario.sucursal, tipo=Caja.MOSTRADOR, fecha_fin__isnull=True)
    assert calcular_saldo_caja(pozo) == Decimal('15000.00')
    assert calcular_saldo_caja(mostrador) == Decimal('5000.00')


@pytest.mark.django_db
def test_traspaso_falla_si_el_destino_no_esta_abierto(usuario):
    abrir_caja(usuario=usuario)

    with pytest.raises(CajaCerradaError):
        traspasar_entre_cajas(
            usuario=usuario, tipo_origen=Caja.MOSTRADOR, tipo_destino=Caja.POZO, importe=Decimal('100.00'),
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
    abrir_caja(usuario=usuario, tipo=Caja.POZO)

    with pytest.raises(TraspasoInvalidoError):
        traspasar_entre_cajas(
            usuario=usuario, tipo_origen=Caja.MOSTRADOR, tipo_destino=Caja.POZO, importe=Decimal('0'),
        )


@pytest.mark.django_db
def test_cerrar_pozo_no_exige_ventas_cobradas(usuario):
    # Las ventas sin cobrar sólo bloquean el cierre del MOSTRADOR -el pozo no tiene nada que ver
    # con las ventas, no debería importarle.
    persona = Persona.objects.create(nombre='Juan', apellido='Cliente', documento_identidad='22222222')
    cliente = Cliente.objects.create(persona=persona, condicion_iva=Cliente.CONSUMIDOR_FINAL)
    persona_emp = Persona.objects.create(nombre='Ana', apellido='Vendedora', documento_identidad='11111111')
    empleado = Empleado.objects.create(persona=persona_emp, cuil='20111111112')
    Venta.objects.create(
        empleado=empleado, fecha=timezone.now(), monto=Decimal('100.00'), descuento=Decimal('0'),
        sucursal=usuario.sucursal, cliente=cliente, usuario=usuario, cobrada=False, anulado=False,
    )
    pozo = abrir_caja(usuario=usuario, tipo=Caja.POZO)

    cerrada = cerrar_caja(pozo, arqueo=Decimal('0'))

    assert cerrada.fecha_fin is not None


@pytest.mark.django_db
def test_movimiento_sin_caja_abierta_de_ese_tipo_rechaza_el_alta(usuario):
    # Un Ingreso/RetiroEfectivo/Gasto directo (admin, o cualquier caller viejo) sigue yendo al
    # mostrador por default -si no hay mostrador abierto, sigue rechazando igual que siempre.
    with pytest.raises(Exception):
        Ingreso.objects.create(
            usuario=usuario, sucursal=usuario.sucursal, tipo='ingreso', importe=Decimal('100.00'),
            concepto='Test',
        )


@pytest.mark.django_db
def test_api_abrir_pozo_y_traspasar(api_client, usuario):
    r_mostrador = api_client.post('/api/v1/caja/abrir/')
    assert r_mostrador.status_code == 201
    r_pozo = api_client.post('/api/v1/caja/abrir/', {'tipo': Caja.POZO})
    assert r_pozo.status_code == 201
    assert r_pozo.json()['tipo'] == Caja.POZO

    tipo_ingreso = TipoIngreso.objects.create(descripcion='Ventas')
    Ingreso.objects.create(
        usuario=usuario, sucursal=usuario.sucursal,
        caja=Caja.objects.get(id=r_mostrador.json()['id']),
        tipo='ingreso', importe=Decimal('10000.00'), concepto='Venta del día', tipo_ingreso=tipo_ingreso,
    )

    r_traspaso = api_client.post('/api/v1/caja/traspasar/', {
        'tipo_origen': Caja.MOSTRADOR, 'tipo_destino': Caja.POZO, 'importe': '4000.00',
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
