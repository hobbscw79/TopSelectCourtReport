/* Spanish for the club site: used only when the phone/browser language is Spanish (navigator.languages[0] starts with "es").
   Translates the site's own wording; team, tournament, venue and opponent names stay as they are.
   Text is split on " · " and each piece translated on its own, so mixed lines (name · date · division) work. */
(function () {
  var langs = (navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || ""]);
  var es = /^es\b/i.test(langs[0] || "");
  var root = document.documentElement;
  if (!es) { root.classList.remove("i18n-wait"); return; }
  root.lang = "es";

  var EX = {
    "Please note:": "Importante:",
    "Tournament": "Torneo", "Details": "Detalles", "Directions": "Cómo llegar", "Dates": "Fechas", "Address": "Dirección",
    "Division": "División", "Venue": "Sede", "Event website": "Sitio del evento", "Entry": "Inscripción", "Pending acceptance": "Pendiente de aceptación",
    "Posted with the schedule": "Se publica con el calendario", "To be announced": "Por anunciar",
    "A Buy tickets button appears here as soon as sales open.": "Aquí aparecerá un botón para comprar entradas en cuanto abra la venta.",
    "Schedule pending": "Calendario pendiente", "Schedule": "Calendario", "Match times": "Horarios", "Pending": "Pendiente",
    "Spectator tickets: not on sale yet": "Entradas para espectadores: aún no están a la venta",
    "Pools & courts": "Grupos y canchas", "What's posted": "Lo publicado", "Results": "Resultados",
    "Pools, courts and match times haven't been posted yet. They usually come out a few days before the tournament, and this page switches to live results as soon as they do, with our first match time and court at the top.":
      "Los grupos, las canchas y los horarios aún no se han publicado. Suelen salir unos días antes del torneo; en cuanto salgan, esta página mostrará los resultados en vivo, con la hora y la cancha de nuestro primer partido arriba.",
    "This tournament runs on AES, a different tournament system. Pools, courts, match times and live results are on its site; tap the button below. This page always links to it.":
      "Este torneo usa AES, otro sistema de torneos. Los grupos, canchas, horarios y resultados en vivo están en su sitio; toca el botón de abajo. Esta página siempre lleva a él.",
    "Schedule & results on AES": "Calendario y resultados en AES", "Schedule & results on AES ↗": "Calendario y resultados en AES ↗",
    "Results on AES": "Resultados en AES", "Results on AES ↗": "Resultados en AES ↗",
    "No results here": "No hay resultados aquí",
    "This tournament's results weren't available from the tournament site.": "Los resultados de este torneo no estaban disponibles en el sitio del torneo.",
    "Team": "Equipo", "Ratio": "Relación", "Sets": "Sets", "W–L": "G–P", "W": "G", "L": "P", "Time": "Hora", "Court": "Cancha",
    "Full pool & bracket": "Grupos y llaves completos", "Our team": "Nuestro equipo", "Our matches": "Nuestros partidos",
    "Every pool and bracket, round by round.": "Todos los grupos y llaves, ronda por ronda.",
    "Swipe left and right to move between pool play, each flight and the standings.": "Desliza a la izquierda y a la derecha para pasar entre la fase de grupos, cada nivel y la clasificación.",
    "← Results": "← Resultados", "Home": "Inicio", "← Club": "← Club", "Complete": "Completo", "Final standings": "Clasificación final",
    "Official": "Oficial", "Podium": "Podio", "Standings": "Clasificación", "Final": "Final", "Gold final": "Final oro",
    "Pool play": "Fase de grupos", "Pools": "Grupos", "Bracket": "Llave", "Flights": "Niveles",
    "Pool play & Crossovers": "Fase de grupos y cruces", "Crossovers & Pool play": "Cruces y fase de grupos", "Pool play & bracket": "Grupos y llaves",
    "Gold": "Oro", "Silver": "Plata", "Bronze": "Bronce",
    "First match": "Primer partido", "Next match": "Próximo partido", "Next up": "Próximo", "Next up: ref duty": "Próximo: arbitraje",
    "Live": "En vivo", "Live now": "En vivo ahora", "No matches yet": "Aún no hay partidos", "def.": "venció a", "vs": "vs",
    "Champions": "Campeones", "Champion: TBD": "Campeón: por definir", "Day complete": "Día completo",
    "Spectator tickets & event info ↗": "Entradas y datos del evento ↗", "Buy spectator tickets ↗": "Comprar entradas ↗",
    "🎟 Tickets not on sale yet": "🎟 Entradas aún no a la venta", "🎟 Buy tickets": "🎟 Comprar entradas", "🎟 Tickets & info": "🎟 Entradas e info",
    "Get the app": "Descarga la app", "Install": "Instalar",
    "Add this to your home screen for one-tap access to schedules and live results.": "Agrégala a tu pantalla de inicio para ver calendarios y resultados en vivo con un toque.",
    "Add the club app to your home screen; it opens to My teams.": "Agrega la app del club a tu pantalla de inicio; abre en Mis equipos.",
    "Add the club app (opens to My teams): tap the Share button in Safari, then \"Add to Home Screen\".": "Agrega la app del club (abre en Mis equipos): toca Compartir en Safari y luego \"Agregar a inicio\".",
    "🔔 Alerts for this team": "🔔 Alertas de este equipo", "🔔 Alerts": "🔔 Alertas", "Schedule, tickets and court changes": "Calendario, entradas y cambios de cancha", "Alerts for this team": "Alertas de este equipo",
    "You will get alerts when the schedule posts, tickets go on sale or a court changes.": "Recibirás alertas cuando se publique el calendario, salgan las entradas o cambie una cancha.",
    "On iPhone and iPad, alerts work from the home-screen app: tap Share, then \"Add to Home Screen\", and open it from there.": "En iPhone y iPad, las alertas funcionan desde la app en la pantalla de inicio: toca Compartir, luego \"Agregar a inicio\", y ábrela desde ahí.",
    "Alerts are turned off for this app. On iPhone: Settings, then Notifications, then Top Select, turn on Allow Notifications, then come back and turn the switch on. If Top Select is not in that list, delete this app icon, add it to your Home Screen again from Safari and tap Allow when asked.":
      "Las alertas están desactivadas para esta app. En iPhone: Configuración, luego Notificaciones, luego Top Select, activa Permitir notificaciones y vuelve a encender el interruptor. Si Top Select no aparece en esa lista, borra el ícono de esta app, agrégala de nuevo a tu pantalla de inicio desde Safari y toca Permitir cuando te pregunte.",
    "Alerts are blocked for this site. Allow notifications for it in your browser settings (the lock or settings icon by the address), then turn the switch on.":
      "Las alertas están bloqueadas para este sitio. Permite las notificaciones en la configuración del navegador (el candado o ícono junto a la dirección) y enciende el interruptor.",
    "🔔 Game-day alerts": "🔔 Alertas de partido", "🔔 Alerts on": "🔔 Alertas activadas", "🔔 Alerts are on": "🔔 Alertas activadas", "Turn on alerts": "Activar alertas",
    "Get a notification when schedules post, tickets go on sale or a court changes, for the teams in My teams.":
      "Recibe un aviso cuando se publique el calendario, salgan a la venta las entradas o cambie una cancha, para los equipos en Mis equipos.",
    "This browser cannot show alerts.": "Este navegador no puede mostrar alertas.",
    "Pick a tournament": "Elige un torneo", "Tournament ": "Torneo", "played": "jugados", "upcoming": "próximos", "Upcoming": "Próximamente",
    "match record": "récord de partidos", "titles": "títulos", "title": "título", "Completed": "Completados",
    "☆ Add to My teams": "☆ Agregar a Mis equipos", "★ In My teams": "★ En Mis equipos",
    "Results & bracket": "Resultados y llaves", "Live results": "Resultados en vivo", "Map": "Mapa",
    "Live now ": "En vivo ahora", "Upcoming ": "Próximo", "Entry pending": "Inscripción pendiente",
    "Nothing on the schedule yet.": "Aún no hay nada en el calendario.", "This week": "Esta semana", "Playing this week": "Juegan esta semana",
    "Teams": "Equipos", "teams": "equipos", "team": "equipo", "tournaments": "torneos", "No tournaments in the next 7 days.": "No hay torneos en los próximos 7 días.",
    "Pick your team. Tap ☆ on a team page to add it to My teams; add as many as you follow.":
      "Elige tu equipo. Toca ☆ en la página de un equipo para agregarlo a Mis equipos; agrega todos los que sigas.",
    "My teams": "Mis equipos", "My team": "Mi equipo", "Season complete": "Temporada terminada",
    "Today": "Hoy", "Tomorrow": "Mañana", "Finished": "Terminado", "Club": "Club", "Navigation": "Navegación", "National": "Nacional", "ranking": "ranking", "Florida rankings": "Rankings de Florida", "Florida rankings ›": "Rankings de Florida ›", "USA Volleyball Florida Region · girls": "USA Volleyball, Región Florida · niñas",
    "The Florida Region posts its first girls ranking report after the first Level I tournament, usually in mid-January. This page fills in automatically.": "La Región Florida publica su primer reporte de ranking de niñas después del primer torneo de Nivel I, normalmente a mediados de enero. Esta página se llena sola.", "Florida ranking": "Ranking de Florida", "First report in January": "Primer reporte en enero", "Not ranked": "Sin ranking", "Pull to refresh": "Desliza para actualizar", "Release to refresh": "Suelta para actualizar", "Refreshing…": "Actualizando…", "Ranks fill in with the first Florida Region report, usually in mid-January.": "Los rankings aparecen con el primer reporte de la Región Florida, normalmente a mediados de enero.", "Full age-group tables appear here once the report is out. This page fills in automatically.": "Las tablas completas por edad aparecen aquí cuando salga el reporte. Esta página se llena sola.", "Pages": "Páginas"
  };
  var TIER = { Gold: "oro", Silver: "plata", Bronze: "bronce", Flight: "nivel", Flights: "niveles" };
  var MON = { Jan: "ene.", Feb: "feb.", Mar: "mar.", Apr: "abr.", May: "may.", Jun: "jun.", Jul: "jul.", Aug: "ago.", Sep: "sep.", Oct: "oct.", Nov: "nov.", Dec: "dic." };
  var DAY = { Mon: "lun", Tue: "mar", Wed: "mié", Thu: "jue", Fri: "vie", Sat: "sáb", Sun: "dom" };
  var M = "(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)", D = "(Mon|Tue|Wed|Thu|Fri|Sat|Sun)";
  function ord(n) { return n + ".º"; }

  function dates(s) {
    s = s.replace(new RegExp(M + " (\\d{1,2})–" + M + " (\\d{1,2}), (\\d{4})", "g"), function (_, m1, d1, m2, d2, y) { return d1 + " de " + MON[m1] + "–" + d2 + " de " + MON[m2] + " de " + y; });
    s = s.replace(new RegExp("\\b" + D + ",? " + M + " (\\d{1,2})(?:, (\\d{4}))?", "g"), function (_, d, m, n, y) { return DAY[d] + " " + n + " de " + MON[m] + (y ? " de " + y : ""); });
    s = s.replace(new RegExp("\\b" + M + " (\\d{1,2})(?:–(\\d{1,2}))?(, (\\d{4}))?(?=$|[ ,·.)])", "g"), function (_, m, a, b, _y, y) { return a + (b ? "–" + b : "") + " de " + MON[m] + (y ? " de " + y : ""); });
    s = s.replace(/(\d{1,2}:\d{2}) ?(am|pm)\b/g, function (_, t, ap) { return t + (ap === "am" ? " a. m." : " p. m."); });
    return s;
  }

  var RX = [
    [/^(?:(?:Gold|Silver|Bronze|Flights?|Pools|Bracket|Final)(?:, | & |$))+$/, function (m) {
      var W = { Gold: "Oro", Silver: "Plata", Bronze: "Bronce", Flight: "Nivel", Flights: "Niveles", Pools: "Grupos", Bracket: "Llave", Final: "Final" };
      return m[0].replace(/Gold|Silver|Bronze|Flights?|Pools|Bracket|Final/g, function (w) { return W[w]; }).replace(" & ", " y "); }],
    [/^of (\d+) in Florida (\d+U)(?: · (.+) bid)?$/, function (m) { return "de " + m[1] + " en Florida " + m[2] + (m[3] ? " · bid " + m[3] : ""); }],
    [/^#(\d+)(?: of (\d+))? nationally \((.+)\)(?: · (.+))?$/, function (m) { return "#" + m[1] + (m[2] ? " de " + m[2] : "") + " a nivel nacional (" + m[3] + ")" + (m[4] ? " · " + dates(m[4]) : ""); }],
    [/^of (\d+)$/, function (m) { return "de " + m[1]; }],
    [/^National \((.+)\)$/, function (m) { return "Nacional (" + m[1] + ")"; }],
    [/^(Open|National|USA|American|Liberty|Freedom|Patriot) bid$/, function (m) { return "bid " + m[1]; }],
    [/^Report (.+) · (\d+) teams$/, function (m) { return "Reporte " + dates(m[1]) + " · " + m[2] + " equipos"; }],
    [/^From the Florida Region of USA Volleyball weekly ranking report \($/, function () { return "Del reporte semanal de ranking de la Región Florida de USA Volleyball ("; }],
    [/^official PDF$/, function () { return "PDF oficial"; }],
    [/^\)\. Top Select teams in gold; ▲▼ = change since the previous report\.$/, function () { return "). Equipos de Top Select en dorado; ▲▼ = cambio desde el reporte anterior."; }],
    [/^(.+) by age group$/, function (m) { return m[1] + " por categoría"; }],
    [/^Region ranking · (.+)$/, function (m) { return "Ranking regional · " + dates(m[1]); }],
    [/^Pool (\w+)$/, function (m) { return "Grupo " + m[1]; }],
    [/^(Gold|Silver|Bronze|Flight) Pool (\w+)$/, function (m) { return "Grupo " + TIER[m[1]] + " " + m[2]; }],
    [/^(Gold|Silver|Bronze) (\w)$/, function (m) { return EX[m[1]] + " " + m[2]; }],
    [/^(Gold|Silver|Bronze|Flights?) flight$/, function (m) { return "Nivel " + TIER[m[1]]; }],
    [/^Flight (\w+)$/, function (m) { return "Nivel " + m[1]; }],
    [/^Crossover (\d+)$/, function (m) { return "Cruce " + m[1]; }],
    [/^Round (\d+)$/, function (m) { return "Ronda " + m[1]; }],
    [/^(\d+)(st|nd|rd|th) place$/, function (m) { return ord(m[1]) + " lugar"; }],
    [/^Finished #(\d+)$/, function (m) { return "Terminó #" + m[1]; }],
    [/^(\d+) teams?$/, function (m) { return m[1] + (m[1] === "1" ? " equipo" : " equipos"); }],
    [/^(\d+[–-]\d+) so far$/, function (m) { return m[1] + " hasta ahora"; }],
    [/^So far: (.+)$/, function (m) { return "Hasta ahora: " + m[1]; }],
    [/^checked (.+)$/, function (m) { return "revisado " + dates(m[1]); }],
    [/^Record (.+)$/, function (m) { return "Récord " + m[1]; }],
    [/^Next: (.+)$/, function (m) { return "Próximo: " + tr(m[1]); }],
    [/^Live now: (.+)$/, function (m) { return "En vivo: " + tr(m[1]); }],
    [/^Live · (.+)$/, function (m) { return "En vivo · " + m[1]; }],
    [/^Updated (.+)$/, function (m) { return "Actualizado " + dates(m[1]); }],
    [/^ratio ([\d.]+)$/, function (m) { return "relación " + m[1]; }],
    [/^Ref: (.+)$/, function (m) { return "Árbitro: " + m[1]; }],
    [/^Ct (\w+)$/, function (m) { return "Can. " + m[1]; }],
    [/^Champion: (.+)$/, function (m) { return "Campeón: " + m[1]; }],
    [/^🏆 (.+) Champion$/, function (m) { return "🏆 Campeón " + m[1]; }],
    [/^(.+) pool & bracket$/, function (m) { return m[1] + ": grupos y llaves"; }],
    [/^(.+) home$/, function (m) { return m[1] + ": inicio"; }],
    [/^(.+) season$/, function (m) { return "Temporada " + m[1]; }],
    [/^In (\d+) days$/, function (m) { return "En " + m[1] + " días"; }],
    [/^Final · (.+)$/, function (m) { return "Final · " + tr(m[1]); }],
    [/^AM$/, function () { return "a. m."; }], [/^PM$/, function () { return "p. m."; }],
    [/^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)$/, function (m) { return DAY[m[1]]; }],
    [/^Add (.+) to your home screen for one-tap access to schedules and live results\.$/, function (m) { return "Agrega " + m[1] + " a tu pantalla de inicio para ver calendarios y resultados en vivo con un toque."; }],
    [/^Add (.+): tap the Share button in Safari, then "Add to Home Screen"\.$/, function (m) { return "Agrega " + m[1] + ": toca Compartir en Safari y luego \"Agregar a inicio\"."; }],
    [/^tap the Share button in Safari, then "Add to Home Screen"\.$/, function () { return "toca Compartir en Safari y luego \"Agregar a inicio\"."; }],
    [/^Schedules come from each tournament's registration list(?: and update daily)?; results update about every 20 minutes during play\. Updated (.+)\.$/,
      function (m) { return "Los calendarios vienen de la lista de inscripción de cada torneo; los resultados se actualizan cada 20 minutos aprox. durante el juego. Actualizado " + dates(m[1]) + "."; }],
    [/^Results from the tournament's official site(?: \(OTTO EVENT\))?, refreshed about every 20 minutes during play\. (.*)$/,
      function (m) { return "Resultados del sitio oficial del torneo, actualizados cada 20 minutos aprox. durante el juego. " + m[1]
          .replace("Live point scores aren't published; scores appear when a match ends.", "Los puntos en vivo no se publican; el marcador aparece al terminar cada partido.")
          .replace("Ratio = points won ÷ points lost.", "Relación = puntos ganados ÷ puntos perdidos.")
          .replace("Bracket scores show sets won; set scores underneath.", "En las llaves se muestran los sets ganados; debajo, el marcador de cada set.")
          .replace(/(.+) highlighted in gold\./, "$1 resaltado en dorado."); }],
    [/^tournament dates, locations, match times and court assignments can change, sometimes on short notice\. Always confirm with the official tournament site and your coach\. (.+) is an unofficial parent-run guide and is not affiliated with the tournament operators\.$/,
      function (m) { return "las fechas, sedes, horarios y canchas de los torneos pueden cambiar, a veces con poco aviso. Confirma siempre en el sitio oficial del torneo y con tu entrenador. " + m[1] + " es una guía no oficial hecha por padres y no está afiliada a los organizadores de los torneos."; }]
  ];
  var PH = [
    ["You will get schedule, ticket and court-change alerts for the teams in My teams. Tap to turn them off.", "Recibirás alertas de calendario, entradas y cambios de cancha para los equipos en Mis equipos. Toca para desactivarlas."],
    ["Alerts are on. Star ☆ a team to choose which alerts you get.", "Las alertas están activadas. Marca ☆ un equipo para elegir qué alertas recibes."],
    [" Alert ID: ", " ID de alertas: "], ["not registered yet", "aún sin registrar"], [" (no push token)", " (sin token)"],
    ["On iPhone, alerts work from the home-screen app: tap Share, then \"Add to Home Screen\", open it from there and turn on alerts.",
      "En iPhone, las alertas funcionan desde la app en la pantalla de inicio: toca Compartir, luego \"Agregar a inicio\", ábrela desde ahí y activa las alertas."],
    ["Alerts are turned off for this app. On iPhone: Settings, then Notifications, then Top Select, turn on Allow Notifications, then come back and tap Turn on alerts. If Top Select is not in that list, delete this app icon, add it to your Home Screen again from Safari and tap Allow when asked.",
      "Las alertas están desactivadas para esta app. En iPhone: Configuración, luego Notificaciones, luego Top Select, activa Permitir notificaciones y vuelve a tocar Activar alertas. Si Top Select no aparece en esa lista, borra el ícono de esta app, agrégala de nuevo a tu pantalla de inicio desde Safari y toca Permitir cuando te pregunte."],
    ["Alerts are blocked for this site. Allow notifications for it in your browser settings (the lock or settings icon by the address), then tap Turn on alerts.",
      "Las alertas están bloqueadas para este sitio. Permite las notificaciones en la configuración del navegador (el candado o ícono junto a la dirección) y toca Activar alertas."]
  ];

  function one(p) {
    if (Object.prototype.hasOwnProperty.call(EX, p)) return EX[p];
    for (var i = 0; i < RX.length; i++) { var m = p.match(RX[i][0]); if (m) return RX[i][1](m); }
    return dates(p);
  }
  function tr(s) {
    var t = s.trim(); if (!t || !/[A-Za-z]/.test(t)) return s;
    var out;
    if (Object.prototype.hasOwnProperty.call(EX, t)) out = EX[t];
    else {
      var whole = one(t);
      if (whole !== dates(t) || t.indexOf(" · ") < 0) out = whole;
      else out = t.split(" · ").map(one).join(" · ");
      for (var k = 0; k < PH.length; k++) if (out.indexOf(PH[k][0]) >= 0) out = out.split(PH[k][0]).join(PH[k][1]);
    }
    if (out === t) return s;
    var lead = s.match(/^\s*/)[0], trail = s.match(/\s*$/)[0];
    return lead + out + trail;
  }
  var SKIP = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, TEXTAREA: 1 };
  function walk(node) {
    if (node.nodeType === 3) { var v = node.nodeValue, n = tr(v); if (n !== v) node.nodeValue = n; return; }
    if (node.nodeType !== 1 || SKIP[node.nodeName]) return;
    ["aria-label", "title", "placeholder", "alt"].forEach(function (a) { var v = node.getAttribute && node.getAttribute(a); if (v) { var n = tr(v); if (n !== v) node.setAttribute(a, n); } });
    for (var c = node.firstChild; c; c = c.nextSibling) walk(c);
  }
  window.tsTr = tr;
  function start() {
    walk(document.body); if (document.title) document.title = tr(document.title);
    root.classList.remove("i18n-wait");
    new MutationObserver(function (ms) {
      ms.forEach(function (m) {
        if (m.type === "characterData") { var v = m.target.nodeValue, n = tr(v); if (n !== v) m.target.nodeValue = n; }
        else m.addedNodes.forEach(walk);
      });
    }).observe(document.body, { childList: true, subtree: true, characterData: true });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
