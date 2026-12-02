# Changelog

All notable changes to **Video Assistant** are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Series ownership at a glance: posters in the library grid, the related-series
  rows and the TMDB pages wear a coloured frame that reads without hovering —
  **blue** airing with every season in (waiting for the next one), **purple**
  seasons missing, **green** finished and whole, **orange** cancelled yet
  whole, **red** cancelled with seasons that may never come out. The frame
  comes from one server-side pass (`/api/libstate`) that crosses the local
  season count with the TMDB status, so a whole grid costs a single request.
- README: screenshot gallery of the console and the web player.

### Fixed

- The ownership frames never painted: the state map was a nested reactive Vue
  never unwrapped, so every frame silently stayed colourless.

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
