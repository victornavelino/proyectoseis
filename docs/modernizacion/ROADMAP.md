# Roadmap

Estados: `PENDIENTE` | `EN CURSO` | `COMPLETADO` | `BLOQUEADO`.

Propuesta de etapas basada en lo relevado (no la lista orientativa genérica de
`especificaciones.md` §9, sino ajustada a lo que el código realmente tiene y necesita). Se puede
reordenar; lo único fijo es que **1 va antes que todo** y que **6 (base React) no puede empezar
sin haber resuelto PEND-A/PEND-B de `DECISIONES.md`**.

| # | Etapa | Estado | Depende de | Criterio de finalización |
|---|---|---|---|---|
| 1 | Auditoría y relevamiento | **COMPLETADO** | — | Esta documentación (`SISTEMA_ACTUAL.md`, `ARQUITECTURA.md`, `API.md`, `DECISIONES.md`, `ROADMAP.md`, `ESTADO.md`) existe y refleja el código real |
| 2 | Resolver decisiones pendientes bloqueantes | **COMPLETADO** | 1 | Usuario respondió PEND-A→DEC-002, PEND-B→DEC-003, PEND-C→DEC-004, PEND-H→DEC-005 (ver `DECISIONES.md`) |
| 3 | Seguridad inmediata (código) | **COMPLETADO** | 2 (DEC-005) | `backup_db.sh` ya no tiene el password hardcodeado, lo toma de `PGPASSWORD` y falla si no está seteada. **Falta acción del usuario sobre infraestructura real**: rotar el password filtrado en el servidor y exportar el nuevo donde corra el cron — ver DEC-005 |
| 4 | Extender DRF a los dominios de negocio | **COMPLETADO** | 2 (DEC-003) | `articulo`, `cliente`, `promocion`, `cuentacorriente`, `venta`, `caja` — los 6 dominios con ViewSets/serializers DRF, verificados con smoke tests. De paso: DEC-008 (bug de `MovimientoCaja` atado a la caja equivocada, corregido a nivel modelo). Movimientos "varios" de caja (`Sueldo`/`Adelanto`/etc.) y PEND-J (anular venta cobrada) quedaron fuera, no eran centrales para venta/cobro — ver `API.md` |
| 5 | OAuth2 para cliente SPA | **COMPLETADO** | 2 (DEC-002) | `Application` OAuth2 pública (authorization-code + PKCE) creada vía management command idempotente; flujo completo verificado con smoke test real (authorize→token→endpoint protegido→refresh con rotación→revoke, más los casos negativos de PKCE); documentado en `API.md`. Bug de config encontrado y corregido (`testing.py`). Pendiente confirmar con el usuario dominio/subdominio del frontend para CORS antes de producción |
| 6 | Base del frontend React | **COMPLETADO** | 4, 5 | Proyecto Vite+TS en `frontend/`, verificado en un navegador real por el usuario: `npm install`/`npm run dev` levantan sin errores, login OAuth2 PKCE completo (con el fix de `LOGIN_URL`, DEC-002), `InicioPage` muestra el perfil del usuario autenticado vía `GET /api/v1/usuario/me/` y permite cerrar sesión |
| 7 | Autenticación en React | **COMPLETADO** | 6 | Ya incluido en la etapa 6: login PKCE, refresh automático, logout, manejo de 401 |
| 8 | Layout y navegación general | **COMPLETADO** | 7 | `AppLayout` (Mantine `AppShell`) con navegación a Artículos/Clientes/Ventas, rutas protegidas |
| 9 | Gestión de artículos/clientes en React | **COMPLETADO** | 8 | `ArticulosPage`/`ArticuloFormModal` (alta/edición sólo staff, vía `perfil.is_staff`), `ClientesPage`/`ClienteFormModal` (búsqueda/creación de Persona integrada). Verificado con `npm run build` real |
| 10 | Venta (punto de venta) en React | **COMPLETADO** | 9 | `VentaNuevaPage`: carrito en memoria, búsqueda de cliente/artículo/empleado, lectura de balanza (`localhost:4700`, DEC-006), previsualización de precio en vivo (`POST /venta/previsualizar/`, nuevo), confirmación vía `POST /venta/crear/` |
| 11 | Cobro en React | **COMPLETADO** | 10 | `CobroVentaPage`: cobro combinado efectivo/tarjeta/cta.cte/transferencia vía `POST /caja/cobrar-venta/` (ya corregía el bug de §15.12 desde que se construyó el endpoint, etapa 4) |
| 12 | Cuenta corriente en React | **COMPLETADO** | 9 | `CuentasCorrientesPage` (alta/edición sólo staff) + `CuentaCorrienteDetalleModal` (saldo, historial, alta de movimiento — cualquier autenticado, igual criterio que la API) |
| 13 | Caja en React | **COMPLETADO** | 11 | `CajaPage`: abrir/cerrar con resumen de cierre (ingresos/egresos), historial por sucursal. `TarjetasPage`/`PlanesTarjetaPage` para el catálogo que usa el cobro |
| 14b | Catálogo secundario en React | **COMPLETADO** (nuevo, no estaba en la lista original) | 9 | Categorías, unidades de medida, tipos de IVA, listas de precio, precios — CRUD completo, todos sólo-staff para escritura salvo lectura |
| 14c | Personal en React | **COMPLETADO** (nuevo) | 9 | Empleados (con búsqueda/creación de Persona integrada, igual patrón que clientes) y Sucursales |
| 14d | Promociones en React | **COMPLETADO** (nuevo) | 9 | Promociones (días de vigencia, artículos con precio fijo anidados) y Descuentos |
| 14 | Stock/Inventario | PENDIENTE | 2 (PEND-C, PEND-D) | Depende 100% de la decisión: reactivar Admin legacy, rediseñar, o dejar fuera de alcance |
| 15 | Reportes/exportaciones en React | PENDIENTE | 10–13 | Los que hoy son exports de Excel (`django-import-export`) y no se resuelvan mejor quedándose en Admin |
| 16 | Impresión de tickets/comprobantes | **COMPLETADO** | 11, 13 | Se optó por PDF vía la API existente (`util/pdf.py`, WeasyPrint) en vez de `window.print()` sobre HTML: `VentaViewSet.imprimir` (nuevo, `GET /api/v1/venta/<numero_ticket>/imprimir/`, mismo template `ticket_venta.html`) autenticado con el Bearer token de la API — la vista legacy (`venta.views.imprimir_ticket`) exigía sesión de Django, no alcanzable desde el SPA, por eso no imprimía nada. Frontend: botón "Imprimir" en `VentasListPage`/`CobroVentaPage` que pide el PDF y lo abre en una pestaña nueva (el visor del navegador da el diálogo de impresión) |
| 17 | Permisos finos en React | PENDIENTE | 7 | Traducir los chequeos ad-hoc de sucursal/superuser (§7, §11) a un modelo consistente expuesto por la API |
| 18 | Testing | PENDIENTE | continuo | Resolver primero que `pytest.ini` apunta a una carpeta `tests/` inexistente (§13); definir estrategia (pytest-django para backend, algo tipo Vitest/RTL para frontend) |
| 19 | Limpieza progresiva de código legacy | PENDIENTE | cada etapa de React equivalente completada | Sólo retirar templates/JS/vistas de un dominio cuando su reemplazo en React esté validado en uso real |
| 20 | Despliegue | **COMPLETADO** | continuo | Corriendo en Dokploy, 3 instancias reales en producción (carnicería, pollería, verdulería) sobre la rama `feature-dokploy` con auto-deploy |
| 20b | Mejoras incrementales de mostrador en producción | **COMPLETADO** (consolidado, sin etapas individuales) | 20 | Entre 2026-10-02 y 2026-11-13, directamente sobre `feature-dokploy` ya en producción (no como etapas planificadas de antemano): permisos Django dedicados por sección de menú (no reusar CRUD de otro modelo); medio de pago QR + modelo `Banco` reutilizable (selector, con borrado protegido); cuenta corriente pasada de "billetera prepaga" a **línea de crédito real hasta un tope** (un crédito genera además un Ingreso en caja); tarjeta de crédito con recargo desglosado por plan en el cierre de caja (mismo criterio que QR por banco); eliminar tarjetas/planes/bancos con bloqueo si tienen cobros asociados; comprobantes PDF imprimibles de cuenta corriente (movimiento individual + estado de cuenta completo); columna "Medio de pago" y desglose de "Ventas de hoy" en el Dashboard; varios fixes de UX y de bugs reales de caja (sobrante de arqueo, aviso de ventas sin cobrar antes de cerrar, menú mobile). Detalle commit por commit: `git log --oneline feature-afip..feature-dokploy` (lista completa, no repetida acá) |
| 21 | Facturación electrónica ARCA (`facturacion`) | **EN CURSO**, en rama separada `feature-afip`, no mergeada a producción | 20 | **Hecho**: migración Django 4.2→5.2 (requisito de `django-afip`, ver DECISIONES.md); app `facturacion` nueva (`ComprobanteVenta` + `afip.Receipt`, Factura C para Monotributo); `facturacion/services.py::generar_y_emitir_comprobante` (emisión a demanda, no automática al cobrar); reparto proporcional del descuento de la venta entre los renglones del comprobante (restricción de `django-afip`); fallback "Consumidor Final sin identificar" (DocTipo 99) para clientes sin DNI numérico válido; PDF con el QR que exige ARCA (usa el builder de `django-afip`, sin template propio); endpoints `POST /api/v1/comprobanteventa/emitir/` y `GET /api/v1/comprobanteventa/<id>/imprimir/`; botón "Facturar"/"Reintentar"/"Ver factura" en `VentasListPage`/`CobroVentaPage`, probado en navegador real (Playwright) con la llamada a ARCA simulada. **Falta**: probar contra un TaxPayer/certificado real de ARCA (sandbox) — todo lo emitido hasta ahora fue con `Receipt.validate()` mockeado/faked, nunca contra el servicio real; armar un entorno de prueba en Dokploy apuntando a esta rama; mergear a `feature-dokploy` con confirmación explícita antes de pushear (dispara redeploy real); decidir a futuro si la emisión pasa a ser automática al cobrar (hoy es deliberadamente manual, ver DECISIONES.md). (`feature-afip` había divergido antes de los ~23 commits de la etapa 20b — ya se trajeron el 2026-11-28, ver DEC-015) |

## Próxima etapa concreta

_(Nota histórica: el bloque original de esta sección, sobre la finalización de las etapas 1-13 y
la verificación pantalla por pantalla del CRUD inicial, quedó obsoleto — todo eso está en
producción y en uso real hace meses. Se reemplaza por el estado actual; para el detalle de cómo
se verificó cada CRUD en su momento, ver el historial de git de este archivo si hace falta.)_

**Etapas 1 a 20 COMPLETADAS**, sistema en producción real (3 instancias vía Dokploy,
`feature-dokploy`) con mejoras incrementales continuas (etapa 20b). **Etapa 21 (Facturación
electrónica ARCA) EN CURSO**, en la rama separada `feature-afip`, todavía no mergeada a
producción — ver `ESTADO.md` para el detalle completo de qué falta.

**Siguiente paso concreto**: conseguir credenciales/certificado real de ARCA (sandbox de
homologación) para poder probar `facturacion` de punta a punta contra el servicio real — hasta
ahora todo se verificó con la llamada a ARCA simulada (tests + un fake temporal usado sólo para
un smoke test en navegador, revertido después). En paralelo, traer a `feature-afip` los commits
de la etapa 20b que le faltan (`git log --oneline feature-afip..feature-dokploy`) antes de
pensar en mergear de vuelta a `feature-dokploy`.

Lo que sigue pendiente del roadmap original, sin tocar hace tiempo:
- Etapa 14 (Stock/Inventario) — sigue bloqueada por DEC-004 (`inventario` desactivado a
  propósito, PEND-C/D).
- Etapa 15 (Reportes/exportaciones), 17 (Permisos finos más allá de lo ya hecho en 20b), 18
  (Testing de frontend — no hay test runner configurado todavía), 19 (Limpieza de código legacy)
  — ninguna arrancada todavía.
- PEND-J (anular venta cobrada) sigue pendiente.

Con "Continuá con la siguiente etapa" se retoma leyendo este archivo + `ESTADO.md`.
