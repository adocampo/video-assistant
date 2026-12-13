# Changelog

All notable changes to **Video Assistant** are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
