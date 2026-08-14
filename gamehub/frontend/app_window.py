"""
gamehub/frontend/app_window.py
================================
Ventana nativa del SO para GameHub, powered by pywebview.

Responsabilidad única:
    Abrir una ventana nativa (WebView2 en Windows) que carga la interfaz
    FastAPI de GameHub en http://127.0.0.1:8765. No gestiona el servidor —
    reutiliza los helpers de gamehub_client.py para detectarlo y lanzarlo.

Funciones públicas:
    abrir_ventana(en_hilo=True)
        Verifica el servidor → lo lanza si es necesario → abre la ventana.
        Si en_hilo=True, corre webview.start() en un hilo daemon (para Jarvis,
        que tiene Tkinter en el hilo principal).
        Si en_hilo=False, corre webview.start() bloqueante (modo standalone).

Modo standalone:
    python -m gamehub.frontend.app_window
    → Levanta el servidor y abre la ventana directamente.

Fallback:
    Si pywebview no está instalado, abre el navegador default con un aviso en consola.
    Instalar con: pip install pywebview

Notas Windows:
    pywebview usa WebView2 (Microsoft Edge Chromium). En Windows 11 ya viene
    instalado. En Windows 10 puede requerirse instalarlo desde:
    https://developer.microsoft.com/microsoft-edge/webview2/
"""

from __future__ import annotations

import logging
import sys
import threading
import webbrowser
from typing import Optional

logger = logging.getLogger(__name__)

# Importación diferida de pywebview — si no está disponible, usamos fallback.
try:
    import webview
    PYWEBVIEW_DISPONIBLE = True
except ImportError:
    PYWEBVIEW_DISPONIBLE = False
    logger.warning(
        "pywebview no está instalado. GameHub usará el navegador del sistema como fallback. "
        "Instalá la dependencia con: pip install pywebview"
    )

# Importar configuración del servidor
from gamehub.config.settings import GAMEHUB_BASE_URL, GAMEHUB_HOST, GAMEHUB_PORT


# ---------------------------------------------------------------------------
# Estado de la ventana (singleton para evitar abrir dos ventanas)
# ---------------------------------------------------------------------------

_ventana_activa: bool = False
_ventana_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Función pública principal
# ---------------------------------------------------------------------------

def abrir_ventana(en_hilo: bool = True) -> None:
    """
    Abre la ventana nativa de GameHub.

    Flujo:
    1. Verifica si el servidor GameHub ya corre (GET /health).
    2. Si no, lo levanta con uvicorn y espera hasta 8 segundos.
    3. Crea la ventana pywebview apuntando a GAMEHUB_BASE_URL.
    4. Si en_hilo=True → lanza webview.start() en un Thread daemon.
       Si en_hilo=False → llama webview.start() bloqueante (standalone).

    Args:
        en_hilo: True cuando se llama desde Jarvis (Tkinter ocupa el hilo principal).
                 False cuando se ejecuta standalone (este módulo como __main__).
    """
    global _ventana_activa

    with _ventana_lock:
        if _ventana_activa:
            logger.info("abrir_ventana: ya hay una ventana de GameHub activa. Ignorando.")
            return

    if not PYWEBVIEW_DISPONIBLE:
        _fallback_navegador()
        return

    # Asegurar que el servidor está corriendo.
    servidor_listo = _asegurar_servidor()
    if not servidor_listo:
        logger.error("No se pudo iniciar el servidor GameHub. Abriendo en navegador.")
        _fallback_navegador()
        return

    if en_hilo:
        hilo = threading.Thread(
            target=_correr_ventana_bloqueante,
            name="gamehub-webview",
            daemon=True,
        )
        hilo.start()
    else:
        _correr_ventana_bloqueante()


# ---------------------------------------------------------------------------
# Helpers privados
# ---------------------------------------------------------------------------

def _asegurar_servidor() -> bool:
    """
    Verifica si el servidor está activo; si no, lo lanza y espera.

    Reutiliza las funciones de gamehub_client para no duplicar lógica.

    Returns:
        True si el servidor está listo (ya corría o se levantó exitosamente).
        False si no se pudo levantar en el tiempo esperado.
    """
    # Import diferido para evitar imports circular al arrancar.
    from gamehub.integration.gamehub_client import (
        _esperar_servidor,
        _lanzar_servidor,
        esta_corriendo_gamehub,
    )

    if esta_corriendo_gamehub():
        logger.debug("_asegurar_servidor: servidor ya activo en %s.", GAMEHUB_BASE_URL)
        return True

    logger.info("_asegurar_servidor: servidor no activo, lanzando uvicorn...")
    try:
        _lanzar_servidor()
    except Exception as exc:
        logger.error("No se pudo lanzar el servidor: %s", exc, exc_info=True)
        return False

    return _esperar_servidor()


def _correr_ventana_bloqueante() -> None:
    """
    Crea la ventana pywebview y llama webview.start() (bloqueante).
    Debe correrse en el hilo correcto (main en macOS, cualquiera en Windows).
    """
    global _ventana_activa

    with _ventana_lock:
        _ventana_activa = True

    try:
        ventana = webview.create_window(
            title="GameHub",
            url=GAMEHUB_BASE_URL,
            width=1280,
            height=800,
            min_size=(960, 600),
            resizable=True,
            frameless=False,
            background_color="#0a0a0c",
            text_select=False,
        )
        logger.info("Ventana GameHub creada, iniciando webview.start()...")
        webview.start(debug=False)
        logger.info("Ventana GameHub cerrada por el usuario.")

    except Exception as exc:
        logger.error("Error en la ventana pywebview: %s", exc, exc_info=True)
        _fallback_navegador()

    finally:
        with _ventana_lock:
            _ventana_activa = False


def _fallback_navegador() -> None:
    """Abre el navegador del sistema como fallback cuando pywebview no está disponible."""
    print(
        f"[GameHub] Abriendo en el navegador del sistema: {GAMEHUB_BASE_URL}\n"
        "         Para una ventana nativa, instalá: pip install pywebview"
    )
    webbrowser.open(GAMEHUB_BASE_URL)


# ---------------------------------------------------------------------------
# Modo standalone
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import os
    # Asegurar que el working directory sea la raíz del proyecto Jarvis
    # para que los imports relativos de gamehub funcionen.
    proyecto_raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if proyecto_raiz not in sys.path:
        sys.path.insert(0, proyecto_raiz)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s | %(message)s")
    print(f"[GameHub] Iniciando en modo standalone → {GAMEHUB_BASE_URL}")
    abrir_ventana(en_hilo=False)   # Bloqueante: no retorna hasta que el usuario cierre la ventana.
