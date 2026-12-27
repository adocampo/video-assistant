# Changelog

All notable changes to **Video Assistant** are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.2.0] — 2026-12-27

### Added

- **Web player (TECHO5 Echo Shows)**: protected plugin content now plays on
  opted-in devices. An order flow (claim → approve → resolve → play) opens a
  launch page on the device, the owner approves with a code, VA resolves the
  target exactly once, and the page reports real presented frames before a
  session opens; manifest, segments and license are relayed so the browser
  never talks cross-origin (proven with real Widevine). Device availability
  (daemon, renderer, Widevine EME proof) is sealed server-side, deadlines
  keep their promise, and a vanished page retires its order cleanly. A global
  quality cap per player (presets, VOD transcode cap, webplayer ABR cap)
  rides every playback.
- **Route-A navigate orders**: a provider can hand over the device's own
  browser (`navigate` + a named profile), so a service signs itself in with
  its own Widevine — the road va-nfl takes: Netflix in Movies/Series with a
  per-device browser session, no DRM bypass, failures visible.
- **Where-to-watch**: the core reads TMDB's `watch/providers` for a
  configurable country (Settings → External, `whereCountry`) across every
  package — flatrate, free, ads, buy — so it sees what flatrate-only readers
  miss (in Spain: rtve, Pluto TV, Runtime). The TMDB-provider→plugin map is
  declared by the plugins (`tmdb_providers`), never hardcoded. TMDB details
  wear an «Other ways to watch» band whose logos jump straight into the
  plugin (the core resolves the title there; when catalogs drift, the honest
  stop is the search), and person cards wear a **cyan frame** on titles you
  don't own but stream in one of your services.
- **Discover (`GET /api/discover`)**: the picker's home in one call —
  continue watching (now cross-source: plugins lend their ledgers and rows,
  with progress bars and resume), on-TV-now, recently added, trending and
  premieres with real-precision dates, and a fifth row where every hub
  plugin lends its main showcase. Sections build concurrently on their own
  clocks: one slow source never eats a row again.
- **TV guide**: one unified program card for every click (Dispatcharr or
  plugins), the teleonline national XMLTV as the generic EPG for plugin
  channels (clean titles and episode synopses RTVE doesn't publish),
  «Next airings» for a title, and a TMDB matcher that survives Spanish EPG
  titles, branded block prefixes and three-digit serials.
- **Plugins**: tabs by declaration (a hub opens on its `main` apartado), row
  actions by declaration (`mutations` — the YouTube goodbye removes the tile
  in place), per-provider search, plugin-served icons, series-shaped fichas
  (seasons, T·E markers, episode pager) and a `discover` flag so a plugin's
  «Continue watching» can join the home row.
- **Playback**: hot audio/subtitle swap without losing position on every
  copy (Plex, files, Dispatcharr VOD, plugin relay); live has a real clock
  (program progress from the EPG); «from the beginning» lands on the cut in
  the browser and in native players; per-user subtitle style for the web
  player.
- **Web**: one detail template for every source (the Plex ficha treatment
  everywhere); the hero obeys switches — trailer and theme tune each with a
  voice, muted autoplay global, the trailer plays inside the hero with the
  cast riding along; the view's search box sweeps the plugins too, with
  cumulative source badges, multi-genre filters and state riding the route;
  person cards with marked filmography (green in library, purple partial,
  orange waiting, red canceled) answered from a cached pass — no more
  fan-out delay.

### Changed

- The server honors proxy headers: behind the reverse proxy, stream URLs are
  https and the embedded web player reaches the relay (mixed content no
  longer kills DRM playback).

### Fixed

- Dispatcharr token stampede: one refresh per account with a 429 retry —
  «On TV now» no longer loses its channels when the JWT expires.
- The relay's subtitle clock starts where the video's does after a hot
  track swap; trimmed playlists carry the spec
  `#EXT-X-START:TIME-OFFSET` so native players land on the cut.
- TMDB matching for single-word titles (a near-identical word now counts as
  similar, with the year guard ruling).
- Person-card filmography marks cached ten minutes (one while the VOD index
  is still building): the grid paints complete, not a title at a time.

## [1.1.0] — 2026-12-13

### Added

- **Plugins**: a full plugin system with isolation and a remote-catalog
  marketplace — install, update and remove providers (like Music Assistant).
  Plugins are first-class sources everywhere: a `kind='plugin'` play path with
  a header-relay playback endpoint, search fan-out across providers, generic
  browse with offset pagination, a `detail()` protocol with track selection
  and an episode pager, and a plugin panel in the web UI with the remote
  catalog. Daily-life integration: an enable switch when adding sources,
  Library→TV mixing and a provider filter in Movies/Series.
- **TECHO5 picker add-on**: provisioning goes through the real
  `addon_command` of the techo5-vass add-on, and the Echo Show path gets
  1-second remux fragments (stutter gone) and copy-MP4 for plugins.
- **Web UI**: global task bar, fresh resume and coloured sliders; cast
  photos and submit feedback that survives closing the detail sheet; TV
  polish — the missing i18n keys, selected filter chips in the primary
  colour, and plugin channels now ask which screen to play on (same popup
  as Dispatcharr) instead of grabbing the active player.
- Series ownership at a glance: posters in the library grid, the related-series
  rows and the TMDB pages wear a coloured frame that reads without hovering —
  **blue** airing with every season in (waiting for the next one), **purple**
  seasons missing, **green** finished and whole, **orange** cancelled yet
  whole, **red** cancelled with seasons that may never come out. The frame
  comes from one server-side pass (`/api/libstate`) that crosses the local
  season count with the TMDB status, so a whole grid costs a single request.
- README: screenshot gallery of the console and the web player.
- Rebranding: the short name moves from «va» to «vass» (à la Music Assistant).

### Changed

- **The entire codebase is now in English** — comments, docstrings, log
  messages, exception texts and UI strings, backend and frontend. Wire keys
  of external APIs and values matched against foreign-language content are
  data, not code, and stay untouched.

### Fixed

- Transcode: NVDEC surface exhaustion now degrades to no-hwaccel instead of
  dying; AVI seeking decodes from 0 (byte-cut was unreliable); always 8-bit
  with HDR tone-map (dumb hardware never paints High10/PQ).
- Playback: `play_media` retries with type «video» when Music Assistant
  rejects the MIME; if the ESPHome video service does not exist, fall back
  to the Android layer.
- The ownership frames never painted: the state map was a nested reactive Vue
  never unwrapped, so every frame silently stayed colourless.
- Discovery: the discovered config is rebuilt on every sweep.
- Players: PUT accepts name+services (HA→VA sync of renames).
- Portal: HLS straight to the Panel; the mp4 remux is kept for the Shows.
- DarrVOD: reconnect on the provider HTTP, and the oven's stderr is visible.
- The `vass.*` logger kept without a handler (log.info messages were lost).

## [1.0.0] — 2026-12-01

Initial public release.

- **Sources**: Plex (full metadata, watched/resume synced), file libraries —
  local/NFS/CIFS, with TV shows parsed from folders into a browsable library —
  and Dispatcharr for live TV (channels + EPG, MPEG-TS relay, VOD).
- **Players**: TECHO5 screens auto-discovered from Home Assistant, VA's own web
  player, any HA `media_player`, and groups for multi-room playback.
- **Transcode proxy**: server-side preparation per player profile — audio by
  language, burned-in or side subtitles (extracted and cached once),
  resolution and bitrate per device; NVENC when there is a GPU, CPU otherwise.
- **Watch state**: resume positions and watched flags shared with Plex;
  «continue watching» merges every source.
- **Web UI** with browse, search, EPG and per-player preferences, and an
  OpenAPI-documented JSON API (`/api/*`) that the
  [Home Assistant integration](https://github.com/adocampo/video-assistant-integration)
  is built on.
