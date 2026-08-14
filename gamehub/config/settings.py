"""
gamehub/config/settings.py
===========================
Configuración central de GameHub.

Responsabilidad única:
    Centralizar todos los parámetros de configuración de la aplicación y
    proveer acceso tipado a los valores almacenados en la tabla `configuracion`
    de la DB. Actúa como capa de tipado entre los strings de la DB y el código.

Diseño:
    - Las constantes en este módulo son los valores por defecto en memoria.
    - En tiempo de ejecución, los valores se leen de la DB y sobreescriben los defaults.
    - Los routers de FastAPI y los módulos de core leen su configuración desde aquí,
      nunca directamente de la DB.

Configuración de proveedores (Fase 2):
    Los proveedores de almacenamiento (carpetas locales, Google Drive) se guardan en
    la tabla `proveedores_almacenamiento` con su `configuracion_json` específico.
    NO se crea una tabla nueva para esto — la tabla de Fase 1 es suficiente.

    Estructura de configuracion_json por tipo:
      Local:
        {"rutas": ["C:/ROMs/SNES", "D:/Games"], "recursivo": true}
      Drive:
        {"folder_id": "1AbcXyz...", "credentials_path": "C:/...", "token_path": "C:/..."}
      NAS (pendiente):
        {"host": "192.168.1.10", "share": "roms", "usuario": "...", "pass_enc": "..."}

# TODO: implementar la carga dinámica desde la DB en fase siguiente.
# TODO: agregar validación de tipos y rangos (ej. cache_max_gb > 0) en fase siguiente.
"""

import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Servidor FastAPI
# ---------------------------------------------------------------------------

GAMEHUB_HOST: str = "127.0.0.1"
GAMEHUB_PORT: int = 8765
GAMEHUB_BASE_URL: str = f"http://{GAMEHUB_HOST}:{GAMEHUB_PORT}"

# ---------------------------------------------------------------------------
# RetroArch — detección automática
# ---------------------------------------------------------------------------

def _detectar_retroarch_executable() -> str:
    """
    Busca el ejecutable de RetroArch en ubicaciones estándar del SO.

    Orden de búsqueda (Windows):
    1. %LOCALAPPDATA%\RetroArch\retroarch.exe
    2. C:\RetroArch-Win64\retroarch.exe
    3. C:\Program Files\RetroArch\retroarch.exe
    4. C:\Program Files (x86)\RetroArch\retroarch.exe
    5. %USERPROFILE%\RetroArch\retroarch.exe

    Linux/macOS:
    1. /usr/bin/retroarch
    2. /usr/local/bin/retroarch
    3. ~/.local/bin/retroarch

    Returns:
        Ruta absoluta si se encontró, string vacío si no.
    """
    if sys.platform == "win32":
        candidatos = [
            Path(__file__).parent.parent / "scripts" / "retroarch" / "RetroArch-Win64" / "retroarch.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "RetroArch" / "retroarch.exe",
            Path("C:/RetroArch-Win64/retroarch.exe"),
            Path("C:/RetroArch/retroarch.exe"),
            Path("C:/Program Files/RetroArch/retroarch.exe"),
            Path("C:/Program Files (x86)/RetroArch/retroarch.exe"),
            Path(os.environ.get("USERPROFILE", "")) / "RetroArch" / "retroarch.exe",
        ]
    else:
        candidatos = [
            Path("/usr/bin/retroarch"),
            Path("/usr/local/bin/retroarch"),
            Path.home() / ".local" / "bin" / "retroarch",
            Path("/snap/bin/retroarch"),
        ]

    for c in candidatos:
        if c.exists() and c.is_file():
            return str(c)
    return ""  # No encontrado — usuario debe configurar manualmente.


def _derivar_cores_dir(executable_path: str) -> str:
    """
    Deriva la carpeta de cores relativa al ejecutable de RetroArch.

    RetroArch almacena los cores en una subcarpeta 'cores/' junto al ejecutable.
    Si no existe la carpeta derivada, devuelve string vacío.

    Args:
        executable_path: Ruta al ejecutable de RetroArch.

    Returns:
        Ruta a la carpeta de cores, o string vacío si no se puede determinar.
    """
    if not executable_path:
        return ""
    cores_dir = Path(executable_path).parent / "cores"
    if cores_dir.exists() and cores_dir.is_dir():
        return str(cores_dir)
    return ""


# Ruta al ejecutable de RetroArch.
# Se detecta automáticamente en las rutas estándar del SO.
# Sobreescribir manualmente si RetroArch está en una ubicación no estándar:
#   RETROARCH_EXECUTABLE_PATH = "D:/Emuladores/RetroArch/retroarch.exe"
RETROARCH_EXECUTABLE_PATH: str = _detectar_retroarch_executable()

# Carpeta de cores libretro (.dll en Windows, .so en Linux/macOS).
# Se deriva automáticamente desde el directorio del ejecutable (subcarpeta 'cores/').
# Sobreescribir si los cores están en otra ubicación.
RETROARCH_CORES_DIR: str = _derivar_cores_dir(RETROARCH_EXECUTABLE_PATH)

# ---------------------------------------------------------------------------
# Base de datos
# Se calcula relativo a la ubicación de este archivo para ser portable.
# gamehub/config/settings.py → ../data/gamehub.db → gamehub/data/gamehub.db
# ---------------------------------------------------------------------------
_GAMEHUB_ROOT = Path(__file__).parent.parent
DB_PATH: str = str(_GAMEHUB_ROOT / "data" / "gamehub.db")
# Fase 1 tenía "gamehub/db/gamehub.db"; corregido a "gamehub/data/gamehub.db"
# para separar los archivos de código de los datos de usuario.
# # TODO: hacer configurable por argumento CLI o variable de entorno en fase siguiente.

# ---------------------------------------------------------------------------
# Caché de ROMs
# ---------------------------------------------------------------------------

CACHE_DIR: str = str(_GAMEHUB_ROOT / "cache_roms")
# Directorio donde se almacenan los ROMs descargados desde proveedores remotos.
# Los ROMs locales NO se copian aquí (se usan directamente desde su ubicación).
# # TODO: respetar la variable de entorno GAMEHUB_CACHE_DIR si está definida.

CACHE_MAX_GB: float = 10.0
CACHE_MAX_JUEGOS: int = 20
CACHE_POLITICA: str = "lru"          # "lru" | "lfu"
CACHE_PROTEGER_FAVORITOS: bool = True

# ---------------------------------------------------------------------------
# RetroArch
# ---------------------------------------------------------------------------

# RETROARCH_PATH se reemplazó por RETROARCH_EXECUTABLE_PATH y RETROARCH_CORES_DIR
# (con auto-detección) — ver la sección "RetroArch" más arriba.

# ---------------------------------------------------------------------------
# Metadatos externos
# ---------------------------------------------------------------------------

METADATA_PROVEEDOR: str = "igdb"     # "igdb" | "thegamesdb" | "screenscraper"
METADATA_API_KEY: str = ""
# Clave de API para el proveedor de metadatos.
# # TODO: leer de variable de entorno GAMEHUB_METADATA_API_KEY por seguridad.

# API key de TheGamesDB (Fase 5) — se lee desde el .env compartido con Jarvis.
# Variable de entorno: THEGAMESDB_API_KEY
# Si no está configurada, el enriquecimiento de metadata queda deshabilitado pero
# el resto de GameHub funciona normalmente.
THEGAMESDB_API_KEY: str = os.getenv("THEGAMESDB_API_KEY", "")

# ---------------------------------------------------------------------------
# Google Drive (credenciales por defecto si no se especifican en el proveedor)
# Cada proveedor Drive puede tener sus propias rutas en configuracion_json.
# Estas constantes son el fallback si no se especifican.
# ---------------------------------------------------------------------------

DRIVE_CREDENTIALS_PATH: str = str(Path.home() / ".jarvis" / "credentials.json")
# Archivo client_secrets de Google Cloud (OAuth 2.0 Desktop App).
# Compartido con Jarvis para no duplicar el proyecto de GCP.

DRIVE_TOKEN_PATH: str = str(Path.home() / ".jarvis" / "token_drive_gamehub.json")
# Token OAuth2 guardado por GameHub (separado del token de Jarvis para no
# interferir si usan scopes distintos).

# ---------------------------------------------------------------------------
# Escaneo de biblioteca
# ---------------------------------------------------------------------------

# Extensiones de archivo que GameHub reconoce como ROMs válidos.
# La fuente de verdad en tiempo de ejecución es la tabla `consolas` en la DB.
# Esta constante se usa SOLO como fallback estático si la DB no está disponible.
EXTENSIONES_ROM_FALLBACK: frozenset[str] = frozenset({
    # Game Boy / GBA
    "gba", "gb", "gbc",
    # Super Nintendo
    "sfc", "smc", "fig", "swc",
    # NES
    "nes", "fds", "unf",
    # Nintendo 64
    "z64", "n64", "v64",
    # Nintendo DS
    "nds",
    # PlayStation
    "bin", "cue", "img", "mdf", "mds", "pbp", "chd",
    # PlayStation 2
    "iso",
    # Sega Genesis / Mega Drive
    "md", "gen", "smd",
    # Arcade (MAME)
    "zip",
})

# ---------------------------------------------------------------------------
# Motores registrados por extensión de archivo
# Mapeo: extensión → nombre del módulo del motor en core/engines/
# ---------------------------------------------------------------------------

MOTORES_POR_EXTENSION: dict[str, str] = {
    # Super Nintendo
    "sfc": "engine_retroarch",
    "smc": "engine_retroarch",
    # NES
    "nes": "engine_retroarch",
    # Game Boy / GBA
    "gb":  "engine_retroarch",
    "gbc": "engine_retroarch",
    "gba": "engine_retroarch",
    # Genesis / Mega Drive
    "md":  "engine_retroarch",
    "gen": "engine_retroarch",
    "smd": "engine_retroarch",
    # N64
    "z64": "engine_retroarch",
    "n64": "engine_retroarch",
    "v64": "engine_retroarch",
    # NDS
    "nds": "engine_retroarch",
    # PlayStation
    "bin": "engine_retroarch",
    "cue": "engine_retroarch",
    "iso": "engine_retroarch",
    "chd": "engine_retroarch",
    "mdf": "engine_retroarch",
    "mds": "engine_retroarch",
    "img": "engine_retroarch",
    "pbp": "engine_retroarch",
    # # TODO: expandir en fase siguiente al implementar motores adicionales.
}
