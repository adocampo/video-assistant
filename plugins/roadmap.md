# Plugin `va-streaming` — streaming de servicios DRM (Netflix, Disney+) vía Chromium

> Estado: **plan cerrado, pendiente de spike (F0)**.

## La idea

Decirle a Assist *«pon en la pantalla X el vídeo de Netflix Y»* y que acabe
reproduciéndose —incluso en reproductores tontos como el TECHO5— sin app nativa
en el destino.

El core del VA dice «DRM: imposible», y es cierto para **extraer el stream**
(Widevine). Pero no hace falta extraerlo: **Chromium es un reproductor Widevine
licenciado**. El plugin no toca el stream cifrado: hace que un Chromium gestionado
reproduzca el título (con la sesión del usuario) y **retransmite la salida ya
decodificada** del propio navegador, igual que un mando a distancia controla un
reproductor.

Por qué es posible capturar: Widevine **L3** (el nivel de Linux desktop) descifra
en software, sin secure video path → los fotogramas decodificados son memoria
normal, capturables con x11grab/pipewire. Es la razón de que Netflix limite L3 a
**720p SDR estéreo** — techo duro, no negociable. Para el TECHO5 (Echo Show 5,
960×480) es irrelevante; para una TV sería downgrade frente a la app nativa.

### Lo que NO se hace (y por qué)

| Idea | Veredicto |
|---|---|
| Chromecast por *mirroring* de pestaña con DRM | ❌ Netflix detecta la ruta de cast y la bloquea (pantalla negra) |
| WebRTC al reproductor | ❌ En LAN, MPEG-TS por HTTP hace lo mismo sin señalización — y ya es el contrato de `/transcode` |
| DLNA | 🟡 Solo otro envase del mismo stream capturado; no es una vía alternativa |
| Chromium embebido dentro del proceso de VA (CEF/Electron) | ❌ Widevine en CEF Linux es un infierno y acopla la fragilidad al servidor. La variante sana: Chromium **gestionada como sidecar** (lanzar/controlar/matar vía CDP) |
| Capturar para **redistribuir** (no para pantallas propias) | ❌ Fuera de alcance, aquí y en ningún sitio |

### Nota legal

Violar el ToS de las plataformas es seguro que ocurre; capturar salida de DRM
roza además las leyes anti-evasión (DMCA 1201 / InfoSoc art. 6). Uso personal en
dispositivos propios: riesgo práctico bajo (lo peor realista es acción sobre la
cuenta). Decisión consciente del proyecto; el diseño en plugin permite apagarlo
de una.

## Arquitectura

```
Assist/SPA ─► VA (samael) ─► plugin va-streaming ─► AGENTE de captura (malevolo, configurable)
                                │                      │  farm: Xvfb + Chrome(CDP) + ffmpeg
                                │                      └─► http://malevolo:PORT/stream/{id}  (MPEG-TS)
                                └─ JustWatch: título → servicio + deep link

TECHO5 ◄── play_video(esa URL) ── guion HA actual (cero cambios en el Show)
```

**El host de captura es configurable** (no un requisito de recursos del host de
VA): VA vivirá en samael (16 GB justos) y la granja quiere ~1,5 GB/sesión +
NVENC, así que el plugin nunca orquesta Chrome en máquina ajena a mano — habla
con un **agente de captura** por HTTP. Si algún día VA se muda a una máquina
fuerte, el agente pasa a ser localhost y nada más cambia.

### Piezas

1. **Core — `va/plugins.py`** (único cambio en el repo)
   - Descubrimiento por entry-points (`group="va.plugins"`).
   - Interfaces mínimas: `Provider.search(q) → [Item{service, title, deep_link, poster}]`,
     `PlayerDriver.play/stop/now`, registro de routers FastAPI, hooks de
     arranque/paro, contribución a `now_playing`.
   - Nada de lógica de streaming en el core.

2. **Paquete `va-streaming`** (repo aparte, `pip install -e` en el venv de VA)
   - `resolve.py` — JustWatch (API no oficial): título → qué servicio lo tiene +
     deep link exacto. Fallback a mapeo manual por título.
   - `services/netflix.py`, `services/disneyplus.py` — plantilla de deep link
     (`netflix.com/title/<id>`, `disneyplus.com/search/<t>`), comprobación de
     sesión viva, rarezas de cada servicio.
   - Driver de reproductor nuevo: `kind: "captured"` (config: URL del agente).
   - Routers propios (estado de sesiones, login).

3. **Agente de captura** (mismo paquete, entry-point propio, systemd en el host)
   - `POST /session {url}` → arranca Xvfb + Chrome
     (`--user-data-dir=<perfil>` — obligatorio desde Chrome 136 para CDP —,
     `--remote-debugging-port`, `--autoplay-policy=no-user-gesture-required`),
     attach CDP, `Page.navigate`, `Media.play`; lanza ffmpeg
     (x11grab + monitor PipeWire → NVENC h264 → MPEG-TS por pipe) y expone
     `GET /stream/{id}` con el mismo contrato de contenido que `/transcode`.
   - `DELETE /session/{id}` (teardown completo), `GET /sessions`.
   - `cdp.py` — cliente CDP mínimo: `Page.navigate`, dominio `Media`
     (`playerInfoChanged` → título/posición/estado; `play/pause/setCurrentTime`
     → control). **Cero scraping de DOM por diseño.**
   - noVNC (x11vnc + websockify) sobre el Xvfb: login único desde la SPA de VA;
     cookies persisten semanas en el perfil.
   - Límite de sesiones concurrentes (patrón `MAX_SESSIONS` del proxy).
   - Requisitos del host documentados (Chrome + Xvfb + ffmpeg con NVENC +
     ~1,5 GB/sesión), no autoimpuestos.

### Matriz de entrega (el «pantalla X» de Assist)

| Destino | Ruta | Calidad |
|---|---|---|
| TECHO5 / reproductores tontos | captura → TS (contrato actual) | 720p — de sobra para el Show |
| Navegador (SPA de VA) | captura → fMP4 | 720p |
| Android TV / Chromecast GTV | **sin capturar**: DIAL lanza la app nativa (`pychromecast`) | L1 completo: 4K HDR — mejor y cero fragilidad |
| TV con DLNA | el TS capturado por DLNA | 720p, opcional |

VA elige captura vs DIAL según el `kind` del reproductor.

## Mapa de fragilidad

| Pieza | Rompe | Mitigación |
|---|---|---|
| Deep links (`netflix.com/title/…`, `disneyplus.com/search/…`) | Casi nunca | — |
| CDP + dominio `Media` | Prácticamente nunca | API estable de Chrome |
| Widevine L3 en Linux | Nunca (política de negocio de Netflix) | — |
| Flag de autoplay | Rara vez | Fallback: `Media.play` por CDP |
| Sesión/login caído | Semanas/meses | re-login por noVNC; health-check por sesión |
| Anti-bot / anti-automatización | **El riesgo real** | CDP plano sobre Chrome real (sin flag `webdriver`), perfil con uso normal |
| JustWatch API | De vez en cuando | Fallback a mapeo manual |
| Scraping DOM | Todo lo que se pueda | **Evitado por diseño** |

Todo lo frágil vive en el plugin: se actualiza el paquete y se reinicia VA sin
tocar el core.

## Fases

- **F0 — Spike en malevolo (sin tocar nada)** — Xvfb + Chrome + Netflix a mano;
  navegar por CDP a un título y reproducir; `ffmpeg` graba 60 s. Veredictos:
  **sync A/V** (el riesgo duro: x11grab + monitor PipeWire con
  `-use_wallclock_as_timestamps`, colas grandes), autoplay real con deep link,
  comportamiento de Disney+, y qué hace Netflix con el perfil en Xvfb.
  Go/no-go honesto.
- **F1 — MVP vertical** — agente + plugin; «pon *Y* en el despacho» (guion de HA)
  → Show reproduciendo TS capturado. Sin control todavía.
- **F2 — Estado y control** — dominio `Media` → `now_playing` en la SPA,
  play/pause/seek; login por noVNC desde la SPA; límite de sesiones.
- **F3 — Voz completa** — JustWatch como `Provider` unificado («¿dónde está Y?»
  responde Plex y streaming).
- **F4 — (apuntada, no planificada)** — driver DIAL para Chromecast/Android TV
  con calidad nativa; DLNA como envase extra; más servicios (HBO/Prime).

## TODO del plugin (futuro)

- [ ] Driver DIAL (`pychromecast`): `kind: "dial"`, app nativa con L1 completo.
- [ ] DLNA como formato de entrega del TS capturado.
- [ ] Más servicios: HBO Max, Prime Video, Movistar+.
- [ ] «Seguir viendo» de los servicios (vía Media domain / perfiles).
- [ ] Re-login asistido cuando el health-check detecte sesión muerta.
