# Novedades

**Última actualización:** 30 de diciembre de 2026

Un resumen de las funciones nuevas, mejoras y arreglos de Purgito, en
lenguaje simple. El detalle técnico completo, para quien quiera leerlo,
vive en el [repositorio en GitHub](https://github.com/Purgito/purgito-bot).

# 2026

## Novedades recientes

### Nuevo
- `dl` y `gif` ya funcionan aunque haya texto antes, también en líneas anteriores: "mira esto !dl <link>". Solo responden si hay un link, un adjunto o una respuesta que procesar.
- Premium acepta archivos más grandes: `dl` hasta 250 MB (lo que no quepa en Discord llega como enlace de 24 horas) y `gif` con videos de hasta 100 MB, imágenes de hasta 25 MB y un resultado hasta el límite de subida del servidor.
- `/dl` en mensajes directos y grupos responde en el idioma de tu Discord (inglés si no es español).
- Sección **Aprendizaje** en la tab Estadísticas: barra de progreso hacia los 50 mensajes que necesita Purgito para generar frases, desglose por canal, mensajes aprendidos por día (separando los de publicación en vivo de los de carga de historial), próximas expiraciones y una proyección solo cuando hay datos suficientes. Explica qué mensajes no cuentan y cuánto se conservan.
- Al activar el aprendizaje de un canal (desde `/settings`, `/setup` o el dashboard) hay que confirmar un aviso: explica qué guarda Purgito, que lo guarda como máximo 30 días, que cada persona puede excluirse y pedir la eliminación de sus datos en el Centro de Privacidad, y que debes avisar a los miembros del servidor. Los canales que ya aprendían no cambian.
- Centro de Privacidad (https://purgito.app/privacidad): cada persona puede descargar sus datos, pedir su eliminación (plazo máximo de 7 días), dejar de ser aprendida e imitada en todos los servidores y hacer otras solicitudes sobre sus datos. Reemplaza a los comandos `/privacidad`, `/mis_datos` y `/borrar_mis_datos`, que se retiran.
- `!dl` ahora también descarga YouTube Shorts (links `youtube.com/shorts/...`). Los videos normales de YouTube siguen sin funcionar.
- Límites de uso visibles por servidor: mensajes aprendidos, GIFs e imágenes de memes tienen un tope, y el dashboard avisa cuando un servidor se acerca a agotarlo.
- Categoría **Frases** en `/settings`: agregar, ver y borrar frases especiales desde Discord, sin pasar por el dashboard.
- **YouTube** y **Memes automáticos** ampliados en `/settings`: ahora se pueden agregar suscripciones y activar memes automáticos directo desde el panel de Discord, no solo quitarlos.
- Botón para vaciar el corpus de un servidor desde `/settings`, con confirmación obligatoria antes de borrar.
- `/imitar_mezcla`: combina el estilo de dos miembros del servidor en un solo mensaje generado.
- Exportar e importar plantillas de embeds como archivo, para reutilizarlas entre servidores.
- Anuncios programados: modo semanal (elegir días de la semana y una hora fija), además de por intervalo o diario.
- Avisos de Twitch en vivo: misma idea que las notificaciones de YouTube, con mención por rol opcional.
- `!dl <link>` / `purgito dl <link>`: descarga un video de Instagram, TikTok, Twitter/X o Facebook y lo sube al canal — también funciona respondiendo a un mensaje que tiene el link, sin tener que repetirlo.
- Comandos de edición de imagen (`!deepfry`, `!caption`, `!triggered`, `!wasted`, `!wanted` y otros — lista completa en `/help`): se aplican a la imagen que subas, a la que respondas, o a tu avatar si no hay ninguna de las dos. Funcionan con `!` o `purgito` adelante, igual que `!dl`.
- `!gif`: convierte un video en GIF -- adjunto, o un link de Instagram/TikTok/Twitter-X/Facebook (propio o del mensaje que respondas), igual que `!dl`. `!gifcaption`, `!gifspeed`, `!gifreverse` y `!gifwide` editan un GIF que ya tengas (agregarle texto, cambiar la velocidad, invertirlo, estirarlo).
- Prefijo de comandos de texto personalizable por servidor (antes era fijo, `!`).
- La tab GIFs del dashboard ahora muestra quién mandó cada GIF, con una vista para ver solo los de una persona puntual.
- Tab Estadísticas ampliada: actividad de los últimos 14 días, quién alimentó más el corpus y las palabras más frecuentes.
- Rol de Gestor (tab Servidor → General): delega un rol de Discord con acceso a Anuncios, Embeds, Frases, Triggers, Reacciones, GIFs y YouTube/Twitch/RSS, sin darle Administrador ni "Gestionar servidor" completo.
- Exportar e importar el comportamiento del chat (activado, frecuencia y probabilidades) como archivo, para reutilizarlo en otro servidor.
- Aviso en el canal de actualizaciones cuando un servidor se acerca o llega al tope de GIFs o frases especiales guardadas.
- Checklist de Primeros pasos en INICIO: tres pasos (elegir canales de aprendizaje, que el servidor ya tenga algo aprendido, personalizar el estilo) que se marcan solos a medida que se cumplen, y el checklist se esconde cuando terminan.
- Página pública de Novedades (`/es/novedades`, `/en/changelog`): resume en lenguaje simple qué cambió en Purgito — enlazada desde Recursos en el menú del sitio.
- Filtro para ver solo los canales ya configurados en la matriz de canales, además de buscar por nombre.
- Deshacer al borrar una frase, un trigger o una reacción: un aviso da unos segundos para cancelar antes de borrarlo de verdad.
- `/dl` ahora existe también como comando de barra, instalable en tu cuenta de Discord: se puede usar en un mensaje directo con Purgito o en un grupo de DM, sin estar en un servidor. `/gif` también es comando de barra ahora, pero se queda solo en servidores, con la opción de subir directamente un video o imagen además del link.

### Mejorado
- Panel más ordenado: las opciones se agrupan en Chat, Automatización, Mensajes y Servidor. YouTube, Twitch y RSS comparten **Avisos de contenido**; los triggers y las reacciones, **Respuestas automáticas**; y Bienvenidas, Despedidas y Boosts, **Eventos del servidor**.
- Cada sección del panel explica cómo funciona, con reglas concretas y un ejemplo animado.
- Los mensajes aprendidos y el estilo de cada persona se conservan ahora como máximo 30 días (antes, 180). Lo que ya pasaba de ese plazo se eliminó. Los GIF y el resto de los plazos no cambian.
- Se retiran los memes (`/momo`, `/meme`, los memes automáticos y la reacción 🎯) y la integración con Groq: Purgito ya no envía mensajes ni imágenes de tu servidor a ningún servicio de IA externo. Los límites y beneficios de Premium que dependían de los memes también se quitan.
- Privacidad: las copias de seguridad de Purgito ahora van cifradas y se eliminan solas; el límite es que ninguna supere los 14 días. Si algún día hubiera que restaurar una copia, las eliminaciones ya pedidas se vuelven a aplicar antes de arrancar. Todo el detalle está en la política de privacidad.
- Privacidad: las copias de seguridad ahora se hacen todos los días (antes, cada semana). Si hubiera que restaurar una, también se vuelven a aplicar los servidores que ya se habían borrado y las exclusiones del aprendizaje.
- Los comandos de texto que suben un archivo (`!dl`, `!gif`, los de edición de imagen como `!deepfry` o `!caption`, y `purgito generar`) ahora agregan «Enviado por @usuario» al mensaje, así se sabe quién lo pidió aunque borre su comando. Con los comandos de barra (`/dl`, `/gif`) no hace falta: Discord ya muestra quién los usó.
- El scroll de la barra lateral en la Guía de Purgito ya no usa el color por defecto del navegador.
- El selector para cambiar de servidor en el dashboard ya no se ve apretado contra el borde del menú.
- Un solo buscador de módulos en el dashboard: antes había dos que hacían lo mismo, y el de la barra lateral se perdía al colapsarla.
- Espaciado más consistente entre título, descripción y contenido dentro de la tab Estadísticas.
- El mensaje de bienvenida ya no menciona memes en servidores sin Premium.
- Frases especiales y reacciones configurables dejaron de ser función Premium: disponibles en todos los servidores.
- Cuando los memes automáticos no pueden postear (sin fotos guardadas o sin suficiente conversación), Purgito avisa una vez en el canal en vez de fallar en silencio cada pocos minutos.
- CHAT y Canales avisan antes de salir si un cambio se sigue guardando o no se pudo guardar, para no perderlo sin darte cuenta.
- La matriz de canales (habla/responde/aprende) se ve como tarjetas legibles en el celular, en vez de una tabla apretada con casillas diminutas.
- La guía de Primeros pasos en INICIO se puede ocultar aunque falten pasos, y el paso sobre aprender mensajes nuevos ya no se confunde con elegir canales.
- Menos módulos redundantes en el dashboard: Personalización se edita directo desde INICIO (antes llevaba a una página aparte con lo mismo), y Prefijo de comandos + Limpieza de memoria se unieron en un solo módulo, General. El canal de novedades del bot se movió a Automatización, junto a YouTube/Twitch/RSS.
- El menú lateral del dashboard arranca con las categorías colapsadas (solo se abre la del módulo que estás viendo), para que no tenga su propio scroll separado del resto de la página.
- `/refeed_channels` tiene un cooldown de 60 segundos por servidor, para evitar relanzarlo sin querer varias veces seguidas.
- El filtro de HISTORIAL por tipo de acción suma opciones específicas para más cambios (exclusión de usuarios, prefijo de comandos, Twitch, canales de menciones, canal de novedades, frases), antes solo visibles agrupados en "Todas las acciones".
- El dashboard carga más rápido, sobre todo la primera vez que se abre en una sesión.
- `!gif` ahora también convierte una imagen (PNG, JPG o WEBP) en GIF, no solo un video -- adjunta, del mensaje que respondas, o embebida en el resultado de otro bot.
- Los comandos de edición de imagen (`!deepfry`, `!caption`, `!wide`, `!invert` y el resto -- lista completa en `/help`) ahora también aceptan un GIF como fuente, no solo una imagen fija: el efecto se aplica a cada cuadro y el resultado sale animado. `!triggered` sigue usando siempre una imagen fija, porque ya genera su propio GIF corto.
- Estadísticas ahora también muestra el cupo de Anuncios, Plantillas de embeds, Packs de frases y Triggers de canal, con el mismo aviso de cupo cercano o agotado que ya tenían los mensajes guardados, GIFs y frases.
- La matriz de Canales marca los canales silenciados (ignorados desde `/settings`) para que no se vean idénticos a uno activo.
- Deshacer al borrar ahora también cubre Anuncios, plantillas en Embeds y "Restablecer" en Bienvenidas/Despedidas/Boosts, igual que ya pasaba con frases, triggers y reacciones.
- Los números del dashboard (miembros, mensajes aprendidos, GIFs y el resto de las estadísticas) ahora se formatean según el idioma del panel, en vez de siempre en formato de números en español aunque lo estuvieras viendo en inglés.
- El Historial de cambios ahora muestra el valor anterior en los ajustes de un solo valor: prefijo de comandos, rol de Gestor, parámetros del chat (globales y por canal), canal de novedades y estilo del bot.

### Corregido
- Cualquier persona puede entrar al Centro de Privacidad con su cuenta de Discord para descargar sus datos, excluirse del aprendizaje o pedir su eliminación, aunque no administre ningún servidor. Antes solo podían entrar quienes administraban uno. El Centro también aparece ahora en el menú **Recursos**.
- Los GIFs guardados antes del último cambio de almacenamiento que ya no se podían abrir se quitaron de la colección del servidor. Si alguien vuelve a compartir uno de esos GIFs, ahora se guarda bien en vez de quedar con un enlace roto.
- El módulo YouTube del dashboard mostraba un error ("emptyState is not defined") en vez de la lista de suscripciones.
- Estadísticas mostraba todos los canales de texto como "leídos" aunque solo unos pocos estuvieran habilitados para aprender.
- En Reacciones automáticas, agregar un emoji cerraba el modal (había que reabrirlo para cada uno) y se bloqueaba seguido por exceso de solicitudes al agregar varios de una sentada.
- Un canal con mucho historial ya no le come el cupo de mensajes aprendidos a los demás canales del mismo servidor — el límite ahora es por canal.
- Mismo arreglo para `/imitar`: un miembro muy activo ya no desplaza el estilo guardado de otro miembro del servidor.
- Videos marcados como contenido sensible por Instagram, TikTok o Twitter solo se pueden subir con `!dl` en un canal marcado como NSFW.
- El paso "Elige de qué canales aprende" de Primeros pasos en INICIO ya refleja bien si sacas todos los canales de aprendizaje — antes quedaba marcado como hecho para siempre.
- Agregar una frase especial idéntica a otra que ya existe en el mismo pool ahora se rechaza, en vez de guardarla duplicada.
- Un GIF nuevo con una miniatura parecida a la de otro servidor ya no se confunde con contenido de ese servidor.
- `!dl` y `!gif` encuentran el video al responder a un mensaje de otro bot que lo muestra como link de vista previa o archivo adjunto; `!gif` ahora también lo encuentra si ese bot postea el video directo en el embed, sin link ni adjunto (ej. el resultado de otro bot de memes) — antes pedía un video aunque hubiera uno a la vista.
- `!gif` ahora también funciona al responder a un link de Instagram, TikTok, Twitter/X o Facebook que Discord mostró como vista previa con video — antes pedía un video aunque el link estuviera ahí, porque esos sitios no dejan bajar el archivo directo desde la vista previa (`!dl` con el mismo link sí funcionaba).
- `!gif` ahora también encuentra el video o GIF al responder al resultado de otro bot, aunque ese bot arme su mensaje con el diseño de tarjetas más nuevo de Discord en vez del recuadro de vista previa clásico — antes se quedaba pidiendo un video aunque estuviera a la vista.
- `!gifwide`, `!gifspeed`, `!gifreverse` y `!gifcaption` ahora encuentran el GIF al responder a un mensaje con uno mandado desde el selector de GIFs de Discord — antes pedían un GIF aunque hubiera uno a la vista, porque ese GIF no llega como archivo adjunto.
- Bienvenida, despedida y avisos de boost: si Purgito pierde el permiso para escribir en el canal elegido, o se borra la plantilla asignada, el panel ahora te avisa en el módulo de Eventos en vez de dejar de mandar mensajes sin ningún indicio.
- Un anuncio programado que se queda sin permiso para publicar en su canal ahora se marca en la lista de Anuncios, en vez de seguir viéndose activo como si todo estuviera bien.
- RSS: si un feed cambia de URL o deja de existir, ahora se marca en la lista igual que ya pasaba con un canal borrado o sin permiso.
- Guardar el prefijo de comandos, el rol de Gestor, una exclusión de usuario o importar la configuración del chat mostraba un mensaje de error confuso cuando algo fallaba, en vez de explicar qué pasó.
- Los selectores de rol (rol de Gestor, mención de YouTube/Twitch/RSS, botones de rol de Layout V2) avisan si el rol elegido se borró, en vez de verse como si nunca hubieras elegido ninguno.
- Se quitó del menú del dashboard el módulo Memes, que no mostraba ninguna función real.
- `!gifwide`, `!gifspeed`, `!gifreverse`, `!gifcaption` y los comandos de edición de imagen ahora reconocen un GIF aunque en los hechos sea un video que se ve igual (típico de algo reenviado desde Twitter o Reddit) — antes pedían un GIF, o los filtros de imagen usaban tu avatar sin avisar, aunque el mensaje mostrara exactamente lo mismo que uno real.
- Los comandos de edición de imagen ahora reconocen un GIF al responder a un mensaje que lo reenvía (la función "Reenviar mensaje" de Discord) o uno subido con una extensión de imagen en vez de GIF (típico al pegarlo desde el portapapeles) — antes usaban tu avatar en silencio, o rechazaban el archivo como formato no compatible, aunque el GIF estuviera a la vista.
- `!dl` respondía "revisa que el post sea público y siga existiendo" cuando el link de Instagram, TikTok o Twitter/X era una foto en vez de un video — ahora avisa que ese post no tiene video para descargar.
- Editar un anuncio programado que ya tenía un embed guardado ya no lo borra al guardar otros cambios (como el canal o el horario).
- Editar la plantilla de Bienvenida, Despedida o Boost cuando usa Layout V2 ya no termina en un error genérico: ahora lleva a editarla desde Embeds.
- Editar desde Bienvenidas/Despedidas/Boosts una plantilla con más de un embed ya no borra en silencio los embeds extra, solo el primero.
- Un Gestor que edita una plantilla clásica desde Embeds ya no ve etiquetas de texto sin traducir en vez del texto real.
- El aviso de una suscripción de YouTube con el feed roto (cambió de URL o dejó de existir) ahora se muestra en el panel, igual que ya pasaba con Twitch y RSS.
- El Simulador de Chat ahora muestra el motivo real por el que no generó una respuesta (por ejemplo, un trigger sin frases disponibles) y el error puntual del servidor cuando lo hay, en vez de un mensaje genérico siempre igual.
- Un trigger de canal que apunta a un pack de frases vacío ahora avisa en el dashboard (en la lista de triggers y al editarlo), en vez de matchear y no mandar nada sin ninguna pista de por qué.
- El botón "Dashboard" de `/help` llevaba a la página de inicio en vez de al dashboard del servidor — ahora abre directo el dashboard, y si no habías iniciado sesión te pide loguearte y te lleva ahí después.
- Las imágenes para embeds y los archivos de Layout V2 de más de 1 MB ahora se suben bien: antes fallaban con un error aunque el límite real es de 8 MB para imágenes y 10 MB para archivos.
- Los comandos de texto (`!`) ahora contestan cuando algo falla o el argumento no es válido; antes se quedaban en silencio.
- Al pasar los 30 días de que Purgito sale de un servidor, ahora también se borran quién mandó cada GIF, los GIFs bloqueados, el estilo del bot y las imágenes subidas desde el panel; antes esos datos se quedaban.
- Los GIFs cuyo link ya no funciona dejaron de frenar la vista previa de los GIFs nuevos.

## Versión 1.1.0 — 28 de junio de 2026

### Nuevo
- Generación de memes con `/momo` y `/meme`, con textos generados por IA.
- Colección de imágenes para memes: reaccionar con 🎯 a una foto la guarda como plantilla.
- Memes automáticos programables por canal.
- Frases especiales configurables, con una probabilidad baja de aparecer y un tiempo mínimo entre una y otra.
- Reacciones automáticas configurables a mensajes del chat.
- Notificaciones de YouTube cuando un canal sube un video nuevo.
- Modo chat: Purgito responde automáticamente al mencionarlo o responderle.
- `/imitar @usuario`: genera un mensaje imitando el estilo de un miembro puntual.
- Mensaje de bienvenida al agregar el bot a un servidor nuevo.
- Panel de configuración `/settings`, organizado por categorías.
- `/setup`: guía paso a paso para configurar un servidor nuevo.

## Versión 1.0.0 — 1 de junio de 2026

### Nuevo
- Primera versión pública: colección de GIFs por servidor y generación de texto a partir de lo que el bot aprende del chat.
