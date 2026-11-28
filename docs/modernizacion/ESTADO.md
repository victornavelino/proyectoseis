# Estado del proyecto

_Última actualización: 2026-11-28._

## Resumen en una frase

Producción (`feature-dokploy`, 3 instancias reales vía Dokploy) tiene el sistema de mostrador
completo (venta, cobro combinado con 5 medios de pago, caja, cuenta corriente como línea de
crédito real, catálogo, promociones, personal, permisos por sección) funcionando y en uso. En
paralelo, una rama separada (`feature-afip`) tiene un módulo nuevo de facturación electrónica
ARCA casi terminado a nivel de código, pero **todavía no mergeado a producción** — falta probarlo
contra ARCA de verdad y traerle el trabajo de producción que le falta (ver abajo).

## Qué hay hecho, en producción (`feature-dokploy`)

- **Backend**: Django 4.2 + DRF + `django-oauth-toolkit` (Authorization Code + PKCE). Dominios
  expuestos como API: `articulo`, `cliente`, `promocion`, `cuentacorriente`, `venta`, `caja`,
  `empleado`, `persona`, `usuario`. Permisos por sección de menú (no sólo CRUD) para separar
  roles tipo "Cajero"/"Vendedor" de "Encargado". Ver `API.md` para cada endpoint y
  `DECISIONES.md` para el porqué de cada decisión.
- **Frontend**: React 19 + TypeScript + Vite + Mantine + React Router, en `frontend/`, servido
  desde el mismo dominio que Django (DEC-009). Sidebar con 7 secciones (Inicio, Ventas, Catálogo,
  Clientes, Personal, Promociones, Caja), con permisos granulares ocultando secciones/acciones
  según el rol. Punto de venta con carrito en memoria, lectura de balanza, previsualización de
  precio en vivo. Cobro combinado: efectivo, tarjeta (con recargo por plan), cuenta corriente, 
  transferencia y QR — los últimos dos con banco obligatorio y comprobante imprimible.
- **Cuenta corriente**: funciona como línea de crédito real hasta un tope configurable (no una
  billetera prepaga) — un crédito del cliente genera además un Ingreso en caja; comprobantes PDF
  imprimibles tanto de un movimiento individual como del estado de cuenta completo.
- **Caja**: cierre con desglose de Total tarjeta (por plan) y Total QR (por banco), más los
  medios tradicionales. Movimientos "varios" (sueldos, adelantos, ingresos, retiros, gastos) con
  permisos separados para crear vs. editar/borrar.
- **Impresión**: tickets de venta y comprobantes de cuenta corriente vía PDF (WeasyPrint),
  autenticados con el Bearer token de la API (no con sesión de Django).
- Manual de usuario ("Manual del Mostrador") versionado dentro del repo, actualizado junto con
  cada pantalla nueva.

Ver `git log --oneline feature-dokploy` para el detalle commit por commit de todo lo anterior —
no está desglosado etapa por etapa en `ROADMAP.md` porque se fue construyendo como mejoras
incrementales sobre el POS ya en uso real, no como etapas planificadas de antemano.

## Qué hay hecho, en progreso (`feature-afip`, NO en producción todavía)

Rama separada que arrancó desde un punto de `feature-dokploy` anterior a buena parte de lo
listado arriba (cuenta corriente como crédito real, tarjeta con recargo por plan, QR/Banco,
comprobantes de cuenta corriente, permisos por sección — ver "Qué falta" abajo). Contiene:

1. **Migración Django 4.2 → 5.2** (requisito duro de `django-afip`) con el bump de dependencias
   que eso arrastra: DRF, `django-oauth-toolkit`, `django-filter`, `social-auth-app-django`
   (pineado en 5.9.x, no 7.x), `cryptography` (pineado en 46.0.7, no 50.x), `jwcrypto` (pineado en
   1.5.8), `weasyprint` (bajado de 69.0 a 67.0 por una dependencia transitiva de `django-afip`,
   re-verificado que no cambia el render de los tickets existentes). Ver `DECISIONES.md` para el
   detalle de cada pin y por qué.
2. **App nueva `facturacion`**: emite comprobantes fiscales electrónicos (Factura C, para
   comercios Monotributo — los 3 clientes actuales lo son) contra ARCA, vía `django-afip`.
   `ComprobanteVenta` vincula una `Venta` con un `afip.Receipt`; `facturacion/services.py`
   (`generar_y_emitir_comprobante`) hace la emisión a demanda (no automática al cobrar) y arma el
   PDF con el QR que exige ARCA. Maneja el caso de cliente sin DNI numérico válido (factura como
   "Consumidor Final sin identificar"). Nuevos endpoints: `POST /api/v1/comprobanteventa/emitir/`
   y `GET /api/v1/comprobanteventa/<id>/imprimir/` — ver `API.md`.
3. **Botón "Facturar" en el frontend** (`VentasListPage`/`CobroVentaPage`): emite/reintenta y
   abre el PDF, con estados visuales (pendiente/error/emitido). Probado en navegador real con
   Playwright (login real, click en los tres estados, sin errores de consola ni 500) — pero
   **todo lo que es la llamada real a ARCA sigue sin probarse contra el entorno de pruebas real de
   AFIP**: toda la verificación hasta ahora usó un mock/fake de `Receipt.validate()`, nunca un
   certificado real.

## Qué falta

1. **Credenciales/certificado real de ARCA** (sandbox de homologación) para poder probar la
   emisión de punta a punta contra el servicio real, no contra un mock. Sin esto, el flujo de
   `generar_y_emitir_comprobante` está verificado por tests y por inspección manual del PDF
   generado, pero nunca ejecutado contra ARCA de verdad.
2. **Entorno de prueba en Dokploy** apuntando a `feature-afip`, con su propia base de datos (no
   la de producción) — ver guía dada en conversación, pendiente de ejecutar en el panel real de
   Dokploy (sin acceso a él desde las sesiones de código).
3. **Traer a `feature-afip` los ~23 commits de `feature-dokploy`** que le faltan (todo lo de
   cuenta corriente como crédito real, tarjeta con recargo por plan, QR/Banco, comprobantes de
   cuenta corriente, permisos por sección — `git log --oneline feature-afip..feature-dokploy`)
   antes de pensar en mergear `feature-afip` de vuelta a producción. El merge se hace trayendo
   `feature-dokploy` hacia `feature-afip`, no al revés.
4. **Mergear `feature-afip` → `feature-dokploy`** recién después de 1-3, y con confirmación
   explícita del usuario antes de pushear a `feature-dokploy` (dispara redeploy a las 3 instancias
   reales).
5. Del roadmap original, lo que seguía pendiente ya antes de todo esto y nadie retomó: Stock/
   Inventario (bloqueado, DEC-004), Reportes/exportaciones, Permisos finos más allá de lo ya hecho,
   Testing de frontend (no hay test runner configurado), Limpieza de código legacy. Ver
   `ROADMAP.md`.
6. Decisiones pendientes sin urgencia (ver `DECISIONES.md` § Decisiones pendientes): PEND-E
   (compras/proveedores), PEND-I (`drf-social-oauth2` roto, evidencia ya encontrada), PEND-J
   (anular venta cobrada).

## Cómo continuar

Antes de tocar código: confirmar en qué rama estás parado (`git branch --show-current`) y qué
rama es la que vas a tocar — `feature-dokploy` es producción real, `feature-afip` es la rama de
trabajo de facturación. Ver `CLAUDE.md` (raíz del repo) para la regla de oro sobre pushes a
`feature-dokploy`.

Si vas a seguir con facturación ARCA: leé `project/apps/facturacion/services.py` primero (está
bien comentado, explica las restricciones de `django-afip` que forzaron cada decisión de diseño)
y las entradas de `DECISIONES.md` relacionadas antes de cambiar nada ahí.
