from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from caja.models import Adelanto, Caja, Gasto, Ingreso, RetiroEfectivo, Sueldo, TipoGasto, TipoIngreso
from empleado.models import Empleado, Sucursal
from persona.models import Persona

Usuario = get_user_model()

# (url, payload_extra) para cada endpoint "simple" de movimiento de caja. `payload_extra` se
# completa en cada test con lo que haga falta (empleado/tipo_ingreso/tipo_gasto).
ENDPOINTS = {
    'sueldo': ('/api/v1/sueldo/', lambda ctx: {'descripcion': 'Sueldo agosto', 'importe': '1000.00', 'empleado': ctx['empleado'].id}),
    'adelanto': ('/api/v1/adelanto/', lambda ctx: {'descripcion': 'Adelanto', 'importe': '500.00', 'empleado': ctx['empleado'].id}),
    'ingreso': ('/api/v1/ingreso/', lambda ctx: {'concepto': 'Alquiler cobrado', 'importe': '2000.00', 'tipo_ingreso': ctx['tipo_ingreso'].id}),
    'retiroefectivo': ('/api/v1/retiroefectivo/', lambda ctx: {'concepto': 'Retiro socio', 'importe': '300.00'}),
    'gasto': ('/api/v1/gasto/', lambda ctx: {
        'concepto': 'Papelería', 'importe': '150.00', 'tipo_gasto': ctx['tipo_gasto'].id, 'medio_pago': 'efectivo',
    }),
}
MODELOS = {
    'sueldo': Sueldo, 'adelanto': Adelanto, 'ingreso': Ingreso, 'retiroefectivo': RetiroEfectivo, 'gasto': Gasto,
}


@pytest.fixture
def sucursal():
    return Sucursal.objects.create(nombre='Casa Central', domicilio='Calle Falsa 123')


@pytest.fixture
def otra_sucursal():
    return Sucursal.objects.create(nombre='Sucursal 2', domicilio='Otra 456')


@pytest.fixture
def usuario(sucursal):
    return Usuario.objects.create_user(username='cajera', password='password', sucursal=sucursal)


@pytest.fixture
def encargado(sucursal):
    # Grupo creado en usuario.migrations.0018_grupo_acceso_completo_staff y resincronizado en
    # cada post_migrate (usuario.apps.UsuarioConfig.ready) -> trae change_/delete_ de estos
    # modelos (ver usuario.permisos.MODELOS_ACCESO_COMPLETO).
    usuario = Usuario.objects.create_user(username='encargada', password='password', sucursal=sucursal, is_staff=True)
    usuario.groups.add(Group.objects.get(name='Acceso completo (staff)'))
    return usuario


@pytest.fixture
def empleado():
    persona = Persona.objects.create(nombre='Ana', apellido='Vendedora', documento_identidad='11111111')
    return Empleado.objects.create(persona=persona, cuil='20111111112')


@pytest.fixture
def tipo_ingreso():
    return TipoIngreso.objects.create(descripcion='Alquileres')


@pytest.fixture
def tipo_gasto():
    return TipoGasto.objects.create(descripcion='Insumos')


@pytest.fixture
def contexto(empleado, tipo_ingreso, tipo_gasto):
    return {'empleado': empleado, 'tipo_ingreso': tipo_ingreso, 'tipo_gasto': tipo_gasto}


@pytest.fixture
def client(usuario):
    client = APIClient()
    client.force_authenticate(user=usuario)
    return client


@pytest.mark.django_db
@pytest.mark.parametrize('recurso', ENDPOINTS.keys())
def test_crear_movimiento_con_caja_abierta(recurso, client, usuario, sucursal, contexto):
    Caja.objects.create(sucursal=sucursal, usuario=usuario, tipo=Caja.CAJA_BANCO, caja_inicial=Decimal('0'))
    url, payload_fn = ENDPOINTS[recurso]

    response = client.post(url, payload_fn(contexto))

    assert response.status_code == 201, response.data
    creado = MODELOS[recurso].objects.get(pk=response.data['id'])
    # usuario/sucursal/caja/tipo los pone el servidor, no vienen del payload.
    assert creado.usuario_id == usuario.id
    assert creado.sucursal_id == sucursal.id
    assert creado.cerrado is False


@pytest.mark.django_db
@pytest.mark.parametrize('recurso', ENDPOINTS.keys())
def test_crear_movimiento_sin_caja_abierta_falla(recurso, client, contexto):
    url, payload_fn = ENDPOINTS[recurso]

    response = client.post(url, payload_fn(contexto))

    assert response.status_code == 400
    assert 'caja' in response.data


@pytest.mark.django_db
@pytest.mark.parametrize('recurso', ENDPOINTS.keys())
def test_crear_movimiento_sin_sucursal_falla(recurso, contexto):
    usuario_sin_sucursal = Usuario.objects.create_user(username='sin_sucursal', password='password')
    client = APIClient()
    client.force_authenticate(user=usuario_sin_sucursal)
    url, payload_fn = ENDPOINTS[recurso]

    response = client.post(url, payload_fn(contexto))

    assert response.status_code == 400
    assert 'caja' in response.data


@pytest.mark.django_db
@pytest.mark.parametrize('recurso', ENDPOINTS.keys())
def test_no_se_puede_editar_ni_borrar_un_movimiento_cerrado(recurso, client, usuario, encargado, sucursal, contexto):
    # La edición/borrado la hace un encargado (tiene change_/delete_) -> lo que se prueba acá es
    # la regla de negocio "cerrado", no el permiso en sí (eso lo cubren los tests de abajo).
    caja = Caja.objects.create(sucursal=sucursal, usuario=usuario, tipo=Caja.CAJA_BANCO, caja_inicial=Decimal('0'))
    url, payload_fn = ENDPOINTS[recurso]
    creado_id = client.post(url, payload_fn(contexto)).data['id']
    modelo = MODELOS[recurso]
    modelo.objects.filter(pk=creado_id).update(cerrado=True)
    client_encargado = APIClient()
    client_encargado.force_authenticate(user=encargado)

    resp_patch = client_encargado.patch(f'{url}{creado_id}/', {'importe': '1.00'})
    resp_delete = client_encargado.delete(f'{url}{creado_id}/')

    assert resp_patch.status_code == 400
    assert 'cerrado' in resp_patch.data
    assert resp_delete.status_code == 400
    assert 'cerrado' in resp_delete.data
    assert modelo.objects.filter(pk=creado_id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize('recurso', ENDPOINTS.keys())
def test_cajero_no_puede_editar_ni_borrar(recurso, client, usuario, sucursal, contexto):
    """Un cajero (sin change_/delete_) puede crear el movimiento, pero no corregirlo ni
    borrarlo -incluso estando recién creado, sin cerrar- eso queda para un encargado."""
    Caja.objects.create(sucursal=sucursal, usuario=usuario, tipo=Caja.CAJA_BANCO, caja_inicial=Decimal('0'))
    url, payload_fn = ENDPOINTS[recurso]
    creado_id = client.post(url, payload_fn(contexto)).data['id']
    modelo = MODELOS[recurso]

    resp_patch = client.patch(f'{url}{creado_id}/', {'importe': '1.00'})
    resp_delete = client.delete(f'{url}{creado_id}/')

    assert resp_patch.status_code == 403
    assert resp_delete.status_code == 403
    assert modelo.objects.get(pk=creado_id).importe != Decimal('1.00')


@pytest.mark.django_db
@pytest.mark.parametrize('recurso', ENDPOINTS.keys())
def test_encargado_puede_editar_y_borrar_un_movimiento_abierto(recurso, client, encargado, sucursal, contexto):
    Caja.objects.create(sucursal=sucursal, usuario=encargado, tipo=Caja.CAJA_BANCO, caja_inicial=Decimal('0'))
    url, payload_fn = ENDPOINTS[recurso]
    creado_id = client.post(url, payload_fn(contexto)).data['id']
    modelo = MODELOS[recurso]
    client_encargado = APIClient()
    client_encargado.force_authenticate(user=encargado)

    resp_patch = client_encargado.patch(f'{url}{creado_id}/', {'importe': '1.00'})
    resp_delete = client_encargado.delete(f'{url}{creado_id}/')

    assert resp_patch.status_code == 200
    assert resp_delete.status_code == 204
    assert not modelo.objects.filter(pk=creado_id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize('recurso', ENDPOINTS.keys())
def test_scoping_por_sucursal(recurso, client, usuario, sucursal, otra_sucursal, contexto):
    """Un movimiento de otra sucursal no debe listarse ni ser editable/borrable desde acá."""
    Caja.objects.create(sucursal=sucursal, usuario=usuario, tipo=Caja.CAJA_BANCO, caja_inicial=Decimal('0'))
    usuario_otra = Usuario.objects.create_user(username='otra_cajera', password='password', sucursal=otra_sucursal)
    Caja.objects.create(sucursal=otra_sucursal, usuario=usuario_otra, tipo=Caja.CAJA_BANCO, caja_inicial=Decimal('0'))
    client_otra = APIClient()
    client_otra.force_authenticate(user=usuario_otra)
    url, payload_fn = ENDPOINTS[recurso]
    ajeno_id = client_otra.post(url, payload_fn(contexto)).data['id']

    listado = client.get(url)
    detalle = client.get(f'{url}{ajeno_id}/')

    assert ajeno_id not in [item['id'] for item in listado.data['results']]
    assert detalle.status_code == 404


@pytest.mark.django_db
def test_gasto_requiere_medio_pago(client, usuario, sucursal, contexto):
    Caja.objects.create(sucursal=sucursal, usuario=usuario, tipo=Caja.CAJA_BANCO, caja_inicial=Decimal('0'))

    response = client.post('/api/v1/gasto/', {
        'concepto': 'Papelería', 'importe': '150.00', 'tipo_gasto': contexto['tipo_gasto'].id,
    })

    assert response.status_code == 400
    assert 'medio_pago' in response.data


@pytest.mark.django_db
def test_gasto_acepta_datos_de_factura_opcionales(client, usuario, sucursal, contexto):
    Caja.objects.create(sucursal=sucursal, usuario=usuario, tipo=Caja.CAJA_BANCO, caja_inicial=Decimal('0'))

    response = client.post('/api/v1/gasto/', {
        'concepto': 'Insumos de limpieza', 'importe': '150.00', 'tipo_gasto': contexto['tipo_gasto'].id,
        'medio_pago': 'transferencia', 'alicuota_iva': '21.00', 'monto_iva': '31.50', 'numero_factura': '0001-00012345',
    })

    assert response.status_code == 201, response.data
    gasto = Gasto.objects.get(pk=response.data['id'])
    assert gasto.medio_pago == 'transferencia'
    assert gasto.alicuota_iva == Decimal('21.00')
    assert gasto.monto_iva == Decimal('31.50')
    assert gasto.numero_factura == '0001-00012345'


@pytest.mark.django_db
def test_gasto_sin_datos_de_factura_queda_en_null(client, usuario, sucursal, contexto):
    Caja.objects.create(sucursal=sucursal, usuario=usuario, tipo=Caja.CAJA_BANCO, caja_inicial=Decimal('0'))

    response = client.post('/api/v1/gasto/', {
        'concepto': 'Papelería', 'importe': '150.00', 'tipo_gasto': contexto['tipo_gasto'].id, 'medio_pago': 'efectivo',
    })

    assert response.status_code == 201, response.data
    gasto = Gasto.objects.get(pk=response.data['id'])
    assert gasto.alicuota_iva is None
    assert gasto.monto_iva is None
    assert gasto.numero_factura is None
