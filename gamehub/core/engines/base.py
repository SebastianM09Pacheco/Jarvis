"""
gamehub/core/engines/base.py
=============================
Interfaz abstracta para motores de emulación.

Responsabilidad única:
    Definir el contrato que todo motor de emulación (RetroArch, mGBA, PCSX2,
    Dolphin, PPSSPP, DuckStation, etc.) debe cumplir. Los consumidores de esta
    interfaz (routes_playback.py, CacheManager) dependen únicamente de esta
    abstracción, nunca de las implementaciones concretas.

Implementaciones concretas:
    - engine_retroarch.py — Motor principal vía CLI/libretro (Fase 2).

Extensión (principio Open/Closed):
    Para agregar un nuevo motor, ver core/engines/README.md.

# TODO: agregar método `obtener_estado_guardado() -> dict` en fase siguiente
#       para integrar la Recomendación C (save states en la nube).
"""

from abc import ABC, abstractmethod


class MotorEmulacion(ABC):
    """
    Interfaz abstracta que deben implementar todos los motores de emulación.

    Ver ARQUITECTURA.md §4 para la documentación completa del contrato.
    """

    @abstractmethod
    def iniciar_juego(self, rom_path: str, core_hint: str | None = None) -> None:
        """
        Lanza el juego especificado usando el motor de emulación concreto.

        Args:
            rom_path:  Ruta absoluta al ROM en disco local.
            core_hint: Core/plugin preferido (ej. "snes9x_libretro"). Opcional.

        Raises:
            MotorNoDisponibleError:   Si el ejecutable no está instalado.
            ROMNoSoportadaError:      Si la extensión no es compatible.
            EmulacionEnProgresoError: Si ya hay una sesión activa.

        # TODO: agregar soporte para parámetros de save state en fase siguiente.
        """

    @abstractmethod
    def detener(self) -> None:
        """
        Detiene la sesión de emulación activa de forma ordenada.

        Operación idempotente: si no hay sesión activa, no lanza excepción.
        Garantiza que el proceso del emulador finaliza antes de retornar.
        """

    @abstractmethod
    def esta_corriendo(self) -> bool:
        """
        Informa si hay actualmente una sesión de emulación en progreso.

        Returns:
            True si el proceso del emulador está activo.
        """

    @abstractmethod
    def motor_soportado(self, extension: str) -> bool:
        """
        Indica si este motor puede emular ROMs con la extensión dada.

        Args:
            extension: Extensión en minúsculas sin punto (ej. "sfc", "gb", "iso").

        Returns:
            True si el motor tiene soporte para esa extensión.
        """


# ---------------------------------------------------------------------------
# Excepciones del módulo engines
# ---------------------------------------------------------------------------

class MotorNoDisponibleError(Exception):
    """El ejecutable del emulador no está instalado o la ruta configurada no existe."""
    # TODO: incluir ruta esperada y sugerencia de instalación en fase siguiente.


class ROMNoSoportadaError(Exception):
    """La extensión del archivo ROM no es compatible con este motor."""
    # TODO: incluir extensión y motores alternativos disponibles en fase siguiente.


class EmulacionEnProgresoError(Exception):
    """Se intentó iniciar una sesión mientras otra estaba activa."""
    # TODO: incluir juego_id de la sesión activa en fase siguiente.
