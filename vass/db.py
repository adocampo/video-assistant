"""Modelos y motor SQLite (SQLModel)."""
from datetime import datetime, timezone

from sqlmodel import Session, SQLModel, Field, create_engine
from sqlalchemy import event

from . import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


engine = create_engine(
    f"sqlite:///{config.DB_PATH}",
    # timeout: busy_timeout de sqlite3 en segundos — sin él, un lector
    # concurrente peta con "database is locked" en cuanto hay un escritor
    connect_args={"check_same_thread": False, "timeout": 15},
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _):
    # WAL: los lectores (auth en cada petición) no se bloquean con los
    # escritores (preheat, subs, sesiones de reproducción). Sin esto nos
    # comimos un «database is locked» en plena reproducción de ficheros.
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.close()


def init_db() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    from . import epg  # noqa: F401  (registra la tabla airings en metadata)
    SQLModel.metadata.create_all(engine)
    _migrate()


def _migrate() -> None:
    """Columnas añadidas sobre tablas existentes (SQLite no las añade solo)."""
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
    ]
    for s in stmts:
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(s)
        except Exception:
            pass  # ya existe


def get_session():
    """Dependencia FastAPI: sesión de BD por petición."""
    with Session(engine) as session:
        yield session


# --- modelos ---

class User(SQLModel, table=True):
    __tablename__ = "users"

    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True, unique=True)
    # None en usuarios creados solo-vía-HA (sin contraseña local)
    password_hash: str | None = None
    role: str = "user"  # admin | user
    ha_user_id: str | None = Field(default=None, index=True)
    ha_name: str | None = None
    display_name: str | None = None
    avatar_url: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class AuthSession(SQLModel, table=True):
    """Sesión de navegador: token aleatorio en cookie httpOnly."""
    __tablename__ = "auth_sessions"

    token: str = Field(primary_key=True)
    user_id: int = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime
    client: str | None = None  # user-agent resumido al crearla


class KV(SQLModel, table=True):
    """Clave-valor persistente: marcas de agua del precalentado, pausa global…"""
    __tablename__ = "kv"

    key: str = Field(primary_key=True)
    value: str = ""


def kv_put(db: Session, key: str, value: str) -> None:
    """Escribir en KV a prueba de concurrencia.

    Dos peticiones que cachean la misma clave a la vez (una página en frío
    que dispara varias llamadas TMDB juntas) chocaban con el INSERT y la
    segunda petaba con UNIQUE constraint. El upsert de SQLite lo evita."""
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    db.execute(sqlite_insert(KV.__table__).values(key=key, value=value)
               .on_conflict_do_update(index_elements=["key"], set_={"value": value}))
    db.commit()


class PreheatItem(SQLModel, table=True):
    """Cola de precalentado de subtítulos: una fila por ítem/fichero visto.

    scope = "lib:{id}" (librería Plex) | "src:{id}" (local/NFS/CIFS);
    item_key = ratingKey de Plex o ruta relativa dentro de la fuente.
    """
    __tablename__ = "preheat_items"

    id: int | None = Field(default=None, primary_key=True)
    scope: str = Field(index=True)
    item_key: str = Field(index=True)
    title: str = ""
    # pending | done | skipped (sin subs del idioma) | error
    state: str = Field(default="pending", index=True)
    prio: int = 0            # mayor se atiende antes (novedades llevan +10)
    tries: int = 0           # reintentos tras error (máx 3)
    detail: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    done_at: datetime | None = None


class ApiToken(SQLModel, table=True):
    """Token de API de larga duración (se guarda solo su hash SHA-256)."""
    __tablename__ = "api_tokens"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    name: str
    token_hash: str = Field(index=True)
    prefix: str  # primeros caracteres, para mostrar en el listado
    created_at: datetime = Field(default_factory=utcnow)
    last_used_at: datetime | None = None


class Source(SQLModel, table=True):
    """Una fuente de contenido conectada (Plex por ahora)."""
    __tablename__ = "sources"

    id: int | None = Field(default=None, primary_key=True)
    kind: str = "plex"
    name: str
    # JSON: {baseurl, token, client_id, ...}. En LAN y sin secretos de terceros:
    # se guarda en claro; cifrar queda para cuando haya exposición exterior.
    config_json: str = "{}"
    enabled: bool = True
    created_at: datetime = Field(default_factory=utcnow)


class Library(SQLModel, table=True):
    """Librería de una fuente, con el flag de "añadida a VASS"."""
    __tablename__ = "libraries"

    id: int | None = Field(default=None, primary_key=True)
    source_id: int = Field(index=True)
    source_key: str  # ratingKey de la sección en Plex
    title: str
    kind: str  # movie | show | ...
    added: bool = False
    sort_order: int = 0
    # JSON: {machine_id, server, base, access_token} — conexión de esta sección
    config_json: str = "{}"


class Player(SQLModel, table=True):
    """Reproductor registrado (TECHO5 hardcodeado en v0.2, gestionable luego)."""
    __tablename__ = "players"

    id: int | None = Field(default=None, primary_key=True)
    name: str
    kind: str  # techo5 | browser | dlna | ...
    # JSON: capacidades (codecs, maxh, subs quemados...) → ver players/base.py
    profile_json: str = "{}"
    config_json: str = "{}"
    builtin: bool = False
    created_at: datetime = Field(default_factory=utcnow)


class Favorite(SQLModel, table=True):
    """Elemento marcado con el corazón (como los favoritos de MA).

    item_key cualifica al proveedor: "plex:{libId}:{ratingKey}". Guardamos
    también una instantánea (título/año/thumb) para que el filtro «solo
    favoritos» pinte la rejilla sin preguntar al proveedor."""
    __tablename__ = "favorites"

    user_id: int = Field(primary_key=True)
    item_key: str = Field(primary_key=True)
    kind: str = "show"          # show | movie
    title: str = ""
    year: int | None = None
    thumb: str = ""             # ruta relativa del proveedor (p.ej. /web/…)
    created_at: datetime = Field(default_factory=utcnow)


class PlaybackSession(SQLModel, table=True):
    """Historial/sesión viva de reproducción."""
    __tablename__ = "playback_sessions"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(index=True)
    player_id: int = Field(index=True)
    source_id: int | None = None
    item_ref: str  # ej. "plex:<ratingKey>"
    # señas estables del ítem ("plex:{lib}:{rk}" | "file:{src}:{path}") — lo
    # que indexa WatchState; vacío en TV en directo, que no se reanuda
    item_key: str = ""
    title: str = ""
    # ficha del ítem tal como la resolvió play(): la pide la UI de HA para
    # pintar «qué está sonando» (tipo, serie, episodio, póster) sin re-consultar Plex
    watch_kind: str = ""      # movie | episode
    show: str = ""            # nombre de la serie (episodes)
    season: int | None = None
    ep: int | None = None
    thumb: str = ""           # ruta de carátula en Plex (/library/…)
    started_at: datetime = Field(default_factory=utcnow)
    state: str = "playing"  # playing | stopped | done
    via_proxy: bool = False
    stream_url: str = ""
    position_s: int = 0
    duration_s: int = 0   # duración del ítem: now_playing la devuelve tal cual
                          # y la barra la pinta sin depender del navegador


class WatchState(SQLModel, table=True):
    """Estado de visionado por usuario e ítem (lo visto, lo a medias, dónde).

    item_key es el mismo que PlaybackSession.item_key. El progreso lo alimentan
    dos caminos: el reproductor Web (corazón exacto desde el <video>) y el
    trabajo de estimación para aparatos tontos (Show: reloj entre sondeos del
    sensor de estado). completed se auto-activa al llegar al final y con el
    marcado manual."""
    __tablename__ = "watch_states"

    user_id: int = Field(primary_key=True)
    item_key: str = Field(primary_key=True)
    kind: str = "movie"           # movie | episode
    title: str = ""
    position_s: int = 0
    duration_s: int = 0
    completed: bool = False
    updated_at: datetime = Field(default_factory=utcnow)
