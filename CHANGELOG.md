# Changelog

Todos los cambios notables de este proyecto se documentan acá.
Formato basado en [Keep a Changelog](https://keepachangelog.com/es/1.0.0/).

Este archivo es el registro **técnico** (infraestructura, esquema, seguridad,
dependencias) para quien desarrolla o despliega. Lo que le importa a quien administra
un servidor de Discord, en lenguaje simple, vive en `docs/NOVEDADES.md`
(`/es/novedades`); ver CLAUDE.md § "CHANGELOG vs NOVEDADES".

## [Unreleased]

### Added
- `src/inline_commands.py`: `dl`/`gif` en medio de un mensaje; `PurgitoBot.process_commands` pasa por ahí.
- Bucket R2 temporal opcional (`R2_TEMP_BUCKET`, `R2_TEMP_PUBLIC_URL`) para archivos de `dl` que superan el límite de Discord en servidores Premium; limpieza cada hora de lo que tenga más de 24 h.
- `limits.env`: `MAX_DL_VIDEO_BYTES_PREMIUM`, `MAX_GIF_SOURCE_VIDEO_BYTES_PREMIUM`, `MAX_GIF_SOURCE_IMAGE_BYTES_PREMIUM`.
- `i18n.context_locale`: los slash en MDs, grupos e instalaciones personales usan el idioma del cliente.

### Fixed
- La web y el bot veían estados Premium distintos: `load_extension` volvía a ejecutar `cogs.premium` y `webapi.py` se quedaba con la copia anterior, así que el panel no reconocía a los servidores Premium tras un reinicio y el webhook de Polar no llegaba al bot hasta reiniciarlo. El conjunto vive ahora en `src/premium_state.py`.
- `GET /api/server/{id}/learning` (panel «Aprendizaje» de la pestaña Estadísticas): solo agregados —
  total vs `MARKOV_MIN_CORPUS`, desglose por canal con estado, conteos diarios de 14 días separando
  aprendizaje orgánico (≤ 300 s desde la publicación según el snowflake) y carga de historial,
  expiraciones de los próximos 14 días y proyección solo si `projection.reliable`.
- `src/learning_stats.py`: cálculos puros (clasificación, proyección, fiabilidad) sin DB ni Discord.
- `db.learning_daily_counts()` y `db.learning_first_created_at()`: consultas agregadas sobre `corpus_messages`.
  Solo devuelven conteos; no leen contenido ni autores.
- Studio: vista **Comandos**, un explorador completo del uso real de cada comando (`!gif`, `!dl`, `/imitar`…): ranking con búsqueda, filtro por tipo, varios órdenes y cambio frente al período anterior, y ficha con historial por hora/día (con los huecos de cobertura sin rellenar), resultado, latencia y de cuántos servidores depende. Nuevo endpoint de solo lectura `GET /internal/studio/commands` (mismo gate, período y filtros que `/report`) que aprovecha la tabla `studio_usage` existente: sin esquema nuevo, sin métricas nuevas y sin identificar servidores (solo cuántos son y qué fracción aporta cada uno). El panel lo reenvía con la misma autenticación de servicio y las mismas protecciones de Access que `/report`. El explorador antiguo de Funciones se sustituye por los cinco comandos más usados y un acceso a la vista nueva.

### Fixed
- **Centro de Privacidad accesible a cualquier cuenta de Discord (D1, auditoría 2026-12-01).** `_auth_callback` rechazaba el
  login de toda cuenta sin Gestionar servidor/Administrador/propietario en algún servidor (`no_manageable_guilds`), de modo que
  las personas cuyos datos se tratan —miembros comunes— no podían usar el Centro. Ahora se separa autenticación y
  autorización: el login se concede a cualquier cuenta, la sesión lleva `can_manage` (calculado al iniciar sesión con el mismo
  filtro de antes) y `_can_administer()` lo exige en `guild_api`, `guild_api_manager`, el nivel Gestor de
  `check_guild_manager_access`, `/api/me/guilds` (lista vacía) y `/api/me/billing*` (403). Una cuenta sin permisos va por defecto a
  `/<idioma>/perfil/privacidad`. No se concede ningún permiso nuevo; las sesiones anteriores al campo se tratan como
  administradoras (ya habían pasado el filtro). Prueba de regresión: `tests/test_privacy_center_access.py` (barrido de todas las
  rutas del router real con una sesión sin permisos). El evento `auth.login_failure` con `reason=no_manageable_guilds` ya no se emite.
- **CI en verde (D2).** Los 45 fallos eran de pruebas, no del producto: dobles de mensaje sin `created_at` (la comprobación de retención
  de `_save_message_to_corpus` lo lee, y `discord.Message` siempre lo trae), una prueba anterior a la confirmación del aprendizaje,
  una aserción sobre `billing@purgito.app` (retirado el 2026-11-07), dos pruebas del registro de privacidad que dependían de que la hora
  de ejecución no contuviera «10», la guarda anti-SQL interpolado, y tres avisos de ShellCheck. `db._remove_gif_senders` ya no interpola
  SQL (sentencias literales); `privacy_rights._COLS` tiene una excepción acotada a ese archivo y una prueba que demuestra que es un literal.
- `deploy/backup_db_test.sh`: la prueba de retención local suponía «sin mirar la edad», anterior al tope de edad de la copia local (ninguna copia supera 14 días);
  ahora usa un previo reciente y comprueba además que una copia de 20 días se borra. Sin cambios en `backup_db.sh`.
- `LearningConfirmView` hereda de `SafeView` (D3): un error en sus botones se informa al usuario (`tests/test_learning_confirm_view.py`).
- Higiene del repositorio público: sin IP, subred ni PARTUUID de la infraestructura real en los archivos actuales.
  `deploy/harden_firewall.sh` toma la subred de su argumento o de `PURGITO_PRIVATE_SUBNET`; `deploy/purgito-tang-enroll.sh` exige
  `PV_TANG_URL`; `deploy/purgito_salud.py` lee `SALUD_TANG_URL` (por `EnvironmentFile=-/etc/purgito-alertas/salud.env`). **Al
  desplegar desde esta versión hay que definir esas variables** (el historial de Git conserva los valores antiguos; no son credenciales).
- Investigación de caché en `forget_user`: no se encontró una ruta legítima que deje filas en `corpus_messages` sin ninguna en
  `user_corpus` para el mismo autor y servidor (el recorte por autor conserva sus filas más recientes; la retención borra ambas tablas con el
  mismo corte). Sin cambios en el motor; la prueba `test_eliminar_invalida_el_modelo_markov_cacheado` cubre el camino natural.
- Comentarios de retención en `cogs/chat.py` y `db.corpus_cutoff` describían una semántica incorrecta.
  Ahora dicen que la comprobación de aprendizaje usa la fecha original del mensaje y la purga usa la de aprendizaje
  (`created_at`). Sin cambio de comportamiento.
- Studio: un fallo puntual al descargar las claves públicas de Cloudflare Access dejaba a todo el mundo fuera 5 minutos (403 `keys-unavailable` y luego `kid`), porque el límite contra descargas forzadas también se aplicaba tras un error. Ahora la descarga se reintenta enseguida una vez y, si vuelve a fallar, a los 10 s; si ya había claves, una renovación fallida sigue usando las anteriores hasta 24 h; las claves se cargan al arrancar el panel, y se registra la causa del fallo. El límite de 5 minutos para `kid` desconocidos con claves válidas no cambia.
- Studio: tras introducir el código de un solo uso de Cloudflare Access, el panel respondía 403 (y seguía así al recargar) porque la vuelta desde `<equipo>.cloudflareaccess.com` es una navegación entre sitios y el origen rechazaba todo `Sec-Fetch-Site: cross-site`, aun con un JWT válido. Ahora se admite solo la navegación de nivel superior que lee el documento (`GET`/`HEAD` a `/`, modo `navigate`, destino `document`); la validación del JWT, la lista de correos, la puerta de loopback/Host y las protecciones CSRF de las escrituras no cambian. Los rechazos registran método, ruta y cabeceras `Sec-Fetch-*` (nunca el token), y el rechazo de escrituras sin JSON/`X-Studio-Request` deja de ser silencioso.

### Retención de mensajes a 30 días y aviso al activar el aprendizaje (2026-11-07)
- `CORPUS_RETENTION_DAYS=30` (antes 180) para `corpus_messages` y `user_corpus`; el registro de remitentes de GIF conserva su plazo (`GIF_SENDER_RETENTION_DAYS=180`). Un único criterio (`db.corpus_cutoff`) para la purga diaria, el recuento previo (`db.count_expired_corpus`), el aprendizaje nuevo y la relectura del historial (`_save_message_to_corpus`, backfill). `scripts/corpus_retention.py` cuenta y purga de forma controlada (informe sin contenido).
- Activar el aprendizaje de un canal exige confirmar un aviso (`src/learning_notice.py`): `/settings`, `/setup` y dashboard; la API rechaza `POST /settings/corpus` sin `confirm_learning` (409). La confirmación queda en `audit_log` (`corpus.add`, con versión del aviso y origen). No sustituye el consentimiento individual ni resuelve la base de licitud.
- `prune-ledger` solo borra lo vencido por defecto; el adelgazamiento pasó a ser opt-in (`--thin` / `LEDGER_THIN=1`) por borrar miles de objetos de R2.
- CI: `ruff format` en todo el repo, F811/F401 corregidos y `test_obs_events` reconoce los eventos `privacy.*`.

### Despliegue seguro de la landing (2026-11-07)
- `deploy/publish_landing.sh` (+ `publish_landing_test.sh`): releases en `/var/www/purgito/releases` y symlink `current`; nginx dejará de servir el árbol de trabajo (incidente del 2026-11-07: `build_docs.py` publicó textos aún no ciertos). `build_docs.py` se niega a escribir en el `landing/` que sirve nginx sin `--allow-live`.
- `deploy/landing_hotfix.sh` + `docs/provisional/`: corrige solo `es/privacidad` y `en/privacy` en un staging aparte.
- `docs/R2_REGLAS.md`: reglas exactas de Bucket Lock y Lifecycle; `tests/test_outage_compat.py`: dumps, registro y lápidas tras apagones largos.

### Cierre de privacidad (2026-11-07)
- `scripts/scrub_oauth_logs.py`: sanea los valores de `code`/`state`/tokens en logs históricos (ensayo por defecto, sin `.bak`, informe sin valores).
- `backup_db.sh`: tope de edad para las copias locales (≥ 13 días se eliminan tras una copia nueva y completa).
- `deploy/verify_privacy_release.sh` (solo lectura) y `docs/DESPLIEGUE_PRIVACIDAD.md`: despliegue coordinado; `docs/LEGITIMIDAD_APRENDIZAJE.md`: análisis de la base de licitud.
- Lifecycle recomendado: 13 d en `gen2/purgito-`, 14 d en `gen2/ledger/` (R2 borra «típicamente dentro de las 24 h»).

### Retención de logs y registro de nginx (2026-11-07)
- `logging_setup.RetainedFileHandler`: `bot.log`, `events.jsonl` y `security.jsonl` rotan a medianoche UTC o a 5 MB y borran segmentos de más de `LOG_RETENTION_DAYS` (30, en `limits.env`); al arrancar se recortan los logs heredados. Motivo: llevan `source_id`, un HMAC derivado de la IP, que no tenía plazo en días.
- `QueryStringFilter` quita la query string del access log de aiohttp (el callback OAuth dejaba `code=` en `bot.log`).
- `deploy/nginx-logging.conf`: formato `purgito` sin query ni Referer para el `access_log` de nginx (ver DEPLOY.md § Logs de nginx).
- Poda: `prune_plan_gfs(grace_days=1)` evita que un domingo de casi 14 días llegue a vivir 15; `reapply_deletions.py` se niega a reconciliar una base más de 15 días anterior al registro (la vida de una lápida) salvo `--aceptar-registro-antiguo`.

### Backups (2026-11-07)
- `prune-ledger` adelgaza `gen2/ledger/` (3 últimas + todas las de 6 h + 1 por hora hasta 48 h + 1 por día hasta 15 días; `--max-delete 300` por pasada). El tope de 15 días y la restauración con `reapply_deletions.py --ledger` no cambian.
- `backup_db.sh`: guardas opcionales (`BACKUP_REQUIRE_GUARD=1`, activas en `purgito-backup.service`): `flock`, 12 h mínimas entre copias completas, rastro de origen/motivo; `deploy/backup_now.sh` para copias manuales con motivo. `SuccessExitStatus=75` en el servicio.
- Nueva `purgito-vault-watch` (`.service`/`.timer`, sin dependencias de la bóveda): falla si `/srv/purgito` no está montada. `backup_check.sh`: umbral de 26 h (antes 36).
- Pruebas: `deploy/backup_guard_test.sh` (sin PostgreSQL ni R2) y pruebas del adelgazamiento con un S3 simulado.

### Privacidad (Fase 2, 2026-11)
- Los comandos `/borrar_mis_datos`, `/mis_datos` y `/privacidad` se retiran: el Centro de Privacidad (https://purgito.app/privacidad) es la única interfaz de autoservicio. Nuevo formulario de «otros derechos» (`privacy_rights_requests`, `POST /api/me/privacy/rights`, plazo interno 30 días), bandeja del operador `scripts/privacy_inbox.py` y contacto alternativo.
- `corpus_messages.author_id`: cada mensaje nuevo lleva su autor y se borra al atender una eliminación; `scripts/migrate_corpus_authors.py` atribuye los heredados por el vínculo exacto con `user_corpus` y elimina los que no se pueden atribuir.
- GIFs: se retiran al borrar el mensaje, el canal o los datos de la persona cuando no queda otro remitente independiente (referencias de R2 respetadas); no se capturan de canales NSFW ni restringidos.
- Políticas ES/EN reescritas; `docs/DISCORD_INTENTS.md` con la justificación de intents.


### Security
- Centro de Privacidad (backend): `privacy_requests` (cola persistente de solicitudes de eliminación, plazo de 7 días, reintentos con espera creciente, arrendamiento que sobrevive a caídas) y `privacy_request_log` (solo-añadir, encadenado por hash, sin ids de persona; `privacy_requests.verify_log`). API: `GET /api/me/privacy`, `PUT /api/me/privacy/exclusion`, `POST /api/me/privacy/requests`, `GET /api/me/privacy/export`. Trabajador cada 60 s en `cogs/privacy.py`.
- Exclusión global: fila `excluded_users.guild_id = 0` (`db.GLOBAL_EXCLUSION_GUILD_ID`), comando `/privacidad`; `save_corpus_and_user_message` la comprueba como última barrera.
- `delete_user_data` borra además `gif_senders`, `member_boost_records` y `frases_especiales`; `db.build_user_export`/`export_payload` alimentan `/mis_datos` y la API.
- Registro externo de eliminaciones: nuevo registro `deletion_request` (solicitudes abiertas); `reapply_deletions.py` las recrea y ahora EXIGE `--ledger` (o `--sin-registro`).
- Avisos por Gmail (`privacy_alerts.py`, `deploy/set_privacy_alert_credentials.sh`) para solicitudes fallidas, próximas a vencer y vencidas; sin credenciales el aviso queda pendiente.
- Se retiran el sistema de memes y la integración con Groq (sin tocar las tablas).
- Pestaña Privacidad en el perfil (`/es/perfil/privacidad`, `/en/perfil/privacidad`; `perfil.js`, `core/privacy.js`, `test_privacy.mjs` en CI): exclusión global, descarga de datos y solicitud de eliminación con su estado.
- Lápidas de mensajes sueltos y canales (`deleted_message_tombstones`, `deleted_channel_tombstones`) en el registro externo, con tope de 100 000 y marca `truncated`; `reapply_deletions.py --aceptar-truncado`.
- `log_anchor` en cada instantánea del registro externo + `scripts/verify_privacy_log.py` (detecta una cadena reescrita entera); `privacy_requests.complete/fail` con token de intento (un trabajador retrasado no pisa al que retomó).
- Seudonimización (no borrado) de `audit_log`, `scheduled_announcements.created_by` y `frases_especiales` al pedir la eliminación; `/mis_datos` y la API los exportan con ids ajenos enmascarados.
- `deploy/check_encryption_at_rest.sh` y `docs/CIFRADO_EN_REPOSO.md` (cifrado en reposo sigue ABIERTO).
- Cifrado en reposo: `deploy/purgito-vault.sh` (volumen LUKS2 en archivo, binds sobre PostgreSQL/WAL, secretos, datos y copias; swap con clave aleatoria; journald volátil sin reenvío a syslog; `open/close/enroll/wipe-*`); el comprobador cubre WAL, logs, syslog, volcados, restos bajo montajes y la clave provisional.
- Retención: `CORPUS_RETENTION_DAYS=180` (`db.purge_expired_corpus`, diaria, por lotes); índices por `created_at`.
- Restauración segura: `privacy_guard` (el bot no arranca con una base restaurada sin reconciliar), registro externo cada 5 min, frescura y orden exigidos en `reapply_deletions.py`, cortes por servidor en lugar de truncar.
- Backups: token de R2 propio (`R2_BACKUP_ACCESS_KEY_ID`/`R2_BACKUP_SECRET_ACCESS_KEY`, `r2.get_backup_client`) sin fallback al de imágenes/GIFs; `delete_backup_sync` solo acepta keys `purgito-*`, `bot-*` y `ledger/*` sin `..`.
- Registro de eliminaciones fuera de la base: `purged_guild_tombstones` (lápida de servidores purgados, 15 días), `src/privacy_ledger.py`, `scripts/export_privacy_ledger.py` + `deploy/export_ledger.sh` (instantánea cifrada con age en `ledger/` de R2, ids y fechas) y `reapply_deletions.py --ledger` (funde el registro, purga servidores, restaura exclusiones sin quitar ninguna).

### Changed (backups)
- Poda compatible con Bucket Lock: `prune-gfs --min-age-days` (default 6, `R2_MIN_AGE_DAYS`) no propone borrar nada más joven que el bloqueo; sin él, un backup manual el mismo día que el del timer provocaba errores 409 en cada pasada. Exportador del registro sin drivers de Python (usa `psql`), `r2_backup.py check --ledger`, `backup_check.sh` y `purgito-ledger`/`purgito-backup-check` (service + timer, sin habilitar); `set_backup_credentials.sh --webhook`.
- Runner aislado de backups: usuario `purgito_backup`, código de root en `/opt/purgito-backup`, credenciales R2 de backups en `/etc/purgito/backup.env` (root:root 0600, `EnvironmentFile=`), rol PostgreSQL de solo lectura por socket `peer`, `purgito-backup.service`/`.timer` (el timer no se habilita al instalar). `deploy/install_backup_runner.sh`, `set_backup_credentials.sh`, `set_media_credentials.sh`, `backup_task.sh`; `r2_backup.py media-check`, `access-check --backup-only` y `head`; `backup_db.sh` acepta entorno libpq (sin `DATABASE_URL`) y `SKIP_PRUNE=1`.
- `backup_db.sh`: guardia de espacio (`MIN_FREE_MB`, default 400, y `BACKUP_EST_MB`) antes del dump y antes de cifrar, y `nice` para pg_dump/age. `r2_backup.py access-check` (solo lectura) verifica que el token de backups y el de imágenes/GIFs están separados. `deploy/gen2_config.sh` cambia solo `BACKUP_AGE_RECIPIENTS` y `R2_BACKUP_PREFIX` del `.env`, con dry-run y `revert`.
- Los backups nuevos usan el MISMO bucket `purgito-backups` bajo el prefijo de generación `gen2/` (`R2_BACKUP_PREFIX`, solo `gen<N>/` con N >= 2): `r2.py` lista, sube, baja y borra únicamente bajo ese prefijo (claves relativas validadas), de modo que ninguna poda ve ni toca la generación 1 de la raíz. `r2_backup.py preflight` (solo lectura) lo comprueba; `deploy/age-revoked-recipients.txt` + `src/backup_recipients.py` impiden cifrar con la clave age antigua.
- Retención de backups separada: disco `KEEP_LAST=2`; R2 `prune-gfs` = 7 diarios + 2 domingos, nada de 14 días o más (`R2_KEEP_DAILY`, `R2_KEEP_WEEKLY`, `BACKUP_MAX_AGE_DAYS`). Cron diario. `r2_backup.py check` (frescura) y `prune-ledger`. Aviso por `BACKUP_ALERT_WEBHOOK` si `backup_db.sh` falla.
- `docs/PRIVACY*.md` y `docs/POSTGRES.md` describen la cantidad, duración y eliminación reales de las copias, el registro de lápidas y la prueba de restauración en Windows.

### Removed
- Sistema de memes y Groq: `cogs/memes.py` (`/momo`, `/meme`, trigger "purgito generar", reacción 🎯, `auto_meme_task`), `meme_generator.py`, `GROQ_API_KEY`/`GROQ_GUILD_COOLDOWN`/`MEME_MAX_BYTES`, la dependencia `groq`, el panel `/settings` → Memes, la categoría de ayuda, `MAX_IMAGES_PER_GUILD_*` y los textos asociados. `is_valid_image` pasa a `src/image_validation.py` (lo usan `imagefx` e `image_filters`). Las tablas `meme_schedule` y `corpus_images` siguen en el esquema y en `_GUILD_PURGE_TABLES` (su `DROP` es una migración posterior y separada, con backup verificado).
- Avisos de arranque/apagado y de loops caídos al canal de Discord del proyecto: se eliminan `LIFECYCLE_ANNOUNCE_CHANNEL_ID`, `bot._send_lifecycle_notice` y `utils.notify_ops`. `lifecycle_state` se conserva porque alimenta `previous_shutdown` del monitor externo; los loops que fallan siguen dejando `log.critical`.

### Changed
- `github/codeql-action` (`init` y `analyze`) sube a 4.39.0 en un solo cambio, y Dependabot los agrupa (`.github/dependabot.yml`): con versiones distintas entre ambos pasos el análisis de CodeQL falla con "configuration error".

### Added
- Purgito Studio privado y opt-in: agregados horarios de uso, inventarios observados, movimientos y cohortes; siete vistas HTML/CSS/JS, comparación y anotaciones. Reutiliza el pool PostgreSQL y OBSERVABILITY_TOKEN sin exportar la telemetría de producto. Incluye buffer acotado, lotes idempotentes, retención y pruebas con PostgreSQL 18. Ver docs/STUDIO.md.
- Purgito Studio, segunda etapa: frontend rediseñado (navegación lateral, portada con estado y cifra principal, gráficos con tooltip y teclado, vista de tabla, mapa de cohortes, estados vacíos con hitos, accesibilidad verificada con axe-core) en módulos ES nativos sin dependencias; las ventanas de más de 72 h terminan en la medianoche UTC y las de hasta 72 h se miden por horas (`hourly`, campo nuevo y aditivo del informe); las anotaciones se listan hasta ahora. Los tests de la lógica pura de JS (`studio/js/test_*.mjs`) y la sintaxis de todos los módulos corren en el job de Node del CI.
- Purgito Studio, tercera etapa (rediseño de la interfaz, sin cambios de backend ni del contrato del informe):
  - Shell nuevo: navegación agrupada, regla del período con cobertura y anotaciones integradas, filtros
    secundarios en un desplegable con chips y estado de la medición en la barra lateral.
  - Una composición propia por vista.
  - Gráficos SVG nuevos (`charts.mjs`): tira de reparto, escala logarítmica de latencia con el p95 como
    intervalo, rejilla de comunidades, carriles de versiones y minicolumnas.
  - Paleta de datos semántica y categórica (`palette.mjs`).
  - Porcentajes sin redondeo engañoso (`fmtShare`/`fmtRate`); sin «▲ 0 pp».
  - Tipografías: IBM Plex Sans 400/600 sustituye a Outfit; Fira Code se reutiliza de la landing.
  - Lógica pura nueva en `derive.mjs` con sus pruebas.
  - `tests/test_studio_browser.py` se adapta a los selectores nuevos.
- Acceso remoto opcional a Studio por Cloudflare Tunnel + Access: el panel verifica en el origen el JWT de Access (RS256, emisor, audiencia, vigencia y correo autorizado) con `cryptography`, sin dependencias nuevas; entrada local con token intacta; falla cerrado y sin configuración no existe. Unit de systemd `deploy/studio-purg.service.template` (+ `render_studio_service.sh`, `studio.env.example`) que no lee el `.env` del bot. Sin aplicar en producción: ver docs/STUDIO_ACCESS.md.
- Capa de observabilidad del nodo (`src/observability/`, ver `docs/OBSERVABILITY.md`, `docs/SECURITY_EVENTS.md`, `docs/RUNBOOKS.md`): eventos estructurados con schema v1 (`data/events.jsonl` y `data/security.jsonl`, 5 MB × 4 cada uno), redacción de secretos en logs de texto y JSON, request ids (`X-Request-ID`), heartbeat y estado del servicio sin PostgreSQL (`data/service_state.json`), `/health/ready`, y `/health/details`, `/metrics` (Prometheus) e `/internal/alerts` protegidos por `OBSERVABILITY_TOKEN` (nginx solo publica `/health`). Reglas de detección declarativas y modelo de alertas (`data/alerts.json`); solo detectan, no actúan.
- Monitor externo opcional (`src/observability/monitor.py`, `MONITOR_*`): heartbeat y eventos importantes hacia `purgito-monitor` (Railway) firmados con HMAC-SHA256, best-effort con backoff y outbox acotado para eventos críticos; `/health` ahora devuelve `{"ok": true, "status": "ok"}` con `Cache-Control: no-store`. Métricas `purgito_monitor_*`.
- `deploy/runbooks/purgito_runbooks.py`: runbooks allowlisted (diagnóstico de solo lectura + `restart_purgito` con confirmación), sin shell, con timeout y salida JSON.
- `deploy/vector/vector.toml`: configuración del collector local → destino externo (validada con Vector 0.58.0; no instalado).
- Dependencia nueva: `prometheus-client==0.25.0` (Apache-2.0 AND BSD-2-Clause). Variables nuevas: `OBSERVABILITY_TOKEN`, `PURGITO_ENV`.

### Fixed
- `!dl` con links de X/Twitter: yt-dlp responde "No video could be found in this tweet" incluso con tuits que sí tienen video, y eso cortaba el flujo antes del respaldo de cobalt; ahora en X se prueba cobalt también en ese caso. Un `tunnel` de cobalt con una imagen (tuit de fotos) deja de guardarse como `.mp4` y se trata como post sin video. Además, la instancia de cobalt no estaba desplegada en este servidor (`COBALT_API_URL` sin definir): se levantó con `~/cobalt/docker-compose.yml` según DEPLOY.md.

### Changed
- Base de datos: SQLite → PostgreSQL 18 (asyncpg vía `src/pgdb.py`, esquema en `src/schema_pg.sql`), cutover del 2026-10-01. Guía en `docs/POSTGRES.md`. `data/bot.db` y su copia pre-cutover se conservan solo como rollback hasta el 2026-10-15.
- R2: tres buckets con rol fijo (imágenes, GIFs, backups privado). El bucket único anterior se eliminó el 2026-10-02 sin migrar contenido histórico.
- Backups: `deploy/backup_db.sh` hace `pg_dump -Fc`, verifica con `pg_restore --list`, cifra con age y sube a R2 (se conservan los 2 más recientes). Cron semanal (domingos 03:17 UTC); primer disparo automático pendiente de verificar.
- Hardening del servidor: UFW, SSH solo por clave, PostgreSQL solo en loopback y unit de systemd endurecido (`deploy/harden_*.sh`, `deploy/security_check.sh`).
- CI: tests y scripts de deploy corren sobre Python 3.14 + PostgreSQL 18 (el stack de producción), con 3.12 + PostgreSQL 16 como piso de compatibilidad en `tests`; el cliente `pg_dump` 18 se instala desde PGDG.
- Documentación: se retiró lo ya ejecutado (migración a 3 buckets, rollback de SQLite, usuario dedicado, `railway.json`) y se pasó a `docs/historico/` lo que solo sirve de contexto.

### Fixed
- Limpieza de referencias al bucket R2 eliminado (2026-10-02): 596 filas de `corpus_gifs` sin archivo recuperable, 510 filas con URL de Tenor/Giphy que conservan la URL pero pierden `media_url`/`content_hash`, 1064 filas de `gif_objects` sin objeto, 46 de `embed_uploaded_images` y avatar/banner de `guild_bot_style`. Las filas de `gif_objects` huérfanas hacían que la deduplicación por `content_hash` no re-subiera un GIF repetido, dejando URLs del bucket nuevo apuntando a un objeto inexistente. Queda 1 plantilla de embed (`embed_templates`) con URLs del host viejo, a propósito (contenido de un admin).
- Se retiró `railway.json` (no era el despliegue de producción) y el directorio vacío `data/tts_cache` (feature TTS eliminada).

### Security
- `!dl`: si el sitio de origen (Instagram, TikTok, Twitter/X o Facebook) marca el video como contenido sensible (`age_limit` de yt-dlp), ahora solo se sube en canales NSFW — antes se subía igual a cualquier canal, sin ningún filtro.
- Race condition en `release_gif_reference` (`db.py`): si mientras se liberaba la última referencia a un GIF alguien volvía a compartir el mismo contenido antes de que el borrado físico en R2 terminara, la referencia nueva podía quedar apuntando a un objeto recién borrado. El borrado de la fila de `gif_objects` ahora se confirma en una segunda pasada atómica justo antes de tocar R2, así que una referencia revivida a tiempo cancela el borrado físico.
- Bloqueo de aprendizaje NSFW: además del gate ya existente en el mensaje en vivo, `/refeed` y la migración de canales, `on_ready` ahora corre `sanitize_nsfw_corpus_channels` en cada arranque — re-valida toda la allowlist del corpus contra el estado NSFW en vivo de Discord, para cubrir el caso de que un canal haya pasado a NSFW mientras el bot estaba desconectado (`on_guild_channel_update` nunca se disparó).
- Rate limit genérico para los endpoints de escritura de `@guild_api` (POST/PUT/PATCH/DELETE), por usuario de sesión: de los ~80 endpoints bajo ese decorador, la mayoría no tenía ningún límite propio.
- `/api/server/{guild_id}/premium` ahora expone `payment_issue` (true cuando la suscripción del guild está en `past_due`), para que cualquier admin vea que el pago está fallando antes de que Premium desaparezca de golpe cuando Polar termine de reintentar.

### Fixed
- Memes automáticos: cuando `auto_meme_task` salta un canal por no tener imágenes en la colección o por corpus vacío, ahora avisa una vez en el canal configurado en vez de saltearlo en silencio cada 10 minutos para siempre. El aviso no se repite mientras el motivo siga siendo el mismo (`meme_schedule.last_error`), y se limpia solo en cuanto el canal vuelve a postear con éxito.

### Added
- `!dl`: respaldo opcional con [cobalt](https://github.com/imputnet/cobalt). Si yt-dlp no logra bajar un link y hay una instancia propia configurada (`COBALT_API_URL`, y `COBALT_API_KEY` si exige autenticación), `!dl` lo intenta ahí antes de fallar. Sin esas variables no cambia nada. Rige la misma lista de sitios que yt-dlp, y un video que llega por cobalt no se marca como sensible (cobalt no informa `age_limit`), así que el filtro de canal NSFW no le aplica. Instalación en `DEPLOY.md` § cobalt; `deploy/preflight_check.sh` comprueba que la instancia responda.
- `!dl` / `purgito dl` ahora también descarga videos de Facebook (`facebook.com`, `fb.watch`), sumado a Instagram, TikTok y Twitter/X.
- Sistema de servidores premium: tabla `premium_guilds`, activada/desactivada por los webhooks de Polar.sh (`/webhooks/polar`) al procesar una suscripción — sin ningún endpoint de administración manual. Las features restringidas (memes, pool de imágenes) siguen siempre activas en `PURGATORY_GUILD_ID` hardcodeado, incondicionalmente; para el resto de los servidores depende exclusivamente de tener una suscripción activa en Polar. `HOME_GUILD_ID` se migra automáticamente a la tabla en el primer arranque.
- Limpieza diferida de datos al salir de un servidor: `on_guild_remove` registra la salida en `guild_departures`; task diaria purga datos (DB + R2) después de `GUILD_DATA_RETENTION_DAYS` (default 30). Reinvitar al bot dentro del período cancela el borrado.
- Límites de almacenamiento por servidor: `MAX_CORPUS_MESSAGES_PER_GUILD_FREE/PREMIUM`
  (15k/50k, **por canal**, no por guild — un canal con mucho historial no
  desplaza el corpus de otros canales del mismo servidor), `MAX_USER_CORPUS_MESSAGES_PER_GUILD_FREE/PREMIUM`
  (2k/8k, **por autor**, no por guild — mismo motivo que el de arriba), `MAX_GIFS_PER_GUILD` (300), `MAX_IMAGES_PER_GUILD` (200) — eviction del registro más viejo al insertar uno nuevo, con limpieza de R2 cuando aplica.
- Límite de tamaño de GIF antes de subir a R2: `MAX_GIF_DOWNLOAD_BYTES` (8MB default); GIFs más grandes se descartan silenciosamente sin guardar la URL en la DB.
- Mensaje de bienvenida en `on_guild_join` adaptado: servidores no-premium no ven referencias a `/momo`, 🎯 ni memes. `/help` marca con ⭐ las funciones premium.
- Categoría **Frases** en `/settings`: agregar, listar y borrar frases especiales desde el panel (antes solo por comando).
- Categoría **YouTube** ampliada en `/settings`: ahora permite agregar suscripciones y configurar el rol de mención directo desde el panel, no solo remover.
- Categoría **Memes** ampliada en `/settings`: ahora permite activar memes automáticos en un canal desde el panel (antes solo remover).
- Categoría **Corpus** ampliada en `/settings`: botón para vaciar el corpus del servidor, con confirmación obligatoria (escribir el nombre exacto del servidor) antes de borrar.
- `/mis_datos`: exporta en un JSON descargable todos los mensajes que el bot guardó del usuario, agrupados por servidor. Cooldown de 60s por persona.
- `/imitar_mezcla @usuario1 @usuario2`: combina el corpus de ambos usuarios en un solo modelo Markov para generar un mensaje que mezcle el estilo de los dos, incluso cuando ninguno por separado llega al mínimo de mensajes que pide `/imitar`.
- Categoría **Plantillas** del panel: exportar la plantilla que se está editando como JSON e importar un archivo exportado — importar siempre crea una plantilla nueva, nunca sobrescribe una existente.
- Anuncios recurrentes: modo **semanal**, además de intervalo y diario — se elige un subconjunto de días de la semana y una hora fija de envío.
- Tab **Estadísticas** del dashboard ampliada con actividad reciente: mensajes aprendidos por día (últimos 14 días), quién alimentó más el corpus del servidor y las palabras más frecuentes (excluyendo muletillas comunes, URLs y menciones). De paso se activó el desglose de mensajes por canal, que la API ya calculaba pero el panel nunca mostraba.
- Avisos de Twitch en vivo: nueva categoría **Twitch** en `/settings` y tab propia en el dashboard, con el mismo diseño que YouTube (mención por rol opcional, aviso de canal borrado/sin permiso). Requiere credenciales opcionales (`TWITCH_CLIENT_ID`/`TWITCH_CLIENT_SECRET`, ver `.env.example`) — sin ellas, la categoría queda visible pero no deja agregar canales, el resto del bot funciona igual.
- `!dl <link>` / `purgito dl <link>`: descarga un video de Instagram, TikTok o Twitter/X (post público) con `yt-dlp` y lo sube al mismo canal. YouTube queda deliberadamente afuera por el bloqueo activo de descargas fuera del navegador. Respeta `guild.filesize_limit` (según el nivel de boost del servidor) además de un tope duro (`MAX_DL_VIDEO_BYTES`, 100MB default, en `limits.env`).
- Prefijo de comandos de texto configurable por servidor: `command_prefix` de discord.py pasó de ser un string fijo (`"!"`) a resolverse por guild (`settings.custom_prefix`, tab **Prefijo** del dashboard, categoría Servidor) — además siempre funciona el prefijo de palabra fijo `purgito ` (mismo `BOT_TRIGGER_NAME` que ya usaba el trigger de texto de memes). El filtro que evita que un comando propio entre al corpus (`OTHER_BOT_PREFIXES` en `cogs/chat.py`) ahora también reconoce el prefijo custom del guild, no solo el `"!"` default.
- Quién mandó cada GIF: `corpus_gifs` solo guardaba la URL deduplicada por servidor, sin autor ni mensaje. Tabla nueva `gif_senders` (usuario + canal/mensaje del envío más reciente + contador) que se actualiza en cada guardado. La tab **GIFs** del dashboard muestra ahora, sobre cada miniatura, un badge con el avatar de quien lo mandó más recientemente (+N si lo mandó más de una persona) con link directo al mensaje de origen, y suma una vista **Por persona** para ver solo los GIFs de alguien puntual. Los GIFs guardados antes de este cambio no tienen remitente conocido.

### Changed
- `is_home_guild()` renombrado a `is_premium_guild()` y ahora consulta un `set` en memoria cargado al arrancar (sin hit a DB por evento/comando).
- `HOME_GUILD_ID` marcada como deprecada en `.env.example` — se sigue leyendo una vez para migrar, luego no tiene efecto en runtime.
- Frases especiales (`/añadir_frase`, `/ver_frases`, `/borrar_frase`) y pool de reacciones (`/reacciones add|quitar|lista`) liberados del gate premium; ahora disponibles en todos los servidores.

### Removed
- `/chatmode`, `/corpus_ignorar` (`add`, `quitar`, `lista`), `/reacciones` (`add`, `quitar`, `lista`), `/youtube_add`, `/youtube_remove`, `/youtube_list`, `/youtube_set_mention`, `/meme_auto` (`activar`, `desactivar`, `lista`), `/añadir_frase`, `/ver_frases`, `/borrar_frase` y `/corpus_wipe` — reemplazados por completo por las categorías correspondientes del panel `/settings`. Total de slash commands: 43 → 25.
- Reproducción de música (`/play`, `/skip`, `/pause`, `/resume`, `/queue`, `/loop`, `/stop`, `/nowplaying`, `/volume`, `/shuffle`, `/leave`): se descartó migrar (SoundCloud-only, proxy residencial) y se eliminó el cog completo (`cogs/musica.py`, `music_player.py`), junto con las dependencias `yt-dlp`, `FFmpeg` y `PyNaCl`, y el setup de `cookies.txt`.

### Fixed
- El bot ya no responde `"..."` cuando todavía no tiene mensajes suficientes del servidor (el estado de cualquier servidor recién agregado): al mencionarlo/responderle o al usar `/generar` ahora explica en lenguaje simple que necesita aprender del historial y sugiere `/refeed_all` o `/setup`. En menciones, las instrucciones completas salen a lo sumo una vez cada 15 min por servidor (después responde una versión corta). Texto nuevo integrado a i18n (es/en).
- Pérdida de mensajes en el backfill de corpus (`/refeed`, `/refeed_all`): el trim de `corpus_messages` era FIFO global por servidor (ordenado por id de inserción), así que backfillear un canal podía desplazar el historial ya guardado de otro canal del mismo servidor. Ahora el trim y el límite (`MAX_CORPUS_MESSAGES_PER_GUILD_FREE/PREMIUM`) son por canal. De paso: `_refeed_channel` reintenta con backoff ante `discord.HTTPException`/`discord.RateLimited` en vez de abortar el canal a medias, conserva el progreso para retomar en la próxima corrida, y loguea fetched/saved/discarded por corrida para auditar la tasa de filtrado.
- Mismo bug en `user_corpus` (alimenta `/imitar`): el trim también era FIFO global por servidor, así que un autor muy activo podía desplazar el historial de otro autor menos activo del mismo servidor. Ahora el trim y el límite (`MAX_USER_CORPUS_MESSAGES_PER_GUILD_FREE/PREMIUM`, bajado de 5k/20k a 2k/8k al pasar de "total del guild" a "por autor") son por autor.

## [1.1.0] — 2026-06-28

### Added
- Generación de memes con `/momo` y `/meme` (Pillow + fuente Impact)
- Captions inteligentes con Groq (llama-4-scout) con fallback a Markov
- Pool de imágenes para memes: reacción 🎯 para guardar plantillas en R2
- Memes automáticos en canales configurables (`/meme_auto activar/desactivar/lista`)
- Pool de frases especiales (`/añadir_frase`, `/ver_frases`, `/borrar_frase`) con 5% de probabilidad y cooldown de 40 min
- Pool de reacciones configurables (`/reacciones add/quitar/lista`) — el bot reacciona al 5% de los mensajes
- Notificaciones de YouTube por RSS cada 15 min (`/youtube_add`, `/youtube_remove`, `/youtube_list`, `/youtube_set_mention`)
- Modo chat: auto-reply cuando mencionan al bot o le hacen reply (`/chatmode on/off`)
- Canales ignorados para el corpus (`/corpus_ignorar add/quitar/lista`)
- Imitación de usuarios individuales con `/imitar @usuario` (corpus por usuario)
- Embed de bienvenida al unirse a un servidor nuevo
- Trigger rápido por texto plano: reply a imagen + `<trigger> generar`
- Panel de configuración `/settings` por categorías
- Onboarding guiado con `/setup` para servidores nuevos

### Changed
- Motor Markov reemplazado por implementación propia (`SimpleMarkov`) sin dependencia de markovify en runtime
- Caché Markov se invalida automáticamente cada 50 inserciones

## [1.0.0] — 2026-06-01

### Added
- Bot base con discord.py y comandos slash
- Sistema de GIFs con almacenamiento en Cloudflare R2 y SQLite
- Galería pública de GIFs en https://gifs.purg4t0ry.com (aiohttp)
- Generación de texto con cadenas de Markov entrenadas en el corpus del servidor
- Reproducción de música con yt-dlp y FFmpeg
- Restricción de comandos al servidor home (PURG4TORY)
- Rate limiting por guild para respuestas especiales
- Clasificación de URLs de GIF: R2, Discord CDN, Giphy, Tenor (embeds)
- Reverse proxy con nginx + Cloudflare (SSL gratuito)

[Unreleased]: https://github.com/Purgito/purgito-bot/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/Purgito/purgito-bot/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/Purgito/purgito-bot/releases/tag/v1.0.0
