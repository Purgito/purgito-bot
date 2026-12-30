# Guía de deploy — purgito-bot

Guía completa para levantar Purgito de cero. Cubre setup local para desarrollo y deploy en producción con systemd + nginx + Cloudflare.

> **Esta guía es agnóstica de distro donde importa.** Producción corrió en
> Oracle Linux hasta el 5 de septiembre de 2026 (Oracle reclamó esa
> instancia al vencer el Free Trial sin aviso) y desde entonces corre en
> Ubuntu. Los pasos que dependen del gestor de paquetes, de SELinux o de la
> estructura de nginx están marcados como **Oracle Linux** o
> **Ubuntu/Debian**: la próxima migración puede caer en cualquiera de los
> dos, o en un tercero. El setup local (secciones 1-6) es agnóstico del SO.
>
> Si te quedaste sin servidor y necesitas levantar en otro proveedor ya,
> `MIGRATION.md` tiene el flujo corto end-to-end; `docs/PORTABILITY.md`
> tiene el inventario de qué hay que copiar para no perder datos. Esta guía
> (`DEPLOY.md`) es la referencia larga de cada paso. La base de datos
> (instalación, backups cifrados, restauración) está en `docs/POSTGRES.md`.

---

## Índice

0. [Checklist de migración a un servidor nuevo](#0-checklist-de-migración-a-un-servidor-nuevo)
1. [Prerrequisitos](#1-prerrequisitos)
2. [Crear el bot en Discord](#2-crear-el-bot-en-discord)
3. [Clonar e instalar](#3-clonar-e-instalar)
4. [Variables de entorno — referencia completa](#4-variables-de-entorno--referencia-completa)
5. [Servicios opcionales](#5-servicios-opcionales)
   - [Cloudflare R2 (imágenes, GIFs y backups)](#cloudflare-r2-imágenes-gifs-y-backups)
   - [cobalt (respaldo de `!dl`)](#cobalt-respaldo-de-dl)
6. [Correr en desarrollo](#6-correr-en-desarrollo)
7. [Deploy en producción](#7-deploy-en-producción)
   - [Paquetes del sistema](#paquetes-del-sistema)
   - [Clonar en el servidor](#clonar-en-el-servidor)
   - [Configurar systemd](#configurar-systemd)
   - [Configurar nginx](#configurar-nginx)
   - [Cloudflare (DNS + SSL)](#cloudflare-dns--ssl)
8. [Actualizar en producción](#8-actualizar-en-producción)
   - [Buckets de R2 (estado actual)](#buckets-de-r2-estado-actual)
   - [Backups de PostgreSQL](#backups-de-postgresql)
   - [Seguridad del servidor](#seguridad-del-servidor)
9. [Troubleshooting](#9-troubleshooting)

---

## 0. Checklist de migración a un servidor nuevo

Todos los pasos de un deploy de cero, en orden, con los problemas ya
tropezados en la migración Oracle→Ubuntu (2026-09-05) como ítems explícitos a
verificar — no solo como prosa a leer, como checklist a tildar. Cada ítem
linkea a la sección con el detalle. Para el flujo corto sin toda la
explicación, ver `MIGRATION.md`.

**Antes de tocar el servidor nuevo:**

- [ ] ¿La instancia vieja todavía está viva? Si sí, corre el checklist de
      "antes de destruir la instancia vieja" de `docs/PORTABILITY.md`
      primero (backup cifrado reciente en R2 y copia del `.env`).

**Sistema operativo — identificar cuál es ANTES de copiar comandos:**

- [ ] ¿Es Oracle Linux (`dnf`, SELinux enforcing por default) o
      Ubuntu/Debian (`apt`, sin SELinux)? Ver [Paquetes del
      sistema](#paquetes-del-sistema) — los comandos de instalación difieren.
- [ ] Si es Oracle Linux: confirmar que SELinux está en `enforcing`
      (`getenforce`) — vas a necesitar `setsebool`/`restorecon` más abajo.
      Si es Ubuntu/Debian: no hay SELinux, ese paso completo no aplica.

**Clonar e instalar (sección 3, con la ruta real del servidor nuevo):**

- [ ] `git clone` en la ruta elegida: anota la ruta real, la necesitas para
      el unit de systemd.
- [ ] `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.
- [ ] **Problema conocido:** confirmar que `.env` es un ARCHIVO, no un
      directorio, antes de asumir que `cp .env.example .env` funcionó
      (`test -f .env`; un `mkdir .env` accidental durante un setup manual
      ya pasó una vez). `deploy/preflight_check.sh` lo chequea solo.
- [ ] Completar `.env` — ver [sección 4](#4-variables-de-entorno--referencia-completa).
      **Problema conocido:** `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET` y
      `SESSION_SECRET` son fáciles de saltear porque sin ellas el bot
      arranca igual, sin ningún error — solo loguea `Dashboard
      deshabilitado: faltan variables obligatorias ...` y cualquiera que
      intente loguearse al panel se encuentra con un 404 sin explicación.
      Si el servidor nuevo debe tener dashboard, las tres son obligatorias.
- [ ] Instalar PostgreSQL 18 y restaurar el último backup cifrado (age) con
      `pg_restore`, siguiendo `docs/POSTGRES.md` § Preparar una base nueva y
      § Restaurar. La clave privada de age se trae temporalmente desde fuera
      del servidor. **Siempre** termina con
      `scripts/reapply_deletions.py --ledger - --apply < registro.jsonl` antes de arrancar el bot: vuelve a
      aplicar los borrados (la eliminación de datos (Centro de Privacidad)) posteriores al backup.
- [ ] Poner `DATABASE_URL`, `R2_BACKUP_BUCKET` y `BACKUP_AGE_RECIPIENTS` en el
      `.env` e instalar el cron de backups (ver § Backups de PostgreSQL).

**systemd (sección 7):**

- [ ] Generar el unit con `deploy/render_service.sh <usuario> <ruta>` en vez
      de copiar `deploy/bot-purg.service.template` a mano y editarlo — el
      template tiene placeholders (`{{DEPLOY_USER}}`, `{{DEPLOY_PATH}}`),
      no una ruta/usuario que sirva tal cual.
- [ ] **Problema conocido:** si activás `ProtectHome`/`ReadOnlyPaths`/
      `ReadWritePaths`/`ProtectSystem=strict` (comentados por default en el
      template), probalos con cuidado — en systemd real sobre Ubuntu
      26.04 esta combinación tiró `status=203/EXEC` con el binario andando
      perfecto a mano. Ver la nota en
      `deploy/bot-purg.service.template` antes de descomentarlas.
- [ ] `sudo systemctl daemon-reload && sudo systemctl enable --now bot-purg`
      y confirmar `active (running)` antes de seguir.

**nginx (sección 7):**

- [ ] Reconstruir `/etc/nginx/conf.d/purgito.conf` desde [Configurar
      nginx](#configurar-nginx) — no está versionado en el repo.
- [ ] **Problema conocido (Ubuntu/Debian):** `/home/<usuario>` viene 750
      (`drwxr-x---`) por default, lo que bloquea a `www-data` de atravesar
      el directorio hacia `/var/www/purgito-landing` si es un symlink
      dentro del home — nginx devuelve 500 en la landing. Nunca pasa en
      Oracle Linux (SELinux maneja el acceso distinto). Fix:
      `chmod o+x /home/<usuario>` + `chmod -R o+rX
      /home/<usuario>/purgito-bot/landing`.
- [ ] **Problema conocido:** confirmar que `location = /es/` y
      `location = /en/` usan `try_files` (no `redirect`/`return 301`) — un
      redirect ahí genera loop infinito, porque el JS de `index.html`
      vuelve a mandar a `/es/` apenas carga en `/`. Ver la nota en la
      sección de nginx.
- [ ] `sudo nginx -t && sudo systemctl reload nginx`.
- [ ] Si es Oracle Linux y nginx da 502/403: ver [Troubleshooting](#9-troubleshooting)
      (SELinux). Si es Ubuntu/Debian, ese troubleshooting no aplica —
      revisar permisos de archivo en cambio.

**Cloudflare / DNS:**

- [ ] Actualizar los A records de `purgito.app`, `www.purgito.app` y
      `gifs.purg4t0ry.com` a la IP del servidor nuevo (fácil de olvidar
      justo este último por ser el dominio "heredado").
- [ ] Purgar caché de Cloudflare después del primer deploy — si "no
      cambia nada" después de publicar, sospechar de la caché antes que
      del código.

**Verificación final:**

- [ ] Correr `deploy/preflight_check.sh` en el servidor nuevo y confirmar
      que todo pasa (o entender por qué no).
- [ ] Avisar en el servidor de soporte si hubo downtime visible para
      usuarios.

---

## 1. Prerrequisitos

### Para desarrollo local

- Python 3.11+
- gifsicle, opcional (`sudo apt install gifsicle` / `brew install gifsicle`) —
  sin él los GIFs se suben a R2 sin comprimir, nada más
- Una cuenta de Discord con permisos para crear bots

### Para producción

- Un usuario con `sudo` sobre el servidor — cualquier distro Linux moderna
  sirve. Ya corrió en Oracle Linux y corre hoy en Ubuntu; los comandos exactos de instalación de paquetes difieren por
  distro, ver [Paquetes del sistema](#paquetes-del-sistema).
- Python 3.11+ (producción usa 3.14)
- PostgreSQL 18 (producción) y `age` para los backups cifrados
- gifsicle — comprime los GIFs antes de subirlos a R2 (degrada con gracia si falta)
- nginx
- Dominios apuntando al servidor: `purgito.app` (+ `www`) y los
  `*.purg4t0ry.com` heredados (ver [Configurar nginx](#configurar-nginx))

---

## 2. Crear el bot en Discord

1. Entrá al [Discord Developer Portal](https://discord.com/developers/applications)
2. **New Application** → coloca el nombre
3. En el menú izquierdo: **Bot**
   - Copiá el **Token** (lo vas a necesitar como `DISCORD_TOKEN`)
   - Activa **Message Content Intent** (imprescindible para el corpus de Markov)
   - Activa **Server Members Intent**
4. En **OAuth2 → URL Generator**:
   - Scopes: `bot` + `applications.commands`
   - Permisos de bot: `Read Messages`, `Send Messages`, `Read Message History`, `Add Reactions`, `Embed Links`, `Connect`, `Speak`
5. Copia la URL generada y ábrela para invitar el bot a tu servidor
6. En **OAuth2 → Redirects**, registra `https://purgito.app/auth/callback`.
   Tiene que coincidir exacto con `{DASHBOARD_BASE_URL}/auth/callback` de
   `urls.env`, o el login falla con `invalid_request`.

> **Tip:** para que los slash commands aparezcan al instante en un servidor específico (sin esperar hasta 1 hora de propagación global), coloca `GUILD_ID` en el `.env` con el ID de ese servidor.

---

## 3. Clonar e instalar

```bash
git clone https://github.com/Purgito/purgito-bot.git
cd purgito-bot

python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

pip install -r requirements.txt
```

Luego copia el archivo de ejemplo:

```bash
cp .env.example .env
```

Edita `.env` con tus valores (ver sección siguiente).

---

## 4. Variables de entorno — referencia completa

```env
# ═══════════════════════════════════════════════════════════
#  OBLIGATORIO
# ═══════════════════════════════════════════════════════════

# Token del bot de Discord.
# Obtenerlo en: Discord Developer Portal → tu aplicación → Bot → Token
# ⚠️ Nunca commitees este valor.
DISCORD_TOKEN=

# ══════════════════════════════════════
#  OBSERVABILIDAD — detalle en docs/OBSERVABILITY.md
# ══════════════════════════════════════

# Bearer para /metrics, /health/details e /internal/alerts (solo por 127.0.0.1;
# nginx no los publica). Vacío = esos endpoints no existen (404).
# Generar: openssl rand -hex 32
OBSERVABILITY_TOKEN=
# Etiqueta "environment" de los eventos (production | staging | dev).
PURGITO_ENV=production

# Monitor externo (purgito-monitor en Railway). Opcional; ver docs/OBSERVABILITY.md.
MONITOR_ENABLED=false
MONITOR_BASE_URL=
MONITOR_NODE_ID=            # estable, p. ej. purgito-prod-01
MONITOR_SHARED_SECRET=      # nunca se loguea
MONITOR_HEARTBEAT_INTERVAL=30

# ══════════════════════════════════════
#  BASE DE DATOS (PostgreSQL) — detalle en docs/POSTGRES.md
# ══════════════════════════════════════

# postgresql://usuario:clave@127.0.0.1:5432/purgito. Sin ella el bot no arranca.
DATABASE_URL=

# Solo para correr los tests: base DISTINTA (purgito_test), los tests la vacían.
# TEST_DATABASE_URL=

# Clave(s) PÚBLICA(S) age (age1...) con las que deploy/backup_db.sh cifra los backups.
# La clave privada no vive en el servidor.
BACKUP_AGE_RECIPIENTS=

# ═══════════════════════════════════════════════════════════
#  OBLIGATORIO PARA EL DASHBOARD WEB
# ═══════════════════════════════════════════════════════════
#
# ⚠️ Sin las tres, el bot arranca igual y no tira ningún error visible — solo
# loguea "Dashboard deshabilitado: faltan variables obligatorias ..." (ver
# DASHBOARD_ENABLED en config.py) y cualquiera que intente loguearse al
# panel se encuentra con un 404 sin explicación. Fáciles de saltear en un
# setup manual porque nada rompe hasta que alguien las necesita.

# ID de la aplicación de Discord (Developer Portal → tu app → OAuth2 →
# Client ID). Es público — aparece en cualquier link de invitación — pero
# igual va acá por conveniencia, junto al resto del setup de OAuth2.
DISCORD_CLIENT_ID=

# Secret de la aplicación (Developer Portal → OAuth2 → Client Secret →
# "Reset Secret" si no lo tenés a mano). Este SÍ es secreto — nunca lo
# commitees.
DISCORD_CLIENT_SECRET=

# Clave random para firmar/cifrar la cookie de sesión del dashboard.
# Generarla con: python3 -c "import secrets; print(secrets.token_hex(32))"
# Si se pierde o cambia (ej. se regeneró "por las dudas" en una migración en
# vez de copiar el .env viejo), todas las sesiones activas se invalidan —
# no es pérdida de datos, cada usuario logueado vuelve a loguearse.
SESSION_SECRET=

# ═══════════════════════════════════════════════════════════
#  CONFIGURACIÓN GENERAL
# ═══════════════════════════════════════════════════════════

# Habilita el intent "Message Content" para leer el texto de los mensajes.
# Debe estar activado también en el Developer Portal (Bot → Privileged Gateway Intents).
# Default: true
ENABLE_MESSAGE_CONTENT=true

# [DEPRECADA] ID del servidor home original. Se lee al arrancar solo para copiarlo a
# premium_guilds (db.py, idempotente); producción no la define. El premium se gestiona
# desde el panel de administración del dashboard.
HOME_GUILD_ID=

# ID del servidor para sincronización instantánea de slash commands (útil en desarrollo;
# sigue activo en el código: bot.py lo usa en on_ready). Sin esto, los comandos nuevos
# pueden tardar hasta 1 hora en aparecer globalmente.
GUILD_ID=

# Prefijo de palabra de los comandos de texto.
# Ej: con "purgito", "purgito dl <link>" descarga un video.
# Default: purgito
BOT_TRIGGER_NAME=purgito

# Puerto del servidor web de la galería pública (gifs.purg4t0ry.com).
# nginx hace proxy a este puerto. No exponer directamente a internet.
# Default: 8080
WEB_PORT=8080

# ═══════════════════════════════════════════════════════════
#  MARKOV, REFEED Y RETENCIÓN — ya no van en .env
# ═══════════════════════════════════════════════════════════

# REFEED_MAX_MESSAGES, REFEED_ALL_MAX_MESSAGES, MARKOV_TRAINING_MESSAGES,
# USER_MARKOV_TRAINING_MESSAGES y GUILD_DATA_RETENTION_DAYS viven en limits.env
# (versionado). Un .env viejo que aún las defina sigue ganando sobre limits.env:
# bórralas del .env para que mande el valor versionado.

# ═══════════════════════════════════════════════════════════
#  OPCIONAL — Cloudflare R2 (3 buckets: imágenes, GIFs y backups)
# ═══════════════════════════════════════════════════════════

# Sin R2, las URLs de Discord CDN pueden expirar y los backups de la base
# quedan solo en el disco del servidor. Las credenciales y el endpoint son los
# mismos para los tres buckets. Detalle en "Cloudflare R2" (sección 5).

# SECRETAS (solo en .env): credenciales del token R2 con permisos
# "Object Read & Write" sobre los tres buckets.
R2_ACCESS_KEY_ID=
R2_SECRET_ACCESS_KEY=

# Endpoint S3 de la CUENTA. Formato: https://<account-id>.r2.cloudflarestorage.com
# NO lleva el nombre de ningún bucket.
R2_ENDPOINT_URL=

# Imágenes (público). La URL pública es la de ESTE bucket, no la de los otros.
R2_IMAGES_BUCKET=purgito-images
R2_IMAGES_PUBLIC_URL=

# GIFs (público), con su propia URL pública.
R2_GIFS_BUCKET=purgito-gifs
R2_GIFS_PUBLIC_URL=

# Backups de la base (PRIVADO): no existe una URL pública para este bucket.
# Déjala vacía si no usas R2 para backups -- con un valor acá, deploy/backup_db.sh
# exige que la subida funcione.
R2_BACKUP_BUCKET=purgito-backups
```

> Las variables `R2_BUCKET_NAME` y `R2_PUBLIC_URL` (un solo bucket para todo) ya
> no se declaran. Si un `.env` viejo las tiene, `src/r2.py` las usa como fallback
> y avisa al arrancar; en producción están vacías.

---

## 5. Servicios opcionales

### Cloudflare R2 (imágenes, GIFs y backups)

Purgito usa **tres buckets independientes**, cada uno con un rol fijo. El código
decide el bucket de cada operación a mano (no hay un "bucket actual" que se
pueda cambiar), así que un GIF nunca cae en el bucket de imágenes ni al revés, y
un backup nunca sale de su bucket.

| Bucket sugerido | Variables | Acceso | Qué guarda |
|---|---|---|---|
| `purgito-images` | `R2_IMAGES_BUCKET`, `R2_IMAGES_PUBLIC_URL` | público (URL) | imágenes subidas desde el editor de embeds, con keys `{guild_id}/{md5}.{ext}` |
| `purgito-gifs` | `R2_GIFS_BUCKET`, `R2_GIFS_PUBLIC_URL` | público (URL) | GIFs deduplicados, con keys `gifs/<2 primeros del hash>/<sha256>.gif` |
| `purgito-backups` | `R2_BACKUP_BUCKET` | **privado** | copias cifradas de la base (`purgito-<fecha>.dump.age`) |

`R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` (secretas) y `R2_ENDPOINT_URL` son los
mismos para los tres. Qué es público y qué no:

- **Secretas:** las dos credenciales. Solo viven en `.env`.
- **Públicas en la práctica:** las URLs de imágenes y GIFs (terminan guardadas en
  la DB y en los mensajes de Discord) y los nombres de bucket. No son secretos,
  pero no hace falta publicarlos.
- **Sin URL pública, a propósito:** el bucket de backups. No hay
  `R2_BACKUP_PUBLIC_URL` y no debe haberla.

Crear y configurar:

1. Cloudflare Dashboard → **R2 Object Storage** → crea los tres buckets
   (`purgito-images`, `purgito-gifs`, `purgito-backups`).
2. **Imágenes y GIFs:** en cada uno, *Settings* → activa el acceso público (la
   *Public Development URL* `https://pub-xxx.r2.dev`, o un dominio propio
   conectado al bucket) y copia esa URL a `R2_IMAGES_PUBLIC_URL` /
   `R2_GIFS_PUBLIC_URL`. Cada bucket tiene SU URL.
3. **Backups:** no actives nada. Sin *Public Development URL*, sin dominio
   personalizado y sin política de CORS. Confirma en *Settings* que el acceso
   público sigue desactivado.
4. **R2 → Manage API tokens** → crea un token con permiso **Object Read & Write**,
   limitado a buckets específicos: marca los tres. Nada más que Object Read &
   Write: el bot no crea ni borra buckets.
5. Copia el **Access Key ID** y el **Secret Access Key** (el secret se muestra
   una sola vez).
6. El **endpoint** es `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`: el de la
   cuenta, sin el nombre de ningún bucket.
7. Completa las variables `R2_*` en `.env`. El bot comprueba la configuración al
   arrancar y loguea qué falta (imágenes o GIFs sin su bucket o su URL pública se
   apagan por separado; el otro sigue funcionando).

### cobalt (respaldo de `!dl`)

[cobalt](https://github.com/imputnet/cobalt) es un servicio que descarga videos
de varias plataformas. `!dl` / `/dl` baja todo con yt-dlp; si yt-dlp falla con un
link y hay una instancia de cobalt configurada, `!dl` lo intenta ahí antes de
rendirse. Es **opcional**: sin `COBALT_API_URL` el bot no cambia en nada.

**Tiene que ser tu propia instancia.** La pública (`api.cobalt.tools`) tiene
protección anti-bots y la documentación de cobalt pide permiso explícito para
usarla en otros proyectos, así que el bot no puede apuntar ahí. cobalt es AGPL-3.0:
corriéndolo sin modificar y hablándole por HTTP, la licencia no alcanza al código
de este repo.

Qué hace y qué no:

- Los links tienen que pasar igual la lista de sitios de `cogs/download.py`
  (`_ALLOWED_HOSTS`): cobalt no suma plataformas, es un segundo motor para las
  mismas.
- Pide 720p y respeta el mismo tope de tamaño que yt-dlp (`MAX_DL_VIDEO_BYTES` y
  el límite del servidor de Discord).
- **No marca contenido sensible.** El filtro que solo sube a canales NSFW los
  videos marcados +18 se basa en el `age_limit` de yt-dlp, y cobalt no informa
  nada equivalente: un video que llega por cobalt se sube en cualquier canal.
- El archivo siempre se baja de `COBALT_API_URL`, no del host que cobalt escriba
  en su respuesta. Las URLs de terceros que pudiera devolver pasan por el mismo
  filtro SSRF que usa `r2.py`.

Instalar en el servidor (el resto de este repo no usa Docker; esto es lo único
que lo necesita):

1. Instalar Docker y el plugin de Compose. **[Ubuntu 24.04]**
   `sudo apt install docker.io docker-compose-v2`. En otras versiones de
   Ubuntu/Debian y en **[Oracle Linux]**, usar el repositorio oficial de Docker
   (`docker-ce`) o podman.
2. Crear `~/cobalt/docker-compose.yml`:

   ```yaml
   services:
     cobalt:
       image: ghcr.io/imputnet/cobalt:11
       init: true
       read_only: true
       restart: unless-stopped
       container_name: cobalt
       ports:
         # Solo loopback: no hay location de nginx ni nada que abrir al exterior.
         - 127.0.0.1:9000:9000
       environment:
         API_URL: "http://127.0.0.1:9000/"
   ```

3. `cd ~/cobalt && docker compose up -d`.
4. Comprobar que responde: `curl -s http://127.0.0.1:9000/` devuelve un JSON con
   la información de la instancia.
5. En `.env`: `COBALT_API_URL=http://127.0.0.1:9000` y reiniciar el bot
   (`sudo systemctl restart bot-purg`).

Como solo escucha en loopback no hace falta autenticación. `COBALT_API_KEY` es
para el caso de una instancia en otra máquina con `API_AUTH_REQUIRED=1`.

Mantenerla al día importa: los sitios cambian seguido y los arreglos de cobalt
salen a la imagen. Actualizar a mano con
`cd ~/cobalt && docker compose pull && docker compose up -d` (el ejemplo oficial
automatiza esto con Watchtower, que necesita acceso al socket de Docker).

Cuando el respaldo se usa, queda en el log del bot (`journalctl -u bot-purg |
grep -i cobalt`): `yt-dlp falló con un link de <host>, probando con cobalt`, y si
cobalt tampoco pudo, el motivo.

---

## 6. Correr en desarrollo

```bash
source .venv/bin/activate
python src/bot.py
```

La galería arranca en el mismo proceso en `http://localhost:8080`. Los slash commands aparecen instantáneamente en el servidor de `GUILD_ID`.

---

## 7. Deploy en producción

### Paquetes del sistema

Identificá primero la distro del servidor nuevo (`cat /etc/os-release`) — los
comandos de instalación no son intercambiables.

#### Oracle Linux (`dnf`)

```bash
sudo dnf update -y
sudo dnf install -y python3 python3-pip python3-devel nginx git

# gifsicle — comprime los GIFs antes de subirlos a R2. Si falta, el bot sigue
# funcionando y sube los GIFs sin optimizar (solo se paga más storage).
# No está en los repos base de Oracle Linux: viene de EPEL.
sudo dnf install -y epel-release
sudo dnf install -y gifsicle

# Verificar
python3 --version  # 3.11+
gifsicle --version
```

Oracle Linux trae SELinux en `enforcing` por default (`getenforce` para
confirmar) — eso agrega dos pasos que en Ubuntu/Debian no existen, ver
[Troubleshooting](#9-troubleshooting) (`setsebool`/`restorecon`) más abajo
cuando llegues a nginx.

#### Ubuntu / Debian (`apt`)

```bash
sudo apt update
sudo apt install -y python3 python3-pip python3-venv nginx git gifsicle

# Verificar
python3 --version  # 3.11+
gifsicle --version
```

`gifsicle` sí está en los repos base de Ubuntu/Debian — no hace falta nada
como EPEL acá. Ubuntu/Debian no tiene SELinux: todo el troubleshooting de
`setsebool`/`restorecon` de la sección 9 no aplica en esta distro. En
cambio, mirá el punto de permisos de `/home/<usuario>` en [Configurar
nginx](#configurar-nginx) — ese sí es específico de Ubuntu/Debian.

### Clonar en el servidor

> El usuario y la ruta del checkout son los que elijas al clonar; el unit de
> systemd se genera a partir de eso (ver [Configurar systemd](#configurar-systemd)),
> no hay que editarlo a mano. Hoy producción corre como el usuario `purgito` en
> `/home/purgito/purgito-bot`.

```bash
git clone https://github.com/Purgito/purgito-bot.git ~/purgito-bot
cd ~/purgito-bot

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Confirmar que copió un ARCHIVO, no un directorio (un `mkdir .env`
# accidental ya pasó una vez y el bot falla al arrancar con un error de
# parseo confuso):
test -f .env && echo "OK: .env es un archivo" || echo "MAL: revisar .env"

nano .env
```

### Configurar systemd

El unit real se **genera** a partir de la plantilla del repo,
[`deploy/bot-purg.service.template`](deploy/bot-purg.service.template) —
esa plantilla tiene placeholders (`{{DEPLOY_USER}}`, `{{DEPLOY_PATH}}`), no
sirve copiada tal cual. Generarla con
[`deploy/render_service.sh`](deploy/render_service.sh):

```bash
deploy/render_service.sh <usuario> </ruta/al/checkout> > /tmp/bot-purg.service
# ejemplo (producción hoy):
#   deploy/render_service.sh purgito /home/purgito/purgito-bot > /tmp/bot-purg.service

cat /tmp/bot-purg.service   # revisar antes de copiar -- ¿dice lo que esperas?
sudo cp /tmp/bot-purg.service /etc/systemd/system/bot-purg.service
```

El bot corre como un usuario normal (`purgito`), no como un usuario de sistema
dedicado: no hace falta crear uno. El aislamiento viene del endurecimiento del
propio unit (`NoNewPrivileges`, `ProtectSystem=full`, `CapabilityBoundingSet`
vacío, etc.; ver [Seguridad del servidor](#seguridad-del-servidor)).

Claves del unit:
- `Restart=on-failure` + `RestartSec=15` — reinicio automático si el proceso muere, con espera entre intentos para no entrar en loops agresivos.
- `StartLimitIntervalSec=0` — systemd nunca deja de reintentar, aunque el problema persista (una caída de red larga no deja el bot muerto de forma permanente).
- `After=network-online.target` — no arranca antes de tener red.
- Sandboxing (`ProtectHome`, `ReadOnlyPaths`, `ReadWritePaths`,
  `ProtectSystem=strict`) queda **comentado por default** en la plantilla:
  esta combinación tiró `status=203/EXEC` en systemd real sobre Ubuntu
  26.04 durante la migración de septiembre, con el mismo binario andando perfecto
  corrido a mano. La causa exacta de la interacción no se identificó — ver
  la nota completa dentro de `deploy/bot-purg.service.template` antes de
  descomentarlas en un servidor nuevo.

```bash
sudo systemctl daemon-reload
sudo systemctl enable bot-purg
sudo systemctl start bot-purg
sudo systemctl status bot-purg
```

Ver logs:

```bash
journalctl -u bot-purg -f
```

### Configurar nginx

> ⚠️ **La config de nginx NO está versionada en este repo.** El archivo real y
> autoritativo vive solo en el servidor, en `/etc/nginx/conf.d/purgito.conf`.
> Lo de abajo describe su estructura para poder reconstruirla, pero ante
> cualquier duda manda el archivo del servidor, no esta guía.

Oracle Linux **y** Ubuntu/Debian cargan por default todo lo que esté en
`/etc/nginx/conf.d/*.conf` (confirmado en ambas distros) — no hace falta
`sites-available`/`sites-enabled` ni `ln -s` en ninguna de las dos.

```bash
sudo nano /etc/nginx/conf.d/purgito.conf
```

Ese archivo contiene **dos server blocks**:

| Server block | Qué hace |
|---|---|
| `gifs.purg4t0ry.com` | Proxy a `127.0.0.1:8080` (dominio heredado de la galería) |
| `purgito.app` + `www.purgito.app` | **Todo el sitio**: estático desde `/var/www/purgito-landing` + proxy por ruta a la app |

> `panel.purg4t0ry.com` **ya no existe** — el dashboard vive dentro de
> `purgito.app` desde que se retiró ese subdominio (ver sección de
> Cloudflare más abajo, que ya tenía esto bien). Si estás reconstruyendo la
> config desde cero y ves un server block para `panel.purg4t0ry.com` en un
> backup viejo, no lo copies.

El heredado es el patrón simple de proxy a la app aiohttp:

```nginx
server {
    listen 80;
    server_name gifs.purg4t0ry.com;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        # $remote_addr, no $proxy_add_x_forwarded_for: nginx es el único
        # proxy delante de la app, así que no hay nada legítimo que
        # "agregar" a una cadena existente. $proxy_add_x_forwarded_for
        # anexa $remote_addr a cualquier X-Forwarded-For que ya venga en
        # el request — si el cliente manda uno propio, su valor queda
        # primero en la lista, y _client_ip() en webapi.py lee el primer
        # valor de la lista como IP real. Eso permite spoofearla.
        proxy_set_header X-Forwarded-For $remote_addr;
    }
}
```

El de `purgito.app` es el importante: **no hay más subdominio `panel.`**. El
mismo host sirve la landing estática desde disco y proxea a la app las rutas
que la app realmente registra en `webapi.py` (`/auth/*`, `/api/*`,
`/webhooks/polar`, `/health`). Todo lo demás es HTML estático, con `try_files`
por prefijo de idioma para que `/es/terminos` resuelva a
`es/terminos/index.html` y `/es/` caiga en el `index.html` de la raíz.

El **dashboard también es estático**: `/es/perfil`, `/es/perfil/conexiones` y
`/es/perfil/facturacion` son carpetas reales y las cubre el `try_files` de
idioma. La única excepción es `/es/dashboard/<id>`, que necesita su propio
`location` (está más abajo, marcado como obligatorio) porque el id del
servidor no existe como carpeta.

```nginx
server {
    listen 80;
    listen [::]:80;
    server_name purgito.app www.purgito.app;
    root /var/www/purgito-landing;
    index index.html;

    # ── Authenticated Origin Pulls (desactivado) ───────────────────
    # Exige que solo Cloudflare pueda hablarle a este origin (mTLS): sin
    # esto, cualquiera que descubra la IP del servidor puede saltarse
    # Cloudflare (y su WAF/cache) y pegarle directo a nginx. Requiere:
    #   1. Activar "Authenticated Origin Pulls" en Cloudflare (SSL/TLS →
    #      Origin Server) y bajar su CA pull certificate desde ahí.
    #   2. Este server block necesita terminar TLS (listen 443 ssl con
    #      ssl_certificate/ssl_certificate_key — hoy Cloudflare habla HTTP
    #      plano con el origin, ver sección Cloudflare más abajo) antes de
    #      que esto tenga efecto: la verificación de cliente pasa durante
    #      el handshake TLS, no sirve sobre el listener 80.
    # ssl_client_certificate /etc/nginx/certs/cloudflare-origin-pull-ca.pem;
    # ssl_verify_client on;
    #
    # No es solo WAF/cache: _client_ip() en webapi.py (la clave de bucket de
    # TODOS los rate limit por IP de la app) prioriza el header
    # CF-Connecting-IP, y este server block lo deja pasar sin tocarlo. Sin
    # AOP, cualquiera que le hable directo a nginx manda el
    # CF-Connecting-IP que quiera y se salta CADA rate limit de la app (login,
    # embeds/send, triggers, checkout de premium, todos) --
    # X-Forwarded-For no sirve de red de respaldo acá: con
    # $remote_addr en vez de $proxy_add_x_forwarded_for (ver más abajo), lo
    # único que llega en X-Forwarded-For para tráfico legítimo es la IP de
    # borde de Cloudflare, compartida por miles de visitantes.
    #
    # Si activar AOP completo (con el cambio de TLS que pide) no es viable
    # todavía, un allowlist de IPs de Cloudflare en nginx alcanza para lo
    # mismo sin tocar TLS: bajar https://www.cloudflare.com/ips/ y agregar
    # un `allow <rango>;` por línea + `deny all;` al final de este server
    # block (o el equivalente vía firewall del servidor). Más simple que AOP,
    # mismo resultado: nada que no venga de Cloudflare llega a nginx.

    # ── Cabeceras de seguridad, para todo lo que sirve este server ──
    # (estático y proxeado). CSP queda afuera a propósito: la API ya pone
    # la suya por request en webapi.py (_security_headers_middleware,
    # restrictiva: default-src 'none') y la landing la suya en el <head>
    # generado (build_docs.py, permite fuentes/tenor/imágenes externas).
    # Sumar una tercera acá, a nivel server, se combinaría con esas dos —
    # el navegador aplica todas las CSP presentes a la vez— y la más
    # estricta rompería la landing en vez de sumar seguridad.
    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options DENY always;
    add_header Referrer-Policy strict-origin-when-cross-origin always;
    # Sin esto, nginx manda "Server: nginx/1.x.x" -- la versión exacta ayuda
    # a buscar CVEs puntuales y no le sirve a nadie real. server_tokens
    # también vale en http{} para cubrir los dos server blocks heredados de
    # más arriba de una sola vez, si se prefiere no repetirlo acá.
    server_tokens off;

    # ── Compresión + cache de estáticos ────────────────────────────
    # Sin esto, dash.js (232 KB) + dash.css (168 KB) + el resto de los
    # módulos de landing/js/ viajan sin comprimir en cada visita al
    # dashboard. Cloudflare comprime en el borde por default cuando el
    # origin no manda ya Content-Encoding, pero no conviene depender solo de
    # eso para el origin. gzip alcanza acá sin sumar el módulo de brotli (no
    # viene compilado en el nginx de los paquetes de Oracle Linux/Ubuntu por
    # default). gzip_proxied any además de lo estático cubre las respuestas
    # JSON de /api/ (proxy_pass): sin esto nginx NO comprime lo que viene de
    # un proxy salvo que se pida explícito.
    gzip on;
    gzip_vary on;
    gzip_proxied any;
    gzip_comp_level 6;
    gzip_min_length 512;
    gzip_types text/css text/javascript application/javascript application/json image/svg+xml;

    # Todo lo que sale con ?v=<hash> (style.css, dash.css, script.js y cada
    # módulo de landing/js/, ver import_map()/stamp() en build_docs.py) es
    # contenido inmutable por diseño: si el archivo cambia, el hash cambia y
    # la URL con él. Cachear un año en el navegador (y que Cloudflare cachee
    # más que su default de 4 h para .js) es seguro porque nada en el sitio
    # pide estos paths SIN el ?v= -- la única forma de ver una versión vieja
    # sería tipear la URL pelada a mano, y el peor caso ahí es CSS/JS viejo,
    # no un dato incorrecto. Va ANTES del location ~ ^/(es|en|ru|ja|de)/ de
    # más abajo: nginx evalúa los location por regex en el orden del archivo
    # y usa el primero que matchee (mismo motivo que el location del
    # dashboard, ver su comentario un poco más abajo).
    location ~* \.(?:css|m?js|png|jpe?g|webp|svg|gif|ico|woff2?)$ {
        # add_header NO hereda del server{} de arriba apenas este location
        # define el suyo propio (así es nginx) -- se repiten acá para no
        # perder las cabeceras de seguridad justo en los estáticos.
        add_header X-Content-Type-Options nosniff always;
        add_header X-Frame-Options DENY always;
        add_header Referrer-Policy strict-origin-when-cross-origin always;
        add_header Cache-Control "public, max-age=31536000, immutable" always;
        try_files $uri =404;
    }

    # ── Dinámico: proxy a la app (rutas registradas en webapi.py) ──
    location /auth/     { proxy_pass http://127.0.0.1:8080; include /etc/nginx/purgito_proxy.conf; }
    # client_max_body_size: nginx corta en 1 MB por defecto, y el dashboard sube
    # imágenes de hasta MAX_EMBED_IMAGE_UPLOAD_BYTES (8 MB) y archivos de Layout V2
    # de hasta MAX_LAYOUT_FILE_UPLOAD_BYTES (10 MB), ver limits.env. Sin esto esas
    # subidas dan un 413 de nginx (HTML) antes de llegar a la app. Un poco por
    # encima del tope más grande; la app aplica el suyo y responde con JSON.
    location /api/      { client_max_body_size 11m; proxy_pass http://127.0.0.1:8080; include /etc/nginx/purgito_proxy.conf; }
    location /webhooks/ { proxy_pass http://127.0.0.1:8080; include /etc/nginx/purgito_proxy.conf; }
    location = /health  { proxy_pass http://127.0.0.1:8080; include /etc/nginx/purgito_proxy.conf; }

    # ── Estático ────────────────────────────────────────────────────
    # ⚠️ OBLIGATORIO para el dashboard: /<lang>/dashboard/<id-del-servidor> es
    # la única ruta del sitio con un segmento dinámico, y ese id no existe
    # como carpeta en disco. Sin este location cae en el try_files de abajo y
    # sirve la homepage. El id lo lee el JS del path (landing/js/core/config.js).
    # Location por regex (no `^~`): nginx evalúa los location por regex en el
    # orden en que aparecen en el archivo y usa el PRIMERO que matchee — este
    # tiene que seguir apareciendo antes que el regex de idiomas de abajo.
    # Generalizado a los 5 códigos (no solo /es/) para que un idioma nuevo con
    # dashboard propio (landing/<lang>/dashboard/) no rompa en silencio: antes
    # esto estaba fijo a /es/dashboard/ y cualquier otro idioma caía en el
    # try_files genérico de abajo, que sirve la homepage en vez del dashboard
    # porque el id tampoco existe como carpeta ahí.
    location ~ ^/(es|en|ru|ja|de)/dashboard(/.*)?$ {
        try_files $uri $uri/ /$1/dashboard/index.html;
    }

    # ⚠️ OBLIGATORIO: /es/ pelado (sin nada después) es un caso especial.
    # landing/es/ SÍ existe como directorio real (tiene subcarpetas de
    # contenido: terminos/, guia/, etc.) pero NO tiene su propio index.html
    # -- la home en español vive en la raíz (index.html). Con try_files
    # normal ($uri $uri/ $uri/index.html /index.html, el de más abajo),
    # nginx encuentra que /es/ ES un directorio real, intenta servirlo como
    # tal (busca index.html adentro), no lo encuentra, y devuelve 403 ahí
    # mismo -- NUNCA llega a probar el fallback /index.html, porque
    # try_files corta apenas $uri/ resuelve a un directorio existente sin
    # index, no sigue a los parámetros siguientes en ese caso.
    #
    # El fix NO es un redirect (`return 301 /;` o similar): el JS de
    # index.html detecta el idioma del navegador y redirige de / a /es/ (o
    # /en/) apenas carga -- un redirect acá crea un loop infinito entre / y
    # /es/. Servir la home en español directo, sin mover la URL:
    location = /es/ {
        try_files /index.html =404;
    }
    # /en/ sí tiene hoy su propio landing/en/index.html (existe como
    # archivo real), así que en teoría el try_files genérico de abajo ya lo
    # resuelve solo -- este location se agrega igual, por las dudas: si el
    # día de mañana ese archivo deja de generarse o de commitearse, la
    # regresión sería el mismo 403 silencioso que /es/, y sin este location
    # explícito nadie lo notaría hasta que un usuario reporte el link roto.
    location = /en/ {
        try_files /index.en.html =404;
    }

    # Las páginas legales y las del perfil son directorios reales
    # (es/terminos/index.html, es/perfil/facturacion/index.html).
    # El prefijo de idioma suelto (/es/, /en/) ya está cubierto arriba;
    # esto es para el resto de rutas de un solo nivel (/es/terminos, etc.)
    # y para ru/ja/de si algún día tienen contenido propio.
    #
    # Decisión registrada (roadmap, sección i18n): mantener la
    # generalización a 5 idiomas en vez de acotarla a es/en. No cuesta nada
    # en runtime -- ru/ja/de sin contenido caen en el try_files genérico de
    # abajo, sirven la homepage, listo -- y sacarla reintroduciría el bug
    # concreto que motivó generalizar esto (ver el dashboard(/.*)?$ de
    # arriba): un idioma nuevo con contenido propio rompería en silencio
    # hasta que alguien se acuerde de tocar nginx.
    location ~ ^/(es|en|ru|ja|de)/ {
        try_files $uri $uri/ $uri/index.html /index.html;
    }

    location / {
        try_files $uri $uri/ /index.html;
    }
}
```

Donde `/etc/nginx/purgito_proxy.conf` son las tres cabeceras de siempre, en un
solo archivo en vez de repetirlas en cada `location`:

```nginx
proxy_set_header Host $host;
proxy_set_header X-Real-IP $remote_addr;
# $remote_addr y no $proxy_add_x_forwarded_for -- mismo motivo que en el
# server block heredado de más arriba: nginx es el único proxy delante de
# la app, y anexar a un X-Forwarded-For que ya trae el cliente permite
# spoofear _client_ip() en webapi.py (que lee el primer valor de la lista).
proxy_set_header X-Forwarded-For $remote_addr;
```

Aplicar cambios:

```bash
sudo nginx -t
sudo systemctl reload nginx
```

> ⚠️ **Ubuntu/Debian:** si `/var/www/purgito-landing` es un symlink que
> apunta dentro del `$HOME` del usuario del deploy (patrón actual, ver
> "Dos puntos que ya estaban sin verificar" más abajo), nginx puede devolver
> **500** al servir la landing aunque el symlink y los archivos estén bien.
> Causa: `/home/<usuario>` viene con permisos `750` (`drwxr-x---`) por
> default en Ubuntu/Debian, lo que bloquea a `www-data` (el usuario de
> nginx) de siquiera atravesar ese directorio para llegar al symlink. Esto
> **no pasa en Oracle Linux** -- ahí SELinux + contextos de archivo manejan
> el acceso de otra forma. Fix:
> ```bash
> chmod o+x /home/<usuario>
> chmod -R o+rX /home/<usuario>/purgito-bot/landing
> ```
> `o+x` en el home alcanza para que nginx pueda *atravesarlo* sin poder
> *listarlo* (no expone el resto de archivos del usuario); el `-R o+rX`
> sobre `landing/` es lo que de verdad habilita leer y servir los archivos.

### Cloudflare (DNS + SSL)

1. DNS → Add record tipo `A` por cada host (`purgito.app`, `www`, y los
   `*.purg4t0ry.com` heredados), valor = IP del servidor, proxy ✅ (naranja).
   `panel.purgito.app` ya no se usa: no le hace falta registro.
2. Cloudflare maneja el SSL automáticamente. No necesitas certbot ni HTTPS en nginx.
3. SSL/TLS → Edge Certificates → activa **HSTS**. El panel maneja sesión con
   cookie (`Secure`, per Sección 1/9 de la auditoría), pero eso protege la
   cookie una vez que la conexión ya es HTTPS -- HSTS es lo que evita que el
   PRIMER request de una red hostil (wifi pública, router comprometido)
   viaje en HTTP plano antes de cualquier redirect (sslstrip clásico). Un
   toggle en Cloudflare, no requiere tocar nginx ni la app.

> **Cloudflare cachea la landing.** Si después de un deploy el sitio "no cambia",
> sospecha primero de la caché de Cloudflare (purge) antes de asumir que el
> código está mal.

---

## 8. Actualizar en producción

**El deploy es manual: no hay CI/CD.** `.github/workflows/ci.yml` revisa cada
PR y cada push a `main` (lint con `ruff`, tests con cobertura mínima, `pip-audit`,
shellcheck y self-check de `deploy/*.sh`, tests de JS de la landing y escaneo de
secretos con gitleaks) y `codeql.yml` hace análisis estático, pero **nada
despliega**: un `main` verde todavía hay que hacerlo `git pull` en el servidor.

> Después de un deploy en un servidor nuevo (o de cualquier cambio a
> systemd/nginx), correr [`deploy/preflight_check.sh`](deploy/preflight_check.sh)
> antes de darlo por terminado -- chequea `.env`, dependencias del sistema,
> el estado del servicio y que nginx responda bien, todo de una vez.

```bash
ssh <usuario>@<servidor>
cd <ruta-del-checkout>             # hoy: /home/purgito/purgito-bot
git pull
source .venv/bin/activate
pip install -r requirements.txt   # solo si requirements.txt cambió
sudo systemctl restart bot-purg
sudo systemctl status bot-purg
```

> Si `.env.example` tiene variables nuevas, añádelas manualmente a tu `.env` antes de reiniciar.
> **Observabilidad:** tras reiniciar, `curl -s http://127.0.0.1:8080/health/ready`
> debe dar `{"ready": true}` y `python3 deploy/runbooks/purgito_runbooks.py diagnose_purgito`
> resume el estado. El collector (`deploy/vector/vector.toml`) **no** forma parte del
> deploy base: instalarlo requiere elegir un destino externo (ver
> `docs/OBSERVABILITY.md` § Vector). `/health/ready` no está en el nginx de
> arriba; publicarlo es opcional (solo para un monitor externo de PostgreSQL).
> Verifica `<usuario>` y `<ruta-del-checkout>` contra el servidor real
> (`whoami`, `pwd`): cambiaron en cada migración y van a volver a cambiar.

### Releases de la landing (nginx NO sirve el árbol de trabajo)

`root /var/www/purgito/current;` es un symlink a `/var/www/purgito/releases/<UTC>-<sha>/`. Publicar:
`sudo deploy/publish_landing.sh publish --ref HEAD --yes` (solo lo commiteado; comprueba antes
`build_docs.py --check`; excluye `build_docs.py`, los `.mjs`, `pages/` y notas de diseño, que hasta ahora eran
públicos). Deshacer: `sudo deploy/publish_landing.sh rollback --yes`. Se conservan 5 releases. Self-check sin
root ni nginx: `bash deploy/publish_landing_test.sh`. Migración desde el árbol servido: `docs/DESPLIEGUE_PRIVACIDAD.md` § A.

### Logs de nginx sin query string ni Referer

El `access_log` por defecto (`combined`) guarda la petición completa y el callback OAuth llega como
`/auth/callback?code=…&state=…`: el código de autorización quedaría 14 días en `/var/log/nginx/access.log`.
`deploy/nginx-logging.conf` define el formato `purgito` (ruta sin parámetros, sin Referer; comprobado con
un nginx de prueba en un puerto alto):

```bash
sudo install -m 0644 deploy/nginx-logging.conf /etc/nginx/purgito-logging.conf
# en /etc/nginx/nginx.conf, dentro de http {} y ANTES del access_log:
#   include /etc/nginx/purgito-logging.conf;
#   access_log /var/log/nginx/access.log purgito;
sudo nginx -t && sudo systemctl reload nginx
```

Lo ya escrito no se reescribe solo: los `access.log*` anteriores conservan sus query strings hasta que `logrotate`
los elimine (`rotate 14`, ~15 días). Para quitarlos antes hay que borrar o rotar esos archivos a mano
(decisión del titular). Después de recargar, `sudo grep -c -E '[?&]code=' /var/log/nginx/access.log` debe dar 0.
El bot filtra además la query string de su propio access log (`QueryStringFilter`) y todos sus logs
(`bot.log`, `events.jsonl`, `security.jsonl`) se conservan `LOG_RETENTION_DAYS` días (30 por defecto).

### Desplegar un cambio de infraestructura (systemd, nginx-adjacente)

Un cambio a `deploy/bot-purg.service.template` (o a cualquier archivo que se
copia a mano fuera del checkout, como la config de nginx) **no existe en el
servidor hasta que se pushea y se hace `git pull` ahí.** Ya pasó (2026-08-12):
un fix quedó commiteado solo en local, y al reinstalar el servicio se copió el
unit viejo con rutas inexistentes; el bot quedó en crash-loop
(`status=203/EXEC`) hasta que se parcheó a mano.

1. `git diff` del archivo que vas a desplegar: confirma que es el cambio que crees.
2. Commitea y pushea.
3. En el servidor: `git pull` y **confirma con `cat`** que el archivo que bajó
   es el esperado.
4. Genera el unit y cópialo:
   ```bash
   deploy/render_service.sh <usuario> <ruta> | sudo tee /etc/systemd/system/bot-purg.service
   sudo systemctl daemon-reload
   sudo systemctl restart bot-purg
   ```
5. **No cortes la sesión SSH todavía**: mira que arranque (`journalctl -u bot-purg -f`).
   Si no levanta, repite 4 con la versión anterior del template
   (`git show HEAD~1:deploy/bot-purg.service.template`).

### Migraciones de datos por servidor

Además del esquema (`src/schema_pg.sql`, que se aplica en cada arranque), hay
migraciones que necesitan la API de Discord y corren **desde el bot, una vez por
servidor**, en el `on_ready` del cog correspondiente (`applied_migrations`). Son
automáticas: no hay comando que ejecutar. La única vigente es `corpus_allowlist_v1`
(rellena `corpus_allowed_channels` con los canales de texto de cada servidor menos
los ignorados). Está aplicada en todos los servidores existentes y no pisa lo que
un admin ajuste después; si el log del primer arranque tras un restore muestra que
falló para algún servidor, hay que configurar los canales a mano en
`/es/dashboard/<id>/chat` → Corpus.

### Buckets de R2 (estado actual)

Las imágenes, los GIFs y los backups tienen cada uno su bucket (ver
[Cloudflare R2](#cloudflare-r2-imágenes-gifs-y-backups)). La migración desde el
bucket único anterior terminó el 2026-10-02: el bucket viejo (`purgatory-gifs`) se
eliminó junto con su credencial y **no se migró contenido histórico** (los objetos
viejos ya no existían). Ese mismo día se limpiaron de la base las referencias al
host viejo: 596 GIFs sin archivo recuperable, 510 filas de GIFs de Tenor/Giphy que
conservan su URL pero perdieron la copia en R2, 1064 filas de `gif_objects` sin
objeto, 46 registros de imágenes de embeds y las URLs de avatar/banner de
`guild_bot_style`. Queda **una** plantilla de embed (`embed_templates`, contenido de
un admin con una galería de imágenes) con URLs del host viejo, a propósito: el admin
tiene que volver a subir las imágenes.

`src/r2.py` todavía acepta `R2_BUCKET_NAME`/`R2_PUBLIC_URL` como fallback heredado;
en producción están vacías. `scripts/migrate_r2_buckets.py` queda solo como
referencia de cómo se hizo.

### Bucket temporal de `dl` (Premium)

Opcional. Sin él, Premium descarga solo hasta el límite de subida de Discord.

1. En Cloudflare R2, crea un bucket propio (p. ej. `purgito-temp`) y dale acceso público con un dominio propio.
2. Añade el bucket al alcance del token de `R2_ACCESS_KEY_ID`.
3. Agrega una regla de ciclo de vida que borre los objetos a 1 día. Es el respaldo: el bot ya borra cada hora lo que tenga más de 24 h, pero solo mientras está corriendo.
4. En `.env`: `R2_TEMP_BUCKET` y `R2_TEMP_PUBLIC_URL`, y reinicia el bot.

### Deduplicar GIFs casi-duplicados (dedup perceptual)

`scripts/backfill_gif_phashes.py` complementa al de arriba: ese deduplica por
content_hash exacto (mismos bytes); este detecta el mismo meme reposteado con
distinta compresión/recorte (bytes distintos, mismo dHash perceptual) y
fusiona esos objetos en uno solo. Se corre a mano después del deploy que trae
esta feature, y de ahí en adelante cada vez que se quiera reprocesar el bucket.

```bash
sudo systemctl stop bot-purg          # evita subidas en paralelo
cd <ruta-del-checkout> && source .venv/bin/activate
pip install -r requirements.txt       # trae imagehash

python scripts/backfill_gif_phashes.py           # backfill de phashes + reporte de clusters, sin fusionar
```

Revisar a ojo el reporte de clusters antes de fusionar nada: `GIF_PHASH_MAX_DISTANCE`
(limits.env, default 4) es la distancia por frame muestreado, pero no es el único
criterio — dos objetos también tienen que coincidir en cantidad de frames,
aspect ratio y duración total (ver r2.GifFingerprint) antes de calificar como
el mismo meme. Aun así puede necesitar ajuste — un umbral mal calibrado
fusiona memes que en realidad son distintos. Si algún cluster no convence,
subir o bajar el valor en limits.env, hacer `git commit`, y volver a correr
el dry-run hasta que el reporte se vea bien. El reporte marca aparte los
pares unidos solo por transitividad (no calificaron entre sí, los unió un
tercer objeto puente) — con incompatibles > 0 conviene mirar ese cluster con
más cuidado antes de fusionar.

```bash
python scripts/backfill_gif_phashes.py --apply   # recién ahora fusiona

sudo systemctl start bot-purg
```

El backfill de fingerprints (llenar frame_count/width/height/duration_ms/phashes
de `gif_objects`) se escribe siempre, tenga o no `--apply` el resto — es
aditivo, no borra ni fusiona nada. Es idempotente: en la segunda corrida los
objetos ya tienen fingerprint y los clusters ya fusionados no vuelven a
aparecer.

### Auditar GIFs cuyo contenido quedó compartido entre servidores

Antes del fix que introdujo `r2.GifFingerprint` (comparar cantidad de
frames, aspect ratio y duración además del dHash, y solo del propio
candidato — nunca cruzando servidores a ciegas con un único hash laxo), un
falso positivo del matching perceptual podía dejar a un servidor sirviendo
el GIF que en realidad había subido otro. `scripts/audit_cross_guild_gifs.py`
detecta los `content_hash` de `gif_objects` referenciados por más de un
`guild_id` en `corpus_gifs`:

```bash
python scripts/audit_cross_guild_gifs.py                      # reporta todos los casos
python scripts/audit_cross_guild_gifs.py --content-hash HASH  # detalle de uno solo
```

Importante: el reporte no distingue contaminación de dedup exacto legítimo
(dos servidores reposteando de buena fe el mismo archivo byte a byte es el
comportamiento normal de `gif_objects`) — revisar cada caso a mano, con los
logs del bot como señal más fuerte (buscar `"GIF casi-duplicado detectado"`
en los logs de antes del fix; un `content_hash` que aparece ahí sí pasó por
matching perceptual). Recién con eso confirmado:

```bash
python scripts/audit_cross_guild_gifs.py --apply --content-hash HASH --keep-guild ID
```

Borra las filas de `corpus_gifs` de ese `content_hash` en todo servidor que
no sea `--keep-guild`, uno a la vez — nunca un barrido masivo. No hay forma
de recuperar el GIF que un servidor afectado quiso guardar originalmente
(nunca llegó a subirse a R2, y el link de Discord ya expiró): lo único que
hace es dejar de servirle contenido ajeno. Ese servidor vuelve a tener su
propio GIF recién cuando alguien lo vuelva a postear.

Nunca toca objetos referenciados por `corpus_images` (las imágenes del pool
heredado también pueden ser `.gif`), ni los huérfanos, que solo informa.

### Backups de PostgreSQL

Guía completa (instalar, migrar, backups cifrados, restaurar, lápidas, rollback)
en [`docs/POSTGRES.md`](docs/POSTGRES.md). Resumen operativo:

- [`deploy/backup_db.sh`](deploy/backup_db.sh) corre por cron: `pg_dump -Fc`,
  verifica con `pg_restore --list`, **cifra con age** (`BACKUP_AGE_RECIPIENTS`, solo
  la clave pública; la privada vive fuera del servidor), sube el `.dump.age` a
  `R2_BACKUP_BUCKET` (bucket **privado**, sin URL pública) bajo el prefijo `gen2/`
  (`R2_BACKUP_PREFIX`; lo que hay en la raíz del bucket es la generación 1 y no se toca),
  con su **propio token** (`R2_BACKUP_ACCESS_KEY_ID`/`R2_BACKUP_SECRET_ACCESS_KEY`), y poda
  por separado:
  **disco: las 2 más recientes** (`KEEP_LAST=2`); **R2: 7 diarios + 2 semanales, nada de
  14 días o más** (`R2_KEEP_DAILY`, `R2_KEEP_WEEKLY`, `BACKUP_MAX_AGE_DAYS`). Con bucket y
  sin destinatarios no hace backup: no sube nada en claro. Si la subida falla, la corrida
  termina con error, no poda nada y avisa a `BACKUP_ALERT_WEBHOOK` si está definido.
  Lee `DATABASE_URL`, `R2_BACKUP_BUCKET` y `BACKUP_AGE_RECIPIENTS` del `.env` del repo
  (cron no lo carga).
- Cron **diario** (03:17 UTC): `17 3 * * * /ruta/purgito-bot/deploy/backup_db.sh >> ~/purgito-bot-backups/backup.log 2>&1`
- Registro de eliminaciones fuera de la base (cron horario, `deploy/export_ledger.sh`): ver `docs/POSTGRES.md` § Registro de eliminaciones.
- Los backups llevan el corpus y tokens de webhook: `.dump.age` 0600 en
  `~/purgito-bot-backups/` (0700).
- Retención de R2: la aplica `r2_backup.py prune-gfs --apply` desde el propio script (el
  token no puede tocar lifecycle rules). Reglas opcionales del dashboard compatibles
  con la política: lifecycle de 14 días y Bucket Lock de 6 días como máximo (detalle en
  `docs/POSTGRES.md` § Retención en R2).
- Ver/bajar de R2: `python scripts/r2_backup.py list` y
  `python scripts/r2_backup.py download latest --dest ~/restore`.
- Prueba de restauración (sin tocar la base activa):
  `AGE_IDENTITY=<clave-privada> deploy/restore_check.sh [r2:latest]` (necesita la base
  `<base>_restorecheck`, ver `docs/POSTGRES.md`). `bash deploy/backup_db_test.sh`
  autoprueba los scripts (requiere `TEST_DATABASE_URL` y `age`).
- Restaurar: ver `docs/POSTGRES.md` § Restaurar. **Siempre** termina con
  `scripts/reapply_deletions.py --ledger - --apply < registro.jsonl` antes de arrancar el bot.

**Estado del cron (2026-10-02): PENDIENTE DE VERIFICACIÓN — primer disparo automático.**
Los backups existentes se lanzaron a mano; el primer disparo del cron es el domingo
2026-10-04 03:17 UTC. Se comprobó que `pg_dump`, `pg_restore`, `age` y el intérprete
del venv se resuelven con el `PATH` mínimo de cron y que `~/purgito-bot-backups`
(0700) y `backup.log` (0600) tienen los permisos correctos. Para darlo por
verificado, después de esa hora: una línea nueva `BACKUP COMPLETE` con fecha del
domingo en `~/purgito-bot-backups/backup.log` y un `purgito-<fecha>.dump.age` nuevo
en `python scripts/r2_backup.py list`.

La copia local vive en el mismo disco que la instancia: lo que protege de
perder el servidor es la copia del bucket de backups.

### Seguridad del servidor

Estado verificado el 2026-10-02. `deploy/security_check.sh` lo comprueba (solo lectura,
código 1 si algo está mal); corre después de cualquier cambio de red o de permisos.

| Capa | Estado | Cómo |
|---|---|---|
| Exposición | Solo SSH (22) y nginx (80) escuchan en todas las interfaces. PostgreSQL (5432) y la API (8080) solo en 127.0.0.1. HTTPS lo termina Cloudflare y llega por `cloudflared` (túnel saliente) a nginx por loopback: el origen no necesita 80/443 públicos. | `ss -lntup` |
| Firewall | UFW activo: todo lo entrante cerrado salvo `tailscale0`, SSH desde la red privada del proveedor y UDP 41641 (Tailscale). | `deploy/harden_firewall.sh <subred_privada>` o `PURGITO_PRIVATE_SUBNET` (con auto-reversión a 15 min; ver el script) |
| SSH | Solo por clave: `passwordauthentication no`, `kbdinteractiveauthentication no`, `pubkeyauthentication yes`. Se entra por Tailscale. | `sshd -T` |
| PostgreSQL | localhost, `pg_hba` solo `purgito_app` por scram, sin replicación, `idle_in_transaction_session_timeout=5min`, log de queries lentas sin parámetros. | `deploy/harden_postgres.sh` |
| systemd | `bot-purg`: NoNewPrivileges, PrivateTmp, PrivateDevices, ProtectSystem=full, ProtectProc, ProtectKernel*, ProtectControlGroups, RestrictAddressFamilies, RestrictNamespaces, CapabilityBoundingSet vacío, UMask=0077. Exposición `systemd-analyze security`: 3.1. | `deploy/bot-purg.service.template` |
| Secretos | `.env` 0600; ningún secreto en git ni en su historial (comprobado por valor contra el `.env`); no hay secretos en el historial del shell ni en los logs. La clave privada de age no está en el servidor (se retiró el 2026-10-02 tras verificar un restore con la clave externa). La copia antigua `~/.env.bak-pre-postgres` se destruyó con `shred` el 2026-10-02 (ext4 con journal: `shred` es de mejor esfuerzo). | `security_check.sh` |
| Permisos | `~/purgito-bot-backups` 0700 y archivos 0600; `data/` 0750; `/home/purgito` 0751 (nginx sirve `landing/` desde ahí y necesita atravesarlo). | `stat` |

**Cifrado en reposo del disco: NO.** `/dev/vda1` es ext4 plano (sin dm-crypt/LUKS) en
una VM KVM/QEMU. No se puede cifrar el volumen raíz en caliente (`cryptsetup`
sobre `/` exige reinstalar o reconstruir el volumen), así que no se intentó. Mientras
tanto: los backups van cifrados con age antes de salir del servidor y de quedar en
disco, los secretos no están en la base, y la base solo es accesible desde la propia
máquina. Lo que sigue sin protegerse en reposo: la base viva (`/var/lib/postgresql`)
y `.env`, para alguien con acceso al disco o a un snapshot del proveedor.

Plan de migración a un volumen cifrado (cuando haya una ventana):

1. Averigua qué ofrece el proveedor: cifrado de volumen/root-disk al crear (lo más
   simple: crear una VM nueva con el disco cifrado por el proveedor) o ninguno.
2. Con cifrado del proveedor: crea la VM nueva con disco cifrado y sigue
   [`MIGRATION.md`](MIGRATION.md) (backup cifrado → restaurar → `reapply_deletions.py`
   → mover el túnel de cloudflared y el nodo de Tailscale). La VM vieja queda intacta
   como rollback hasta que la nueva lleve 7 días estable.
3. Sin cifrado del proveedor: instala la VM nueva con LUKS en el instalador de
   Ubuntu (la imagen cloud no lo trae), o un segundo volumen LUKS solo para
   `/var/lib/postgresql` y `~/purgito-bot-backups`. LUKS exige una passphrase en cada
   arranque (consola) o un mecanismo de desbloqueo remoto (Tang/dropbear-initramfs);
   una clave en el mismo disco anula el cifrado. Decide cuánto downtime en un reinicio
   es aceptable antes de elegirlo.
4. Rollback: apagar la VM nueva, volver a apuntar el túnel de cloudflared a la vieja y
   restaurar el último backup si hubo escrituras (las escrituras posteriores al corte
   solo están en la nueva).
5. Tamaño: ~3.9 MB/día de corpus (mediana de los últimos 10 días) + dumps de ~30 MB
   (×2 locales) + `pg_wal` hasta 1 GB: 8.6 GB alcanzan unos meses; para el volumen
   nuevo, 25–30 GB.

**Pendientes de seguridad del servidor: ninguno crítico.** Cerrados el 2026-10-02: la
clave privada de age salió del servidor (la clave externa descifra un backup real;
`security_check.sh` devuelve 0), SSH solo por clave, token de R2 antiguo revocado y
bucket `purgatory-gifs` eliminado. Abiertos y no críticos: el cifrado en reposo del
disco (arriba) y las URLs del bucket viejo que quedan en una plantilla de embed (ver § "Buckets de R2").

### Capacidad (disco y memoria)

Medido el 2026-10-02: VM de 2 vCPU y 1,9 GB de RAM (con 2 GB de swap, 285–600 MB
en uso), disco de 8,6 GB al 77 % (2,1 GB libres). La base pesa ~241 MB
(`user_corpus` 136 MB, `corpus_messages` 90 MB) y crece ~4 MB por día; los dos
dumps locales ocupan ~60 MB y `pg_wal` puede llegar a 1 GB.

- El 2026-10-15 se liberan ≈ 384 MB al retirar el rollback de SQLite (ver
  `docs/POSTGRES.md`).
- **Umbrales:** disco al 85 % (≈ 1,3 GB libres) = planificar; al 90 % = actuar ya
  (ampliar disco o mover a una VM mayor). Swap sostenido por encima de ~1 GB = revisar
  qué crece antes de ampliar RAM.
- **Recomendación futura (no hecha):** en la próxima migración de VM
  (p. ej. la del disco cifrado, ver § Seguridad del servidor) dimensionar 25–30 GB de
  disco y 4 GB de RAM. No hace falta tocar la infraestructura actual mientras se
  respeten los umbrales.

---

## 9. Troubleshooting

| Problema | Causa probable | Fix |
|---|---|---|
| Slash commands no aparecen | `GUILD_ID` no configurado o sin scope `applications.commands` | Poner `GUILD_ID` en `.env` y reiniciar, o esperar 1h si es global |
| GIFs de Discord CDN no se suben a R2 | Faltan `R2_ENDPOINT_URL`/credenciales, o `R2_GIFS_BUCKET`/`R2_GIFS_PUBLIC_URL` | Completarlas en `.env` y reiniciar; el log de arranque dice cuál falta |
| Las imágenes se guardan con su URL de Discord | Falta `R2_IMAGES_BUCKET` o `R2_IMAGES_PUBLIC_URL` | Completarlas en `.env` y reiniciar |
| `backup_db.sh` sale con error "NO subió a R2" | `R2_BACKUP_BUCKET` está definida pero la subida falló (token sin acceso al bucket de backups, bucket inexistente, sin red) | Leer el error de arriba; `python scripts/r2_backup.py list` prueba el acceso. El backup local se conserva y no se poda nada |
| `!dl` falla y en el log aparece "cobalt tampoco pudo bajar el video" | La instancia de cobalt está caída o sin actualizar, o `COBALT_API_URL` apunta a otro puerto/host | `docker ps` + `curl -s http://127.0.0.1:9000/`; `docker compose pull && docker compose up -d`. Si el motivo del log es HTTP 401/429, revisar `COBALT_API_KEY` / el rate limit de la instancia |
| La galería o el panel no cargan | nginx caído o DNS sin propagar | `systemctl status nginx` + verificar DNS |
| Dashboard da 404 al loguearse, o `/es/dashboard/*` no responde | Faltan `DISCORD_CLIENT_ID`/`DISCORD_CLIENT_SECRET`/`SESSION_SECRET` en `.env` -- el bot arranca igual, sin error visible | `journalctl -u bot-purg \| grep -i "Dashboard deshabilitado"` para confirmar; completar las tres variables (ver sección 4) y reiniciar |
| `.env` "no tiene efecto" / bot no arranca con error de parseo raro | `.env` es un directorio, no un archivo (`mkdir` accidental en vez de `cp`) | `test -f .env`; si falla, `rmdir .env && cp .env.example .env` |
| **[Oracle Linux]** nginx devuelve **502** en los hosts que proxean a `:8080` | SELinux (enforcing por defecto en Oracle Linux) bloquea que nginx abra conexiones de red | `sudo setsebool -P httpd_can_network_connect 1` |
| **[Oracle Linux]** nginx devuelve **403** solo en `purgito.app` | Contexto SELinux incorrecto en `/var/www/purgito-landing` | `sudo restorecon -Rv /var/www/purgito-landing` |
| **[Ubuntu/Debian]** nginx devuelve **500** al servir la landing (sin nada en el log de la app) | `/home/<usuario>` viene `750` por default -- bloquea a `www-data` de atravesar hacia el symlink de `/var/www/purgito-landing`. No aplica en Oracle Linux. | `chmod o+x /home/<usuario>` + `chmod -R o+rX /home/<usuario>/purgito-bot/landing` (ver [Configurar nginx](#configurar-nginx)) |
| `/es/` pelado da **403** (pero `/es/terminos` funciona bien) | Falta el `location = /es/` explícito -- el `try_files` genérico corta en 403 apenas `$uri/` resuelve a un directorio real sin `index.html` adentro | Agregar `location = /es/ { try_files /index.html =404; }` (ver [Configurar nginx](#configurar-nginx)); **nunca** un `return 301`, genera loop infinito con el redirect JS de `index.html` |
| El sitio no cambia después de un `git pull` + restart | Caché de Cloudflare, no el código | Purgear caché en Cloudflare y reintentar |
| El bot arranca pero no lee mensajes | `ENABLE_MESSAGE_CONTENT=false` o intent desactivado en el portal | Activar Message Content Intent en el Developer Portal |
| `ModuleNotFoundError` | venv no activado o `pip install` no corrió | `source .venv/bin/activate && pip install -r requirements.txt` |
| Bot se cae y no reinicia | `Restart=always` no está en el `.service` | Verificar el `.service` y `systemctl daemon-reload` |
| Servicio falla con `status=203/EXEC` aunque el binario anda bien a mano | `ProtectHome`/`ReadOnlyPaths`/`ReadWritePaths`/`ProtectSystem=strict` activados -- combinación no resuelta en systemd real (ver nota en `deploy/bot-purg.service.template`) | Comentar esas 4 directivas en el unit generado, `daemon-reload` + `restart` |

## Centro de Privacidad: entrada https://purgito.app/privacidad

nginx redirige `/privacidad` (sin idioma) al Centro según `Accept-Language`; las políticas siguen en `/es/privacidad` y `/en/privacy`.
Añadir dentro del `server` de purgito.app (antes de `location /`) y recargar nginx:

    location = /privacidad {
        if ($http_accept_language ~* "^en") { return 302 https://$host/en/perfil/privacidad/; }
        return 302 https://$host/es/perfil/privacidad/;
    }

Despliegue de la Fase 2 (orden): respaldo (`systemctl start purgito-backup`) → `git merge --ff-only` → reiniciar `bot-purg`
(crea `privacy_rights_requests` y `corpus_messages.author_id`) → `scripts/migrate_corpus_authors.py` (dry-run y luego `--apply`) →
reiniciar `bot-purg` otra vez para reconstruir las cachés de Markov → comprobar el Centro.
