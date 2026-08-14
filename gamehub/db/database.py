"""
gamehub/db/database.py
=======================
Motor SQLAlchemy, fábrica de sesiones e inicialización de la base de datos.

Responsabilidad única:
    - Crear el engine SQLite con los PRAGMAs correctos.
    - Exponer `get_session()` como generador compatible con `Depends()` de FastAPI.
    - Exponer `init_db()` para crear tablas y sembrar datos iniciales en el arranque.

La DB se almacena en `gamehub/data/gamehub.db` (relativo a la raíz del proyecto Jarvis).
La carpeta `data/` se crea automáticamente si no existe.

Uso en FastAPI:
    from gamehub.db.database import get_session
    @router.get("/foo")
    def endpoint(session: Session = Depends(get_session)):
        ...

Uso en tareas de background (NO usar el generador — crear sesión propia):
    from gamehub.db.database import SessionLocal
    with SessionLocal() as session:
        ...
"""

import json
import logging
from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from gamehub.db.models import Base, CacheEstado, Configuracion, Consola

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Ruta de la DB — relativa a la ubicación de este archivo:
#   gamehub/db/database.py  →  ../../data/gamehub.db  →  gamehub/data/gamehub.db
# ---------------------------------------------------------------------------
_DATA_DIR = Path(__file__).parent.parent / "data"
_DB_FILE = _DATA_DIR / "gamehub.db"

DATABASE_URL = f"sqlite:///{_DB_FILE.resolve()}"

# ---------------------------------------------------------------------------
# Engine — check_same_thread=False permite usar la misma conexión en varios
# hilos, lo cual es necesario para BackgroundTasks de FastAPI con SQLite.
# ---------------------------------------------------------------------------
engine = create_engine(
    DATABASE_URL,
    echo=False,          # Cambiar a True para ver SQL en desarrollo.
    connect_args={"check_same_thread": False},
)


@event.listens_for(engine, "connect")
def _configurar_pragmas(dbapi_conn, _connection_record) -> None:
    """Aplica PRAGMAs en cada nueva conexión, tal como especifica db/schema.sql."""
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.execute("PRAGMA synchronous = NORMAL")
    cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# ---------------------------------------------------------------------------
# Datos iniciales: consolas
# ---------------------------------------------------------------------------
# Nota sobre conflictos de extensión:
#   ".bin" es compartida por PlayStation y Sega Genesis. El escáner la asigna
#   a la primera consola que la registra (PlayStation, al ser más común).
#   Si el usuario necesita separar ambos, puede editar las extensiones desde
#   routes_config.py.  # TODO: resolver conflictos por carpeta en Fase siguiente.
_CONSOLAS_SEED: list[dict] = [
    {
        "nombre": "Game Boy Advance",
        "core_retroarch": "mgba_libretro",
        "extensiones_soportadas": json.dumps(["gba"]),
        "color_primario": "#6A0DAD",
        "color_acento": "#C77DFF",
    },
    {
        "nombre": "Game Boy / Game Boy Color",
        "core_retroarch": "gambatte_libretro",
        "extensiones_soportadas": json.dumps(["gb", "gbc"]),
        "color_primario": "#2E7D32",
        "color_acento": "#A5D6A7",
    },
    {
        "nombre": "Super Nintendo",
        "core_retroarch": "snes9x_libretro",
        "extensiones_soportadas": json.dumps(["sfc", "smc", "fig", "swc"]),
        "color_primario": "#6A1B9A",
        "color_acento": "#CE93D8",
    },
    {
        "nombre": "Nintendo Entertainment System",
        "core_retroarch": "nestopia_libretro",
        "extensiones_soportadas": json.dumps(["nes", "fds", "unf"]),
        "color_primario": "#B71C1C",
        "color_acento": "#EF9A9A",
    },
    {
        "nombre": "Nintendo 64",
        "core_retroarch": "mupen64plus_next_libretro",
        "extensiones_soportadas": json.dumps(["z64", "n64", "v64"]),
        "color_primario": "#1565C0",
        "color_acento": "#90CAF9",
    },
    {
        "nombre": "Nintendo DS",
        "core_retroarch": "desmume_libretro",
        "extensiones_soportadas": json.dumps(["nds"]),
        "color_primario": "#E65100",
        "color_acento": "#FFCC80",
    },
    {
        "nombre": "PlayStation",
        "core_retroarch": "mednafen_psx_hw_libretro",
        # ".bin" incluido aquí; Genesis usa solo "md/gen/smd" para evitar ambigüedad.
        "extensiones_soportadas": json.dumps(["bin", "cue", "img", "mdf", "mds", "pbp", "chd"]),
        "color_primario": "#0D47A1",
        "color_acento": "#BBDEFB",
    },
    {
        "nombre": "PlayStation 2",
        "core_retroarch": "pcsx2_libretro",
        "extensiones_soportadas": json.dumps(["iso"]),
        "color_primario": "#004D61",
        "color_acento": "#80DEEA",
    },
    {
        "nombre": "Sega Genesis / Mega Drive",
        "core_retroarch": "genesis_plus_gx_libretro",
        # ".bin" excluido para evitar conflicto con PlayStation.
        "extensiones_soportadas": json.dumps(["md", "gen", "smd"]),
        "color_primario": "#1B5E20",
        "color_acento": "#A5D6A7",
    },
]

# ---------------------------------------------------------------------------
# Datos iniciales: configuración
# Coherente con los INSERT OR IGNORE de db/schema.sql.
# ---------------------------------------------------------------------------
_CONFIG_SEED: list[dict] = [
    {"clave": "cache_max_gb",            "valor": "10",    "descripcion": "Espacio máximo en GB para caché de ROMs."},
    {"clave": "cache_max_juegos",        "valor": "20",    "descripcion": "Número máximo de ROMs en caché simultáneamente."},
    {"clave": "cache_politica",          "valor": "lru",   "descripcion": "Política de retención: lru o lfu."},
    {"clave": "cache_proteger_favoritos","valor": "true",  "descripcion": "Si true, los favoritos están exentos de la limpieza automática."},
    {"clave": "retroarch_path",          "valor": "",      "descripcion": "Ruta absoluta al ejecutable de RetroArch."},
    {"clave": "metadata_proveedor",      "valor": "thegamesdb", "descripcion": "Proveedor de metadatos: igdb, thegamesdb o screenscraper."},
]


# ---------------------------------------------------------------------------
# Funciones públicas
# ---------------------------------------------------------------------------

def init_db() -> None:
    """
    Crea las tablas (si no existen) y siembra los datos iniciales.

    Se llama una sola vez al arrancar la aplicación FastAPI (evento `startup`).
    Es idempotente: si las tablas y datos ya existen, no los sobreescribe.
    """
    # Crear directorio data/ si no existe.
    _DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Crear todas las tablas definidas en db/models.py.
    Base.metadata.create_all(bind=engine)
    logger.info("Tablas de GameHub verificadas/creadas en: %s", _DB_FILE)

    with SessionLocal() as session:
        _sembrar_consolas(session)
        _sembrar_configuracion(session)
        session.commit()


def _sembrar_consolas(session: Session) -> None:
    """Inserta las consolas iniciales si la tabla está vacía."""
    if session.query(Consola).count() > 0:
        return
    logger.info("Sembrando %d consolas iniciales...", len(_CONSOLAS_SEED))
    for datos in _CONSOLAS_SEED:
        session.add(Consola(**datos))


def _sembrar_configuracion(session: Session) -> None:
    """Inserta los valores de configuración por defecto si la tabla está vacía."""
    if session.query(Configuracion).count() > 0:
        return
    logger.info("Sembrando configuración inicial...")
    for datos in _CONFIG_SEED:
        session.add(Configuracion(**datos))


def get_session() -> Generator[Session, None, None]:
    """
    Generador de sesión SQLAlchemy para usar con `Depends()` en FastAPI.

    La sesión se cierra automáticamente al finalizar el request, incluso si
    ocurre una excepción. NO usar este generador en BackgroundTasks — usar
    `SessionLocal` directamente con un bloque `with`.

    Ejemplo:
        @router.get("/juegos")
        def listar(session: Session = Depends(get_session)):
            return session.query(Juego).all()
    """
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
