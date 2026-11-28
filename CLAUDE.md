# Sistema de Gestión (carnicería/pollería/verdulería)

Sistema de punto de venta (POS) + backoffice para comercios chicos de Argentina (carnicería,
pollería, verdulería — 3 instancias reales en producción, cada una un despliegue separado del
mismo código). Django + Django Admin de backoffice, con un frontend React nuevo para la operación
diaria de mostrador (venta, cobro, caja, cuenta corriente). Historia completa de la modernización
(por qué se hizo cada cosa así) en `docs/modernizacion/`.

## Antes de tocar nada: ramas y riesgo de despliegue

- **`feature-dokploy` es producción.** Tiene auto-deploy configurado en Dokploy: un push a esa
  rama redespliega las 3 instancias reales (carnicería, pollería, verdulería) casi
  inmediatamente. **Nunca hacer `git push` a `feature-dokploy` sin que el humano lo confirme
  explícitamente en esa conversación puntual** — una aprobación anterior no vale para la próxima
  vez. Commitear localmente ahí es normal y seguro; el push es lo que dispara el despliegue.
- **`feature-afip`** es donde vive el trabajo de facturación electrónica ARCA (`django-afip`,
  Django 5.2) — todavía **no mergeado** a `feature-dokploy`. Pushear a esta rama es de bajo
  riesgo (no dispara ningún despliegue), tratarlo con más soltura una vez que el humano dio luz
  verde para esa rama en la conversación.
- `feature-afip` había divergido de `feature-dokploy` antes de ~23 commits de producción (cuenta
  corriente como línea de crédito real, tarjeta con recargo desglosado por plan, medio de pago QR
  + modelo Banco, comprobantes imprimibles de cuenta corriente, permisos por sección de menú, y
  más). Ese desfasaje **ya se resolvió** (merge de `feature-dokploy` hacia `feature-afip`,
  2026-11-28, verificado con la suite completa de tests + typecheck/build de frontend): `feature-afip`
  tiene hoy todo lo de producción más el trabajo de facturación ARCA encima. Igual, antes de
  asumir que sigue así, confirmar con `git log --oneline feature-afip..feature-dokploy` (debería
  dar vacío) — si `feature-dokploy` avanzó de nuevo después de esa fecha, va a haber que repetir
  este merge.
- Si existe una rama como `sync-afip-dokploy` u otra rama de prueba de merge: puede ser
  **descartable y local-only** (nunca pusheada) — no asumir que representa el estado real de
  nada; confirmar con `git log`/`git branch -a` antes de apoyarse en ella.

## Qué leer, y en qué orden

1. `docs/modernizacion/ESTADO.md` — estado actual real del proyecto (qué está hecho, qué falta,
   qué quedó a mitad de camino). Léelo primero, siempre.
2. `docs/modernizacion/ROADMAP.md` — etapas, cuáles están completas, cuáles pendientes.
3. `docs/modernizacion/DECISIONES.md` — el "por qué" de cada decisión no obvia (DEC-001 en
   adelante) y las decisiones todavía pendientes (PEND-letra). Antes de proponer un cambio de
   arquitectura, buscar acá si ya se consideró y por qué se descartó.
4. `docs/modernizacion/ARQUITECTURA.md` — diagrama y estructura real del backend/frontend.
5. `docs/modernizacion/API.md` — cada endpoint DRF, por dominio.
6. `docs/modernizacion/SISTEMA_ACTUAL.md` — **histórico**: describe el sistema legacy tal como
   estaba antes de empezar esta modernización (Django Admin puro, sin DRF ni React). Sirve de
   contexto arqueológico, no como descripción del presente.

## Stack

- **Backend**: Django 5.2 + Django REST Framework + `django-oauth-toolkit` (OAuth2 Authorization
  Code + PKCE para el frontend) + WeasyPrint (PDFs de tickets/comprobantes) + `django-afip`
  (facturación ARCA, en `feature-afip`, todavía no en producción).
- **Frontend**: `frontend/` — React 19 + TypeScript + Vite + Mantine + React Router 7. Se sirve
  desde el **mismo dominio** que Django en producción (DEC-009): el build de Vite queda como
  estático servido por WhiteNoise, no hay CORS real en producción.
- **Base de datos**: PostgreSQL (Dokploy en producción; sqlite en memoria para tests).

## Correr el proyecto localmente

Backend:
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements/development.txt
echo "DATABASE_URL=sqlite:////ruta/absoluta/db.sqlite3" > .env   # mínimo indispensable
python manage.py migrate
python manage.py crear_aplicacion_oauth_spa   # imprime el client_id para el frontend
python manage.py runserver
```

Frontend (en otra terminal):
```bash
cd frontend
cp .env.example .env   # completar VITE_OAUTH_CLIENT_ID con el que imprimió el comando de arriba
npm install
npm run dev
```

Nota: `project/settings/base.py` evalúa `DATABASE_URL` vía `environ.Env()` al importarse, así que
la variable tiene que estar seteada (en `.env` o el entorno) aunque el settings module en uso la
termine pisando (pasa con `project.settings.testing`, que la pisa por sqlite en memoria pero
igual explota si `DATABASE_URL` no existe).

## Tests

- **Backend**: `pytest` (pytest-django, `requirements/testing.txt`). Necesita `DATABASE_URL`
  seteada igual que arriba.
- **Frontend**: no hay test runner configurado todavía. La verificación histórica de cambios de
  frontend es `npx tsc --noEmit` / `npm run build` (compilación real) más un smoke test manual en
  navegador (típicamente con Playwright, ya preinstalado en sesiones cloud) — login real, navegar
  a las pantallas tocadas, revisar consola sin errores ni HTTP 500.

## `facturacion` (ARCA/AFIP) — en progreso, no en producción

App nueva en `feature-afip` que emite comprobantes fiscales electrónicos (Factura C, para
comercios Monotributo) contra ARCA vía `django-afip`. Ver `DECISIONES.md` (entradas de
facturación/AFIP) para el porqué de cada elección, y `API.md` para los endpoints. Pendiente antes
de ir a producción: credenciales/certificado real de ARCA (sandbox), un entorno de prueba en
Dokploy apuntando a esta rama, y mergear `feature-afip` de vuelta a `feature-dokploy` (con
confirmación explícita antes de pushear, dispara redeploy de producción).
