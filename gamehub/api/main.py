"""
gamehub/api/main.py
===================
Entrypoint de la aplicación FastAPI de GameHub.

Responsabilidad única:
    Crear la instancia de FastAPI, registrar el evento de inicio (init_db),
    inicializar el motor de emulación, el monitor de sesión, el gestor de caché
    y el scheduler de limpieza, montar los routers de cada dominio, configurar
    CORS para pywebview, y servir los archivos estáticos del frontend.

Arranque (desde la raíz del proyecto Jarvis):
    uvicorn gamehub.api.main:app --host 127.0.0.1 --port 8765 --reload

Dependencias:
    pip install fastapi uvicorn[standard] sqlalchemy
    pip install google-api-python-client google-auth-oauthlib  # solo si hay proveedor Drive

Nota sobre pywebview:
    La ventana de pywebview carga `http://127.0.0.1:8765/` directamente.
    FastAPI sirve tanto la API REST como el frontend HTML desde el mismo proceso.

Estado almacenado en `app.state`:
    motor:            EngineRetroArch   — instancia única del motor de emulación.
    monitor:          SessionMonitor    — observa sesiones activas y actualiza DB.
    cache_manager:    CacheManager      — descarga bajo demanda y política LRU.
    cache_scheduler:  CacheScheduler    — limpieza periódica automática.
    event_loop:       asyncio loop      — para cross-thread WebSocket broadcast.
"""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from gamehub.api.routes_biblioteca import router as router_biblioteca
from gamehub.api.routes_juego import router as router_juego
from gamehub.api.routes_playback import router as router_playback, ws_manager
from gamehub.api.routes_config import router as router_config
from gamehub.db.database import SessionLocal, init_db
from gamehub.db.models import Consola

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Rutas del frontend
# ---------------------------------------------------------------------------
_FRONTEND_DIR = Path(__file__).parent.parent / "frontend"
_STATIC_DIR = _FRONTEND_DIR / "static"
_INDEX_HTML = _FRONTEND_DIR / "index.html"


# ---------------------------------------------------------------------------
# Helpers de inicialización
# ---------------------------------------------------------------------------

def _cargar_extensiones_desde_db() -> set[str]:
    """
    Lee la tabla `consolas` y devuelve todas las extensiones soportadas.
    Se usa para inicializar el motor con las extensiones correctas de la DB.
    """
    extensiones: set[str] = set()
    try:
        with SessionLocal() as session:
            consolas = session.query(Consola).all()
            for c in consolas:
                try:
                    exts = json.loads(c.extensiones_soportadas or "[]")
                    extensiones.update(e.lower().lstrip(".") for e in exts)
                except (json.JSONDecodeError, TypeError):
                    logger.warning("Consola '%s' tiene extensiones malformadas.", c.nombre)
    except Exception as e:
        logger.warning("No se pudo leer extensiones de la DB: %s — usando settings.", e)
    return extensiones


# ---------------------------------------------------------------------------
# Lifespan: eventos de inicio y cierre de la aplicación
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Ejecuta init_db(), inicializa el motor y el monitor al arrancar.
    El bloque antes del `yield` es el startup; el bloque después es el shutdown.
    """
    # 1. Base de datos.
    logger.info("GameHub iniciando — inicializando base de datos...")
    try:
        init_db()
        logger.info("Base de datos lista.")
    except Exception as e:
        logger.error("Error al inicializar la base de datos: %s", e, exc_info=True)
        raise

    # 2. Motor de emulación.
    extensiones = _cargar_extensiones_desde_db()
    logger.info("Extensiones ROM cargadas desde DB: %d tipos.", len(extensiones))

    from gamehub.core.engines.engine_retroarch import EngineRetroArch
    motor = EngineRetroArch.desde_settings(extensiones=extensiones or None)

    if motor.disponible:
        logger.info("RetroArch detectado y disponible.")
    else:
        logger.warning(
            "RetroArch NO encontrado. Los intentos de iniciar juegos devolverán error 503. "
            "Configura RETROARCH_EXECUTABLE_PATH en gamehub/config/settings.py."
        )

    app.state.motor = motor

    # 3. Event loop para WebSocket cross-thread.
    loop = asyncio.get_event_loop()
    app.state.event_loop = loop

    # 4. Monitor de sesión.
    from gamehub.core.engines.session_monitor import SessionMonitor
    monitor = SessionMonitor(
        engine=motor,
        db_factory=SessionLocal,
        loop=loop,
        broadcast_fn=ws_manager.broadcast,
    )
    app.state.monitor = monitor

    # 5. CacheManager.
    from gamehub.config import settings as cfg_settings
    from gamehub.core.cache.cache_manager import CacheManager

    def _ws_notificar(mensaje: dict) -> None:
        """Callback thread-safe para que CacheManager notifique por WebSocket."""
        if loop and not loop.is_closed():
            asyncio.run_coroutine_threadsafe(ws_manager.broadcast(mensaje), loop)

    cache_manager = CacheManager(
        db_factory=SessionLocal,
        cache_dir=cfg_settings.CACHE_DIR,
        notificar=_ws_notificar,
    )
    app.state.cache_manager = cache_manager
    logger.info("CacheManager inicializado. Directorio: %s", cfg_settings.CACHE_DIR)

    # 6. CacheScheduler (limpieza periódica cada 30 minutos).
    from gamehub.core.cache.cache_scheduler import CacheScheduler
    scheduler = CacheScheduler(cache_manager=cache_manager, intervalo_segundos=30 * 60)
    scheduler.iniciar()
    app.state.cache_scheduler = scheduler

    logger.info("Motor, monitor y cache listos.")

    yield  # La aplicación corre aquí.

    # Shutdown: detener sesión activa y scheduler.
    scheduler.detener(timeout=10.0)

    if motor.esta_corriendo():
        logger.info("GameHub cerrando — deteniendo sesión de emulación activa...")
        motor.detener()

    logger.info("GameHub cerrado.")


# ---------------------------------------------------------------------------
# Aplicación FastAPI
# ---------------------------------------------------------------------------

app = FastAPI(
    title="GameHub API",
    description=(
        "API local de GameHub — centro de emulación integrado con Jarvis. "
        "Documentación completa en gamehub/docs/ARQUITECTURA.md."
    ),
    version="0.4.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# ---------------------------------------------------------------------------
# CORS — necesario para que pywebview (webview2/WebKit) pueda llamar a la API.
# ---------------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8765", "http://localhost:8765", "null"],
    # "null" cubre el origen que algunos webviews reportan para archivos locales.
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Routers de la API
# ---------------------------------------------------------------------------
app.include_router(router_biblioteca)
app.include_router(router_juego)
app.include_router(router_playback)
app.include_router(router_config)

# ---------------------------------------------------------------------------
# Archivos estáticos del frontend
# ---------------------------------------------------------------------------
if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")
else:
    logger.warning(
        "Directorio de estáticos no encontrado: '%s'. "
        "El frontend no estará disponible hasta que se implemente en Fase 6.",
        _STATIC_DIR,
    )


# ---------------------------------------------------------------------------
# Ruta raíz: sirve el SPA del frontend
# ---------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
async def raiz():
    """Sirve el index.html del frontend de GameHub."""
    if _INDEX_HTML.exists():
        return FileResponse(str(_INDEX_HTML))
    return {
        "app": "GameHub",
        "version": "0.3.0",
        "estado": "API activa. Frontend disponible en Fase 6.",
        "docs": "/docs",
    }


@app.get("/health", tags=["sistema"])
async def health_check():
    """Endpoint de healthcheck con estado del motor y caché."""
    from gamehub.core.engines.engine_retroarch import EngineRetroArch
    motor: EngineRetroArch = getattr(app.state, "motor", None)
    cache_mgr = getattr(app.state, "cache_manager", None)
    return {
        "status": "ok",
        "app": "GameHub",
        "version": "0.4.0",
        "retroarch_disponible": motor.disponible if motor else False,
        "emulacion_activa": motor.esta_corriendo() if motor else False,
        "bytes_cacheados": cache_mgr.calcular_espacio_usado() if cache_mgr else 0,
    }
