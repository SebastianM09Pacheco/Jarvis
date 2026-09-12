"""
discord_presence.py — Rich Presence animada de Discord para Jarvis.

Muestra el nombre "JARVIS" armándose y desarmándose letra por letra
en el perfil de Discord del usuario (vía IPC local, NO es un bot).

─── PASO MANUAL REQUERIDO ANTES DE USAR ─────────────────────────────────────
1. Entra a https://discord.com/developers/applications
2. Haz clic en "New Application" y ponle cualquier nombre (ej. "Jarvis").
3. Copia el "Application ID" que aparece en la sección General Information.
4. Pégalo en tu archivo .env:
       DISCORD_CLIENT_ID=123456789012345678
   (o cámbialo directamente en la constante DISCORD_CLIENT_ID de jarvis.py)
─────────────────────────────────────────────────────────────────────────────

Limitación técnica de Discord RPC:
- El protocolo IPC de Discord impone un límite DURO de 1 update cada 15 segundos.
- Cualquier llamada a update() dentro de esa ventana es silenciosamente ignorada.
- Por eso el intervalo entre pasos de la animación es de 15.5s (margen de seguridad).
- Un ciclo completo de 11 pasos tarda ~2.8 minutos.

Dependencia: pip install pypresence
"""

import threading
import itertools
import logging

logger = logging.getLogger(__name__)

# ─── Secuencia de animación ──────────────────────────────────────────────────
# Build (J→ JARVIS) + teardown (JARVIS → J), sin repetir extremos al ciclar.
# Nota: Discord RPC exige que 'details' tenga al menos 2 caracteres.
# El paso "J" (1 char) se representa como "J." para cumplir el requisito.
SECUENCIA_JARVIS = [
    "J.", "JA", "JAR", "JARV", "JARVI", "JARVIS",
    "JARVI", "JARV", "JAR", "JA", "J.",
]

# Intervalo entre pasos (segundos). NO reducir: límite duro de Discord RPC.
_INTERVALO_S = 15.5

# Tiempo de espera entre reintentos de conexión cuando Discord no está abierto.
_REINTENTO_S = 30.0


class RichPresenceManager:
    """Gestiona la Rich Presence animada de Discord para Jarvis.

    Corre en un hilo daemon en segundo plano; nunca bloquea ni tumba Jarvis
    si Discord no está disponible.
    """

    def __init__(self, client_id: str) -> None:
        """Inicializa el manager.

        Args:
            client_id: Application ID obtenido en discord.com/developers/applications.
        """
        self._client_id = client_id
        self.rpc = None
        self._stop_event = threading.Event()
        self._thread = None
        self._conectado = False

    # ─── API pública ─────────────────────────────────────────────────────────

    def iniciar(self) -> None:
        """Lanza el hilo de animación en background.

        Seguro de llamar aunque Discord no esté abierto; el hilo reintentará
        la conexión automáticamente con backoff de 30 segundos.
        """
        if self._thread and self._thread.is_alive():
            return  # ya corriendo

        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="discord-presence",
            daemon=True,
        )
        self._thread.start()
        print("[Discord Presence] Hilo iniciado.")

    def detener(self) -> None:
        """Detiene el hilo y limpia la Rich Presence del perfil de Discord.

        Se llama al cerrar Jarvis. Hace join con timeout corto para no bloquear
        el apagado si el hilo está en medio de una espera larga.
        """
        self._stop_event.set()

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

        # Cerrar la conexión RPC para que la activity desaparezca del perfil.
        if self.rpc is not None:
            try:
                self.rpc.close()
                print("[Discord Presence] Presence eliminada y conexión cerrada.")
            except Exception as e:
                pass  # silencioso al cerrar
            finally:
                self.rpc = None
                self._conectado = False

    # ─── Lógica interna ──────────────────────────────────────────────────────

    def _conectar(self) -> bool:
        """Intenta establecer conexión IPC con el cliente de Discord.

        Returns:
            True si la conexión fue exitosa, False en caso contrario.

        No lanza excepciones; cualquier fallo se loggea como aviso
        y devuelve False para que _loop() pueda reintentar con backoff.
        """
        try:
            from pypresence import Presence  # lazy import

            self.rpc = Presence(self._client_id)
            self.rpc.connect()
            self._conectado = True
            print("[Discord Presence] Conectado al cliente de Discord.")
            return True

        except Exception as e:
            self.rpc = None
            self._conectado = False
            print(
                f"[Discord Presence] No se pudo conectar a Discord ({e}). "
                f"¿Está Discord Desktop abierto? Reintentando en {_REINTENTO_S:.0f}s."
            )
            return False

    def _loop(self) -> None:
        """Bucle principal del hilo de Rich Presence.

        - Si no hay conexión activa, intenta conectar y espera _REINTENTO_S.
        - Si hay conexión, recorre SECUENCIA_JARVIS en ciclo infinito,
          actualizando la presence cada _INTERVALO_S segundos.
        - Si la conexión se pierde (Discord cerrado mientras Jarvis corre),
          marca la conexión como caída y vuelve a intentar en la siguiente vuelta.
        - Respeta self._stop_event: sale limpiamente en cuanto se active.
        """
        secuencia = itertools.cycle(SECUENCIA_JARVIS)

        while not self._stop_event.is_set():

            # ── Fase 1: asegurar conexión ────────────────────────────────────
            if not self._conectado:
                if not self._conectar():
                    # Discord no disponible; esperar antes del próximo reintento.
                    self._stop_event.wait(_REINTENTO_S)
                    continue  # volver al inicio del while

            # ── Fase 2: actualizar presence ──────────────────────────────────
            texto = next(secuencia)
            # Guarda defensiva: Discord RPC exige details >= 2 caracteres.
            if len(texto) < 2:
                texto = texto.ljust(2, ".")
            try:
                self.rpc.update(
                    details=texto,
                    large_text="Jarvis AI",
                )
            except Exception as e:
                # Discord se cerró mientras Jarvis corría, o cualquier otro error RPC.
                print(f"[Discord Presence] Conexión perdida ({e}). Reconectando...")
                self._conectado = False
                self.rpc = None
                # No esperamos _INTERVALO_S; volvemos al inicio para reconectar.
                continue

            # ── Fase 3: esperar hasta el próximo paso ────────────────────────
            # wait() permite salir inmediatamente si detener() se llama,
            # en lugar de bloquear los 15.5s completos en sleep().
            self._stop_event.wait(_INTERVALO_S)
