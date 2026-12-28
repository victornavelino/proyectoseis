# Decisiones arquitectónicas

Formato: `DEC-XXX: título` + motivo + alternativas consideradas + implicancias. Se agregan a
medida que se toman, en orden cronológico ascendente.

---

## DEC-001: Mantener Django Admin como backoffice

**Decisión**: Django Admin sigue existiendo indefinidamente como herramienta administrativa,
en paralelo al nuevo frontend React. No se retira ninguna funcionalidad de Admin como parte de
esta modernización salvo que se documente explícitamente lo contrario.

**Motivo**: Es requisito explícito del usuario (`especificaciones.md` §1, §6, §8) y evita una
reescritura riesgosa "a ciegas": gran parte de la lógica de negocio real hoy vive en
personalizaciones de Admin (ver `SISTEMA_ACTUAL.md` §7) que tomaría tiempo no trivial reproducir
1:1 en React sin antes entenderlas a fondo.

**Alternativas consideradas**: reemplazo total inmediato de Admin por React — descartada por
riesgo de pérdida de funcionalidad y por instrucción explícita del usuario.

**Implicancias**: el backend debe seguir sirviendo tanto vistas Admin como API DRF sobre los
mismos modelos; la lógica de negocio compartida (cálculo de precios, saldo de caja, etc.) debe
extraerse a funciones/servicios reutilizables por ambos consumidores en vez de duplicarse.

---

## DEC-002: OAuth2 con Authorization Code + PKCE para el cliente React

**Decisión**: el frontend React se autentica contra Django usando el flujo **Authorization Code
con PKCE** de OAuth2, sobre `django-oauth-toolkit` (ya instalado). No se usa Resource Owner
Password Credentials.

**Motivo**: es el flujo recomendado para SPAs públicas (sin client secret embebido en el
navegador) y evita manejar credenciales de usuario directamente en el frontend.

**Alternativas consideradas**: password grant simple — descartado, deprecado en OAuth 2.1 y menos
seguro para este caso.

**Implicancias**: hay que crear una `Application` de tipo *public* + *authorization-code* en
`django-oauth-toolkit`, definir la pantalla/redirect de callback en React, y resolver el
almacenamiento del `access_token`/`refresh_token` en el cliente (ver `ARQUITECTURA.md` §
Autenticación). Queda como trabajo concreto de la etapa "OAuth2 para cliente SPA" del roadmap.

**Implementación y verificación (etapa 5, ejecutada)**:
- `project/settings/base.py`: `OAUTH2_PROVIDER` configurado explícitamente (`SCOPES` como dict
  `{'read': ..., 'write': ...}`, `ACCESS_TOKEN_EXPIRE_SECONDS=1800` /30 min/,
  `REFRESH_TOKEN_EXPIRE_SECONDS=2592000` /30 días/, `ROTATE_REFRESH_TOKEN=True`,
  `PKCE_REQUIRED=True` — estas dos últimas ya eran el default de la librería, se dejaron
  explícitas para que la intención quede documentada en el propio settings).
- `OAUTH2_SPA_REDIRECT_URIS` (nuevo setting, desde env `OAUTH2_SPA_REDIRECT_URIS`): redirect
  URI(s) del frontend.
- Management command nuevo `crear_aplicacion_oauth_spa` (`usuario` app): crea/actualiza
  (idempotente, por `name`) la `Application` pública de `django-oauth-toolkit`
  (`client_type=public`, `authorization_grant_type=authorization-code`). No genera
  `client_secret` (no aplica a un cliente público). Se corre con
  `python manage.py crear_aplicacion_oauth_spa` (toma las redirect URIs de
  `OAUTH2_SPA_REDIRECT_URIS`) o pasando `--redirect-uris` a mano.
- **Bug encontrado y corregido en el camino**: `project/settings/testing.py` traía su propio
  `OAUTH2_PROVIDER = {'SCOPES': ['read', 'write', 'groups']}` (lista), que pisaba por completo
  el `OAUTH2_PROVIDER` (dict) de `base.py` y rompía con
  `AttributeError: 'list' object has no attribute 'keys'` en cuanto se ejercitaba un flujo de
  autorización real — la librería instalada espera `SCOPES` como dict. Sólo afectaba a
  `testing.py` (usado por pytest y por los smoke tests de esta sesión), **no** a
  `development`/`production`, que ya usaban el dict correcto de `base.py`. Se sacó la
  redefinición de `testing.py` para que herede el `OAUTH2_PROVIDER` de `base.py`.
- **Verificado con un smoke test funcional end-to-end** (no simulado): `Authorization Code +
  PKCE` completo — `/oauth2/authorize/` (con `code_challenge`/`code_challenge_method=S256`) →
  `/oauth2/token/` (con `code_verifier`) → llamada real a un endpoint protegido con el
  `access_token` (`Authorization: Bearer ...`, pasando por `OAuth2Authentication`, no
  `force_authenticate`) → `refresh_token` (confirmado que rota: el `refresh_token` viejo deja de
  servir y el `access_token` viejo se invalida) → `revoke_token` (confirmado que invalida el
  token). También se probó que el flujo **rechaza** un `code_verifier` incorrecto (400
  `invalid_grant`) y que **exige** PKCE (sin `code_challenge`, `/authorize/` redirige con
  `error=invalid_request&error_description=Code+challenge+required.`).
- **Hallazgo para PEND-I**: al forzar un login con `AUTHENTICATION_BACKENDS` tal como está
  configurado hoy, el primer backend (`drf_social_oauth2.backends.DjangoOAuth2`) **falla al
  instanciarse** (`social_core.exceptions.DefaultStrategyMissingError`) porque `social_django`
  no está en `INSTALLED_APPS` ni hay `SOCIAL_AUTH_STRATEGY` configurado. No es sólo "posiblemente
  sin usar" — está roto si algo lo invoca. Refuerza la sospecha de PEND-I. No se tocó
  `AUTHENTICATION_BACKENDS` todavía (fuera de alcance de esta etapa; se decide en PEND-I).

**Bug real encontrado recién al probar contra un navegador de verdad (etapa 6, no en el smoke
test de la etapa 5 — ver por qué abajo) y corregido**: `/oauth2/authorize/` exige sesión iniciada
(`LoginRequiredMixin`) y redirige a `settings.LOGIN_URL` si no la hay. Este proyecto nunca definió
`LOGIN_URL`, así que Django usaba su default (`/accounts/login/`), **inexistente acá** → 404 real
al hacer click en "iniciar sesión" desde el frontend. El smoke test de la etapa 5 no lo detectó
porque usaba `Client.force_login()`, que setea la sesión directamente sin pasar por ninguna
pantalla de login — un atajo de testing que sortea exactamente el tramo que estaba roto.

Corrección:
- `project/urls.py`: nuevas rutas `path('login/', ...)` / `path('logout/', ...)` con las vistas
  estándar de `django.contrib.auth.views` (`LoginView`/`LogoutView`).
- `project/templates/registration/login.html` (nuevo): template mínimo para `LoginView`.
- `project/settings/base.py`: `LOGIN_URL = '/login/'`, `LOGIN_REDIRECT_URL = '/admin/'`.
- **Importante — por qué no se usó `/admin/login/`** (que sí existe): el login de Django Admin
  exige `is_staff=True` (`AdminAuthenticationForm.confirm_login_allowed`), por diseño. Si
  `LOGIN_URL` hubiera apuntado ahí, cualquier empleado de mostrador con cuenta no-staff (la
  mayoría — `is_staff` está pensado para quien accede al backoffice) **jamás hubiera podido
  loguearse en el frontend React**, con usuario y contraseña correctos y todo. `/login/` usa el
  `AuthenticationForm` genérico, que sólo exige `is_active`.
- Re-verificado con un smoke test que **no usa `force_login`**: sesión anónima real →
  `/oauth2/authorize/` → 302 a `/login/` → `GET` de la página de login (200, confirma que el
  template existe y renderiza) → `POST` real del formulario con usuario/contraseña de un
  **usuario explícitamente no-staff** → redirige de vuelta a `/oauth2/authorize/` → pantalla de
  consentimiento (200) → `POST allow` → `code` de vuelta al frontend. Circuito completo, sin
  atajos de testing, con el caso exacto que se había roto.

---

## DEC-003: Respuestas de la API en JSON plano (no JSON:API)

**Decisión**: todos los endpoints DRF, incluidos los 2 que ya existían (`persona`, `usuario`),
usan JSON plano (`rest_framework.renderers.JSONRenderer`/`JSONParser`) en vez del formato
JSON:API que traía `djangorestframework-jsonapi`.

**Motivo**: simplifica el consumo desde React (sin necesidad de una librería cliente JSON:API ni
de desanidar `data.attributes`) y evita mantener dos convenciones de respuesta a medida que se
agreguen ViewSets nuevos.

**Alternativas consideradas**: mantener JSON:API para lo existente y usar JSON plano sólo para
endpoints nuevos — descartada por significar dos convenciones conviviendo permanentemente.

**Implicancias — ya ejecutado en esta sesión**:
- `REST_FRAMEWORK` en `project/settings/base.py`: renderer/parser/paginación pasaron a las
  clases estándar de DRF; se sacó `EXCEPTION_HANDLER` y `DEFAULT_METADATA_CLASS` (eran
  específicos de JSON:API, ahora usan los default de DRF).
- `util/paginations.py`: `LargePagination` ahora extiende
  `rest_framework.pagination.PageNumberPagination` en vez de `JsonApiPageNumberPagination`.
- `persona/serializers.py` y `usuario/serializers.py`: import cambiado de
  `rest_framework_json_api` a `rest_framework`; se sacó `included_serializers` (concepto de
  JSON:API); se agregó `id` explícito a los campos (antes lo exponía el renderer JSON:API
  automáticamente); `UsuarioSerializer.groups` ahora se declara explícito como
  `GroupSerializer(many=True, read_only=True)` para seguir devolviendo el objeto completo
  (antes lo resolvía `included_serializers`); se sacó del `PersonaSerializer` un
  `extra_kwargs={'usuario': {'read_only': True}}` que referenciaba un campo `usuario` que
  **no existe** en el modelo `Persona` (código muerto/incorrecto de antes, no relacionado con
  este cambio pero se limpió de paso por tocar el mismo archivo).
- `requirements/base.txt`: se sacó `djangorestframework-jsonapi` (ya no se usa en ningún lado del
  código, verificado con grep antes de sacarlo).
- Verificado con `manage.py check` (settings de testing) y una instanciación manual de los
  serializers: ambos endpoints existentes siguen respondiendo con la misma información (incluido
  `id`, `telefonos` anidados, `groups` anidados), sólo cambia el sobre JSON.
- **Pendiente para quien despliegue**: correr `pip install -r requirements/production.txt` (o el
  que corresponda) de nuevo para que el entorno reinstale sin `djangorestframework-jsonapi`; no
  rompe si queda instalado de más, pero conviene limpiarlo.

---

## DEC-004: `inventario` queda desactivado por ahora

**Decisión**: no se reactiva el Admin de `inventario` (hoy comentado por completo, ver
`SISTEMA_ACTUAL.md` §7) ni se diseña stock nuevo en esta etapa. La app y sus modelos siguen en el
código tal cual están, sin tocar.

**Motivo**: decisión explícita del usuario — no es prioridad ahora.

**Implicancias**: la etapa "Stock/Inventario" del `ROADMAP.md` queda pospuesta indefinidamente
(no se planifica ni se estima todavía). Si en el futuro se retoma, hay que volver a preguntar si
se reactiva tal cual estaba o se rediseña (sigue sin existir un campo de stock/saldo por
artículo, ver `SISTEMA_ACTUAL.md` §14).

---

## DEC-005: Contraseña de `backup_db.sh` fuera del archivo, por variable de entorno

**Decisión**: `backup_db.sh` ya no contiene la contraseña de PostgreSQL en texto plano; la toma
de la variable de entorno `PGPASSWORD`, que debe exportarse en el entorno donde corre el script
(crontab del servidor, o un archivo local no versionado que se source antes de invocarlo), y el
script falla explícitamente si no está seteada.

**Motivo**: la contraseña estaba commiteada en texto plano en el historial de git (commit
`e87d3a5`) — un secreto real filtrado, hallazgo de la auditoría (`SISTEMA_ACTUAL.md` §11, §15.1).

**Implicancias — importante, acción pendiente del usuario sobre infraestructura real**:
1. **Rotar la contraseña de PostgreSQL en el servidor de producción** (la que estaba filtrada,
   `vallE.852`, hay que asumirla comprometida aunque el servidor no sea públicamente accesible).
   Esto no se puede hacer desde este repositorio.
2. Exportar la nueva contraseña como `PGPASSWORD` en el entorno donde se ejecuta
   `backup_db.sh` (por ejemplo, agregando una línea al crontab del usuario que corre el backup, o
   un `source /ruta/no/versionada/backup.env` al principio de la tarea programada).
3. El código de `backup_db.sh` ya está corregido en este commit; **el secreto sigue existiendo en
   el historial de git** de todos modos (commit `e87d3a5`) — si se quiere eliminarlo también de
   ahí (reescritura de historia con `git filter-repo`/BFG + force-push), es una operación
   destructiva sobre un repositorio compartido que requiere coordinación aparte y no se hizo acá;
   avisar si se quiere encarar.

---

## DEC-006: la balanza sigue siendo un llamado directo del navegador (PEND-F resuelto)

**Decisión**: React sigue llamando directo a `http://localhost:4700` desde el navegador para
leer el peso, igual que el JS legacy — no se cambia esa arquitectura.

**Motivo**: en cada máquina de venta hay un script Python propio (fuera de este repositorio) que
expone el peso de la balanza en ese puerto local de esa máquina específica. Es una integración
por-máquina, no algo que Django pueda intermediar sin agregar una dependencia de red innecesaria
(el navegador ya está físicamente en la misma máquina que la balanza).

**Implicancias**: el endpoint transaccional de alta de venta (`venta/api.py`, acción `crear`)
recibe `cantidad_peso` ya resuelta en el payload — no intenta leer la balanza ni conocer su
existencia. Queda documentado en `venta/services.py`/`API.md` para que quien construya la pantalla
de venta en React sepa que ese paso (leer `http://localhost:4700`) sigue siendo responsabilidad
100% del frontend, tal como hoy.

---

## DEC-007: `venta.CierreVentas` queda sin migrar (PEND-G resuelto)

**Decisión**: `CierreVentas` no se migra a DRF ni se reactiva su Admin. Sólo el cierre de caja
(`caja.Caja` + `caja` app) es el flujo vigente.

**Motivo**: confirmado por el usuario — el cierre de ventas por rango de tickets ya no se usa,
sólo el cierre de caja.

**Implicancias**: el modelo `CierreVentas` y las funciones de cálculo asociadas
(`venta.utils.calcular_importe_eventuales/descuentos/asado/blandos`) quedan tal cual están,
sin tocar, como candidatas a limpieza de código legacy en la etapa 19 (no se hizo ahora — no es
parte de esta etapa, y no rompen nada por seguir existiendo). El endpoint DRF de `venta` no
expone nada relacionado a `CierreVentas`.

---

## DEC-008: corregir `MovimientoCaja.clean()` para que filtre por sucursal

**Decisión**: `caja.models.MovimientoCaja.clean()` ahora toma la última `Caja` **de la sucursal
del movimiento** (`Caja.objects.filter(sucursal=self.sucursal).latest('id')`) en vez de la
última creada en **todo el sistema** (`Caja.objects.latest('id')`).

**Motivo**: al construir el endpoint de cobro combinado (`caja/services.py`) se detectó que el
bug ya señalado en la auditoría (`SISTEMA_ACTUAL.md` §15.8) era más grave de lo estimado: con más
de una sucursal operando cajas simultáneamente, **todos** los movimientos de caja del sistema
(`CobroVenta`, `Sueldo`, `Adelanto`, `Ingreso`, `RetiroEfectivo`, `Gasto` — todas las subclases de
`MovimientoCaja`, en Admin y ahora también en la API) terminaban atados a la caja creada más
recientemente en cualquier sucursal, no a la caja abierta de la sucursal donde realmente estaba
operando el usuario. Peor aún: si esa caja "más reciente globalmente" estaba cerrada, el sistema
rechazaba **todo** movimiento de caja en **cualquier** sucursal, aunque la caja de esa sucursal
estuviera abierta.

**Alternativas consideradas**: dejarlo como estaba y sólo documentarlo (opción que se le
planteó explícitamente al usuario) — se descartó porque el usuario pidió corregirlo.

**Implicancias**:
- Cambio en `project/apps/caja/models.py`, método `MovimientoCaja.clean()` — mismo
  comportamiento cuando sólo hay una sucursal operando (caso más común hasta ahora), cambia el
  comportamiento sólo cuando hay más de una caja abierta en sucursales distintas al mismo tiempo
  — que es exactamente el caso que estaba roto.
- No requiere migración (no cambia campos del modelo, sólo lógica de validación).
- Afecta tanto a Django Admin como a la API nueva, porque comparten el mismo modelo — es
  intencional, es la corrección de un bug, no un cambio de regla de negocio.
- Verificado con un smoke test específico: se abrieron cajas en dos sucursales distintas (la
  segunda con id mayor que la primera) y se confirmó que un cobro en la primera sucursal quedó
  atado a **su propia** caja, no a la de la segunda.

---

## DEC-009: el frontend React vive en el mismo dominio que Django

**Decisión**: en producción, el frontend React se sirve desde el mismo dominio que la API
Django (no un subdominio ni un dominio separado).

**Motivo**: decisión explícita del usuario. Simplifica CORS (las requests del frontend a la API
son same-origin, no hace falta configurar orígenes cruzados en producción) y permite que el
`refresh_token` viaje en una cookie `httpOnly`+`secure` de primer origen, sin la complejidad de
cookies cross-subdomain ni de un proxy intermedio.

**Alternativas consideradas**: subdominio distinto (`app.dominio.com` hablando con
`api.dominio.com`) — descartada por el usuario, hubiera requerido `CORS_ALLOWED_ORIGINS` y
cookies `SameSite=None`/cross-subdomain.

**Implicancias**:
- `CORS_ALLOW_ALL_ORIGINS = True` (estaba así desde antes de esta modernización) se reemplaza
  por `CORS_ALLOWED_ORIGINS` explícito, tomado de una variable de entorno — en producción no
  debería necesitarse ningún origen cross-site una vez que el build de React se sirva desde el
  mismo dominio, pero **en desarrollo** el servidor de Vite corre en otro puerto
  (`localhost:5173` por defecto) que técnicamente sí es "otro origen" para el navegador, así que
  se necesita igual una lista chica de orígenes de desarrollo permitidos.
- El `redirect_uri` de la `Application` OAuth2 (`OAUTH2_SPA_REDIRECT_URIS`, DEC-002) en
  producción va a ser una ruta bajo el mismo dominio (ej.
  `https://carniceria.dominio.com/auth/callback`), no un dominio aparte.
- Si en el futuro se decide separar el frontend a otro dominio, esta decisión debería
  revisitarse (nueva entrada `DEC-0XX`, no editar esta retroactivamente).

---

## DEC-010: Migrar a Django 5.2 (y el bump de dependencias que arrastra), sólo en `feature-afip`

**Decisión**: para poder usar `django-afip` (ver DEC-011), se sube Django de 4.2.30 a 5.2.18 en
la rama `feature-afip` — `django-afip==14.1.0` lo exige como mínimo. Esto no es un bump aislado:
arrastra actualizar varias dependencias que fijan su propia compatibilidad con la versión de
Django o entre sí. `feature-dokploy` (producción) sigue en Django 4.2 hasta que este trabajo se
mergee.

**Motivo**: no había forma de usar `django-afip` sin subir Django primero — es un requisito duro
de la librería, no una preferencia.

**Alternativas consideradas**: fijar `django-afip` a una versión vieja compatible con Django
4.2 — descartada, las versiones viejas de `django-afip` no tienen el soporte de ARCA/RG 4892 (QR
obligatorio) que se necesita; quedarse en Django 4.2 y escribir la integración con ARCA a mano
(SOAP/WSFEv1 directo) — descartada, ver DEC-011.

**Implicancias — cada pin de `requirements/base.txt` tiene una razón concreta, no es "lo último
disponible"**:
- `social-auth-app-django` sube a `5.9.0`, pero **no** a la última (7.x). Desde la 5.9,
  `social_django` necesita estar en `INSTALLED_APPS` para que `PythonSocialAuthConfig.ready()`
  inicialice lo que antes se parchaba al importar el módulo (ver el comentario ya existente en
  `project/settings/base.py`, `THIRD_PARTY_APPS`) — se agregó. Versiones más nuevas (7.x) tienen
  cambios de API que rompen `drf_social_oauth2.backends.DjangoOAuth2` (pierde `MissingBackend`,
  que ese backend necesita) — no vale la pena resolver eso ahora sólo para estar en la última
  versión.
- `cryptography` se pinea en `46.0.7`, **no** se sube a la última (50.x disponible). Versiones
  más nuevas rompen la generación de CSR de `django-afip` (`OpenSSL.crypto.X509Req`, usado para
  pedir el certificado de ARCA) — confirmado al intentar subir, no es preventivo.
- `jwcrypto` se pinea en `1.5.8`, **no** a 1.6+. Desde `jwcrypto` 1.5.9, la librería exige
  `cryptography>=49`, lo que choca directo con el pin de arriba. `django-oauth-toolkit` no fija
  una versión de `jwcrypto`, así que sin este pin explícito `pip` se lleva la última y rompe la
  resolución de dependencias.
- `weasyprint` **baja** de `69.0` a `67.0` — es el único downgrade real del lote. Lo arrastra
  `django-renderpdf` (usado internamente por `django_afip.pdf.PdfBuilder` para armar el PDF del
  comprobante), que no soporta weasyprint 69. Antes de aceptar el downgrade se re-renderizó el
  ticket de cierre de caja (`ticket_cierre_caja.html`) con la 67.0 y se comparó pixel a pixel
  contra el render conocido con la 69.0 — idéntico, no hay regresión visual en los tickets ya
  existentes.
- El resto de los bumps (DRF 3.16.1→3.18.3, `django-oauth-toolkit` 2.4.0→3.4.1, `django-filter`
  25.1→26.2, `django-import-export`, `django-js-asset`, `django-mptt`) son simplemente lo que
  pedía la resolución de dependencias al fijar Django 5.2 y los pines de arriba — no hubo una
  decisión particular en cada uno, sólo se corrió la suite completa de tests después y se verificó
  que siguiera en verde.
- Toda esta migración vive sólo en `feature-afip` — fusionarla a `feature-dokploy` significa que
  producción (3 instancias reales) pasa a correr sobre Django 5.2 de un día para el otro, así que
  el merge se hace con el mismo cuidado que cualquier cambio que toque producción (confirmación
  explícita antes de pushear, ver `CLAUDE.md`).

---

## DEC-011: `django-afip` como librería para la facturación ARCA, alcance Factura C / Monotributo

**Decisión**: la emisión de comprobantes fiscales electrónicos se hace con la librería
`django-afip` (ya probada, mantenida, con modelos Django propios para `TaxPayer`/
`PointOfSales`/`Receipt`/`ReceiptEntry`/`ReceiptPDF`) en vez de escribir un cliente SOAP propio
contra WSAA/WSFEv1 de ARCA. El alcance inicial es sólo **Factura C**, sin discriminar IVA, para
emisores **Monotributo** — los 3 comercios que usan este sistema hoy están en ese régimen.

**Motivo**: `django-afip` ya resuelve, probado y mantenido por terceros, las partes más
riesgosas de integrar con ARCA: el manejo de WSAA (autenticación por certificado, tickets de
acceso con expiración), la generación del CSR, el armado del QR que exige la RG 4892, y un
template de PDF ya armado para Factura C — reimplementar todo eso a mano para un sistema de 3
comercios chicos no se justifica. Limitar el alcance a Factura C/Monotributo evita diseñar de
entrada para Responsable Inscripto (Factura A/B con IVA discriminado), que hoy no hace falta.

**Alternativas consideradas**: cliente SOAP propio contra WSFEv1 — descartada, mucho más trabajo
y riesgo para el mismo resultado; cubrir desde el principio Responsable Inscripto también —
descartada, ningún cliente actual lo necesita y hubiera complicado el modelo de datos sin un caso
de uso real que lo pida.

**Implicancias**: si en el futuro un comercio pasa a Responsable Inscripto (o se suma uno nuevo
que ya lo sea), hay que extender `facturacion/services.py` para discriminar IVA y elegir
Factura A/B según el `condicion_iva` del cliente — hoy sólo contempla el camino Monotributo
(`CONDICION_IVA_CLIENTE_ARCA`, ver el módulo).

---

## DEC-012: la emisión del comprobante es a demanda, no automática al cobrar la venta

**Decisión**: `facturacion/services.py::generar_y_emitir_comprobante` se dispara explícitamente
(botón "Facturar" en el frontend, o acción de admin) — cobrar una venta (`caja/services.py::
cobrar_venta`) nunca llama a este servicio automáticamente.

**Motivo**: ARCA es un servicio externo (WSAA/WSFEv1) que puede estar caído o responder lento. Si
la emisión fuera parte del flujo de cobro, una caída de ARCA bloquearía o demoraría el cobro de
una venta real en el mostrador — inaceptable para un POS en uso real. Separando ambas cosas, el
cobro siempre funciona (dependa sólo de la base de datos local) y la facturación se reintenta
después sin afectar la venta ya cobrada.

**Alternativas consideradas**: emisión automática con reintentos en background (ej. una tarea
async/celery) — descartada por ahora, el proyecto no tiene infraestructura de tareas en segundo
plano y agregarla sólo para esto es desproporcionado al tamaño del problema; se puede reconsiderar
más adelante si la emisión manual resulta tediosa en el uso real.

**Implicancias**: `ComprobanteVenta.estado` (`pendiente`/`emitido`/`error`) vive independiente de
`Venta.cobrada` — una venta puede estar cobrada hace rato sin tener nunca un comprobante, o con
uno en estado `error` esperando un reintento. El frontend refleja esto con tres estados visuales
distintos en el botón de facturar (ver `ESTADO.md`).

---

## DEC-013: reparto proporcional del descuento entre los renglones del comprobante

**Decisión**: cuando una venta tiene `descuento` a nivel total, `_crear_entradas_receipt`
(`facturacion/services.py`) lo reparte proporcionalmente como el campo `discount` de cada
`ReceiptEntry` (renglón real, un artículo vendido), a prorrata del peso de cada renglón sobre el
bruto, con el resto del redondeo absorbido primero por el último renglón y, si ese renglón no
tiene bruto suficiente para absorberlo todo (ver más abajo), empujado hacia atrás a los
renglones anteriores que todavía tengan margen.

**Motivo**: se intentó primero representar el descuento como un renglón aparte con precio
negativo — se descartó: `ReceiptEntry` no admite precios negativos, y la intención es que cada
renglón sea un descuento *sobre ese artículo*, no una línea libre (`discount` tiene un
`MinValueValidator(0)`; no hay, en cambio, ningún constraint real de `django-afip` que impida
`discount > quantity * unit_price` en una fila -se pensaba que sí, corregido más abajo). Un solo
artículo además puede no alcanzar para "absorber" todo el descuento de la venta si se intentara
poner todo en un renglón cualquiera.

**Alternativas consideradas**: poner todo el descuento en el primer/último renglón sin prorratear
— descartada, puede dejar ese renglón con un `discount` mayor a su propio bruto (ver abajo); no
desglosar descuento en el PDF (sólo reflejarlo en el total) — descartada, el PDF debe mostrar de
dónde sale cada número para que sea un comprobante legible.

**Implicancias**: la suma de `discount` de todos los renglones siempre coincide exactamente (al
centavo) con `venta.descuento` — verificado con tests que ejercitan el redondeo con montos no
exactos (`facturacion/tests/test_totales_coinciden_con_arca.py`).

**Corrección 2026-12 (bug encontrado, sin llegar a producción)**: la versión original le daba
al ÚLTIMO renglón lo que quedara de `descuento_restante` sin tope contra su propio bruto -con
varios artículos y un descuento cercano al 100% del total, el redondeo de los renglones
anteriores podía dejarle al último más resto del que su bruto alcanzaba a cubrir (`discount >
quantity * unit_price` en esa fila). Revisando el modelo de `django-afip` se confirmó que esto
NO rompe con una excepción (no hay `CheckConstraint` real, sólo el `MinValueValidator(0)` ya
mencionado, que ni corre en un `.objects.create()` directo) — el efecto real era un renglón con
subtotal sin sentido en el PDF (nunca afecta lo que ARCA recibe, que es sólo el total del
`Receipt`, independiente de los renglones). Arreglado empujando el excedente hacia atrás, a
renglones anteriores con margen, en vez de dejarlo sin tope en el último.

**Limitación aparte, no resuelta (inherente a `django-afip`, preexistente)**: `ReceiptEntry.quantity`
sólo admite 2 decimales, mientras que acá se pesa a los gramos (`VentaArticulo.cantidad_peso`,
3 decimales) — un peso como "1.234 kg" se trunca a "1.23" al guardar el renglón del PDF. No
afecta el total que ve ARCA (siempre exacto, viene de `venta.monto - venta.descuento`, no se
recalcula de los renglones), pero sí puede hacer que la suma mostrada de los renglones del PDF
difiera en algunos centavos del total impreso en ese mismo comprobante. Sin resolver: cambiarlo
implicaría perder la información de precio-por-kg en el renglón (mostrar `quantity=1` con
`unit_price` igual al monto ya calculado) o tocar el schema de `django-afip`, ninguna alternativa
claramente mejor que convivir con el redondeo a los 10 gramos.

---

## DEC-014: "Consumidor Final sin identificar" (DocTipo 99) para clientes sin DNI numérico válido

**Decisión**: si `Persona.documento_identidad` del cliente de la venta no es un número válido
(dato de carga rápida para un cliente de mostrador, texto libre), el comprobante se factura con
DocTipo 99 ("Doc. (Otro)") y DocNro 0 — la combinación estándar de ARCA para "Consumidor Final
sin identificar" — en vez de fallar.

**Motivo**: `Persona.documento_identidad` es un `CharField` libre (único, pero no validado como
DNI numérico) — siempre hay un valor no vacío (constraint de base), pero no siempre es un número
real. Antes de esta decisión, intentar facturar a uno de estos clientes rompía con `ValueError`
al construir el `Receipt`.

**Alternativas consideradas**: exigir que el cliente tenga un DNI numérico antes de poder
facturar (bloquear la emisión) — descartada, obligaría a recargar datos de clientes históricos
sólo para poder facturarles, cuando ARCA ya tiene un código estándar pensado exactamente para
este caso.

**Implicancias**: ninguna migración de datos necesaria; el comportamiento es automático y
transparente — el cajero no tiene que saber ni elegir nada distinto al facturar a este tipo de
cliente.

---

## DEC-015: `feature-afip` como rama larga, separada de `feature-dokploy`, hasta validar contra ARCA real

**Decisión**: todo el trabajo de facturación (DEC-010 a DEC-014) vive en la rama `feature-afip`,
sin mergear a `feature-dokploy` (producción, con auto-deploy a 3 instancias reales) hasta que se
cumpla: se haya probado la emisión contra un entorno de pruebas real de ARCA (no sólo mocks).

**Motivo**: el bump de Django 5.2 (DEC-010) y una integración externa nueva (ARCA) son dos
cambios de alto impacto para tocar producción real sin haberlos validado del todo. Mezclar código
no probado contra el servicio real en la misma rama que corre 3 negocios reales sería asumir un
riesgo innecesario — no hay apuro de negocio que lo justifique (la facturación ARCA es un
requisito nuevo, no algo que esté bloqueando el funcionamiento actual del POS).

**Alternativas consideradas**: mergear ya y resolver lo que falte directamente en
`feature-dokploy` — descartada, mezclaría un bump de Django no probado en producción con
desarrollo activo de una integración externa nueva, dos fuentes de riesgo a la vez sobre el
mismo despliegue que usan 3 negocios reales todos los días.

**Implicancias**: hasta el 2026-11-28, `feature-afip` había divergido de un punto anterior a
buena parte de las mejoras de producción (cuenta corriente como crédito real, tarjeta con recargo
por plan, QR/Banco, comprobantes de cuenta corriente, permisos por sección — ver `ROADMAP.md`
etapa 20b) y cualquiera que trabajara ahí tenía que asumir que no tenía el estado completo de
`feature-dokploy`. Ese día se hizo el merge `feature-dokploy` → `feature-afip` (verificado con la
suite completa de tests + typecheck/build de frontend), así que `feature-afip` ya tiene todo lo
de producción al día — pero esto se puede volver a desincronizar si `feature-dokploy` sigue
recibiendo commits mientras `feature-afip` no se mergea de vuelta: conviene repetir el merge en
este mismo sentido periódicamente (o justo antes de dar por buena la emisión real contra ARCA),
no asumir que el estado de un día cualquiera sigue vigente.

---

## DEC-016: `django-afip` necesita un volumen persistente para `MEDIA_ROOT` en Dokploy

**Hallazgo** (no una decisión tomada, un requisito de infraestructura descubierto probando en
`devcarniceria`): la clave privada y el certificado del `TaxPayer` (`afip/taxpayers/keys/` y
`afip/taxpayers/certs/`), más cada PDF de comprobante generado (`afip/receipts/`), se guardan
como archivos reales en disco bajo `MEDIA_ROOT` (`/opt/carniceriavv/media/` dentro del
contenedor, ver `DJANGO_MEDIA_ROOT`/`MEDIA_ROOT` en `project/settings/base.py`) — no en la base
de datos. Sin un volumen persistente mapeado a esa carpeta en Dokploy, **cada redeploy arranca
con el filesystem vacío** y se pierde todo lo subido antes (certificado incluido): pasó en
`devcarniceria` al redeployar para traer la migración de `anular_comprobante` -el certificado de
homologación que ya estaba cargado desapareció, y hubo que rehacer todo el trámite de WSASS de
nuevo.

**Por qué nadie lo había necesitado antes**: ninguna otra app de este proyecto guarda archivos
subidos por el usuario en disco — los PDFs de tickets/comprobantes de cuenta corriente
(`venta`/`cuentacorriente`) se generan al vuelo y se devuelven como `HttpResponse` en la misma
request (`util/pdf.py`), nunca se persisten a `MEDIA_ROOT`. `django-afip` es la primera
funcionalidad de todo el sistema que necesita almacenamiento de archivos realmente persistente
entre despliegues.

**Pendiente antes de mergear `feature-afip` a `feature-dokploy` y cargar certificados reales**:
agregar un volumen persistente (named volume o bind mount, cualquiera sirve) mapeado al
`MEDIA_ROOT` del contenedor en **las 3 instancias de producción**, no sólo en el entorno de
prueba — si no, el primer redeploy después de cargar el certificado real de ARCA de cada comercio
se lo comería igual que pasó acá, y habría que rehacer el trámite con ARCA por cada negocio.

**Trampa adicional encontrada al agregar el volumen en `devcarniceria` (anotar para repetir en las
3 instancias reales)**: un volumen/mount nuevo en Dokploy queda montado con dueño `root:root` y
permisos `755` por defecto. El contenedor corre como el usuario no-root `app` (`USER app` en el
`Dockerfile`), así que sin ajustar el dueño, cualquier escritura a `MEDIA_ROOT` (clave, certificado,
CSR, PDFs) revienta con `PermissionError` → Server Error 500 — exactamente lo que pasó con
"Generar clave" en el admin, con un log de aspecto inocente (`Tried to generate key for a taxpayer
that already had one`, un no-op previo sin relación) que no ayudaba a verlo. Se confirma con
`docker exec -it <container_id> ls -la /opt/carniceriavv/media` (dueño `root root`) y se arregla
una sola vez, inmediatamente después de agregar el volumen y antes de cargar ningún certificado,
corriendo como root dentro del contenedor (Swarm lo permite con `-u root` en `docker exec`):

```
docker exec -u root -it <container_id> chown -R app:app /opt/carniceriavv/media
```

Hay que repetir este `chown` en cada una de las 3 instancias de producción la primera vez que se
les agregue el volumen — si no, el primer intento de generar clave/certificado/CSR real de cada
negocio va a dar el mismo 500.

---

## DEC-017: Carnicería Virgen del Valle es Responsable Inscripto, no Monotributo -Factura A/B con
IVA discriminado, setting `FACTURACION_CONDICION_EMISOR` por instancia

**Cambio de alcance real, no un ajuste de diseño**: DEC-011 asumió Monotributo (Factura C, IVA no
discriminado) para las 3 instancias por igual, en base a la suposición inicial del usuario. Al
preparar las preguntas para el dueño del comercio (ver `docs/modernizacion/ESTADO.md`), la
respuesta real fue: Responsable Inscripto, con clave fiscal nivel 3, Punto de Venta 2 ya en uso
("sí facturan" con otro sistema hoy), y factura a consumidor final, al Estado (Factura B), a
comedores (Factura B) y a otros responsables inscriptos (Factura A) — nunca sólo Factura C.
Confirmado explícitamente por el usuario que es el mismo comercio (Carnicería Virgen del Valle),
no uno nuevo: "pensé que con lo de monotributo quedábamos cubiertos, pero veo que no es así".

**Por qué no se asume el mismo régimen para las 3 instancias**: pollería y verdulería corren el
mismo código pero son comercios distintos, con su propia condición frente al IVA, todavía sin
confirmar. Generalizar a Responsable Inscripto por defecto para las 3 hubiera sido tan arriesgado
como el error original (asumir Monotributo para las 3) — en vez de eso, se agregó el setting
`FACTURACION_CONDICION_EMISOR` (`project/settings/base.py`, convención env-driven como
`TICKET_ANCHO_MM`), con default `'monotributo'` que preserva el comportamiento de DEC-011/012/013
sin tocar nada para una instancia que no setee la variable. Carnicería es la única que la va a
tener en `'responsable_inscripto'`.

**Diseño de la emisión con IVA discriminado** (`facturacion/services.py`): con
`FACTURACION_CONDICION_EMISOR='responsable_inscripto'`, el tipo de comprobante depende del
`condicion_iva` del `Cliente` — Responsable Inscripto → Factura A (código 1), cualquier otro caso
(Consumidor Final, Exento, Monotributo, Responsable No Inscripto) → Factura B (código 6). Factura
A exige el CUIT real del receptor (`DocTipo=80`, 11 dígitos) — a diferencia de B/C, ARCA la
rechaza con "Consumidor Final sin identificar" (ver DEC-014). Si el cliente es Responsable
Inscripto pero su `documento_identidad` cargado no es un CUIT válido de 11 dígitos, se levanta
`ClienteSinCuitValidoError` en vez de facturar mal — error de carga de datos, no algo que el
código deba adivinar.

El IVA se discrimina agrupando los artículos vendidos por `categoria.tipo_iva.porcentaje`, un
`Vat` (modelo real de `django-afip`, por comprobante, no por renglón) por cada alícuota distinta
presente en la venta, mapeada al código real de ARCA (`VatType`: 4=10.5%, 5=21%, entre otros).
Igual que en DEC-013, lo único que importa para que ARCA acepte el comprobante es que
`net_taxed + Σ Vat.amount == total_amount` **exacto** — se logra definiendo `Vat.amount` como el
resto (`bruto_del_grupo - neto_del_grupo`) en vez de calcularlo de forma independiente y redondear
cada lado por separado, mismo principio que ya se usaba para el descuento por renglón. El
prorrateo del descuento de la venta entre grupos de alícuota reusa el mismo algoritmo de DEC-013
(`_prorratear`, ahora factorizado como helper compartido en vez de estar inlineado sólo para el
PDF). `anular_comprobante` genera la Nota de Crédito que corresponde al tipo de la factura
original (A→3, B→8, C→13, no siempre C) y replica el mismo desglose de `Vat`.

**Hallazgo de datos, no de código, que bloquea facturar bien aunque el código ya esté listo**: el
catálogo real de `TipoIva` tiene sólo 2 filas (21% y 10.5%), pero las 6 `Categoria` reales están
**todas** cargadas hoy en 10.5%, incluidas "Vinos" y "Conservas y condimentos" (deberían ser 21%
por ley). El código lee lo que esté configurado, sea correcto o no — lo anota en
`docs/modernizacion/ESTADO.md` como pendiente del usuario (corregir la categoría y avisar al
dueño), no bloquea el desarrollo pero sí bloquea emitir una Factura A/B con el IVA real correcto
hasta que se corrija.

**Pendiente, no resuelto por esta decisión**: confirmar el régimen real de pollería y verdulería
(quedan en Monotributo/Factura C por el default hasta entonces); si el hecho de que ya facturan
hoy con otro sistema en el Punto de Venta 2 implica algún requisito de continuidad de numeración
(a priori no debería, `fetch_last_receipt_number()` ya consulta el último número real a ARCA antes
de emitir, pero no se verificó explícitamente contra ARCA real todavía); certificado real de ARCA
para Carnicería Virgen del Valle (el dueño todavía no lo tiene — trámite administrativo, no
código).

---

## DEC-018: leyenda de Transparencia Fiscal al Consumidor (Ley 27.743) en los tickets, salvo
Factura A; y el bug del comentario Django de una sola línea que la hizo saltar

**Hallazgo, no pedido por el usuario**: comparando una Factura A real de otro comercio (foto)
contra nuestros tickets, apareció un recuadro "Transparencia Fiscal (Ley 27.743)" / "IVA
Contenido" que los nuestros no tienen. Es un requisito legal real y ya vigente, no cosmético: el
Título VII de la Ley 27.743, reglamentado por la RG 5614/2024 de ARCA, obliga desde abril de 2025
a mostrar, en comprobantes A/B/C/E, la leyenda "Régimen de Transparencia Fiscal al Consumidor
(Ley 27.743)" junto con "IVA Contenido: [monto]" y "Otros Impuestos Nacionales Indirectos:
[monto]". Una segunda foto (de otra carnicería de la competencia, mismo rubro) mostró lo mismo en
un "Tique" (Cód. 083, de controlador fiscal) — confirma que el recuadro de IVA Contenido es un
estándar real del rubro, no una particularidad de un solo comercio.

**Alcance que se implementó — los 3 tipos, A incluida "por las dudas"**: según la fuente más
precisa encontrada (un PDF de un consejo profesional que cita la RG), el régimen alcanza a un
Responsable Inscripto que facture a un cliente Consumidor Final, Monotributista o Exento — no a
otro Responsable Inscripto. En este sistema, Factura A **siempre** es a un cliente Responsable
Inscripto (ver DEC-017), así que una lectura estricta de esa fuente la dejaría afuera. La primera
versión de esta decisión la excluyó por ese motivo — pero la foto de una Factura A real de otro
comercio (a un cliente marcado RI) mostraba el recuadro igual, y el usuario pidió explícitamente
agregarlo también acá "por las dudas" ante esa falta de certeza sobre el alcance exacto (no se
pudo confirmar contra el texto oficial de la RG: los dominios de ARCA/boletín oficial y varios
blogs contables no eran alcanzables desde esta sesión, sólo vía el resumen que arma la propia
búsqueda web). Por eso `code_1.html`/`code_3.html` (Factura A y su Nota de Crédito) también
incluyen `_transparencia_fiscal.html`, igual que `code_6.html`/`code_8.html`/`code_11.html`/
`code_13.html` — mostrar la leyenda de más (si en el fondo no correspondía para A) no tiene
sanción; omitirla cuando sí correspondía, sí.

**Cómo se calcula "IVA Contenido"**: `total_amount - net_untaxed - net_taxed - exempt_amount`
(`facturacion.templatetags.facturaciontags.iva_contenido`) — el mismo despeje de la ecuación de
ARCA que ya se usaba para discriminar el IVA (DEC-017): da exactamente `Σ Vat.amount` para B
(coincide con el desglose de `_desglose_iva.html`) y da `$0` para C sin necesidad de un `if`
aparte (Monotributo no tiene `Vat` adjunto, así que `total_amount == net_taxed`, la resta da 0 —
coincide con lo que hacen otros sistemas reales, que muestran el recuadro con IVA Contenido en
$0 para el monotributista en vez de omitirlo). "Otros Impuestos Nacionales Indirectos" queda
hardcodeado en `$0` -no hay otros tributos nacionales indirectos implementados en este sistema.

**Bug real encontrado haciendo esto, ya corregido**: el primer intento escribió el comentario
explicativo de `_desglose_iva.html` y `_transparencia_fiscal.html` con la sintaxis corta de
Django `{# ... #}` abarcando varios renglones. Django **no soporta** que ese comentario corto
tenga un salto de línea adentro (limitación documentada, no una falla nueva) — cuando lo tiene,
dejó de reconocerlo como comentario y lo imprimió **literal, visible, en el PDF real** (se vio
recién al mirar el PDF renderizado, no alcanzaba con que `mensaje_error` quedara vacío y el test
pasara). Se corrigió pasando esos comentarios a la sintaxis de bloque (que sí soporta varios
renglones), y se agregó `test_templates_receipts.py::test_ningun_template_de_receipts_tiene_un_comentario_corto_multilinea`
— un test parametrizado por archivo que escanea TODOS los `.html` de `receipts/` buscando
`{# ... #}` con un salto de línea adentro, para que este error puntual no se pueda repetir en
ningún template nuevo de esa carpeta sin que un test lo marque. **Lección**: para un template que
se renderiza fuera del flujo normal (PDF vía `django_renderpdf`, sin ir a un navegador real), un
test que sólo verifica que no hubo excepción/`mensaje_error` no alcanza — hace falta mirar el
contenido renderizado de verdad al menos una vez (acá, generando el PDF real y abriéndolo).

---

## DEC-019: Caja Pozo — segundo centro de fondos por sucursal, vía `Caja.tipo`

_Nota: en `feature-dokploy` (donde se hizo este trabajo) esta misma entrada está numerada
DEC-010 — esa rama todavía no tiene las DEC-010 a DEC-018 de `feature-afip` (facturación ARCA),
que sólo existen acá. Se renumera a DEC-019 en este merge para no colisionar; no hace falta
unificar los números entre ramas hasta que converjan del todo (ver DEC-015)._

**Pedido real**: la contadora de la carnicería pidió un segundo "centro de fondos" aparte de la
caja del mostrador (la de siempre: ventas, cobros, ciclo diario de apertura/cierre/arqueo) — una
"caja pozo"/caja fuerte adonde se traspasa el efectivo que se le retira al cajero al final de la
jornada (dejándole sólo cambio), que se va acumulando ahí con el tiempo.

**Por qué no un modelo `Cuenta` nuevo (alternativa considerada primero)**: la primera idea fue
generalizar con un modelo padre `Cuenta` (Caja como un tipo, "Banco" como otro) para cubrir
también movimientos bancarios en general. Se descartó por sobre-ingeniería frente a lo que
realmente se pidió: no hace falta un concepto nuevo, sólo que pueda haber **más de una Caja por
sucursal**, con traspasos de plata entre ellas. Mucho menor superficie de cambio sobre código que
ya funciona en las 3 instancias reales.

**Diseño**: `Caja` gana `tipo` (`mostrador`/`pozo`, choices fijo, default `mostrador` — todas las
Cajas ya existentes quedan `mostrador` sin tocar nada). La restricción de "una sola Caja abierta"
(antes por sucursal sola, en `abrir_caja`/`MovimientoCaja.clean()`) pasa a ser por
**`(sucursal, tipo)`** — mostrador y pozo pueden estar abiertas a la vez sin pisarse, cada una con
su propia cadena de aperturas/cierres (abrir la pozo por primera vez no hereda el `caja_inicial`
de un mostrador cerrado, son fondos separados). La caja pozo no tiene por qué cerrarse todos los
días — se abre una vez (con la misma acción `abrir_caja(tipo=Caja.POZO)`) y sencillamente junta
lo que se le traspasa; `cerrar_caja` sigue andando sobre ella igual si alguna vez hace falta
arquearla, sólo que el chequeo de "ventas sin cobrar" (que no tiene sentido para una caja que
nunca recibe ventas) queda acotado a `tipo == MOSTRADOR`.

**`MovimientoCaja.clean()` cambia de forma sutil pero importante**: antes SIEMPRE sobreescribía
`self.caja` con "la última Caja de la sucursal" sin mirar el tipo — con una sola Caja por
sucursal esto era inofensivo, pero con dos (mostrador y pozo) hubiera mandado cualquier
movimiento, incluido un traspaso a la pozo, de vuelta al mostrador. Ahora: si `self.caja` ya
viene seteado (`caja.services._crear_movimiento_caja`/`traspasar_entre_cajas` lo eligen de
antemano) se respeta, sólo se revalida que siga abierta; si no viene seteado (alta vía Django
Admin, que nunca lo setea — ver `caja/admin.py`, o cualquier caller viejo) se mantiene el
comportamiento de siempre: la última Caja **mostrador** de la sucursal. La caja pozo nunca se
autoasigna por default, siempre se elige a propósito.

**El traspaso** (`caja.services.traspasar_entre_cajas`) no inventa un modelo nuevo: arma un
`RetiroEfectivo` (egreso, origen) + un `Ingreso` (ingreso, destino) — los mismos movimientos
"simples" que ya existían — enlazados entre sí vía un campo nuevo,
`MovimientoCaja.movimiento_relacionado` (self-FK, mismo patrón que ya usaba
`inventario.MovimientoInterno.movimiento_relacionado` en el app legacy para pares de movimientos
ligados). Funciona en cualquier sentido (mostrador→pozo o pozo→mostrador), a pedido explícito del
usuario.

**Frontend** (`CajaPage.tsx`): un `SegmentedControl` simple (Mostrador/Caja pozo) arriba de la
pantalla escopa todo (abrir, cerrar, saldo, historial) al tipo elegido; un botón "Traspasar a
[la otra]" (la dirección se infiere del tipo seleccionado) abre un modal con el importe. Probado
de punta a punta en navegador real (Playwright): abrir ambas cajas de forma independiente,
traspaso parcial (no hace falta mover el saldo completo) en los dos sentidos, saldos
reflejados correctamente en cada pestaña.

**Pendiente, no resuelto por esta decisión**: permisos de quién puede operar la caja pozo — por
ahora el endpoint `traspasar` exige el mismo permiso que abrir/cerrar caja (`caja.add_caja`), sin
un permiso dedicado. El usuario explícitamente pidió postergar esto ("lo de permisos lo vemos
después"). Tampoco valida que el traspaso no supere el saldo disponible en la caja de origen
(consistente con el resto de los egresos del sistema, que tampoco lo validan hoy) — ofrecido
agregar, a la espera de que el usuario confirme si lo quiere.

---

## DEC-020: "Caja pozo" pasa a llamarse "Caja Banco" + ahora recibe todo lo que no sea venta

_Nota: en `feature-dokploy` (donde se hizo este trabajo) esta misma entrada está numerada
DEC-011 — mismo motivo que la nota de DEC-019 arriba. Las referencias a "DEC-011" dentro del
código (comentarios en `caja/models.py`, `caja/services.py`, etc.) son las de `feature-dokploy`;
acá quedan igual a propósito, no se tocó el código al traer este commit a esta rama._

Amplía y renombra DEC-019 (completado mientras tanto: frontend con selector de caja + traspaso,
y paginado del historial de cajas).

**Rename**: al usuario no le gustó "pozo" ("no me gusta pozo"). `Caja.POZO` (`'pozo'`) pasa a
`Caja.CAJA_BANCO` (`'caja_banco'`, display "Caja Banco") en todo el código (modelo, servicios,
API, frontend) y en los datos ya cargados (migración de datos, por si ya había Cajas `tipo='pozo'`
cargadas en el entorno de prueba de `feature-afip`).

**Cambio de fondo, no sólo de nombre**: el usuario pidió explícitamente que, además de los
traspasos manuales ("Mover Saldo"), **todo movimiento que no sea un cobro de venta real se impute
a la Caja Banco por default, no al mostrador** — Sueldos, Adelantos, Ingresos Varios, Retiros de
Efectivo y Gastos. Antes estos 5 cerraban contra el mostrador (la caja de siempre); el mostrador
queda reservado exclusivamente para lo que entra por una venta cobrada (`CobroVenta`).

**Implementación**: `MovimientoCaja.clean()` (el fallback que corre cuando nadie setea `self.caja`
a mano — Django Admin, o cualquier alta directa) ahora elige `Caja.MOSTRADOR` si la instancia es
un `CobroVenta`, y `Caja.CAJA_BANCO` para cualquier otro subtipo. Del lado de
`caja.services._crear_movimiento_caja` (el camino que usa el frontend/API nuevos para
Sueldo/Adelanto/Ingreso/RetiroEfectivo/Gasto), el default también pasa a ser Caja Banco, con un
parámetro `tipo_caja` para el único caso borde que se dejó sin tocar a propósito (ver abajo).

**Consecuencia operativa importante, a tener en cuenta en el día a día**: a partir de ahora hace
falta tener **la Caja Banco abierta** (además del mostrador) para poder cargar un Sueldo, Adelanto,
Ingreso Varios, Retiro de Efectivo o Gasto — si sólo está abierto el mostrador, estas 5 pantallas
van a rechazar el alta con "Caja Banco cerrada". Al ser una caja que no se cierra todos los días
(DEC-019), en la práctica basta con abrirla una vez.

**Caso borde dejado sin tocar, a confirmar con el usuario más adelante**: un cliente que paga su
cuenta corriente en efectivo (`cuentacorriente._registrar_cobro_en_caja`) también termina llamando
a `crear_ingreso` por dentro — pero ese caso **se dejó yendo al mostrador** (vía el nuevo parámetro
`tipo_caja=Caja.MOSTRADOR`, explícito en esa única llamada), no a Caja Banco, porque es efectivo
real entrando por el cajón del mostrador en el momento, no un movimiento de administración. El
usuario no lo mencionó explícitamente al pedir este cambio (habló de los 5 ítems del menú lateral:
Ingresos varios/Sueldos/Adelantos/Retiros de efectivo/Gastos) — queda pendiente confirmar si esto
es lo que quiere a largo plazo.

**Bug preexistente encontrado y corregido de paso**: al escribir el primer test que ejercitaba el
alta "sin pasar `caja` a mano" con éxito (no sólo el caso de rechazo, que ya existía desde DEC-019),
apareció que `MovimientoCaja.caja` tenía `blank=False` — Django rechaza el campo como "vacío" en
`clean_fields()` **antes** de que `clean()` llegue a asignarlo, sin importar que `clean()` lo
complete después. Esto rompía cualquier alta que no pasara `caja` explícito, Django Admin incluido
(que nunca lo setea él mismo), desde que existe este `clean()`. No lo había agarrado ningún test
porque ninguno ejercitaba ese camino con una Caja realmente abierta. Se corrigió con
`blank=True` en el campo (no cambia nada a nivel de base de datos, sólo la validación).

---

## Decisiones pendientes (a resolver con el usuario cuando corresponda su etapa)

Estas **no son decisiones tomadas**, son los puntos donde la auditoría (o el trabajo de una
etapa) encontró que hace falta una definición explícita más adelante. No bloquean el trabajo
actual.

- **PEND-E — Compras/proveedores**: no existen en el sistema actual. ¿Está fuera de alcance o hay
  que diseñarlo de cero? (relacionado con DEC-004, ambos pospuestos)
- **PEND-I — `drf-social-oauth2`**: ¿login social realmente en uso, o vestigial? Afecta si se
  simplifica `AUTHENTICATION_BACKENDS` al terminar de integrar OAuth2 PKCE (DEC-002). Se retoma
  en la etapa "OAuth2 para cliente SPA".
- **PEND-J — Anular una venta ya cobrada**: nueva, surgida al construir `venta/api.py`. Anular
  una venta que ya tiene cobros/cupones de tarjeta/movimientos de cuenta corriente asociados
  implica decidir qué pasa con esos movimientos: ¿se reversan?, ¿se genera un egreso
  compensatorio en caja?, ¿no se permite directamente y hay que hacer una nota de crédito
  aparte? El código legacy nunca resolvió esto realmente (intentaba borrar el `CobroVenta` pero
  con un bug que lo dejaba sin efecto, `SISTEMA_ACTUAL.md` §15.7). El endpoint DRF nuevo
  (`venta/api.py`, acción `anular`) por ahora **sólo permite anular ventas no cobradas** y
  responde 400 explicando por qué en el caso cobrado, en vez de decidir esto unilateralmente. Se
  retoma al migrar `caja` (que es quien conoce los `CobroVenta`/`CuponPagoTarjeta`) o antes, si
  el usuario lo prioriza.
