# Grupo RP — Backend API

Backend modular en Django 5 para Grupo RP (Respaldo y Precisión), distribuidor colombiano de implantes y dispositivos médicos. Cubre pedidos operativos, reportería financiera y cartera directa desde Saint ERP, y un agente IA ejecutivo con Claude.

Python recomendado: **3.13.x** (alineado con la imagen Docker base).

---

## Arquitectura de módulos

| Módulo | Ruta | Responsabilidad |
| --- | --- | --- |
| `core` | `apps/core/` | Modelo base con UUID, timestamps y borrado lógico |
| `catalogo` | `apps/catalogo/` | Modelos de solo lectura sobre Saint (SACLIE, SAVEND, SACIUDAD, SAFACT, SAACXC) |
| `reporteria` | `apps/reporteria/` | ETLs, snapshots de cartera y bancos, distribuidores de correo/WhatsApp |
| `agente` | `apps/agente/` | Motor de IA con Claude, conversaciones, clasificador de dominio, contexto enriquecido |
| `operativo/pedidos` | `apps/operativo/pedidos/` | CRUD de pedidos quirúrgicos con máquina de estados y permisos por rol |
| `saint_sync` | `apps/saint_sync/` | Cliente pyodbc para consultas directas a SQL Server Saint |
| `usuarios` | `apps/usuarios/` | Autenticación JWT con cookies HTTP-only, perfil de usuario |

---

## Stack tecnológico

- **Framework:** Django 5 + Django REST Framework
- **Base de datos principal:** PostgreSQL
- **Base de datos Saint:** SQL Server (pyodbc, solo lectura)
- **Cache:** Redis (django-redis)
- **Tareas asíncronas:** Celery + django-celery-beat
- **IA:** Anthropic Claude (`claude-sonnet-4-6`, SDK oficial)
- **Autenticación:** JWT con `djangorestframework-simplejwt` vía cookies HTTP-only
- **Admin:** Unfold (panel personalizado)

---

## Instalación local

### 1. Entorno virtual y dependencias

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
source .venv/bin/activate     # Linux / macOS
pip install -r requirements.txt
```

Si aparece error de compilación con pandas en Python 3.13.x:

```bash
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
```

### 2. Variables de entorno

```bash
copy .env.example .env        # Windows
cp .env.example .env          # Linux / macOS
```

Editar `.env` con los valores reales (ver sección Variables de entorno).

### 3. Base de datos y migraciones

```bash
python manage.py migrate
python manage.py bootstrap_superuser
```

### 4. Levantar servicios

```bash
python manage.py runserver
celery -A config worker -l info -Q default,etl,notificaciones -c 4
celery -A config beat -l info --scheduler django_celery_beat.schedulers:DatabaseScheduler
```

### Con Docker (todo en contenedores)

```bash
docker network create hub_net   # una sola vez
docker compose up --build
```

---

## Variables de entorno principales

Todas documentadas en `.env.example`. Resumen de las críticas para operación actual:

### Django y seguridad

| Variable | Descripción |
| --- | --- |
| `SECRET_KEY` | Clave secreta Django |
| `DEBUG` | `True` en desarrollo, `False` en producción |
| `ALLOWED_HOSTS` | Hosts permitidos separados por comas |
| `CORS_ALLOWED_ORIGINS` | Origenes permitidos para CORS (frontend) |

### PostgreSQL

| Variable | Descripción |
| --- | --- |
| `POSTGRES_DB` | Nombre de la base de datos |
| `POSTGRES_USER` | Usuario |
| `POSTGRES_PASSWORD` | Contraseña |
| `POSTGRES_HOST` | Host (ej. `localhost` o `postgres` en Docker) |
| `POSTGRES_PORT` | Puerto (default `5432`) |

### Saint SQL Server

| Variable | Descripción |
| --- | --- |
| `SAINT_HOST` | IP del servidor Saint (ej. `192.168.X.X`) |
| `SAINT_USER` | Usuario SQL Server (ej. `sa`) |
| `SAINT_PASSWORD` | Contraseña SQL Server |
| `SAINT_ODBC_DRIVER` | Driver ODBC instalado (ej. `ODBC Driver 18 for SQL Server`) |
| `SAINT_CARTERA_DB_CANDIDATES` | BDs candidatas para cartera separadas por coma (ej. `Cierremes,EnterpriseAdmin_RP`) |
| `SAINT_BANKS_DB_CANDIDATES` | BDs candidatas para ventas/recaudo |

### Celery y Redis

| Variable | Descripción |
| --- | --- |
| `CELERY_BROKER_URL` | URL de Redis (ej. `redis://localhost:6379/0`) |
| `CELERY_RESULT_BACKEND` | Backend de resultados Celery |

### Anthropic

| Variable | Descripción |
| --- | --- |
| `ANTHROPIC_API_KEY` | API Key de Anthropic (console.anthropic.com) |
| `ANTHROPIC_MODEL` | Modelo a usar (ej. `claude-sonnet-4-6`) |
| `ANTHROPIC_MAX_TOKENS` | Máximo de tokens por respuesta (ej. `4096`) |
| `ANTHROPIC_TEMPERATURE` | Temperatura del modelo (ej. `0.3`) |

### Operación recomendada

```env
NOTIFICATIONS_EMAIL_ONLY=True
AGENTE_ENABLE_WHATSAPP=False
LANGUAGE_CODE=es
JUAN_CARLOS_EMAIL=correo_destino_resumenes_ia
```

### Superusuario inicial (idempotente)

```env
SUPERUSER_USERNAME=admin_rp
SUPERUSER_EMAIL=admin@gruporp.com
SUPERUSER_PASSWORD=contraseña_segura
```

---

## API REST — Endpoints

Base URL: `/api/`

### Autenticación

| Método | Ruta | Descripción |
| --- | --- | --- |
| `POST` | `api/auth/login/` | Obtener JWT (respuesta con cookie HTTP-only) |
| `POST` | `api/auth/refresh/` | Renovar token con cookie |
| `POST` | `api/auth/logout/` | Invalidar sesión |
| `GET` | `api/auth/me/` | Perfil del usuario autenticado |

### Dashboard y reportería

| Método | Ruta | Descripción |
| --- | --- | --- |
| `GET` | `api/dashboard/resumen/` | KPIs globales (bancos, cartera, pipelines, alertas) |
| `GET` | `api/dashboard/bancos/` | Dashboard ventas netas vs recaudo (con filtros año/mes/ciudad/vendedor) |
| `GET` | `api/bancos/` | Snapshots de conciliación bancaria |
| `GET` | `api/cartera/` | Cartera directa desde Saint con filtros de fecha |
| `GET` | `api/cartera/facturas/` | Facturas detalladas por cliente (`?cliente_nit=`) |
| `GET` | `api/cartera/ciudades/` | Cartera agrupada por ciudad |
| `GET` | `api/cartera/comerciales/` | Cartera agrupada por comercial/vendedor |
| `GET` | `api/cartera/proximos-vencimientos/` | Facturas próximas a vencer |
| `GET/POST` | `api/cartera/analisis-ia/` | Análisis narrativo de cartera generado por Claude |
| `GET` | `api/logs/` | Historial de envíos (correo/WhatsApp) |


### Agente IA

| Método | Ruta | Descripción |
| --- | --- | --- |
| `GET/POST` | `api/agente/conversaciones/` | Listar o crear conversaciones |
| `GET/PATCH/DELETE` | `api/agente/conversaciones/<uuid>/` | Detalle, renombrar o eliminar conversación |
| `GET/POST` | `api/agente/conversaciones/<uuid>/mensajes/` | Historial o enviar mensaje (invoca Claude) |

### WhatsApp (opcional, si `AGENTE_ENABLE_WHATSAPP=True`)

| Método | Ruta | Descripción |
| --- | --- | --- |
| `GET/POST` | `webhooks/wa/` | Webhook Meta WhatsApp Business API |

---

## Consulta directa a Saint

La cartera y las ventas/recaudo se consultan en tiempo real desde SQL Server Saint vía `pyodbc`. El sistema descubre automáticamente la base de datos correcta entre los candidatos configurados.

Tablas consultadas:

| Tabla | Datos |
| --- | --- |
| `SAACXC` | Cuentas por cobrar (cartera) |
| `SACLIE` | Clientes |
| `SAVEND` | Vendedores / comerciales |
| `SACIUDAD` | Ciudades |
| `SAFACT` | Facturas (ventas netas, recaudo) |

La conexión usa `TrustServerCertificate=yes` y timeout de 15 s. Los resultados se cachean en Redis (600 s para cartera, 300 s para bancos).

### Pipeline ETL atómico (staging → core → dw)

Se incluye el comando `sync_saint_atomic` para extracción robusta por VPN y construcción idempotente en PostgreSQL:

- Extracción por lotes (`fetchmany`) para tablas pesadas.
- Reintentos con backoff exponencial para conectividad VPN/SQL Server.
- Carga *as-is* idempotente en `staging` con `TRUNCATE`.
- Normalización de columnas a `snake_case` en `core`.
- Upsert en `core` con `ON CONFLICT` cuando hay PK disponible.
- Transformación atómica a esquema analítico `dw` (dimensiones/hechos + vista de resumen).

Ejemplos:

```bash
# Ejecución única con tablas por defecto:
# EnterpriseAdmin_RP.SACLIE, EnterpriseAdmin_RP.SAOFER, CIRUGIAS.CIRUGIAS
python manage.py sync_saint_atomic

# Tablas explícitas
python manage.py sync_saint_atomic --tables "EnterpriseAdmin_RP.SACLIE,EnterpriseAdmin_RP.SAOFER,CIRUGIAS.CIRUGIAS"

# Ajuste de lotes/reintentos
python manage.py sync_saint_atomic --chunk-size 10000 --max-retries 5 --retry-delay 8

# Modo reactivo (re-ejecuta cada 300s)
python manage.py sync_saint_atomic --watch-seconds 300
```

---

## Comandos útiles

```bash
# Tests
python manage.py test
pytest

# Shell interactivo
python manage.py shell_plus

# Limpiar archivos estáticos
python manage.py collectstatic --noinput

# ETL manual de cartera
python manage.py procesar_cartera

# ETL manual de bancos
python manage.py shell_plus -c "from apps.reporteria.etl.bancos import ETLBancos; ETLBancos().ejecutar()"

# Docker
docker compose up --build
docker compose up -d
docker compose ps
docker compose logs -f web
docker compose logs -f celery
```

---

## Seguridad en producción

- Red Docker externa dedicada (`hub_net`), sin exposición pública de PostgreSQL ni Redis.
- `cap_drop: [ALL]` y `no-new-privileges` en todos los contenedores.
- Healthchecks para `web`, `postgres` y `redis`.
- Workers Celery separados por cola (`default`, `etl`, `notificaciones`).
- Límites de memoria por servicio.
- JWT vía cookies `HttpOnly; SameSite=Lax` — no expuesto a JavaScript.
- Identificadores SQL construidos con whitelist de caracteres alfanuméricos (`_safe_ident`, `_safe_db_name`).

---

## Principios operativos

- Sin hardcode de secretos ni endpoints sensibles en Python.
- Saint conectado como base de datos de solo lectura con descubrimiento automático de BD.
- Pedidos con borrado lógico (`deleted_at`) y trazabilidad completa de estados.
- Reportería generada desde snapshots, no con consultas directas durante la distribución.
- Agente IA con contexto enriquecido de cartera, bancos y pedidos activos.
- Errores Anthropic tipados (`ErrorCreditos`, `ErrorRateLimit`, `ErrorConexion`) con retry y backoff exponencial.

---

## Exposición segura para revisión externa (Cloudflare Tunnel + DEMO_MODE)

### 1) Aislar PostgreSQL en Docker

En `docker-compose.yml`, el servicio `postgres` **no debe tener** sección `ports`. Debe quedar accesible solo por red interna de Docker (`hub_net`) para `web/celery`.

### 2) Activar capa de privacidad

Configura en `.env`:

```env
DEMO_MODE=True
ACCESS_TOKEN_REQUIRED=True
ACCESS_TOKEN=token-largo-y-unico
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,demo-rp.tu-dominio.com
DJANGO_DEBUG=False
```

Con `DEMO_MODE=True`, endpoints de **Cartera** y **Tesorería** ofuscan nombres/montos para revisión.

### 3) Middleware de acceso

Con `ACCESS_TOKEN_REQUIRED=True`, todas las rutas (excepto `/healthz`, `/static`, `/media`) requieren token:

- Query param: `?token=...`
- Header: `X-Access-Token: ...`
- Header: `Authorization: Bearer ...`

### 4) Instalar y configurar cloudflared (Windows)

Instalación:

```powershell
winget install --id Cloudflare.cloudflared -e
```

Login y creación de túnel:

```powershell
cloudflared tunnel login
cloudflared tunnel create rp-demo
cloudflared tunnel route dns rp-demo demo-rp.tu-dominio.com
```

Copia `scripts\cloudflared-config.yml.example` a `C:\Users\<usuario>\.cloudflared\config.yml` y reemplaza:
- `tunnel`
- `credentials-file`
- `hostname`

### 5) Ejecución segura (app + túnel)

Levantar app:

```powershell
docker compose up -d --build
```

Levantar túnel:

```powershell
cloudflared tunnel run rp-demo
```

Acceso recomendado:

```text
https://demo-rp.tu-dominio.com/?token=TU_TOKEN
```
