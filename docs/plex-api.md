# Plex API notes (1.43.x, verified 2026-11-17)

Everything we learned the hard way.

## Pin flow (plex.tv/api/v2)

- The v2 API lives on **`plex.tv`**, not `myplex.tv` (that one is the web
  frontend and returns HTML).
- `POST /api/v2/pins?pin=XXXX` answers **bare JSON** (no `MediaContainer`)
  with `{id, code, authToken, ...}`; Plex generates the 4-char code itself.
- `GET /api/v2/pins/{id}`: `authToken` null = pending; 404 = expired.
- `GET /api/v2/resources` also returns a **bare JSON list**.

## JSON: ask for the Accept header or it eats your XML

Plex answers **XML by default**. Without `-H "Accept: application/json"` JSON
parsers blow up with "Expecting value: line 1 column 1" (which looks like an
empty response; it isn't).

## The metadata structure that matters

```
/library/sections/                          → libraries (key → title)
/library/sections/<key>/all?query=<t>       → DEAD in 1.43: the query is
                                              ignored and the whole section
                                              comes back
/library/search?query=<t>&sectionID=<key>&types=1|2
                                              → the real search (1=movie, 2=episode).
                                              Returns MediaContainer.SearchResult[]
                                              with {score, Metadata} (a dict, not a list!)
/library/sections/<key>/all?X-Plex-Container-Size=250&sort=addedAt:desc&includeDetails=1
                                              → the "recently added" with streams included
/library/metadata/<ratingKey>?includeDetails=1
                                              → full item with Media[]→Part[]→Stream[]
```

- Keys are **capitalized**: `MediaContainer`, `Metadata`, `Media`, `Part`, `Stream`.
- `includeDetails=1` is what puts each `Part`'s `Stream` list into the response.
- **`/library/parts/<id>` is NOT metadata: it serves the binary file** (and
  keeps streaming until your timeout). For part details, go to
  `/library/metadata/<ratingKey>?includeDetails=1` and find the Part by `id`.
  (Classic bug: building the URL with `?includeDetails=1?X-Plex-Token=` — two
  `?` = Plex doesn't see the token = 401. Use `&`.)
- Global `/library/search?query=…`: unreliable (it missed a show that
  `sections/1/all?query=` found). Use it as a hint, never as truth.
- Cold queries on big sections take **~10 s**; under disk load they can pass
  20. Budget your client timeouts accordingly (45 s works).

## Stream fields we use

| Field | Note |
|---|---|
| `streamType` | **1=video, 2=audio, 3=subtitle** (don't trust old docs saying 0=video) |
| `index` | **the stream's ABSOLUTE index in the container** — maps 1:1 to ffmpeg's `-map 0:<index>`. Not 1-based per type |
| `language` / `languageTag` / `languageCode` | "Español" / `es` / `spa` — match by tag or code |
| `default`, `selected` | default/chosen tracks — the proxy's fallbacks |
| `forced` (subs) | forced subtitle = on-screen text only; **prefer the full one** |
| `codec` (subs) | `srt`/`subrip`/`ass` are burnable; `pgs`/`hdmv_pgs_subtitle` are NOT |
| `file` (Part) | a path **inside Plex's container** — with mirrored mounts it's valid as-is in the proxy |

Real example (Sense and Sensibility): hevc video at `index 0`, opus audio at
`index 1..3` (the Spanish one is 1 and `default+selected`!), subs at
`index 4..7` (srt es, pgs es, srt en, pgs en).

## What you CANNOT do (tested to exhaustion)

- **Plex does not transcode for anonymous clients.** Tested four ways
  (`stream.mkv` with parameters, `Accept-*` query params, `Accept-video-codecs`
  headers, legacy PHT client headers): it always answers direct-play of the
  original. It only transcodes for clients it recognizes (Plex Web/official
  apps). A client that "only knows how to request a URL" has no way to
  convince it. → That's why this proxy exists.
- **Subtitle conversion via API is dead**: `/library/streams/<id>?format=srt`
  (and `.srt`, `format=ass`, with client headers) → **501 Not Implemented** in
  1.43. There is no HTTP way to get an SRT without reading the whole MKV.
- **Plex's DLNA is useless in a host-network setup**: the "Plex DLNA Server"
  child process dies in a loop with `Unable to start UPNP server: -20105`
  because something else (e.g. Home Assistant on host network) already holds
  UDP 1900 (SSDP). Two `network_mode: host` containers → structural conflict
  with no clean fix. And even if it worked: no track selection by URL and no
  on-demand transcoding. **Don't retry this route.**

## "Continue watching": `onDeck`, not `filter=inprogress=1`

- `filter=inprogress=1` on a TV section returns **almost the whole library**:
  any series with unwatched episodes counts as "in progress" (including never
  started ones, `lastViewedAt=null`). The Discover row fills with shows
  nobody ever touched.
- `/library/onDeck` is the **curated** list the Plex app shows: half-watched
  movies + per in-progress series the episode to resume or the next unwatched
  one. One call covers all sections; each item carries `librarySectionID`
  (careful: `librarySectionKey` comes back null) and for episodes
  `grandparentThumb` is the show's poster (the episode's `thumb` is a frame).
  "Next unwatched" items come with `lastViewedAt` null → they fall to the end
  of the row when sorting by date. See `plex.on_deck()`.

## Tokens

- Keep the Plex token wherever your deployment keeps secrets (env var, HA
  `secrets.yaml`, vault) — never in the repo.
- Tokens pasted by hand: always verify against `/library/sections` before
  trusting one (a stale one answers 400).
