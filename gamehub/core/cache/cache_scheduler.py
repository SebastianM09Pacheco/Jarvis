"""
gamehub/core/cache/cache_scheduler.py
========================================
Tarea periódica de limpieza del caché en background.

Responsabilidad única:
    Ejecutar `CacheManager.liberar_espacio_si_necesario()` y
    `CacheManager.aplicar_expiración_inactividad()` en intervalos regulares,
    sin bloquear el event loop de FastAPI.

Diseño de concurrencia:
    Mismo patrón que `session_monitor.py` de Fase 3:
    - Un `threading.Thread` daemon con `threading.Event` para detención limpia.
    - El hilo crea su propia sesión de DB (vía `db_factory`) en cada ciclo.
    - Se inicia y detiene desde el `lifespan` de `main.py`.

Configuración:
    El intervalo de limpieza se puede ajustar al construir el scheduler.
    Por defecto: 30 minutos entre limpiezas automáticas.

Ejemplo de uso (en main.py lifespan):
    scheduler = CacheScheduler(cache_manager=cache_mgr, intervalo_segundos=1800)
    scheduler.iniciar()
    yield
    scheduler.detener()
"""

import logging
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gamehub.core.cache.cache_manager import CacheManager

logger = logging.getLogger(__name__)

# Intervalo por defecto: 30 minutos.
_INTERVALO_DEFECTO_SEGUNDOS: int = 30 * 60


class CacheScheduler:
    """
    Hilo background que corre la limpieza de caché periódicamente.

    Attributes:
        _cache_manager: Instancia de CacheManager ya configurada.
        _intervalo:     Segundos entre cada ciclo de limpieza.
        _hilo:          Thread daemon en ejecución.
        _stop_event:    Señal para detener el hilo limpiamente.
    """

    def __init__(
        self,
        cache_manager: "CacheManager",
        intervalo_segundos: int = _INTERVALO_DEFECTO_SEGUNDOS,
    ) -> None:
        """
        Args:
            cache_manager:      Instancia de CacheManager a usar para las limpiezas.
            intervalo_segundos: Tiempo entre ciclos de limpieza automática.
                                Default: 1800s (30 minutos).
        """
        self._cache_manager = cache_manager
        self._intervalo = intervalo_segundos
        self._hilo: threading.Thread | None = None
        self._stop_event = threading.Event()

    def iniciar(self) -> None:
        """
        Arranca el hilo de limpieza periódica.

        El hilo corre inmediatamente un primer ciclo al iniciar
        (para detectar posible inconsistencia de espacio al arrancar la app),
        luego espera el intervalo configurado entre ciclos sucesivos.
        """
        if self._hilo and self._hilo.is_alive():
            logger.warning("CacheScheduler ya está corriendo — ignorando llamada a iniciar().")
            return

        self._stop_event.clear()
        self._hilo = threading.Thread(
            target=self._loop_limpieza,
            daemon=True,
            name="cache-scheduler",
        )
        self._hilo.start()
        logger.info(
            "CacheScheduler iniciado — limpieza cada %d minutos.",
            self._intervalo // 60,
        )

    def detener(self, timeout: float = 5.0) -> None:
        """
        Detiene el hilo de limpieza.

        Args:
            timeout: Segundos máximos a esperar a que el hilo termine.
        """
        if not self._hilo or not self._hilo.is_alive():
            return

        logger.info("CacheScheduler deteniendo...")
        self._stop_event.set()
        self._hilo.join(timeout=timeout)
        logger.info("CacheScheduler detenido.")

    def ejecutar_ahora(self) -> None:
        """
        Dispara un ciclo de limpieza inmediatamente (sin esperar el intervalo).

        Llamado desde `POST /config/cache/liberar-ahora`.
        Corre en el mismo hilo del llamador (el route de FastAPI).
        """
        logger.info("Limpieza manual de caché iniciada...")
        self._ciclo_limpieza()

    # ------------------------------------------------------------------
    # Loop principal del hilo
    # ------------------------------------------------------------------

    def _loop_limpieza(self) -> None:
        """
        Loop de limpieza: ejecuta un ciclo, espera el intervalo, repite.

        Primer ciclo: inmediato al arrancar (para detectar estado incorrecto
        tras un reinicio forzado de la app).
        """
        logger.debug("Hilo CacheScheduler activo.")

        while not self._stop_event.is_set():
            self._ciclo_limpieza()

            # Esperar el intervalo, con verificación cada 5s para
            # responder rápido a la señal de detención.
            for _ in range(self._intervalo // 5):
                if self._stop_event.is_set():
                    break
                time.sleep(5)

        logger.debug("Hilo CacheScheduler terminado.")

    def _ciclo_limpieza(self) -> None:
        """
        Ejecuta un ciclo completo de mantenimiento del caché:
        1. Libera espacio si se superaron los límites.
        2. Aplica expiración por inactividad si está configurada.
        """
        try:
            liberados = self._cache_manager.liberar_espacio_si_necesario()
            if liberados > 0:
                logger.info(
                    "Scheduler: %d MB liberados en ciclo de limpieza.",
                    liberados // 1024 ** 2,
                )
        except Exception as e:
            logger.error("Error en limpieza de espacio: %s", e, exc_info=True)

        try:
            eliminados = self._cache_manager.aplicar_expiración_inactividad()
            if eliminados > 0:
                logger.info("Scheduler: %d juegos eliminados por inactividad.", eliminados)
        except Exception as e:
            logger.error("Error en expiración por inactividad: %s", e, exc_info=True)
