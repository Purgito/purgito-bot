// Explicación específica + ejemplo animado de cada módulo del dashboard.
// El ejemplo es un chat simulado en HTML/CSS (hace de "GIF" sin pesar ni
// quedar atado a un idioma). Cada regla describe lo que hace el código del bot:
// si cambia la conducta en src/cogs/, actualizar acá.

import { el } from '/js/core/dom.js';
import { currentLocale } from '/js/core/config.js';

// Líneas de demo: ['u', autor, texto] mensaje de un miembro · ['b', texto]
// mensaje de Purgito · ['r', emoji] reacción al mensaje anterior ·
// ['s', texto] evento del servidor o aviso. Máximo 4 por demo (ver dash.css).
const HELP = {
  es: {
    summary: 'Cómo funciona, con ejemplo',
    chat: {
      rules: [
        'Responde siempre que lo mencionas o le respondes a un mensaje suyo, hasta el límite de menciones por persona y hora.',
        'También habla por su cuenta: cada cierta cantidad de mensajes aprendidos tira la probabilidad que configures.',
        'Arma las frases con lo que aprendió del servidor, así que necesita al menos 50 mensajes aprendidos.',
      ],
      demos: [['Mención', [['u', 'Ana', '@Purgito qué opinas'], ['b', 'opino que el lunes debería ser opcional']]]],
    },
    canales: {
      rules: [
        'Aprende: solo de los canales marcados. Si no marcas ninguno, no aprende de nadie.',
        'Habla por su cuenta y responde menciones: si no marcas ninguno, lo hace en todos.',
        'Silenciado: en ese canal no aprende, no responde, no reacciona y no dispara respuestas automáticas.',
      ],
      demos: [['Canal silenciado #reglas', [['u', 'Leo', '@Purgito hola'], ['s', 'Purgito no contesta en #reglas']]]],
    },
    frases: {
      rules: [
        'Son textos fijos que escribes tú. Purgito los puede mandar en vez de una frase generada.',
        'Un pack agrupa frases para un tema: asígnalo a un canal o úsalo en una respuesta automática.',
        'Admiten variables: {{user.name}}, {{user.mention}}, {{channel.name}}, {{guild.name}}, {{markov.word}}.',
      ],
      demos: [['Frase «bienvenido a {{channel.name}}, {{user.name}}»', [['u', 'Ana', 'hola'], ['b', 'bienvenido a general, Ana']]]],
    },
    gifs: {
      rules: [
        'Guarda los GIFs que se comparten en canales visibles para todos (no en NSFW, restringidos ni silenciados).',
        'Cuando va a hablar, a veces manda uno de la galería en vez de texto, según la probabilidad de GIF del chat.',
        'Puedes agregar o borrar GIFs a mano desde aquí.',
      ],
      demos: [['Un GIF de la galería como respuesta', [['u', 'Leo', '@Purgito ganamos'], ['b', '[GIF: gato celebrando]']]]],
    },
    playground: {
      rules: [
        'Elige un canal, escribe un mensaje de prueba y mira qué regla se activaría y qué respondería.',
        'No manda nada a Discord ni gasta cupos.',
      ],
      demos: [['Simulación en #general', [['u', 'Tú', 'gg'], ['s', 'Coincide la respuesta automática «gg»'], ['b', 'gg, bien jugado']]]],
    },
    triggers: {
      rules: [
        'Eliges un canal y un texto. Cuando un mensaje coincide, Purgito responde sin que lo mencionen.',
        'Texto exacto: el mensaje entero, sin importar mayúsculas. Empieza con: solo el principio.',
        'Regex: busca en cualquier parte del mensaje y distingue mayúsculas. Para «contiene pizza» sin distinguirlas usa (?i)pizza.',
        'Si coinciden varias, gana la que creaste primero.',
        'Responde con una frase de un pack, con texto generado (máximo una vez cada 5 segundos por canal) o una mezcla.',
      ],
      demos: [
        ['Texto exacto «gg»', [['u', 'Ana', 'GG'], ['b', 'gg, bien jugado'], ['u', 'Leo', 'gg a todos'], ['s', 'No coincide: no es el mensaje exacto']]],
        ['Empieza con «!ping»', [['u', 'Leo', '!ping servidor'], ['b', 'pong']]],
      ],
    },
    reacciones: {
      rules: [
        'No depende de palabras: en cada mensaje (de una persona, en un canal no silenciado) se tira la probabilidad.',
        'Si sale, pone un emoji al azar de tu colección. Con 10, reacciona a cerca de 1 de cada 10 mensajes.',
        'Para que conteste con texto a algo concreto, usa la pestaña «Por palabra o patrón».',
      ],
      demos: [['Probabilidad 10, colección 😂 🔥', [['u', 'Ana', 'me caí de la silla'], ['r', '😂'], ['u', 'Leo', 'voy a cenar'], ['s', 'Esta vez no tocó']]]],
    },
    youtube: {
      rules: [
        'Sigue un canal de YouTube y publica el aviso en el canal de Discord que elijas.',
        'Revisa cada 15 minutos, así que el aviso puede tardar un poco.',
      ],
      demos: [['Video nuevo', [['s', 'El canal sube un video'], ['b', '📺 Nuevo video: «Cómo hacer pan» youtu.be/…']]]],
    },
    twitch: {
      rules: [
        'Avisa cuando un canal de Twitch empieza a transmitir. Puedes mencionar un rol.',
        'Revisa cada 3 minutos.',
      ],
      demos: [['Empieza el directo', [['s', 'El canal entra en vivo'], ['b', '🔴 @Directos ¡estamos en vivo!']]]],
    },
    rss: {
      rules: [
        'Para blogs y sitios con feed RSS o Atom: pega la dirección del feed, no la de la portada.',
        'Revisa cada 15 minutos y publica las entradas nuevas.',
      ],
      demos: [['Entrada nueva en un blog', [['s', 'https://ejemplo.com/feed.xml publica algo'], ['b', '📰 Novedades del parche 2.0']]]],
    },
    welcome: {
      rules: [
        'Se envía cuando alguien entra al servidor, en el canal que elijas.',
        'El mensaje es una plantilla de Embeds con variables como {user}, {server_name} o {server_membercount}.',
      ],
      demos: [['«¡Hola {user}! Ya somos {server_membercount}»', [['s', 'Ana entró al servidor'], ['b', '¡Hola @Ana! Ya somos 128']]]],
    },
    goodbye: {
      rules: [
        'Se envía cuando alguien sale del servidor.',
        'Usa {user_name} para escribir su nombre: la mención de alguien que ya se fue puede no verse.',
      ],
      demos: [['«{user_name} se fue»', [['s', 'Leo salió del servidor'], ['b', 'Leo se fue']]]],
    },
    boost: {
      rules: [
        'Se envía cuando un miembro empieza a mejorar el servidor.',
        'Puedes usar {user} y {server_boostcount}.',
      ],
      demos: [['«Gracias {user}»', [['s', 'Ana mejoró el servidor'], ['b', 'Gracias @Ana 💜']]]],
    },
    anuncios: {
      rules: [
        'Publicaciones que se repiten solas: cada tantos minutos, cada día a una hora o ciertos días de la semana.',
        'Puedes hacer que se borren solas después de unos segundos.',
      ],
      demos: [['Todos los días a las 20:00', [['s', '20:00'], ['b', 'Recordatorio: noche de juegos en #voz']]]],
    },
    embeds: {
      rules: [
        'Aquí diseñas y guardas mensajes. Guardar una plantilla no la publica.',
        'Las plantillas guardadas se eligen luego en Bienvenidas, Despedidas y Boosts.',
      ],
      demos: [['Guardar y usar', [['s', 'Guardas la plantilla «Bienvenida»'], ['s', 'La eliges en Eventos del servidor'], ['b', '¡Hola @Ana!']]]],
    },
    general: {
      rules: [
        'El prefijo es el símbolo de los comandos de texto, como !dl.',
        'La limpieza borra lo aprendido en las últimas 24 horas y no se puede deshacer.',
        'El rol de Gestor deja entrar al panel sin el permiso «Gestionar servidor», con acceso limitado.',
      ],
      demos: [['Prefijo «?»', [['u', 'Ana', '?dl <link>'], ['b', '[video]']]]],
    },
    updates: {
      rules: ['Es el canal donde Purgito publica sus propias novedades. No publica contenido de tu servidor.'],
      demos: [['Versión nueva', [['b', '✨ Novedades de Purgito: …']]]],
    },
    historial: {
      rules: ['Muestra quién cambió qué en la configuración y cuándo. Sirve para revisar un cambio que no esperabas.'],
      demos: [['Una entrada', [['s', 'Ana agregó una respuesta automática «gg»']]]],
    },
  },
  en: {
    summary: 'How it works, with an example',
    chat: {
      rules: [
        'It always replies when mentioned or replied to, up to the per-person hourly mention limit.',
        'It also talks on its own: every so many learned messages it rolls the probability you set.',
        'It builds sentences from what it learned in your server, so it needs at least 50 learned messages.',
      ],
      demos: [['Mention', [['u', 'Ana', '@Purgito thoughts?'], ['b', 'mondays should be optional']]]],
    },
    canales: {
      rules: [
        'Learning: only from checked channels. If none is checked, it learns from nobody.',
        'Talking on its own and answering mentions: if none is checked, it does so everywhere.',
        'Ignored: in that channel it does not learn, reply, react or fire automatic replies.',
      ],
      demos: [['Ignored channel #rules', [['u', 'Leo', '@Purgito hi'], ['s', 'Purgito stays quiet in #rules']]]],
    },
    frases: {
      rules: [
        'Fixed texts you write. Purgito can send one instead of a generated sentence.',
        'A pack groups phrases by theme: assign it to a channel or use it in an automatic reply.',
        'Variables: {{user.name}}, {{user.mention}}, {{channel.name}}, {{guild.name}}, {{markov.word}}.',
      ],
      demos: [['Phrase “welcome to {{channel.name}}, {{user.name}}”', [['u', 'Ana', 'hi'], ['b', 'welcome to general, Ana']]]],
    },
    gifs: {
      rules: [
        'It saves GIFs shared in channels everyone can see (not NSFW, restricted or ignored ones).',
        'When it is about to talk it sometimes sends a GIF instead of text, based on the chat GIF probability.',
        'You can add or delete GIFs by hand here.',
      ],
      demos: [['A saved GIF as a reply', [['u', 'Leo', '@Purgito we won'], ['b', '[GIF: cat celebrating]']]]],
    },
    playground: {
      rules: [
        'Pick a channel, type a test message and see which rule would fire and what it would answer.',
        'Nothing is sent to Discord and no quota is used.',
      ],
      demos: [['Simulation in #general', [['u', 'You', 'gg'], ['s', 'Matches the automatic reply “gg”'], ['b', 'gg, well played']]]],
    },
    triggers: {
      rules: [
        'Pick a channel and a text. When a message matches, Purgito replies without being mentioned.',
        'Exact text: the whole message, ignoring case. Starts with: only the beginning.',
        'Regex: searches anywhere and is case sensitive. For “contains pizza” in any case use (?i)pizza.',
        'If several match, the one created first wins.',
        'It answers with a phrase from a pack, generated text (at most once every 5 seconds per channel) or a mix.',
      ],
      demos: [
        ['Exact text “gg”', [['u', 'Ana', 'GG'], ['b', 'gg, well played'], ['u', 'Leo', 'gg all'], ['s', 'No match: not the exact message']]],
        ['Starts with “!ping”', [['u', 'Leo', '!ping server'], ['b', 'pong']]],
      ],
    },
    reacciones: {
      rules: [
        'Not tied to words: every message (from a person, in a non-ignored channel) rolls the probability.',
        'On a hit it adds a random emoji from your collection. At 10, that is about 1 in 10 messages.',
        'To answer something specific with text, use the “By word or pattern” tab.',
      ],
      demos: [['Probability 10, collection 😂 🔥', [['u', 'Ana', 'I fell off my chair'], ['r', '😂'], ['u', 'Leo', 'dinner time'], ['s', 'No hit this time']]]],
    },
    youtube: {
      rules: [
        'Follows a YouTube channel and posts the alert in the Discord channel you choose.',
        'Checks every 15 minutes, so the alert can lag a bit.',
      ],
      demos: [['New video', [['s', 'The channel uploads a video'], ['b', '📺 New video: “How to bake bread” youtu.be/…']]]],
    },
    twitch: {
      rules: [
        'Alerts when a Twitch channel goes live. You can mention a role.',
        'Checks every 3 minutes.',
      ],
      demos: [['Stream starts', [['s', 'The channel goes live'], ['b', '🔴 @Streams we are live!']]]],
    },
    rss: {
      rules: [
        'For blogs and sites with an RSS or Atom feed: paste the feed address, not the home page.',
        'Checks every 15 minutes and posts new entries.',
      ],
      demos: [['New blog entry', [['s', 'https://example.com/feed.xml publishes'], ['b', '📰 Patch 2.0 notes']]]],
    },
    welcome: {
      rules: [
        'Sent when someone joins the server, in the channel you choose.',
        'The message is an Embeds template with variables like {user}, {server_name} or {server_membercount}.',
      ],
      demos: [['“Hi {user}! We are {server_membercount}”', [['s', 'Ana joined the server'], ['b', 'Hi @Ana! We are 128']]]],
    },
    goodbye: {
      rules: [
        'Sent when someone leaves the server.',
        'Use {user_name} to write their name: a mention of someone who left may not render.',
      ],
      demos: [['“{user_name} left”', [['s', 'Leo left the server'], ['b', 'Leo left']]]],
    },
    boost: {
      rules: [
        'Sent when a member starts boosting the server.',
        'You can use {user} and {server_boostcount}.',
      ],
      demos: [['“Thanks {user}”', [['s', 'Ana boosted the server'], ['b', 'Thanks @Ana 💜']]]],
    },
    anuncios: {
      rules: [
        'Posts that repeat on their own: every so many minutes, daily at a time or on chosen weekdays.',
        'They can delete themselves after a few seconds.',
      ],
      demos: [['Every day at 20:00', [['s', '20:00'], ['b', 'Reminder: game night in #voice']]]],
    },
    embeds: {
      rules: [
        'Design and save messages here. Saving a template does not post it.',
        'Saved templates are then picked in Welcome, Goodbye and Boosts.',
      ],
      demos: [['Save and use', [['s', 'You save the “Welcome” template'], ['s', 'You pick it in Server events'], ['b', 'Hi @Ana!']]]],
    },
    general: {
      rules: [
        'The prefix is the symbol for text commands, such as !dl.',
        'The cleanup deletes what was learned in the last 24 hours and cannot be undone.',
        'The Manager role grants panel access without “Manage Server”, with limits.',
      ],
      demos: [['Prefix “?”', [['u', 'Ana', '?dl <link>'], ['b', '[video]']]]],
    },
    updates: {
      rules: ['The channel where Purgito posts its own news. It does not post your server content.'],
      demos: [['New version', [['b', '✨ What is new in Purgito: …']]]],
    },
    historial: {
      rules: ['Shows who changed which setting and when. Useful to check a change you did not expect.'],
      demos: [['One entry', [['s', 'Ana added an automatic reply “gg”']]]],
    },
  },
};

function demoLine([kind, a, b], i) {
  const step = ` hd-s${i + 1}`;
  if (kind === 's') return el('div', { class: 'hd-line hd-system' + step }, a);
  if (kind === 'r') return el('div', { class: 'hd-line hd-react' + step }, el('span', { class: 'hd-chip' }, a + ' 1'));
  const isBot = kind === 'b';
  return el('div', { class: 'hd-line' + step + (isBot ? ' hd-bot' : '') },
    el('span', { class: 'hd-author' }, isBot ? 'Purgito' : a),
    el('span', { class: 'hd-text' }, isBot ? a : b));
}

export function hasHelp(key) {
  return Boolean(HELP.es[key]);
}

export function helpCard(key) {
  const lang = HELP[currentLocale()] || HELP.es;
  const data = lang[key];
  if (!data) return null;
  return el('details', { class: 'help-card' },
    el('summary', { class: 'help-summary' }, lang.summary),
    el('div', { class: 'help-body' },
      el('ul', { class: 'help-rules' }, ...data.rules.map(r => el('li', {}, r))),
      el('div', { class: 'help-demos' }, ...data.demos.map(([title, lines]) =>
        el('figure', { class: 'help-demo' },
          el('figcaption', {}, title),
          el('div', { class: 'help-chat', role: 'img', 'aria-label': lines.map(l => l.slice(1).join(': ')).join('. ') },
            ...lines.map(demoLine)))))));
}
