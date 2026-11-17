# Integración con Home Assistant

## El script: `script.plex_a_despacho`

Vive en el repo `~/development/home-assistant/config/scripts.yaml` (commit
inicial `fd08571`, v2 con proxy `6b536b0`). Es la «capa de orquestación» hasta
que exista el `/search` del v0.2.

### Campos

| Campo | Tipo | Notas |
|---|---|---|
| `consulta` | text | título a buscar (vacío = última añadida; fallback a `input_text.plex_busqueda`) |
| `libreria` | select | Movies / Documentales / Películas Anime / Películas infantiles / Tutorials |
| `audio` | select | `""` defecto · `es` · `en` · `ja` |
| `subs` | select | `""` sin subs · `es` · `en` · `ja` |

### Lógica de elección (resumen del Jinja)

1. Consulta a Plex: 250 más recientes de la librería con `includeDetails=1`.
2. Filtra por título (`consulta` en minúsculas, substring).
3. `ns.direct` = primera versión **direct-play** para el Show
   (videoCodec h264/msmpeg4v3/mpeg4/mpeg2video, audioCodec aac/mp3/ac3/eac3,
   ancho ≤1920). `ns.any` = primera versión a secas.
4. Elección: si `audio` o `subs` pedidos explícitamente → **siempre proxy**
   (`ns.any`); si no, directa si existe, si no proxy.
5. `play_video` con `url_final` (directa o `http://192.168.1.100:8098/transcode?...`).
6. Nada encontrado → `persistent_notification.plex_despacho_sin_resultado`.

El `src` del proxy se construye **sin url-encode**: funciona porque tokens Plex
son `[A-Za-z0-9_-]` y las keys no llevan `&`. Si algún token raro lo rompe,
codificar con `urlencode`… que no existe en Jinja de HA → tocaría pasar los
componentes por separado (`host`, `key`, `token`).

### Dependencias en el repo HA

- `rest_command.plex_http` en `configuration.yaml` — **un `rest_command:` vacío
  no carga la integración**, tiene que definir al menos un comando con nombre.
  `timeout: 45` (queries frías de Plex).
- Secreto `plex_token_despacho`.
- El reproductor: acciones ESPHome `esphome.despacho_play_video|stop_video|...`
  y sensores `sensor.despacho_despacho_video_state|title|error`. El master switch
  `switch.despacho_despacho_video` debe estar ON para que reproduzca.

## Voz (Assist / Mephisto)

- Pipeline preferido: `assist_pipeline.pipelines` → engine
  `conversation.mephisto_halogen_halogen_qwen3_8_flash_next_ai_agent` (lang es).
- El script está **expuesto a Assist** (entity registry option
  `conversation.should_expose: true`). Los `selector` de los campos llegan al
  LLM como slots: Mephisto rellena `consulta`/`libreria`/`audio`/`subs` del
  lenguaje natural sin configuración extra. Frases verificadas:
  - «pon en el Show del despacho la última peli de documentales»
  - «pon Criaturas luminosas en el Show del despacho con subtítulos en español»
  - «pon Supergirl en el despacho» (prueba con audio=es/en)
- **Defecto conocido**: a veces Mephisto narra mal el resultado («no lo he
  encontrado…» mientras suena) porque el script no devuelve texto al intent.
  Mejora posible para v0.2: que el script devuelva/haya algo legible (p. ej.
  sensor `last_played` o `response` en el script) para que el agente narre bien.
- Si el script está corriendo (`mode: single`, `max_exceeded: silent`), las
  llamadas extra de Mephisto se ignoran en silencio — no lo cambies a `restart`
  o verás dobles lanzamientos cuando el agente reintente.

### Probar voz sin hablar

```python
# websocket, tras auth:
{"type": "conversation/process",
 "text": "pon en el despacho la última de documentales",
 "agent_id": "conversation.mephisto_halogen_halogen_qwen3_8_flash_next_ai_agent"}
```
Ojo: `text`, no `input` (renombrado en 2026.x). Sin `agent_id` usa el pipeline
preferido… que a veces cae al agente default en inglés — para pruebas
deterministas, pasa `agent_id` siempre.

## Rarezas de HA 2026.x (websocket/API) — todas en carne propia

| Cosa | 2026.x |
|---|---|
| `rest_command` `response_variable` | el JSON está en `plex['content']`, **no** en `response.json` |
| websocket `auth` | el mensaje **no lleva `id`** |
| `config/entity_registry/list` | >1 MB → cliente `websockets` con `max_size=None` |
| exponer a Assist | `homeassistant/expose_entity` con `entity_ids` + `assistants:["conversation"]` (el `options` de `config/entity_registry/update` ya no vale para esto) |
| `pipeline/list` | **no existe** → leer `.storage/assist_pipeline.pipelines` por SSH |
| `conversation/process` | campo `text`; sin `name` |
| `trace/list` / `trace/get` | usan `item_id` (no `domain_id`) |
| Lovelace | no hay REST: websocket `lovelace/config` + `lovelace/config/save` (url_path `"lovelace"`) |
| `input_text.create` | no existe como servicio |
| `first(n, true)` de Jinja | no existe; usa slicing `b[:120]` |

## Protocolo del repo HA (obligatorio)

`scripts/pull.sh` → `backup.py --reuse 12 "pre-<motivo>-<fecha>"` (necesita
`.env` cargado) → editar → `check.sh <fichero>` → `deploy.sh <fichero>` (reinicia
HA, espera ~20 s antes de verificar) → commit con mensaje denso. `.storage` **no**
está trackeado: los cambios de entity registry/lovelace son runtime y no pasan
por el repo.
