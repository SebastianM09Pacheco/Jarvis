"""
gamehub/api/routes_playback.py
================================
Router FastAPI para el control de reproducción (emulación).

Responsabilidad única:
    Exponer los endpoints de inicio, detención y estado de sesiones de emulación.
    Toda la lógica de proceso está en `core/engines/engine_retroarch.py`.
    Las actualizaciones de stats en DB están en `core/engines/session_monitor.py`.
    La descarga bajo demanda está en `core/cache/cache_manager.py`.

Endpoints:
    POST /playback/iniciar/{juego_id}   — Lanza el juego con RetroArch.
                                          Si el ROM es de Drive y no está cacheado,
                                          descarga en background y devuelve {estado: "descargando"}
                                          inmediatamente; lanza RetroArch al terminar.
    POST /playback/detener              — Detiene la sesión activa.
    GET  /playback/estado               — Estado de la sesión actual (REST).
    WS   /playback/ws/estado            — Push en tiempo real de eventos de sesión y descarga.
"""

import asyncio
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy.orm import Session

from gamehub.core.engines.base import (
    EmulacionEnProgresoError,
    MotorNoDisponibleError,
    ROMNoSoportadaError,
)
from gamehub.db.database import get_session
from gamehub.db.models import Juego

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/playback", tags=["playback"])


# ---------------------------------------------------------------------------
# WebSocket — ConnectionManager
# ---------------------------------------------------------------------------

class ConnectionManager:
    """
    Administra conexiones WebSocket activas.

    Thread-safe: usa asyncio locks porque `connect()` y `broadcast()` son
    coroutines que corren en el event loop, pero pueden ser llamadas desde
    múltiples coroutines concurrentes.
    """

    def __init__(self) -> None:
        self._connections: list[WebSocket] = []
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._connections.append(ws)
        logger.debug("WebSocket conectado. Total: %d.", len(self._connections))

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            if ws in self._connections:
                self._connections.remove(ws)
        logger.debug("WebSocket desconectado. Total: %d.", len(self._connections))

    async def broadcast(self, mensaje: dict) -> None:
        """
        Envía un mensaje JSON a todos los clientes conectados.
        Los clientes desconectados se eliminan silenciosamente.
        """
        async with self._lock:
            conns = list(self._connections)

        desconectados: list[WebSocket] = []
        for ws in conns:
            try:
                await ws.send_json(mensaje)
            except Exception:
                desconectados.append(ws)

        if desconectados:
            async with self._lock:
                for ws in desconectados:
                    if ws in self._connections:
                        self._connections.remove(ws)

    @property
    def total_conectados(self) -> int:
        return len(self._connections)


# Singleton — importado por session_monitor.py (ver _notificar_sync en monitor).
ws_manager = ConnectionManager()


# ---------------------------------------------------------------------------
# Schemas de respuesta
# ---------------------------------------------------------------------------

class IniciarRespuesta(BaseModel):
    ok: bool
    sesion_id: str
    juego_id: int
    nombre_juego: str
    consola: Optional[str]
    core_usado: Optional[str]
    estado: str


class DetenerRespuesta(BaseModel):
    ok: bool
    sesion_id: str
    juego_id: int
    duracion_segundos: int
    mensaje: str


class EstadoRespuesta(BaseModel):
    corriendo: bool
    sesion_id: Optional[str]
    juego_id: Optional[int]
    nombre_juego: Optional[str]
    tiempo_transcurrido_segundos: Optional[int]
    retroarch_disponible: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_motor(request: Request):
    """Dependency: devuelve el motor desde app.state."""
    motor = getattr(request.app.state, "motor", None)
    if motor is None:
        raise HTTPException(503, "Motor de emulación no inicializado.")
    return motor


def _get_monitor(request: Request):
    """Dependency: devuelve el SessionMonitor desde app.state."""
    monitor = getattr(request.app.state, "monitor", None)
    if monitor is None:
        raise HTTPException(503, "Monitor de sesión no inicializado.")
    return monitor


# ---------------------------------------------------------------------------
# Endpoints REST
# ---------------------------------------------------------------------------

@router.post(
    "/iniciar/{juego_id}",
    response_model=IniciarRespuesta,
    summary="Iniciar emulación de un juego",
    description=(
        "Busca el juego en la DB y lanza RetroArch con el core correcto. "
        "Si el juego es de Google Drive y no está cacheado, inicia la descarga "
        "en background y devuelve inmediatamente {estado: 'descargando'}. "
        "El progreso se emite por WebSocket /playback/ws/estado."
    ),
)
def iniciar_juego(
    juego_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
):
    # 1. Buscar el juego en la DB.
    juego: Optional[Juego] = session.query(Juego).filter(Juego.id == juego_id).first()
    if juego is None:
        raise HTTPException(404, f"Juego con id={juego_id} no encontrado en la biblioteca.")

    # 2. Resolver ruta real del ROM (con descarga si es Drive y no está cacheado).
    cache_manager = getattr(request.app.state, "cache_manager", None)
    es_drive = juego.proveedor and juego.proveedor.tipo == "drive"
    ya_en_disco = juego.ruta_rom and Path(juego.ruta_rom).exists()

    if es_drive and not ya_en_disco:
        # --- ROM de Drive no cacheado → descarga en background ---
        if cache_manager is None:
            raise HTTPException(
                status_code=503,
                detail="CacheManager no inicializado. No se puede descargar el ROM.",
            )

        # Verificar core antes de arrancar la descarga.
        core_hint = juego.consola.core_retroarch if juego.consola else None
        if not core_hint:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"La consola '{juego.consola.nombre if juego.consola else 'desconocida'}' "
                    "no tiene 'core_retroarch' configurado."
                ),
            )

        motor = _get_motor(request)
        monitor = _get_monitor(request)
        loop = getattr(request.app.state, "event_loop", None)
        nombre_juego = juego.nombre
        consola_nombre = juego.consola.nombre if juego.consola else None

        def _descargar_y_lanzar():
            """Tarea de background: descarga el ROM y luego lanza RetroArch."""
            logger.info("Background: iniciando descarga de juego_id=%d...", juego_id)
            try:
                # Notificar inicio de descarga por WebSocket.
                if loop and not loop.is_closed():
                    asyncio.run_coroutine_threadsafe(
                        ws_manager.broadcast({
                            "evento": "descarga_iniciada",
                            "juego_id": juego_id,
                            "nombre": nombre_juego,
                            "timestamp": datetime.now().isoformat(),
                        }),
                        loop,
                    )

                ruta_rom = cache_manager.asegurar_disponible(juego_id)

                logger.info("Background: ROM listo en '%s'. Lanzando RetroArch...", ruta_rom)
                motor.iniciar_juego(
                    rom_path=ruta_rom,
                    core_hint=core_hint,
                    juego_id=juego_id,
                )
                sesion = motor.sesion_activa
                if sesion:
                    monitor.iniciar(
                        sesion_id=sesion.sesion_id,
                        juego_id=juego_id,
                        hora_inicio=sesion.hora_inicio,
                    )
                    if loop and not loop.is_closed():
                        asyncio.run_coroutine_threadsafe(
                            ws_manager.broadcast({
                                "evento": "emulacion_iniciada",
                                "juego_id": juego_id,
                                "sesion_id": sesion.sesion_id,
                                "nombre_juego": nombre_juego,
                                "consola": consola_nombre,
                                "timestamp": datetime.now().isoformat(),
                            }),
                            loop,
                        )

            except (RuntimeError, FileNotFoundError, KeyError) as e:
                logger.error("Error al descargar juego_id=%d: %s", juego_id, e)
                if loop and not loop.is_closed():
                    asyncio.run_coroutine_threadsafe(
                        ws_manager.broadcast({
                            "evento": "descarga_error",
                            "juego_id": juego_id,
                            "mensaje_error": str(e),
                            "timestamp": datetime.now().isoformat(),
                        }),
                        loop,
                    )
            except Exception as e:
                logger.error(
                    "Error inesperado al descargar/lanzar juego_id=%d: %s", juego_id, e,
                    exc_info=True,
                )

        background_tasks.add_task(_descargar_y_lanzar)

        # Respuesta inmediata: la descarga sigue en background.
        return IniciarRespuesta(
            ok=True,
            sesion_id="pending-download",
            juego_id=juego_id,
            nombre_juego=nombre_juego,
            consola=consola_nombre,
            core_usado=core_hint,
            estado="descargando",
        )

    # ROM disponible localmente (proveedor local O Drive ya cacheado).
    if not ya_en_disco:
        raise HTTPException(
            status_code=404,
            detail=(
                f"El archivo ROM de '{juego.nombre}' no existe en la ruta configurada: "
                f"'{juego.ruta_rom}'. Ejecutá un nuevo escaneo de biblioteca."
            ),
        )

    # Registrar acceso si hay CacheManager disponible.
    if cache_manager:
        try:
            cache_manager.registrar_acceso(juego_id)
        except Exception:
            pass  # No bloquear el lanzamiento por un error en el registro.

    # 3. Verificar core configurado en la consola.
    core_hint = juego.consola.core_retroarch if juego.consola else None
    if not core_hint:
        raise HTTPException(
            status_code=422,
            detail=(
                f"La consola '{juego.consola.nombre if juego.consola else 'desconocida'}' "
                "no tiene 'core_retroarch' configurado en la DB."
            ),
        )

    # 4. Lanzar el juego.
    motor = _get_motor(request)

    try:
        motor.iniciar_juego(
            rom_path=juego.ruta_rom,
            core_hint=core_hint,
            juego_id=juego_id,
        )
    except MotorNoDisponibleError as e:
        raise HTTPException(
            status_code=503,
            detail=f"RetroArch no está disponible: {e}",
        )
    except EmulacionEnProgresoError as e:
        raise HTTPException(
            status_code=409,
            detail=f"Ya hay un juego corriendo: {e}",
        )
    except ROMNoSoportadaError as e:
        raise HTTPException(
            status_code=422,
            detail=str(e),
        )

    sesion = motor.sesion_activa  # Sesión recién creada, siempre presente aquí.
    sesion_id = sesion.sesion_id

    # 5. Lanzar el monitor de sesión en background.
    monitor = _get_monitor(request)
    monitor.iniciar(
        sesion_id=sesion_id,
        juego_id=juego_id,
        hora_inicio=sesion.hora_inicio,
    )

    # 6. Notificar inicio a clientes WebSocket (fire-and-forget thread-safe).
    loop = getattr(request.app.state, "event_loop", None)
    if loop and not loop.is_closed():
        asyncio.run_coroutine_threadsafe(
            ws_manager.broadcast({
                "evento": "emulacion_iniciada",
                "juego_id": juego_id,
                "sesion_id": sesion_id,
                "nombre_juego": juego.nombre,
                "consola": juego.consola.nombre if juego.consola else None,
                "timestamp": datetime.now().isoformat(),
            }),
            loop,
        )

    return IniciarRespuesta(
        ok=True,
        sesion_id=sesion_id,
        juego_id=juego_id,
        nombre_juego=juego.nombre,
        consola=juego.consola.nombre if juego.consola else None,
        core_usado=core_hint,
        estado="corriendo",
    )


@router.post(
    "/detener",
    response_model=DetenerRespuesta,
    summary="Detener la sesión de emulación activa",
    description=(
        "Detiene RetroArch limpiamente (SIGTERM → espera 5s → SIGKILL si necesario) "
        "y registra el tiempo jugado en la DB de forma inmediata (no espera el poll del monitor)."
    ),
)
def detener_juego(request: Request):
    motor = _get_motor(request)
    monitor = _get_monitor(request)

    sesion = motor.sesion_activa
    if sesion is None:
        raise HTTPException(404, "No hay ninguna sesión de emulación activa.")

    sesion_id = sesion.sesion_id
    juego_id = sesion.juego_id
    hora_inicio = sesion.hora_inicio
    duracion = int(time.time() - hora_inicio)

    # Detener el proceso.
    motor.detener()

    # Finalizar sesión inmediatamente (actualiza DB sin esperar al monitor).
    monitor.finalizar_ahora(
        sesion_id=sesion_id,
        juego_id=juego_id,
        hora_inicio=hora_inicio,
    )

    return DetenerRespuesta(
        ok=True,
        sesion_id=sesion_id,
        juego_id=juego_id,
        duracion_segundos=duracion,
        mensaje=f"Sesión detenida. Tiempo jugado en esta sesión: {duracion}s.",
    )


@router.get(
    "/estado",
    response_model=EstadoRespuesta,
    summary="Estado actual de la emulación",
    description="Consulta REST (alternativa al WebSocket) del estado de la sesión activa.",
)
def estado_emulacion(request: Request, session: Session = Depends(get_session)):
    motor = _get_motor(request)

    sesion = motor.sesion_activa
    corriendo = motor.esta_corriendo()

    if not corriendo or sesion is None:
        return EstadoRespuesta(
            corriendo=False,
            sesion_id=None,
            juego_id=None,
            nombre_juego=None,
            tiempo_transcurrido_segundos=None,
            retroarch_disponible=motor.disponible,
        )

    # Buscar nombre del juego.
    juego: Optional[Juego] = session.query(Juego).filter(Juego.id == sesion.juego_id).first()
    nombre = juego.nombre if juego else f"juego_id={sesion.juego_id}"

    return EstadoRespuesta(
        corriendo=True,
        sesion_id=sesion.sesion_id,
        juego_id=sesion.juego_id,
        nombre_juego=nombre,
        tiempo_transcurrido_segundos=sesion.duracion_segundos,
        retroarch_disponible=motor.disponible,
    )


# ---------------------------------------------------------------------------
# WebSocket — Push en tiempo real
# ---------------------------------------------------------------------------

@router.websocket("/ws/estado")
async def ws_estado(websocket: WebSocket):
    """
    WebSocket de estado de emulación.

    El cliente conecta y recibe:
    - Estado actual inmediatamente al conectar.
    - Evento "emulacion_iniciada" cuando se lanza un juego.
    - Evento "emulacion_detenida" (con duracion_segundos) cuando termina.
    - "ping" cada 30 segundos como heartbeat.

    El cliente puede enviar cualquier texto (ej. "ping") y será ignorado.
    Para detener una sesión, usar el endpoint REST POST /playback/detener.

    Payload de eventos:
        {
            "evento": "emulacion_detenida" | "emulacion_iniciada" | "estado_actual" | "ping",
            "juego_id": int | null,
            "sesion_id": str | null,
            "duracion_segundos": int | null,
            "corriendo": bool,
            "timestamp": str (ISO 8601)
        }
    """
    await ws_manager.connect(websocket)

    # Enviar estado actual al conectar.
    try:
        motor = getattr(websocket.app.state, "motor", None)
        sesion = motor.sesion_activa if motor else None
        await websocket.send_json({
            "evento": "estado_actual",
            "corriendo": motor.esta_corriendo() if motor else False,
            "sesion_id": sesion.sesion_id if sesion else None,
            "juego_id": sesion.juego_id if sesion else None,
            "tiempo_transcurrido_segundos": sesion.duracion_segundos if sesion else None,
            "timestamp": datetime.now().isoformat(),
        })
    except Exception as e:
        logger.warning("Error al enviar estado inicial por WebSocket: %s", e)

    try:
        while True:
            try:
                # Esperar mensaje del cliente con timeout para heartbeat.
                await asyncio.wait_for(
                    websocket.receive_text(),
                    timeout=30.0,
                )
                # Mensaje recibido del cliente — ignorar contenido.
            except asyncio.TimeoutError:
                # Heartbeat: enviar ping si la conexión sigue viva.
                await websocket.send_json({
                    "evento": "ping",
                    "timestamp": datetime.now().isoformat(),
                })
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.debug("WebSocket cerrado con error: %s", e)
    finally:
        await ws_manager.disconnect(websocket)
