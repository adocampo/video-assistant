# Transcode-proxy architecture (v0.1)

> **Historical in part.** The first sections describe the original stdlib-only
> transcode proxy, which now lives in `transcode-proxy/`. The server today is
> the FastAPI app in `vass/` (see "Repository layout" in the README). The later
> sections on direct play, auto-heal and TV multiplexing apply to it.

## What it is

An HTTP server in **pure Python stdlib** (no dependencies, no pip) that
orchestrates `ffmpeg` to serve Plex video adapted for players with minimal
capabilities. Every `/transcode` request builds a pipeline:

```
Plex (direct stream or local file) ─► ffmpeg ─► MPEG-TS over pipe ─► player
        NVDEC decoding (or CPU)     ├─ picks the audio track by language
        subtitle burn-in            ├─ downloads and burns text subs
        NVENC h264 encoding         └─ scales down when needed
```

## Endpoints

### `GET /transcode`

| Parameter | Req | Description |
|---|---|---|
| `src` | yes | Plex part URL **with token**: `http://host:32400/library/parts/<partID>/<ts>/file.mkv?X-Plex-Token=...` |
| `item` | yes | the item's `ratingKey` in Plex (that's where the streams come from; see plex-api.md) |
| `audio` | no | track language: `es`, `en`, `ja`, `fr`, `de`, `it`, `pt`, `ca`. Empty = the file's default track |
| `subs` | no | subtitle language to burn in (same codes). Empty = no subs |
| `fmt` | no | `ts` (default, MPEG-TS) or `mp4` (fragmented MP4) |
| `maxh` | no | max height (default 720). Only scales down |

Useful response headers:

- `X-Audio-Lang`: the language of the track finally chosen
- `X-Audio-Matched`: `1` if it matched what was asked, `0` if it fell back to default
- `X-Subs`: `1` burned · `pending` (being extracted, this time no subs) · `0` none available

Errors before headers are sent → `502` with JSON `{"error": ...}`.

### `GET /health`

`{"ok": true, "gpu": {"nvenc": bool, "note": str}, "sessions": N}`. The GPU
test runs once at startup (a 0.1 s encode of synthetic video with
`h264_nvenc`).

## Design decisions (and why)

**MPEG-TS by default.** The TECHO5 player accepts MP4/MKV/TS/HLS; TS is the
only thing that can be emitted over a pipe without the container "looking for
the moov" or needing fragmentation, and the player digests it without weird
buffering. `fmt=mp4` exists in case some player prefers it (fMP4 with
`frag_keyframe+empty_moov`).

**Local file reads when possible.** The container mirrors Plex's media mounts
(read-only), so the `file` field the Plex API returns is a valid path inside
the proxy. Benefits: no token on the ffmpeg command line, no HTTP round-trip
to Plex, and subtitle extraction runs at disk speed. If the file isn't
mounted, it falls back to the `src` URL over HTTP without issue.

**Subtitles: local extraction + cache, never block the stream.** Plex's
subtitle-conversion endpoint is dead (501, see plex-api.md), so subs are
extracted from the MKV itself with `ffmpeg -map 0:<index> -c:s srt -f srt`.
That implies reading the whole file (~20 s on a RAID for 4 GB) — and the Show
player gives up if it doesn't get data within ~15 s. Therefore:

1. Cached (`subcache/<streamID>.srt`)? → burn it and done.
2. Not cached? → extraction is launched in a **background thread** and this
   playback starts **without subs** (`X-Subs: pending`). The next one is
   instant. (Rejected alternative: block until extracted = player timeout.)

**`pick_sub` prefers full subtitles over `forced`.** Forced subs only carry
on-screen foreign text; if picked, users think the subs "are broken".
(Caught with a series whose first SRT was "Castellano Forzado".)

**Audio selection with fallbacks.** Language match (`languageCode` ISO-639-2
or `languageTag` ISO-639-1) → `selected` track → `default` track → first one.
It never fails because a language is missing: `X-Audio-Matched: 0` says so,
but it still plays.

**NVENC with CPU fallback.** At startup `h264_nvenc` is tried; with no GPU or
driver everyone gets `libx264 -preset veryfast`. GPU parameters:
`-hwaccel cuda` (decoding, auto-download to RAM so the `subtitles` filter can
be used), `h264_nvenc -preset p4 -rc vbr -b:v 2500k -maxrate 2500k -bufsize
6000k -g 50`. On a T400 that's comfortable for several 720p sessions.

**Session life tied to the connection.** Player stops = socket closed =
`BrokenPipeError` in the write loop = `proc.kill()` on the ffmpeg. There is no
teardown API. `MAX_SESSIONS=4` limit (returns 502 "proxy saturated" beyond it).

**No state beyond the cache.** `subcache/` is the only on-disk state (a host
volume). It can be deleted freely: it regenerates.

## Environment variables

| Var | Default | |
|---|---|---|
| `PORT` | 8098 | (8097 is taken by Music Assistant on many setups) |
| `MAXH` | 720 | default height |
| `VB` | 2500k | video bitrate |
| `MAX_SESSIONS` | 4 | concurrency |
| `SUBCACHE` | /subcache | subtitle cache path |

## Direct-play decisions, auto-heal and landmines (why "it used to play and now it doesn't")

The promise: **any video plays on any device**. Per-player settings (quality,
channels) fine-tune; they never gate whether something plays. Three layers
keep that promise, and none depends on per-movie settings:

1. **Direct-play decision with container, bit-depth and landmines.** It's not
   enough that the device decodes the codecs: it must know how to DEMOUNT the
   container. An Xvid+AC-3 inside an AVI passed the Show's codec filter
   (mpeg4 and ac3 are on its list) and died on the device with "invalid data
   found when processing input" or "there is no video in it" — the TECHO5
   player only demuxes MP4/MKV/TS. Every profile now declares
   `direct_containers` (and browsers declare theirs: Chrome doesn't demux AVI
   either); an unknown container or one missing from the list NEVER goes
   direct. Same for bit-depth: a 10-bit h264 (high10) doesn't pass either.
   The normalized route is the guaranteed baseline: **h264 + AAC + MPEG-TS**
   for devices (`/files/?stream=va&fmt=ts` or `/transcode`), fMP4 for the
   browser. If ffprobe can't probe the file (NFS down, exotic format), an
   external device doesn't play roulette either: it goes normalized.

2. **Auto-heal (`vass/autoheal.py`).** Heuristics fail; the safety net doesn't.
   The Show leaves the rejection reason in its HA `error_sensor`; the `watch`
   heartbeat (20 s) looks at live sessions and if a direct one just grew an
   error — or never started playing and there's an error — it relaunches the
   SAME session normalized (`force_proxy` on Plex, `stream=va` on files,
   `venc=1` bake for Dispatcharr VOD). The error sensor is sticky and repeats
   its text: the trigger demands a fresh error (`last_updated` after the
   session started) or a device that never got playing, so we don't relaunch
   videos the user stopped by hand. One repair per session: if the remedy also
   fails, the error shows and that's that.

3. **Learned landmines (`vass/landmines.py`).** Every healed failure records the
   combination (device kind + container [+codec]) in KV; next time that
   combination is born normalized and the device never sees the error at all.
   A whole container only gets burned after two different codecs fail inside
   it (one HEVC movie in MKV doesn't poison all MKVs). Clear it by deleting
   the `landmines` key from the DB.

## Known limits

- **PGS is not burned** (Blu-ray bitmap subtitles): text only
  (`subrip/srt/ass/webvtt/mov_text`).
- **AV1**: Turing doesn't decode it in hardware → CPU (`dav1d`); 720p is just
  about enough.
- **No catalog API** (that's v0.2): the proxy is "one item, one stream".
- The `src` travels with the token in the query (unencoded — Plex tokens are
  `[A-Za-z0-9_-]`, safe for `parse_qs`). LAN only, no auth of its own.
- If the client disconnects during background extraction, the extraction still
  finishes (and caches) — that's desired behavior.

## TV channel multiplexing (Dispatcharr)

Measured empirically (2026-11-21): **Dispatcharr already multiplexes** — N
clients asking for the same channel share **a single** connection to the IPTV
provider (netstat inside the Dispatcharr container: 4 consumers → 1 ESTABLISHED
connection to the provider; 2 different channels → 2). Factory behavior; no tee
needed in VASS.

Practical consequences with 3 contracted streams:

- One VASS channel can be watched on N devices (browsers, Show): all the
  `/play/darr/{src}/{uuid}` relays for that channel feed from a single
  provider stream.
- Each browser opens its own relay + ffmpeg (`-c:v copy -af aresample` for
  Web; `vh=` transcode for Show): ~1 CPU thread per consumer in copy mode,
  negligible.
- Web player state lives in the browser (reactive local state in
  `webplayer.js`): two browsers play different channels independently with no
  server coordination.
- Careful: other direct consumers of the provider (Plex, apps) each count;
  what doesn't add up is VASS's fan-out over one same channel.
