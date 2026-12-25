# COORDINATION — bugs del feature de reproducción (e98b7ad), verificados en vivo

Reportados por el owner la noche del 2026-12-14 (reproduciendo La 1 en el
Despacho vía relay HLS). El orquestador ha verificado cada causa contra el
stream real de RTVE. Prioridad del owner: **esto antes de terminar teleonline**
(o en cuanto teleonline esté commiteado, en commits separados).

## 1. «Ver desde el principio» aterriza en el directo (card y popup)

Causa doble, ambas confirmadas:

a) **Semántica del recorte invertida.** El web manda `start` = segundos
   **hacia atrás desde el borde vivo** (card: `now − program_start`;
   popup: `dvrSeconds`). `trim_media_playlist` corta los primeros `start`
   segundos **desde el principio de la ventana** (que ya está `dvr` s antes
   del borde). Con la peli empezada hace 47 min y ventana de 7200 s, recorta
   desde live−7200+2820 (26 min antes de la peli, mal); y el popup manda
   `start = dvrSeconds = 7200` → descarta la ventana entera → `seq >= anchor`
   → devuelve el playlist sin recortar → directo.
   **Arreglo:** el servidor debe convertir: `drop = max(0, ventana − start)`
   segundos desde la cabeza del playlist (el ancla absoluta sigue igual,
   calculada sobre `drop`). Con `start = ventana` → drop 0 → sale por el
   punto más antiguo. Con `start = back` → sale por el inicio del programa.
   Nunca dejar el playlist vacío (garantizar ≥1 segmento).

b) **Un playlist recortado sigue siendo "live"** (sin ENDLIST) y los
   reproductores nativos (Portal/ExoPlayer, y hls.js por defecto) saltan al
   borde vivo da igual lo que quede dentro. **Arreglo:** al recortar,
   inyectar `#EXT-X-START:OFFSET=-N` con `N = min(start, ventana)` (segundos
   del punto de corte al borde en el primer vistazo; el tag sólo se lee al
   cargar, así que basta escribirlo en cada snapshot). Comprobar que hls.js
   en el navegador también aterriza en el corte con `startTrimmed` (si
   `config.startPosition` lo pisa, ajustar playWeb).

Verificado en vivo: `probe_master` sobre
`https://rtvelivestream.rtve.es/rtvesec/la1/la1_main_dvr.m3u8` responde
`dvr=7200`, tracks OK — el probe NO es el problema. Tests nuevos: semántica
del recorte (start=back, start=ventana, start>ventana), EXT-X-START
inyectado, y el ancla sigue anclada cuando la ventana rueda.

## 2. Selector de audio/subtítulos: no cambia nada en el aparato

Verificado en vivo contra el master real de La 1: `_rewrite_hls` con
`audio=1` (ínt, lo que manda el popup: `String(a.index)`) y con lenguas
(`'qaa'`, `'spa'`) fuerza DEFAULT y quita rivales correctamente; `_hls_hit`
casa por índice. El backend está sano. Sospechas a cerrar con un test
end-to-end **a través del relay** (token nuevo → GET al master servido →
assert DEFAULT en la pista pedida), y luego:

- ¿la relanzada de `switchTracks` llega de verdad al aparato? (añadir log
  INFO con player_id, audio/subs y start en el POST /api/play).
- Ojo al caso muxed-vs-URI: «Castellano» es la pista muxed (dentro del
  vídeo); al elegir «Original» (URI) la línea muxed debe desaparecer (ya lo
  hace en el rewrite) — verificar que el Portal del Despacho no se queda en
  la pista muxed por caché del master (token nuevo ⇒ URL nueva ⇒ no debería).
- Cosmética: `qaa` no significa nada para el usuario; en `trackName`
  (TracksPopup) mostrar «V.O.» para `qaa`/`mul` y tal vez nombre en español
  de las lenguas comunes (es→Español, ca→Català…). Los datos del wire
  siguen intactos.

## 3. La barra de control no pinta progreso (0:00 / 0:00)

En reproducción live por relay `duration=0` y la barra se queda en
0:00/0:00. El `/api/play/now` ya manda `start_back` y `program_start`
(routers/playback.py ~1454). Arreglo en el web:

- La ficha debe pasar también `program_end` al target (lo conoce:
  `program.end`), y el servidor guardarlo en el token y mandarlo en el now
  igual que `program_start`.
- Con `program_start`/`program_end`: barra = progreso real del programa
  (elapsed/total, punto rojo de LIVE). Sin ellos pero con DVR: barra
  relativa a la ventana (start_back..dvr). Ni lo uno ni lo otro: «LIVE»
  estático, nunca 0:00/0:00.

## 4. «Next on TV» muestra «A continuación», no cuándo repiten el título

El owner lo pide claro: **cuándo vuelven a dar ESTE programa/serie**, no la
siguiente emisión del canal. Cambios:

- La sección debe buscar el título en la rejilla completa (Dispatcharr
  `epg.search` hoy; teleonline `upcoming(title)` en cuanto esté — encaja
  con tu tarea actual, úsalo como fuente primaria para canales plugin).
  Coincidencia por título normalizado, franjas futuras nada más.
- Si no hay emisiones futuras del título: **ocultar la sección** (para una
  peli que no repiten, la respuesta correcta es nada, no «Noticias 24 H»).
- El `epg.upcoming` del plugin (rejilla del canal) ya no vale como
  «Next on TV»; si algo de él sobra en el card, fuera.

## Verificación en el aparato (la pantalla del Despacho se puede capturar)

El orquestador puede hacer screenshot de la pantalla del Despacho (techo5,
192.168.1.104) bajo demanda: `http://192.168.1.104:8181/screen.png?key=<k>`
con `k` en `/data/misc/techo5/state.json` del aparato (campo
`security.screen_key`, legible por SSH root). Pedídsela al orquestador al
cerrar cada bug: «desde el principio» debe verse arrancando con el programa
(y no en el teletexto del directo), y el cambio de pista debe reiniciar la
emisión con la pista nueva. El orquestador guarda las capturas en
/tmp/opencode/shots/.

## Reglas

Código en inglés; literales de datos en español (lenguas, nombres de
pista) son datos. Sin dependencias nuevas. No reiniciar el 8099 (lo hace el
orquestador). Suite pytest verde. Commits separados por bug, referencing
this file. Al cerrar: actualizar este fichero con la causa real de cada uno
y nota al INBOX del orquestador.

---

## Cierre — 2026-12-14 (causa real y arreglo de cada uno)

**§1 — a4a0ffb.** Causa real: las dos sospechas eran ciertas. `trim_media_
playlist` cortaba `start` segundos desde la cabeza de la ventana (semántica
de offset absoluto) cuando el web manda `start` hacia atrás desde el borde
vivo; con `start = dvrSeconds` el ancla caía más allá del playlist y
`seq >= anchor` devolvía el playlist intacto → directo puro. Arreglado:
`drop = max(0, ventana − start)` con el ancla calculada sobre el drop, el
último segmento nunca cae (playlist jamás vacío), y cada snapshot recortado
lleva `#EXT-X-START:OFFSET=-min(start, ventana)` (debajo del MEDIA-SEQUENCE)
para ExoPlayer/ffmpeg. En el navegador no hizo falta tocar `playWeb`: hls.js
ignora EXT-X-START, pero `playPluginItem` ya lanzaba con `startTrimmed`
(`fromStart` → `currentTime = 0` en MANIFEST_PARSED), que aterriza en el
corte porque el relay recorta de verdad. Tests: start=back, start=ventana,
start>ventana, ancla al rodar la ventana, nunca vacío, tag inyectado.

**§2 — 60a960b.** El rewrite estaba sano (confirmado aquí también): el aguje
ro real era la falta de evidencia end-to-end. Añadidos tres tests que pasan
por el relay entero (token nuevo → `_plugin_m3u8` → master servido): la
pista pedida sale DEFAULT con las rivales fuera, por índice y por lengua, y
sin selección el master sale "lean" a propósito (solo muxed). Log INFO en
`POST /api/play` (player, target, audio/subs, start) para ver la relanzada
del `switchTracks` desde el log del servidor. Cosmética: `trackName` ahora
traduce lenguas sueltas (es→Español, ca→Català…, qaa/mul→V.O.); el wire no
se toca. Pendiente de una pasada en vivo del owner (Portal del Despacho):
si aún se queda en la pista muxed, el log dirá si la relanzada llega.

**§3 — 32ef1bf.** Causa real: el target nunca llevaba `program_end` (la ficha
lo conocía y lo tiraba) y la barra no tenía rama para live sin duración.
Ahora `program_end` viaja target → token → `/api/play/now`, y `liveProg` en
PlayerBar pinta: progreso real del programa (elapsed/total + chip LIVE) con
el reloj de la guía; DVR relativo (`dvr − start_back`) sin él; chip LIVE
estático si no hay nada. Nunca 0:00/0:00 con algo sonando. Cubre barra
colapsada y ambos fullscreen, web y aparatos externos.

**§4 — 64fb962.** Causa real: la ficha priorizaba `program.upcoming` (la
rejilla del canal disfrazada de «Next on TV»). Fuera como fuente: ahora
teleonline `upcoming(title)` primero para canales plugin (ya commiteado,
6045879), luego la búsqueda por título de Dispatcharr (`/api/tv/upcoming`,
que ya existía), y sección oculta si el título no repite en 7 días.

Suite: 106 tests verdes; `npm run build` verde. Sin dependencias nuevas, sin
tocar el 8099.

---

## Segundo cierre — 2026-12-14 (ronda del navegador y pistas adelantadas)

El owner revalidó el lote en el aparato pero encontró dos huecos que el cierre
de arriba dejó vivos, más el rótulo negro de la ficha de Clan. Tres commits:

**§1 (navegador) — f6e30a8.** El cierre anterior daba el navegador por bueno
(`startTrimmed` → `currentTime = 0` en MANIFEST_PARSED) y no lo era: el seek
caía sobre un buffer vacío (el `<video>` nuevo ya estaba en 0 — no-op), y
luego hls.js sincronizaba al borde vivo igual. Y el tag que escribíamos,
`#EXT-X-START:OFFSET=-N`, **no es el atributo de la spec**: la spec y hls.js
(1.2+) parsean `TIME-OFFSET`; `OFFSET` era decoración que nadie leía. Causa
doble, arreglo doble: el tag ahora es `#EXT-X-START:TIME-OFFSET=-N` (lo leen
hls.js, ExoPlayer y ffmpeg), el **master** también lo lleva cuando el token
tiene corte (hls.js prioriza el offset del multivariante para que main,
audio y subtítulos arranquen juntos), y `createHls` fija
`startPosition: 0` en hls.js con streams recortados (más un snap a cero
one-shot al primer FRAG_BUFFERED por si algo sigue derivando al borde).
Verificado en vivo con Clan: master y variante recortada (seq 8257, 120
segmentos) salen con el tag spec.

**Pistas adelantadas — f32e93c.** Reporte del owner (nota INBOX 16:20-a):
tras cambiar pista en caliente los VTT van un pelín por delante. El origen
RTVE está probablemente sincronizado (reloj VTT == PTS del vídeo, mismo
espacio sn), pero el relay dejaba que **cada playlist calculase su propio
ancla** la primera vez que se servía: la ventana de subtítulos va un segmento
por delante de la de vídeo (y en el cambio en caliente se ve aún más tarde),
así que la cabeza recortada de subs caía en un segmento absoluto distinto y
el reloj absoluto del VTT (X-TIMESTAMP-MAP LOCAL:0/MPEGTS:0) jugaba ese hueco
como subtítulos adelantados. Arreglo: **un corte por token** — la primera
ancla del token es compartida; toda playlist cuyo espacio sn la contiene
ancla al mismo segmento absoluto (las que tengan espacio sn propio siguen con
su aritmética). Verificado en vivo: variante y subs servidos al mismo
`MEDIA-SEQUENCE` (8282).

**Ficha de Clan sin póster — 6f6df99.** No era del relay: `match_program`
enviaba a TMDB el título del EPG tal cual («Una casa de locos T2 E7 · De
armas tomar; La foto completa») — el hint T/E se cortaba pero el título del
episodio se quedaba en la query y TMDB no encontraba nada (negativo cacheado
24 h). La query ahora **para en el hint** (lo que viene detrás es el título
del episodio, nunca de la serie; un subtítulo ANTES del hint sigue
perteneciendo al nombre EPG). De paso: el regex del hint solo tragaba
episodios de 2 dígitos — las diarias («La Promesa T1 E968») no cogían ni
hint; ahora hasta 3. Caché de match a v3 (los negativos viejos caducan hoy).
Verificado en vivo: «Una casa de locos» casa (The Loud House, ep 7 fijado,
póster) y «La Promesa» también.

Suite: 134 verdes. Servidor 8099 reiniciado con los tres commits (el owner
autorizó el reinicio esta ronda, nota INBOX mediante). Pendiente de la nota
16:20: el apartado (b) — «desde el inicio» cae unos segundos antes del
capítulo real porque `program_start` de la rejilla incluye sintonías del
corte anterior — sigue abierto (limite de la rejilla documentado).
