"""SQLite models and engine (SQLModel)."""
from datetime import datetime, timezone

from sqlmodel import Session, SQLModel, Field, create_engine
from sqlalchemy import event

from . import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


engine = create_engine(
    f"sqlite:///{config.DB_PATH}",
    # timeout: sqlite3 busy_timeout in seconds — without it, a concurrent
    # reader blows up with "database is locked" as soon as there's a writer
    connect_args={"check_same_thread": False, "timeout": 15},
    # every authenticated request holds a session for its whole life (the
    # auth lookup opens it), and a slow plugin or Plex fetch holds it long.
    # The default 5+10 drained under a normal Películas page (60 proxied
    # posters + library fetches + shelf builds) and the whole server froze:
    # the watch tick waited for a connection ON the event loop. anyio gives
    # requests 40 worker threads, so 20+30 can never be starved by them.
    pool_size=20,
    max_overflow=30,
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _):
    # WAL: readers (auth on every request) don't block against writers
    # (preheat, subs, playback sessions). Without this we ate a
    # «database is locked» in the middle of file playback.
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.close()


def init_db() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    from . import epg  # noqa: F401  (registers the airings table in metadata)
    from . import teleonline  # noqa: F401  (registers tele_programme too)
    SQLModel.metadata.create_all(engine)
    _migrate()


def _migrate() -> None:
    """Columns added over existing tables (SQLite doesn't add them by itself)."""
    stmts = [
        "ALTER TABLE users ADD COLUMN avatar_url TEXT",
        "ALTER TABLE users ADD COLUMN display_name TEXT",
        "ALTER TABLE auth_sessions ADD COLUMN client TEXT",
        "ALTER TABLE libraries ADD COLUMN config_json TEXT DEFAULT '{}'",
        "ALTER TABLE playback_sessions ADD COLUMN duration_s INTEGER DEFAULT 0",
        "ALTER TABLE playback_sessions ADD COLUMN item_key TEXT DEFAULT ''",
        "ALTER TABLE playback_sessions ADD COLUMN watch_kind TEXT DEFAULT ''",
        "ALTER TABLE playback_sessions ADD COLUMN show TEXT DEFAULT ''",
        "ALTER TABLE playback_sessions ADD COLUMN season INTEGER",
        "ALTER TABLE playback_sessions ADD COLUMN ep INTEGER",
        "ALTER TABLE playback_sessions ADD COLUMN thumb TEXT DEFAULT ''",
        "ALTER TABLE playback_sessions ADD COLUMN tracks_json TEXT DEFAULT ''",
        "ALTER TABLE playback_sessions ADD COLUMN audio TEXT DEFAULT ''",
        "ALTER TABLE playback_sessions ADD COLUMN subs TEXT DEFAULT ''",
        "ALTER TABLE playback_sessions ADD COLUMN source TEXT DEFAULT ''",
        "ALTER TABLE web_launches ADD COLUMN watch_kind TEXT DEFAULT ''",
        "ALTER TABLE web_launches ADD COLUMN navigate TEXT DEFAULT ''",
        "ALTER TABLE web_launches ADD COLUMN profile TEXT DEFAULT ''",
        "ALTER TABLE watch_states ADD COLUMN thumb TEXT DEFAULT ''",
    ]
    for s in stmts:
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(s)
        except Exception:
            pass  # already exists


def get_session():
    """FastAPI dependency: one DB session per request."""
    with Session(engine) as session:
        yield session


# --- models ---

class User(SQLModel, table=True):
    __tablename__ = "users"

    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True, unique=True)
    # None for users created via-HA only (no local password)
    password_hash: str | None = None
    role: str = "user"  # admin | user
    ha_user_id: str | None = Field(default=None, index=True)
    ha_name: str | None = None
    display_name: str | None = None
    avatar_url: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class AuthSession(SQLModel, table=True):
    """Browser session: random token in an httpOnly cookie."""
    __tablename__ = "auth_sessions"

    token: str = Field(primary_key=True)
    user_id: int = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime
    client: str | None = None  # user-agent summarized at creation time


class KV(SQLModel, table=True):
    """Persistent key-value: preheat watermarks, global pause…"""
    __tablename__ = "kv"

    key: str = Field(primary_key=True)
    value: str = ""


def kv_put(db: Session, key: str, value: str) -> None:
    """Concurrency-proof KV write.

    Two requests caching the same key at once (a cold page firing several
    TMDB calls together) collided on the INSERT and the second one blew up
    with UNIQUE constraint. SQLite's upsert avoids it."""
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    db.execute(sqlite_insert(KV.__table__).values(key=key, value=value)
               .on_conflict_do_update(index_elements=["key"], set_={"value": value}))
    db.commit()


class PreheatItem(SQLModel, table=True):
    """Subtitle preheat queue: one row per watched item/file.

    scope = "lib:{id}" (Plex library) | "src:{id}" (local/NFS/CIFS);
    item_key = Plex ratingKey or relative path within the source.
    """
    __tablename__ = "preheat_items"

    id: int | None = Field(default=None, primary_key=True)
    scope: str = Field(index=True)
    item_key: str = Field(index=True)
    title: str = ""
    # pending | done | skipped (no subs in the language) | error
    state: str = Field(default="pending", index=True)
    prio: int = 0            # higher is served first (new items carry +10)
    tries: int = 0           # retries after error (max 3)
    detail: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    done_at: datetime | None = None


class ApiToken(SQLModel, table=True):
    """Long-lived API token (only its SHA-256 hash is stored)."""
    __tablename__ = "api_tokens"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    name: str
    token_hash: str = Field(index=True)
    prefix: str  # first characters, to show in the listing
    created_at: datetime = Field(default_factory=utcnow)
    last_used_at: datetime | None = None


class Source(SQLModel, table=True):
    """A connected content source (Plex for now)."""
    __tablename__ = "sources"

    id: int | None = Field(default=None, primary_key=True)
    kind: str = "plex"
    name: str
    # JSON: {baseurl, token, client_id, ...}. On LAN and without third-party
    # secrets: stored in clear; encryption is left for when there's external exposure.
    config_json: str = "{}"
    enabled: bool = True
    created_at: datetime = Field(default_factory=utcnow)


class Library(SQLModel, table=True):
    """A library from a source, with the "added to VASS" flag."""
    __tablename__ = "libraries"

    id: int | None = Field(default=None, primary_key=True)
    source_id: int = Field(index=True)
    source_key: str  # ratingKey of the section in Plex
    title: str
    kind: str  # movie | show | ...
    added: bool = False
    sort_order: int = 0
    # JSON: {machine_id, server, base, access_token} — connection for this section
    config_json: str = "{}"


class Player(SQLModel, table=True):
    """Registered player (TECHO5 hardcoded in v0.2, manageable later)."""
    __tablename__ = "players"

    id: int | None = Field(default=None, primary_key=True)
    name: str
    kind: str  # techo5 | browser | dlna | ...
    # JSON: capabilities (codecs, maxh, burned-in subs...) → see players/base.py
    profile_json: str = "{}"
    config_json: str = "{}"
    builtin: bool = False
    created_at: datetime = Field(default_factory=utcnow)


class Favorite(SQLModel, table=True):
    """Item marked with the heart (like MA favorites).

    item_key qualifies the provider: "plex:{libId}:{ratingKey}". We also keep
    a snapshot (title/year/thumb) so the «favorites only» filter can render
    the grid without asking the provider."""
    __tablename__ = "favorites"

    user_id: int = Field(primary_key=True)
    item_key: str = Field(primary_key=True)
    kind: str = "show"          # show | movie
    title: str = ""
    year: int | None = None
    thumb: str = ""             # provider relative path (e.g. /web/…)
    created_at: datetime = Field(default_factory=utcnow)


class PlaybackSession(SQLModel, table=True):
    """Playback history / live session."""
    __tablename__ = "playback_sessions"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    player_id: int = Field(index=True)
    source_id: int | None = None
    item_ref: str  # e.g. "plex:<ratingKey>"
    # stable item identifiers ("plex:{lib}:{rk}" | "file:{src}:{path}") — what
    # WatchState indexes; empty for live TV, which doesn't resume
    item_key: str = ""
    title: str = ""
    # item card as play() resolved it: HA's UI asks for it to render «what's
    # playing» (type, series, episode, poster) without re-querying Plex
    watch_kind: str = ""      # movie | episode
    show: str = ""            # series name (episodes)
    season: int | None = None
    ep: int | None = None
    thumb: str = ""           # cover art path in Plex (/library/…)
    started_at: datetime = Field(default_factory=utcnow)
    state: str = "playing"  # playing | stopped | done
    via_proxy: bool = False
    # where the playback really came from, recorded at launch: plex,
    # dispatcharr, local, or the plugin's display name (RTVE Play, YouTube…).
    # The history's «Vía» column reads this, never a guess.
    source: str = ""
    stream_url: str = ""
    position_s: int = 0
    duration_s: int = 0   # item duration: now_playing returns it verbatim
                          # and the bar renders it without depending on the browser
    # tracks the stream announced at play time (JSON {audio, subs}) and the
    # choice it was launched with: /api/play/now echoes them, so any bar can
    # offer the hot swap even when the playback started elsewhere
    tracks_json: str = ""
    audio: str = ""
    subs: str = ""


class WebLaunch(SQLModel, table=True):
    """A webplayer order (V2): one Firefox request → one Echo screen.

    Deliberately separate from PlaybackSession: the order exists before
    there is any playback (the session is only created when the first
    frames are reported, V4), and its lifecycle is the order's, not the
    history's. The launch_id identifies the order — it never grants access
    (identity is verified per launch, V2+). Secrets never ride here: the
    error column keeps a sanitized reason, and provider responses are never
    stored in full.

    States (§5 of the common contract): opening → loading →
    playing ↔ paused → stopping → stopped; error keeps the reason. Only one
    order per destination is live at a time (opening and stopping included),
    so a late control for an old order is always recognisable as stale.
    """
    __tablename__ = "web_launches"

    launch_id: str = Field(primary_key=True)   # UUID v4, public
    user_id: int = Field(index=True)
    player_id: int = Field(index=True)         # the destination (the Echo)
    item_ref: str = ""                          # f"{kind}:{target}" as play() got it
    item_key: str = ""                          # reserved for the V4 session link
    title: str = ""                             # what the target announced (no secrets)
    # the card's watch kind (movie | episode) the play request carried: the
    # V4 session is born with it, so the history's badge is honest (V4)
    watch_kind: str = ""
    # idempotency key of the logical Firefox request: repeating the request
    # returns the same order instead of doubling it
    request_id: str = Field(default="", index=True)
    state: str = Field(default="opening", index=True)
    # route A (browser handoff): when `navigate` carries a clean https URL,
    # the order opens no stream — the claimed page hands the browser over to
    # that URL and the device plays with its own session and its own
    # Widevine. `profile` names the browser profile the renderer must wake
    # up in (the one holding this device's own sign-in, e.g. "netflix").
    navigate: str = ""
    profile: str = ""
    error: str = ""                             # sanitized reason when state == "error"
    # provider release, tracked separately from the order states (§5):
    # not_opened | active | pending | released | unknown
    release: str = "not_opened"
    created_at: datetime = Field(default_factory=utcnow)
    # deadline of the current phase: an opening order expires OPEN_TIMEOUT_S
    # after creation; later phases (V4 events) renew it with their own. The
    # sweep expires what passed its deadline — it never replays it.
    expires_at: datetime | None = None
    last_report: datetime | None = None         # last events beat (V4)
    session_id: int | None = None               # PlaybackSession once frames flow (V4)


class WatchState(SQLModel, table=True):
    """Watch state per user and item (watched, half-watched, where).

    item_key is the same as PlaybackSession.item_key. Progress is fed by two
    paths: the Web player (exact position from the <video>) and the estimation
    work for dumb devices (Show: clock between sensor state polls). completed
    self-activates at the end and with the manual marking."""
    __tablename__ = "watch_states"

    user_id: int = Field(primary_key=True)
    item_key: str = Field(primary_key=True)
    kind: str = "movie"           # movie | episode
    title: str = ""
    thumb: str = ""               # cover art the player carried (plugin posters
                                  # live here: the cont row paints from it)
    position_s: int = 0
    duration_s: int = 0
    completed: bool = False
    updated_at: datetime = Field(default_factory=utcnow)
