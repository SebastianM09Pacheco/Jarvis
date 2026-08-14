"""
gamehub/integration/gamehub_client.py
========================================
Cliente liviano de GameHub para ser importado desde jarvis.py.

Responsabilidad única:
    Proveer funciones de alto nivel (gh_*) que jarvis.py puede llamar sin conocer
    nada de FastAPI, SQLAlchemy ni emuladores. Todas las funciones son síncronas,
    no levantan excepciones y devuelven mensajes en español listos para ser dichos
    por voz.

    Este archivo es una capa fina sobre jarvis_bridge.py: reutiliza sus helpers
    _get/_post y agrega la lógica de auto-arranque del servidor.

Funciones públicas:
    gh_abrir_juego(nombre)          → Busca y lanza un juego por nombre.
    gh_buscar_juego(query)          → Devuelve lista de matches.
    gh_listar_favoritos()           → Lista de juegos favoritos.
    gh_abrir_interfaz_completa()    → Levanta el servidor si es necesario y abre el navegador.

Diseño:
    - Usa stdlib únicamente (subprocess, webbrowser, urllib). No requiere dependencias nuevas.
    - Si el servidor no está corriendo, lo levanta en un subproceso daemon y espera
      hasta 8 segundos a que responda en /health antes de abrir el navegador.
    - Pywebview (ventana nativa): # TODO: Fase 6

# TODO: Fase 6 — reemplazar webbrowser.open() por apertura de ventana pywebview.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time
import webbrowser
from typing import Optional

from gamehub.integration.jarvis_bridge import (
    abrir_juego,
    buscar_juego,
    esta_corriendo_gamehub,
    listar_favoritos,
)
from gamehub.config.settings import GAMEHUB_BASE_URL, GAMEHUB_HOST, GAMEHUB_PORT

# Import diferido de app_window para no requerir pywebview en el arranque de Jarvis.
# Se carga solo cuando el usuario pide abrir la interfaz.
try:
    from gamehub.frontend import app_window as _app_window
    _PYWEBVIEW_DISPONIBLE = True
except ImportError:
    _app_window = None
    _PYWEBVIEW_DISPONIBLE = False

logger = logging.getLogger(__name__)

# Tiempo máximo en segundos que esperamos al servidor tras lanzarlo.
_STARTUP_TIMEOUT: float = 8.0
# Intervalo entre intentos de health-check.
_HEALTH_POLL_INTERVAL: float = 0.5


# ---------------------------------------------------------------------------
# Funciones públicas (prefijo gh_ para evitar colisiones con jarvis.py)
# ---------------------------------------------------------------------------

def gh_abrir_juego(nombre: str) -> dict:
    """
    Busca el juego por nombre y lanza la emulación.

    Args:
        nombre: Nombre del juego tal como lo dijo el usuario.

    Returns:
        {
            "ok": bool,
            "juego_id": int | None,
            "nombre_juego": str | None,
            "mensaje": str,           ← listo para speak_and_wait()
            "coincidencias": list | None
        }
    """
    return abrir_juego(nombre)


def gh_buscar_juego(query: str) -> list[dict]:
    """
    Busca juegos en la biblioteca por nombre.

    Returns:
        Lista de dicts con: id, nombre, consola, portada_url.
        Lista vacía si no hay coincidencias o el servidor no responde.
    """
    return buscar_juego(query)


def gh_listar_favoritos() -> list[dict]:
    """
    Devuelve todos los juegos marcados como favorito.

    Returns:
        Lista de dicts con: id, nombre, consola, portada_url, tiempo_jugado_segundos.
    """
    return listar_favoritos()


def gh_abrir_interfaz_completa() -> dict:
    """
    Abre la interfaz completa de GameHub.

    Flujo (Fase 6):
    1. Si el servidor ya está corriendo → abre la ventana pywebview y retorna.
    2. Si no está corriendo → lanza uvicorn en un subproceso daemon.
    3. Espera hasta _STARTUP_TIMEOUT segundos a que /health responda.
    4. Abre la ventana pywebview (o el navegador si pywebview no está instalado).

    Returns:
        {
            "ok": bool,
            "mensaje": str     ← listo para speak_and_wait()
        }
    """
    # Asegurar que el servidor esté corriendo.
    if not esta_corriendo_gamehub():
        logger.info("gh_abrir_interfaz_completa: servidor no activo, lanzando uvicorn...")
        try:
            _lanzar_servidor()
        except Exception as exc:
            logger.error("No se pudo lanzar el servidor GameHub: %s", exc, exc_info=True)
            return {
                "ok": False,
                "mensaje": (
                    "No pude iniciar GameHub. "
                    f"Error: {exc}. "
                    "Probá ejecutarlo manualmente: "
                    "uvicorn gamehub.api.main:app --host 127.0.0.1 --port 8765"
                ),
            }

        listo = _esperar_servidor()
        if not listo:
            return {
                "ok": False,
                "mensaje": (
                    "Lancé GameHub pero no respondió a tiempo. "
                    "Esperá unos segundos y decime 'abre GameHub' de nuevo."
                ),
            }

    # --- Fase 6: abrir ventana pywebview (o navegador como fallback) ---
    if _PYWEBVIEW_DISPONIBLE and _app_window is not None:
        # en_hilo=True: webview.start() corre en un hilo daemon para no bloquear Jarvis/Tkinter.
        _app_window.abrir_ventana(en_hilo=True)
        return {
            "ok": True,
            "mensaje": "GameHub abierto en ventana nativa.",
        }
    else:
        # Fallback: pywebview no instalado → navegador del sistema.
        webbrowser.open(GAMEHUB_BASE_URL)
        return {
            "ok": True,
            "mensaje": (
                "GameHub abierto en el navegador. "
                "Instalá pywebview para una ventana nativa: pip install pywebview"
            ),
        }


# ---------------------------------------------------------------------------
# Helpers privados
# ---------------------------------------------------------------------------

def _lanzar_servidor() -> None:
    """
    Lanza el servidor GameHub como subproceso daemon usando uvicorn.

    El proceso se separa del proceso padre (CREATE_NEW_PROCESS_GROUP en Windows,
    start_new_session en Unix) para que sobreviva al ciclo de vida de jarvis.py
    si el usuario lo cierra.
    """
    cmd = [
        sys.executable, "-m", "uvicorn",
        "gamehub.api.main:app",
        "--host", GAMEHUB_HOST,
        "--port", str(GAMEHUB_PORT),
        "--log-level", "warning",    # Silenciar logs de uvicorn en la consola de Jarvis
    ]

    kwargs: dict = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }

    # En Windows usar CREATE_NEW_PROCESS_GROUP para que no muera con Jarvis.
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True

    subprocess.Popen(cmd, **kwargs)
    logger.info("Servidor GameHub lanzado en %s (proceso separado).", GAMEHUB_BASE_URL)


def _esperar_servidor(timeout: float = _STARTUP_TIMEOUT) -> bool:
    """
    Espera hasta que /health responda 200 o se agote el timeout.

    Returns:
        True si el servidor está listo, False si se agotó el tiempo.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if esta_corriendo_gamehub():
            return True
        time.sleep(_HEALTH_POLL_INTERVAL)
    return False
