"""
gamehub/core/engines/session_monitor.py
========================================
Monitor de sesión de emulación en background.

Responsabilidad única:
    Observar si el proceso del emulador sigue activo, y cuando termina
    (ya sea por cierre manual del usuario, por `detener()` del route, o por crash):
    1. Calcular la duración de la sesión.
    2. Actualizar `tiempo_jugado_segundos`, `veces_iniciado` y `ultima_vez_abierto`
       en la tabla `juegos`.
    3. Limpiar el registro de sesión del motor (`engine.limpiar_sesion()`).
    4. Notificar a los clientes WebSocket conectados.

Diseño de concurrencia:
    - El monitor corre en un `threading.Thread` daemon por sesión.
    - Las actualizaciones de DB usan una `SessionLocal()` propia (no la sesión
      del request HTTP, que ya está cerrada cuando el background thread corre).
    - La notificación WebSocket se envía usando `asyncio.run_coroutine_threadsafe()`
      al event loop del servidor FastAPI (pasado en el constructor).
    - `_finalizar_sesion()` es idempotente: un set de sesiones ya procesadas
      garantiza que no se actualice la DB dos veces si el monitor y el route
      llaman a finalización simultáneamente.

Nota sobre `sesiones_juego` (Recomendación B de ARQUITECTURA.md):
    La tabla `sesiones_juego` fue documentada como opcional en Fase 1.
    # TODO: insertar registro en `sesiones_juego` aquí una vez que la tabla
    #       esté creada (requiere migración Alembic — Fase siguiente).
"""

import asyncio
import logging
import threading
import time
from datetime import datetime
from typing import Callable, Optional

from gamehub.db.models import Juego

logger = logging.getLogger(__name__)

# Intervalo de polling: cada cuántos segundos se verifica si el proceso terminó.
_POLL_INTERVAL_SEGUNDOS: float = 1.5

# Set de session_ids ya finalizados — evita doble-procesamiento si el route
# y el monitor coinciden en llamar a _finalizar_sesion().
_sesiones_procesadas: set[str] = set()
_lock_procesadas = threading.Lock()


def _finalizar_sesion(
    sesion_id: str,
    juego_id: int,
    duracion_segundos: int,
    db_factory: Callable,
    engine,
    notificar: Optional[Callable[[dict], None]] = None,
) -> bool:
    """
    Cierra contablemente una sesión de emulación y notifica a los clientes.

    Esta función es thread-safe e idempotente: si se llama dos veces con el
    mismo `sesion_id`, solo la primera llamada realiza las actualizaciones.

    Args:
        sesion_id:         Identificador único de la sesión.
        juego_id:          ID del juego en la tabla `juegos`.
        duracion_segundos: Duración de la sesión en segundos enteros.
        db_factory:        Callable que devuelve un context manager de sesión SQLAlchemy
                           (tipicamente `SessionLocal` de database.py).
        engine:            Instancia de EngineRetroArch para llamar a `limpiar_sesion()`.
        notificar:         Callable opcional que recibe un dict y lo envía por WebSocket.

    Returns:
        True si esta llamada procesó la sesión; False si ya había sido procesada.
    """
    with _lock_procesadas:
        if sesion_id in _sesiones_procesadas:
            return False
        _sesiones_procesadas.add(sesion_id)

    logger.info(
        "Finalizando sesión %s — juego_id=%d, duración=%ds.",
        sesion_id, juego_id, duracion_segundos,
    )

    # 1. Actualizar DB.
    try:
        with db_factory() as session:
            juego: Optional[Juego] = session.query(Juego).filter(Juego.id == juego_id).first()
            if juego:
                juego.tiempo_jugado_segundos += duracion_segundos
                juego.veces_iniciado += 1
                juego.ultima_vez_abierto = datetime.now()
                session.commit()
                logger.info(
                    "Stats actualizadas — juego='%s' total_tiempo=%ds total_inicios=%d.",
                    juego.nombre,
                    juego.tiempo_jugado_segundos,
                    juego.veces_iniciado,
                )
            else:
                logger.warning("juego_id=%d no encontrado en la DB al finalizar sesión.", juego_id)

        # TODO: insertar en `sesiones_juego` cuando la tabla exista (Fase siguiente).

    except Exception as e:
        logger.error("Error al actualizar DB al finalizar sesión %s: %s", sesion_id, e, exc_info=True)

    # 2. Limpiar registro del motor.
    try:
        engine.limpiar_sesion()
    except Exception as e:
        logger.error("Error al limpiar sesión del motor: %s", e, exc_info=True)

    # 3. Notificar WebSocket.
    if notificar:
        try:
            notificar({
                "evento": "emulacion_detenida",
                "juego_id": juego_id,
                "sesion_id": sesion_id,
                "duracion_segundos": duracion_segundos,
                "timestamp": datetime.now().isoformat(),
            })
        except Exception as e:
            logger.error("Error al notificar WebSocket al finalizar sesión: %s", e, exc_info=True)

    return True


class SessionMonitor:
    """
    Observa una sesión de emulación activa en un hilo background y actúa
    cuando el proceso del emulador termina.

    Uso típico (desde routes_playback.py):
        monitor = request.app.state.monitor
        monitor.iniciar(sesion_id, juego_id, hora_inicio)

    El monitor se detiene automáticamente cuando el proceso termina.
    Para detención manual, el route llama a `engine.detener()` y luego
    a `monitor.finalizar_ahora()`.
    """

    def __init__(
        self,
        engine,
        db_factory: Callable,
        loop: Optional[asyncio.AbstractEventLoop] = None,
        broadcast_fn: Optional[Callable] = None,
    ) -> None:
        """
        Args:
            engine:       Instancia de EngineRetroArch.
            db_factory:   `SessionLocal` de database.py (context manager factory).
            loop:         Event loop de FastAPI para llamadas WebSocket cross-thread.
            broadcast_fn: Coroutine async que recibe un dict y broadcastea por WS.
                          Si es None, no se envían notificaciones WebSocket.
        """
        self._engine = engine
        self._db_factory = db_factory
        self._loop = loop
        self._broadcast_fn = broadcast_fn
        self._hilo: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    def iniciar(self, sesion_id: str, juego_id: int, hora_inicio: float) -> None:
        """
        Lanza el hilo monitor para una sesión recién iniciada.

        Args:
            sesion_id:   ID de la sesión de emulación.
            juego_id:    ID del juego en la DB.
            hora_inicio: `time.time()` al momento de iniciar el juego.
        """
        self._stop_event.clear()
        self._hilo = threading.Thread(
            target=self._monitorear,
            args=(sesion_id, juego_id, hora_inicio),
            daemon=True,
            name=f"monitor-{sesion_id[:8]}",
        )
        self._hilo.start()
        logger.debug("Monitor iniciado para sesión %s.", sesion_id)

    def finalizar_ahora(self, sesion_id: str, juego_id: int, hora_inicio: float) -> None:
        """
        Finaliza la sesión inmediatamente sin esperar el poll del hilo.

        Llamado por el route de `/playback/detener` para que las stats se
        actualicen en el mismo request, sin esperar el próximo tick del monitor.

        Args:
            sesion_id:   ID de la sesión.
            juego_id:    ID del juego en la DB.
            hora_inicio: `time.time()` al inicio de la sesión.
        """
        self._stop_event.set()  # Señal al hilo para que termine.
        duracion = int(time.time() - hora_inicio)
        _finalizar_sesion(
            sesion_id=sesion_id,
            juego_id=juego_id,
            duracion_segundos=duracion,
            db_factory=self._db_factory,
            engine=self._engine,
            notificar=self._notificar_sync,
        )

    # ------------------------------------------------------------------
    # Hilo privado de monitoring
    # ------------------------------------------------------------------

    def _monitorear(self, sesion_id: str, juego_id: int, hora_inicio: float) -> None:
        """
        Loop principal del hilo monitor.

        Hace polling de `engine.esta_corriendo()` hasta que el proceso termina
        o recibe la señal de detención via `_stop_event`.
        """
        logger.debug(
            "Hilo monitor activo — sesion_id=%s juego_id=%d.",
            sesion_id, juego_id,
        )

        while not self._stop_event.is_set():
            if not self._engine.esta_corriendo():
                # El proceso terminó de forma natural (usuario cerró RetroArch,
                # o crash del emulador).
                duracion = int(time.time() - hora_inicio)
                logger.info(
                    "Proceso de emulación terminado — sesion_id=%s duración=%ds.",
                    sesion_id, duracion,
                )
                _finalizar_sesion(
                    sesion_id=sesion_id,
                    juego_id=juego_id,
                    duracion_segundos=duracion,
                    db_factory=self._db_factory,
                    engine=self._engine,
                    notificar=self._notificar_sync,
                )
                return  # El hilo termina.

            self._stop_event.wait(timeout=_POLL_INTERVAL_SEGUNDOS)

        # Si llegamos aquí, fue `_stop_event` (detención manual vía route).
        # La actualización de DB ya fue hecha por `finalizar_ahora()`.
        logger.debug("Hilo monitor detenido por señal externa — sesion_id=%s.", sesion_id)

    # ------------------------------------------------------------------
    # Notificación WebSocket cross-thread
    # ------------------------------------------------------------------

    def _notificar_sync(self, mensaje: dict) -> None:
        """
        Envía un mensaje WebSocket de forma segura desde un hilo no-async.

        Usa `asyncio.run_coroutine_threadsafe()` para publicar la coroutine
        del broadcast en el event loop de FastAPI.
        """
        if not self._broadcast_fn or not self._loop or self._loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self._broadcast_fn(mensaje),
                self._loop,
            )
        except Exception as e:
            logger.error("Error al enviar notificación WebSocket desde hilo: %s", e)
