# Video Assistant

> **What Music Assistant is to music, Video Assistant wants to be to video.**
> A video aggregator with **player profiles**: it knows what each screen can
> swallow and prepares the stream server-side (audio by language, burned-in
> subtitles, compatible codec and resolution) before the player ever sees it
> — then launches it on the device through Home Assistant.

![Video Assistant — Discover](docs/screenshots/discover.webp)

Voice in, video on the right screen, no app per device:

```
"play the movie Dune on the panel"  ──►  Home Assistant (Assist + LLM)
                                            │
                 ┌──────────────────────────┴──────────────┐
                 │ Video Assistant integration (HA)        │
                 ▼                                          │
      Video Assistant server ── resolves: direct play? ────┘
      (this repo)               transcode to the player's
      libraries · sources       profile? audio/subs? resume
      players · profiles        point?
                 │
                 └─► esphome.<dev>_play_video / media_player.play_media ─► screen
```

Everything the device receives is already digested by it: a TECHO5 Show gets
720p H.264/AAC with Spanish subs burned in if it needs them; a browser gets
whatever it can decode natively, remuxed when only the audio is in the way.

## Sources

What VASS can serve today:

| Source | Content | Notes |
|---|---|---|
| **Plex** | movies, shows, episodes | full metadata, posters, watched/resume state synced with Plex; multiple servers/libraries |
| **Files** (local, NFS, CIFS) | movie folders and **TV shows folders** | shows are parsed from the filesystem (`Show/Season 1/…S01E02….mkv`) into a browsable library with generated posters; resume works too |
| **Dispatcharr** (IPTV) | **live TV channels** + VOD | channel list + EPG guide («what's on La 1?»), MPEG-TS relay with per-player normalization, VOD with subtitle extraction |

Known walls: DRM services (Netflix/Disney/HBO — Widevine) are out of reach
today and their feasibility is doubtful, though we are looking into whether
something can be done; YouTube/Twitch would be a maintenance race.

## Players

A player is a screen VASS can launch on, with a **profile** describing what it
digests (direct-play codecs/containers, max height for the transcode):

- **TECHO5** ([techo5](https://github.com/adocampo/techo5) firmware on Echo
  Shows): discovered automatically from Home Assistant — VASS reads HA for
  devices exposing `esphome.<slug>_play_video` + state sensors and creates
  the player itself. Renames in HA propagate; new devices appear within ~2
  minutes, no restart.
- **Web**: VASS's own SPA player (any browser).
- **Generic**: any HA `media_player` (DLNA, Android boxes…) — play via
  `media_player.play_media`, everything through the proxy.
- **Groups**: several players played at once (multi-room video).

The [Home Assistant integration](https://github.com/adocampo/video-assistant-integration)
turns every player into a `media_player` entity with full voice control —
**that repo's README is the voice reference** (phrases for movies, series,
live TV, seek, continue-watching and the touch picker).

## Install

### Docker

```bash
git clone https://github.com/adocampo/video-assistant && cd video-assistant
# edit docker-compose.yml: port, volumes (your media paths, VASS_DATA_DIR), env
docker compose up -d --build
```

The image bundles the SPA, the FastAPI server and ffmpeg. GPU is optional:
with an NVIDIA card VASS uses NVENC/NVDEC; without one it falls back to CPU
(capped to 720p to keep real time).

### From source

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
(cd web && npm install && npm run build)          # SPA → vass/static
VASS_DATA_DIR=$PWD/data SUBCACHE=$PWD/data/subcache \
  .venv/bin/python -m uvicorn vass.server:app --host 0.0.0.0 --port 8099
# → http://localhost:8099  (first run: create the admin)
```

### Tests

```bash
.venv/bin/pip install -e '.[test]' && .venv/bin/python -m pytest
(cd web && npm test)
```

### Configuration (env)

| Variable | What |
|---|---|
| `VASS_DATA_DIR` | where the SQLite DB lives |
| `VASS_PUBLIC_URL` | base URL the **devices** use to reach VASS (streams, picker). Only needed when it differs from the host you browse with |
| `VASS_HA_URL` + `VASS_HA_TOKEN` | Home Assistant URL + a long-lived access token: enables HA login, player discovery and launching |
| `SUBCACHE` | subtitle extraction cache directory |
| `VASS_WEBPLAYER_ENABLED` | experimental: serves the lightweight web player pages under `/player/*` (demo page for the TECHO5 Echo bench). Off by default: the routes 404 |

### First steps

1. Open the web UI, create the admin.
2. **Settings → Sources**: connect Plex (base URL + token), add file sources
   (local/NFS/CIFS paths), and/or Dispatcharr (user/password) for live TV.
3. **Settings → API tokens**: create one (`vat_…`) for the HA integration.
4. Install the [HA integration](https://github.com/adocampo/video-assistant-integration#end-to-end-setup),
   point it at this server, and talk to your screens.

## What you get

- **Web UI**: browse every source with the player's eyes (posters, seasons,
  EPG), play in the browser or cast to any player, per-player audio/subtitle
  preferences, «continue watching» across sources, per-player advanced
  settings.
- **Transcode proxy**: ffmpeg + NVENC (or CPU) — audio by language, burned-in
  or side subtitles (extracted and cached once per item), resolution/bitrate
  per player profile, MPEG-TS relay for IPTV. **PGS (bitmap) subtitles are
  supported too**: burned in-stream with ffmpeg's sub2video (container PTS,
  so no desync), opt-in under Settings → System since the burn costs CPU.
- **Watch state**: resume positions and watched flags, shared with Plex when
  the item lives there; «continue watching» merges everything.
- **API** (`/api/*`, OpenAPI at `/docs`): search, play/stop/pause/seek,
  players, sources, EPG, watch list — what the HA integration is built on.
  Token auth (`Authorization: Bearer vat_…`).

## Gallery

<table>
  <tr>
    <td><img src="docs/screenshots/movies.webp" alt="Movies library" width="480"></td>
    <td><img src="docs/screenshots/tv-shows.webp" alt="TV shows library" width="480"></td>
  </tr>
  <tr>
    <td><sub>Movies, every source in one grid</sub></td>
    <td><sub>TV shows, seasons and watched state included</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/show-detail.webp" alt="Show detail" width="480"></td>
    <td><img src="docs/screenshots/episode-detail.webp" alt="Episode detail" width="480"></td>
  </tr>
  <tr>
    <td><sub>A show: seasons in the library, ratings, related series</sub></td>
    <td><sub>An episode: audio and subtitle streams, per source</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/play-on.webp" alt="Play on" width="480"></td>
    <td><img src="docs/screenshots/now-playing.webp" alt="Web player" width="480"></td>
  </tr>
  <tr>
    <td><sub><em>Play on</em>: any player, from any screen</sub></td>
    <td><sub>VASS's own web player</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/players.webp" alt="Players" width="480"></td>
    <td><img src="docs/screenshots/group.webp" alt="Group playback" width="480"></td>
  </tr>
  <tr>
    <td><sub>Players, discovered from Home Assistant, and recent playback</sub></td>
    <td><sub>A group: several screens played at once</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/sources.webp" alt="Sources" width="480"></td>
    <td><img src="docs/screenshots/add-source.webp" alt="Add source" width="480"></td>
  </tr>
  <tr>
    <td><sub>The library's sources: Plex, files, IPTV</sub></td>
    <td><sub>A new source: Plex, disk, NFS, CIFS, Dispatcharr</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/resume.webp" alt="Resume" width="480"></td>
    <td><img src="docs/screenshots/settings.webp" alt="Settings" width="480"></td>
  </tr>
  <tr>
    <td><sub>Resume, wherever the item lives and whatever played it last</sub></td>
    <td><sub>Settings</sub></td>
  </tr>
</table>

## Repository layout

```
video-assistant/
├── vass/                  ← FastAPI server
│   ├── routers/         ← /api: auth, sources, libraries, playback, watch, epg…
│   ├── transcode/       ← the proxy (core + router), NVENC/CPU
│   ├── playback.py      ← resolve (direct vs proxy) + launch on the player
│   ├── players.py       ← profiles and player JSON
│   ├── hadiscover.py    ← auto-discovery of HA screens
│   ├── fslib.py         ← file libraries (shows parsed from folders)
│   └── dispatcharr.py   ← IPTV/VOD client
├── web/                 ← SPA (Vue 3 + Vuetify), built into vass/static
├── Dockerfile / docker-compose.yml
└── docs/
    ├── architecture.md  ← endpoints and design decisions
    ├── plex-api.md      ← everything that hurts about the Plex 1.43 API
    └── screenshots/     ← the gallery above
```

## Status

**Under heavy development.** The sources above run daily in my own house,
but expect rough edges — what works in my setup may not work in yours.
Issues and reports welcome; the voice surface is the
[HA integration](https://github.com/adocampo/video-assistant-integration)
(HA 2026.11+). Jellyfin and more player profiles are on the roadmap.

## License

MIT
