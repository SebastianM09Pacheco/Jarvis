"""
gamehub/core/engines/engine_retroarch.py
=========================================
Implementación concreta de MotorEmulacion para RetroArch.

Responsabilidad única:
    Controlar el proceso de RetroArch vía CLI/libretro: iniciar la emulación
    con un ROM y un core específico, detener el proceso limpiamente, y reportar
    el estado de la sesión activa.

Nota sobre el contrato ABC (base.py):
    `iniciar_juego(rom_path, core_hint)` devuelve `None` según el ABC.
    La clase concreta almacena el session_id en `self.sesion_id` (propiedad),
    que el llamador puede leer inmediatamente después de `iniciar_juego()`.

    `iniciar_juego()` acepta `juego_id: int = 0` como kwarg adicional, más allá
    del ABC. Esto NO viola LSP porque el ABC no prohíbe kwargs adicionales, y los
    consumidores del ABC nunca pasarán ese argumento.

Nota sobre retroarch.cfg personalizado:
    Ver core/engines/README.md §"Configuración avanzada" para la recomendación
    de generar un cfg con menu_driver mínimo y teclas de quick-menu deshabilitadas.
    No implementado en esta fase para no agregar complejidad innecesaria.

Arranque de RetroArch sin menú principal:
    `retroarch -L <core.dll> <rom_path> --fullscreen`
    El flag `-L` carga el contenido directamente, saltando el menú de selección.
"""

import logging
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from gamehub.core.engines.base import (
    EmulacionEnProgresoError,
    MotorEmulacion,
    MotorNoDisponibleError,
    ROMNoSoportadaError,
)

logger = logging.getLogger(__name__)

# Extensión del archivo de core según el sistema operativo.
_CORE_EXTENSION = ".dll" if sys.platform == "win32" else ".so"

# Tiempo (segundos) que se espera a que RetroArch responda a terminate()
# antes de usar kill() como fallback.
_TIMEOUT_TERMINAR = 5


# ---------------------------------------------------------------------------
# Dataclass de sesión activa (registro interno del motor)
# ---------------------------------------------------------------------------

@dataclass
class SesionActiva:
    """
    Agrupa toda la información de una sesión de emulación en curso.
    Una instancia existe entre `iniciar_juego()` y el cierre del proceso.
    """
    sesion_id: str
    juego_id: int
    proceso: subprocess.Popen
    hora_inicio: float              # time.time() al lanzar el proceso.
    core_hint: str
    rom_path: str
    pid: int = field(init=False)

    def __post_init__(self):
        self.pid = self.proceso.pid

    @property
    def duracion_segundos(self) -> int:
        """Tiempo transcurrido desde el inicio, en segundos enteros."""
        return int(time.time() - self.hora_inicio)


# ---------------------------------------------------------------------------
# Motor
# ---------------------------------------------------------------------------

class EngineRetroArch(MotorEmulacion):
    """
    Adaptador para RetroArch CLI. Implementa `MotorEmulacion`.

    Solo permite una sesión activa simultánea (una partida a la vez).
    El estado se guarda en `self._sesion`; es thread-safe vía `self._lock`.

    Attributes:
        _executable:  Path al ejecutable de RetroArch.
        _cores_dir:   Path a la carpeta de cores libretro.
        _extensiones: Set de extensiones soportadas (cargado desde DB al init).
        _sesion:      SesionActiva en curso, o None si no hay ninguna.
        _lock:        Lock para acceso concurrente desde monitor + routes.
    """

    def __init__(
        self,
        executable_path: str,
        cores_dir: str,
        extensiones: Optional[set[str]] = None,
    ) -> None:
        """
        Args:
            executable_path: Ruta al ejecutable `retroarch.exe` / `retroarch`.
            cores_dir:       Ruta a la carpeta de cores (`.dll` / `.so`).
            extensiones:     Set de extensiones soportadas, cargado desde la tabla
                             `consolas` de la DB. Si es None, usa EXTENSIONES_ROM_FALLBACK
                             de settings como respaldo.
        """
        self._executable = Path(executable_path) if executable_path else Path("")
        self._cores_dir = Path(cores_dir) if cores_dir else Path("")
        self._extensiones: frozenset[str] = self._cargar_extensiones(extensiones)
        self._sesion: Optional[SesionActiva] = None
        self._lock = threading.Lock()

    @classmethod
    def desde_settings(cls, extensiones: Optional[set[str]] = None) -> "EngineRetroArch":
        """
        Factory que construye el motor leyendo settings.py.

        Args:
            extensiones: Extensiones cargadas desde la DB (ver main.py lifespan).
        """
        from gamehub.config import settings
        return cls(
            executable_path=settings.RETROARCH_EXECUTABLE_PATH,
            cores_dir=settings.RETROARCH_CORES_DIR,
            extensiones=extensiones,
        )

    @staticmethod
    def _cargar_extensiones(extensiones: Optional[set[str]]) -> frozenset[str]:
        """Usa extensiones de la DB si están disponibles; settings como fallback."""
        if extensiones:
            return frozenset(extensiones)
        try:
            from gamehub.config.settings import EXTENSIONES_ROM_FALLBACK
            return frozenset(EXTENSIONES_ROM_FALLBACK)
        except ImportError:
            return frozenset()

    # ------------------------------------------------------------------
    # Propiedades públicas (más allá del ABC — para uso de routes/monitor)
    # ------------------------------------------------------------------

    @property
    def sesion_id(self) -> Optional[str]:
        """ID de la sesión activa, o None si no hay ninguna."""
        with self._lock:
            return self._sesion.sesion_id if self._sesion else None

    @property
    def sesion_activa(self) -> Optional[SesionActiva]:
        """Copia de la sesión activa, o None. Thread-safe."""
        with self._lock:
            return self._sesion

    @property
    def disponible(self) -> bool:
        """True si el ejecutable de RetroArch existe en disco."""
        return self._executable.exists() and self._executable.is_file()

    # ------------------------------------------------------------------
    # Implementación de MotorEmulacion (ABC)
    # ------------------------------------------------------------------

    def iniciar_juego(
        self,
        rom_path: str,
        core_hint: str | None = None,
        juego_id: int = 0,          # Kwarg extra más allá del ABC — ver docstring del módulo.
    ) -> None:
        """
        Lanza RetroArch con el core y el ROM especificados.

        Después de llamar a este método, leer `self.sesion_id` para obtener
        el identificador de la sesión recién iniciada.

        Args:
            rom_path:  Ruta absoluta al ROM en disco local.
            core_hint: Nombre del core sin extensión (ej. "mgba_libretro").
                       Si es None, se lanza ROMNoSoportadaError.
            juego_id:  ID del juego en la DB (para registro de stats). Default 0.

        Raises:
            MotorNoDisponibleError:   Si RetroArch no está instalado.
            ROMNoSoportadaError:      Si el core no existe o la extensión no es soportada.
            EmulacionEnProgresoError: Si ya hay una sesión activa.
        """
        self._validar_disponibilidad()
        self._validar_no_en_progreso()

        ruta_rom = Path(rom_path)
        if not ruta_rom.exists():
            raise ROMNoSoportadaError(
                f"El archivo ROM no existe en disco: '{rom_path}'. "
                "Si el juego es de Google Drive, primero debe descargarse (Fase 4 pendiente)."
            )

        if not core_hint:
            raise ROMNoSoportadaError(
                "Se requiere un core_hint (ej. 'snes9x_libretro'). "
                "Verificá que la consola del juego tiene 'core_retroarch' configurado en la DB."
            )

        core_path = self._resolver_core(core_hint)

        cmd = [
            str(self._executable),
            "-L", str(core_path),
            str(ruta_rom),
            "--fullscreen",
        ]
        logger.info("Lanzando: %s", " ".join(f'"{c}"' for c in cmd))

        try:
            proceso = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                # No crear nueva ventana de consola en Windows.
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except OSError as e:
            raise MotorNoDisponibleError(
                f"No se pudo lanzar RetroArch: {e}"
            ) from e

        sesion = SesionActiva(
            sesion_id=str(uuid.uuid4()),
            juego_id=juego_id,
            proceso=proceso,
            hora_inicio=time.time(),
            core_hint=core_hint,
            rom_path=str(ruta_rom.resolve()),
        )

        with self._lock:
            self._sesion = sesion

        logger.info(
            "Sesión iniciada — id=%s pid=%d juego_id=%d rom='%s'",
            sesion.sesion_id, proceso.pid, juego_id, ruta_rom.name,
        )

    def detener(self) -> None:
        """
        Detiene la sesión de emulación activa de forma ordenada.

        Primero intenta `terminate()` (SIGTERM / WM_CLOSE en Windows).
        Si no responde en {_TIMEOUT_TERMINAR}s, usa `kill()` (SIGKILL / TerminateProcess).
        Operación idempotente: si no hay sesión activa, no hace nada.
        """
        with self._lock:
            sesion = self._sesion

        if sesion is None:
            logger.debug("detener() llamado sin sesión activa — no-op.")
            return

        proceso = sesion.proceso

        if proceso.poll() is not None:
            # Ya terminó por sí solo.
            logger.debug("Proceso ya terminado (pid=%d).", sesion.pid)
            return

        logger.info("Terminando sesión %s (pid=%d)...", sesion.sesion_id, sesion.pid)
        proceso.terminate()

        try:
            proceso.wait(timeout=_TIMEOUT_TERMINAR)
            logger.info("RetroArch terminó limpiamente (pid=%d).", sesion.pid)
        except subprocess.TimeoutExpired:
            logger.warning(
                "RetroArch no respondió a terminate() en %ds — usando kill() (pid=%d).",
                _TIMEOUT_TERMINAR, sesion.pid,
            )
            proceso.kill()
            proceso.wait()
            logger.info("RetroArch finalizado forzosamente (pid=%d).", sesion.pid)

    def esta_corriendo(self) -> bool:
        """
        Devuelve True si el proceso de RetroArch sigue activo.

        Usa `Popen.poll()` que no bloquea: devuelve None si el proceso vive,
        o el código de retorno si terminó.
        """
        with self._lock:
            sesion = self._sesion
        if sesion is None:
            return False
        return sesion.proceso.poll() is None

    def motor_soportado(self, extension: str) -> bool:
        """
        Indica si RetroArch puede emular ROMs con la extensión dada.

        La lista de extensiones se carga desde la tabla `consolas` al crear el motor
        (ver `desde_settings()` + lifespan en main.py). Si la carga de DB falla,
        usa EXTENSIONES_ROM_FALLBACK de settings como respaldo.

        Args:
            extension: Extensión en minúsculas sin punto (ej. "sfc", "gba").
        """
        return extension.lower().lstrip(".") in self._extensiones

    # ------------------------------------------------------------------
    # Métodos adicionales (más allá del ABC — usados por routes y monitor)
    # ------------------------------------------------------------------

    def limpiar_sesion(self) -> None:
        """
        Limpia el registro de sesión activa del motor.

        Llamado por SessionMonitor después de procesar el cierre. Después de
        esto, `sesion_id` es None y `esta_corriendo()` devuelve False.
        """
        with self._lock:
            self._sesion = None
        logger.debug("Sesión limpiada del registro del motor.")

    # ------------------------------------------------------------------
    # Validaciones privadas
    # ------------------------------------------------------------------

    def _validar_disponibilidad(self) -> None:
        """Lanza MotorNoDisponibleError si RetroArch no está instalado."""
        if not self._executable or not self._executable.exists():
            raise MotorNoDisponibleError(
                f"RetroArch no encontrado en '{self._executable}'. "
                "Configurá RETROARCH_EXECUTABLE_PATH en gamehub/config/settings.py "
                "o instalá RetroArch en una ubicación estándar."
            )

    def _validar_no_en_progreso(self) -> None:
        """Lanza EmulacionEnProgresoError si ya hay una sesión activa."""
        with self._lock:
            sesion = self._sesion

        if sesion and sesion.proceso.poll() is None:
            raise EmulacionEnProgresoError(
                f"Ya hay una sesión activa (sesion_id='{sesion.sesion_id}', "
                f"juego_id={sesion.juego_id}). "
                "Detené el juego actual antes de iniciar otro."
            )

        # Si había sesión pero el proceso terminó de forma natural
        # (sin que el monitor lo haya procesado aún), limpiar aquí.
        if sesion and sesion.proceso.poll() is not None:
            logger.debug("Sesión huérfana detectada — limpiando antes de nuevo inicio.")
            with self._lock:
                self._sesion = None

    def _resolver_core(self, core_hint: str) -> Path:
        """
        Convierte un nombre de core (ej. "mgba_libretro") a la ruta real del .dll/.so.

        Args:
            core_hint: Nombre del core sin extensión ni separadores de path.

        Returns:
            Path absoluto al archivo del core.

        Raises:
            ROMNoSoportadaError: Si el archivo del core no existe en `_cores_dir`.
            MotorNoDisponibleError: Si `_cores_dir` no está configurada.
        """
        if not self._cores_dir or str(self._cores_dir) == ".":
            raise MotorNoDisponibleError(
                "La carpeta de cores de RetroArch no está configurada. "
                "Configurá RETROARCH_CORES_DIR en gamehub/config/settings.py."
            )

        if not self._cores_dir.exists():
            raise MotorNoDisponibleError(
                f"La carpeta de cores no existe: '{self._cores_dir}'. "
                "Verificá RETROARCH_CORES_DIR en settings.py."
            )

        core_path = self._cores_dir / f"{core_hint}{_CORE_EXTENSION}"

        if not core_path.exists():
            raise ROMNoSoportadaError(
                f"Core '{core_hint}' no encontrado. "
                f"Archivo esperado: '{core_path}'. "
                "Instalá el core desde el gestor de cores de RetroArch "
                "(Main Menu → Load Core → Download a Core)."
            )

        return core_path
