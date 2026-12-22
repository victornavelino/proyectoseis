# Estado del proyecto

_Última actualización: 2026-12-22._

## Resumen en una frase

Producción (`feature-dokploy`, 3 instancias reales vía Dokploy) tiene el sistema de mostrador
completo (venta, cobro combinado con 5 medios de pago, caja, cuenta corriente como línea de
crédito real, catálogo, promociones, personal, permisos por sección) funcionando y en uso. En
paralelo, `feature-afip` tiene ese mismo estado de producción **ya incorporado** (merge de
`feature-dokploy` hacia `feature-afip` hecho el 2026-11-28, verificado con la suite completa de
tests + typecheck/build de frontend) más un módulo nuevo de facturación electrónica ARCA casi
terminado a nivel de código — pero **todavía no mergeado de vuelta a producción**: falta probarlo
contra ARCA de verdad (ver abajo).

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

Rama que tiene todo lo de arriba (se le trajo `feature-dokploy` completo el 2026-11-28 — antes
de esa fecha había divergido y le faltaban ~23 commits de producción) más lo siguiente, propio de
esta rama:

1. **Migración Django 4.2 → 5.2** (requisito duro de `django-afip`) con el bump de dependencias
   que eso arrastra: DRF, `django-oauth-toolkit`, `django-filter`, `social-auth-app-django`
   (pineado en 5.9.x, no 7.x), `cryptography` (pineado en 46.0.7, no 50.x), `jwcrypto` (pineado en
   1.5.8), `weasyprint` (bajado de 69.0 a 67.0 por una dependencia transitiva de `django-afip`,
   re-verificado que no cambia el render de los tickets existentes). Ver `DECISIONES.md` para el
   detalle de cada pin y por qué.
2. **App nueva `facturacion`**: emite comprobantes fiscales electrónicos contra ARCA vía
   `django-afip`. `ComprobanteVenta` vincula una `Venta` con un `afip.Receipt`;
   `facturacion/services.py` (`generar_y_emitir_comprobante`) hace la emisión a demanda (no
   automática al cobrar) y arma el PDF con el QR que exige ARCA. Maneja el caso de cliente sin DNI
   numérico válido (factura como "Consumidor Final sin identificar"). Nuevos endpoints:
   `POST /api/v1/comprobanteventa/emitir/` y `GET /api/v1/comprobanteventa/<id>/imprimir/` — ver
   `API.md`.
   - Dos regímenes, según el setting `FACTURACION_CONDICION_EMISOR` (DEC-017): **Monotributo**
     (default, preserva el comportamiento original) → siempre Factura C sin discriminar IVA;
     **Responsable Inscripto** (Carnicería Virgen del Valle, confirmado por el dueño) → Factura A
     (cliente Responsable Inscripto, exige CUIT válido) o Factura B (cualquier otro caso), con el
     IVA discriminado por alícuota real de cada artículo vendido. `anular_comprobante` emite la
     Nota de Crédito que corresponde al tipo de la factura original (A/B/C), no sólo C. Código
     implementado y con tests (`test_factura_a_b_responsable_inscripto.py`), con su propia
     plantilla de ticket PDF (`code_1.html`/`code_6.html`/`code_3.html`/`code_8.html`, con el
     desglose de IVA por alícuota) probada generando los 4 comprobantes de punta a punta.
3. **Botón "Facturar" en el frontend** (`VentasListPage`/`CobroVentaPage`): emite/reintenta y
   abre el PDF, con estados visuales (pendiente/error/emitido). Probado en navegador real con
   Playwright (login real, click en los tres estados, sin errores de consola ni 500) — pero
   **todo lo que es la llamada real a ARCA sigue sin probarse contra el entorno de pruebas real de
   AFIP**: toda la verificación hasta ahora usó un mock/fake de `Receipt.validate()`, nunca un
   certificado real.

## Qué falta

1. **Corregir el `tipo_iva` de las categorías de artículos** (`Catálogo → Categorías`): las 6
   categorías reales de Carnicería Virgen del Valle están TODAS cargadas en 10,5% hoy, incluidas
   "Vinos" y "Conservas y condimentos" — la alícuota reducida (10,5%) sólo corresponde a
   carne/achuras frescas sin elaborar; productos envasados/elaborados y bebidas alcohólicas van al
   21% general. Pendiente: el usuario lo corrige y avisa al dueño — bloquea emitir Factura A/B con
   el IVA discriminado correcto (ver DEC-017), aunque no bloquea el código en sí (el cálculo lee
   el porcentaje cargado en cada categoría, sea cual sea).
2. **Credenciales/certificado real de ARCA** (sandbox de homologación) para poder probar la
   emisión de punta a punta contra el servicio real, no contra un mock. Sin esto, el flujo de
   `generar_y_emitir_comprobante` está verificado por tests y por inspección manual del PDF
   generado, pero nunca ejecutado contra ARCA de verdad.
3. **Entorno de prueba en Dokploy** apuntando a `feature-afip`, con su propia base de datos (no
   la de producción) — ver guía dada en conversación, pendiente de ejecutar en el panel real de
   Dokploy (sin acceso a él desde las sesiones de código).
4. **Agregar un volumen persistente para `MEDIA_ROOT`** (`/opt/carniceriavv/media/`) a **las 3
   instancias de producción** en Dokploy, antes de cargar ahí los certificados reales de ARCA —
   ver DEC-016. Sin esto, cualquier redeploy posterior a cargar el certificado real lo borra (pasó
   en `devcarniceria`, obligó a rehacer todo el trámite de WSASS). **Al agregar el volumen, correr
   también** `docker exec -u root -it <container_id> chown -R app:app /opt/carniceriavv/media`
   **inmediatamente** — el volumen nuevo queda `root:root` por defecto y el contenedor corre como
   usuario no-root, así que sin este paso cualquier escritura (clave/certificado/CSR/PDF) da
   Server Error 500 (ver DEC-016, pasó en `devcarniceria`).
5. ~~Plantillas de ticket PDF propias para Factura A/B y sus Notas de Crédito~~ — hecho:
   `code_1.html`/`code_6.html`/`code_3.html`/`code_8.html` (más `_desglose_iva.html`, partial
   compartido) espejan las de Factura C (`code_11.html`/`code_13.html`) agregando el desglose de
   Neto Gravado + IVA por alícuota. Probado generando los 4 comprobantes de punta a punta (PDF
   real con WeasyPrint, CAE simulado) — ver DEC-017. También se agregó la leyenda "Régimen de
   Transparencia Fiscal al Consumidor (Ley 27.743)" + "IVA Contenido" (obligatoria desde abril de
   2025, RG 5614/2024 ARCA) a Factura A, B y C (A incluida por las dudas, ver DEC-018 sobre el
   alcance exacto todavía no confirmado contra el texto oficial de la RG).
6. **Mergear `feature-afip` → `feature-dokploy`** recién después de 1-4, y con confirmación
   explícita del usuario antes de pushear a `feature-dokploy` (dispara redeploy a las 3 instancias
   reales). Ya no hace falta traer nada de `feature-dokploy` antes (eso se hizo el 2026-11-28) —
   sólo confirmar que `feature-dokploy` no avanzó de nuevo mientras tanto
   (`git log --oneline feature-afip..feature-dokploy`, debería dar vacío; si no, repetir el merge
   en ese sentido antes de ir al revés).
   - **Después de ese merge/deploy**, otorgar a mano el permiso `usuario.ver_seccion_facturacion`
     ("Puede ver la sección Facturación del menú") al grupo de los cajeros en **cada una de las 3
     instancias de producción** (`/admin/auth/group/`) — es un permiso nuevo (sección
     "Facturación" del menú, listado + anular comprobantes), sólo lo tiene automático el grupo
     "Acceso completo (staff)"; el grupo real de cajeros en cada negocio puede no llamarse igual
     que el "Acceso operativo (ventas y caja)" definido en código, confirmar el nombre real en
     cada base antes de tildarlo.
6. Del roadmap original, lo que seguía pendiente ya antes de todo esto y nadie retomó: Stock/
   Inventario (bloqueado, DEC-004), Reportes/exportaciones, Permisos finos más allá de lo ya hecho,
   Testing de frontend (no hay test runner configurado), Limpieza de código legacy. Ver
   `ROADMAP.md`.
7. Decisiones pendientes sin urgencia (ver `DECISIONES.md` § Decisiones pendientes): PEND-E
   (compras/proveedores), PEND-I (`drf-social-oauth2` roto, evidencia ya encontrada), PEND-J
   (anular venta cobrada — sólo la parte de venta/caja/cta.cte.: el lado fiscal ya está resuelto,
   ver `facturacion.services.anular_comprobante`).

## Cómo continuar

Antes de tocar código: confirmar en qué rama estás parado (`git branch --show-current`) y qué
rama es la que vas a tocar — `feature-dokploy` es producción real, `feature-afip` es la rama de
trabajo de facturación. Ver `CLAUDE.md` (raíz del repo) para la regla de oro sobre pushes a
`feature-dokploy`.

Si vas a seguir con facturación ARCA: leé `project/apps/facturacion/services.py` primero (está
bien comentado, explica las restricciones de `django-afip` que forzaron cada decisión de diseño)
y las entradas de `DECISIONES.md` relacionadas antes de cambiar nada ahí.
