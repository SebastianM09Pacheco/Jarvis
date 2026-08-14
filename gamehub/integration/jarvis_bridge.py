"""
gamehub/integration/jarvis_bridge.py
======================================
Puente de integración entre Jarvis y GameHub.

Responsabilidad única:
    Exponer un conjunto de funciones de alto nivel que jarvis.py puede llamar
    para interactuar con GameHub sin conocer los detalles de FastAPI, la DB,
    ni la lógica de emulación. Todas las funciones realizan llamadas HTTP
    al servidor FastAPI local (http://127.0.0.1:8765) usando `urllib` (stdlib).

Uso desde jarvis.py:
    from gamehub.integration.jarvis_bridge import abrir_juego, buscar_juego
    resultado = abrir_juego("Super Mario World")
    # resultado: {"ok": True, "juego_id": 7, "mensaje": "Iniciando Super Mario World..."}

Diseño:
    - Usa `urllib.request` (stdlib) para evitar dependencias adicionales.
      Si en el futuro se quiere `httpx` para async, ver TODO al final.
    - Todas las funciones capturan errores de red y devuelven dicts de error
      sin propagar excepciones a Jarvis. Jarvis puede usar `resultado["ok"]`
      directamente en su lógica de respuesta de voz.
    - El servidor GameHub debe estar corriendo antes de llamar estas funciones.
      Ver `iniciar_servidor()` para el modo auto-start (implementación futura).

# TODO: agregar función `iniciar_servidor()` para que Jarvis pueda levantar
#       GameHub como subproceso si no está corriendo (Fase siguiente).
# TODO: migrar a httpx AsyncClient cuando Jarvis tenga un event loop propio.
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional, Union

from gamehub.config.settings import GAMEHUB_BASE_URL

logger = logging.getLogger(__name__)

# Timeout para llamadas HTTP al servidor local. Si tarda más de esto,
# algo está muy mal (el servidor probablemente no está corriendo).
_HTTP_TIMEOUT: float = 5.0


# ---------------------------------------------------------------------------
# HTTP helpers (sin dependencias externas)
# ---------------------------------------------------------------------------

def _get(path: str, params: Optional[dict] = None) -> dict:
    """
    HTTP GET al servidor GameHub. Devuelve el JSON parseado o un dict de error.

    Args:
        path:   Path relativo (ej. "/biblioteca/juegos").
        params: Parámetros de query string (ej. {"buscar": "mario", "limit": 10}).

    Returns:
        JSON parseado, o {"ok": False, "error": "<mensaje>"} en caso de fallo.
    """
    url = GAMEHUB_BASE_URL + path
    if params:
        url += "?" + urllib.parse.urlencode(params)

    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        logger.warning("GET %s → HTTP %d: %s", path, e.code, body)
        try:
            detail = json.loads(body).get("detail", body)
        except Exception:
            detail = body
        return {"ok": False, "error": f"HTTP {e.code}", "detalle": detail}
    except urllib.error.URLError as e:
        logger.warning("GET %s → No se pudo conectar: %s", path, e.reason)
        return {"ok": False, "error": "servidor_no_disponible", "detalle": str(e.reason)}
    except Exception as e:
        logger.error("GET %s → Error inesperado: %s", path, e, exc_info=True)
        return {"ok": False, "error": "error_desconocido", "detalle": str(e)}


def _post(path: str, body: Optional[dict] = None) -> dict:
    """
    HTTP POST al servidor GameHub. Devuelve el JSON parseado o un dict de error.

    Args:
        path: Path relativo (ej. "/playback/iniciar/7").
        body: Cuerpo JSON (opcional).

    Returns:
        JSON parseado, o {"ok": False, "error": "<mensaje>"} en caso de fallo.
    """
    url = GAMEHUB_BASE_URL + path
    data = json.dumps(body or {}).encode()

    try:
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body_str = e.read().decode(errors="replace")
        logger.warning("POST %s → HTTP %d: %s", path, e.code, body_str)
        try:
            detail = json.loads(body_str).get("detail", body_str)
        except Exception:
            detail = body_str
        return {"ok": False, "error": f"HTTP {e.code}", "detalle": detail, "codigo": e.code}
    except urllib.error.URLError as e:
        logger.warning("POST %s → No se pudo conectar: %s", path, e.reason)
        return {
            "ok": False,
            "error": "servidor_no_disponible",
            "detalle": (
                "El servidor GameHub no está corriendo. "
                f"Inicialo con: uvicorn gamehub.api.main:app --port 8765 ({e.reason})"
            ),
        }
    except Exception as e:
        logger.error("POST %s → Error inesperado: %s", path, e, exc_info=True)
        return {"ok": False, "error": "error_desconocido", "detalle": str(e)}


# ---------------------------------------------------------------------------
# Funciones públicas de la API del bridge
# ---------------------------------------------------------------------------

def abrir_juego(nombre_o_id: Union[str, int]) -> dict:
    """
    Busca el juego por nombre (fuzzy) o ID y lanza la emulación.

    Lógica de búsqueda:
    - Si `nombre_o_id` es entero o string numérico: búsqueda por ID exacto.
    - Si es string no numérico: búsqueda LIKE `%texto%` (insensible a mayúsculas).
      - 0 resultados → {"ok": False, "mensaje": "No se encontró ningún juego..."}
      - 1 resultado   → se lanza directamente la emulación.
      - 2+ resultados → devuelve la lista de coincidencias para que Jarvis decida
                        cuál comunicar por voz (no adivina).

    Args:
        nombre_o_id: Nombre del juego (búsqueda difusa) o ID entero exacto.

    Returns:
        {
            "ok": bool,
            "juego_id": int | None,
            "nombre_juego": str | None,
            "mensaje": str,
            "coincidencias": list[dict] | None  # Solo si hubo ambigüedad.
        }
    """
    # 1. Determinar si es búsqueda por ID o por nombre.
    es_id = isinstance(nombre_o_id, int) or (
        isinstance(nombre_o_id, str) and nombre_o_id.strip().isdigit()
    )

    if es_id:
        juego_id = int(nombre_o_id)
        return _lanzar_por_id(juego_id)

    # 2. Búsqueda por nombre con LIKE.
    texto = str(nombre_o_id).strip()
    if not texto:
        return {"ok": False, "juego_id": None, "mensaje": "El texto de búsqueda está vacío.", "coincidencias": None}

    respuesta = _get("/biblioteca/juegos", params={"buscar": texto, "limit": 10})

    if "error" in respuesta:
        return {
            "ok": False,
            "juego_id": None,
            "nombre_juego": None,
            "mensaje": f"No se pudo conectar con GameHub: {respuesta.get('detalle', '')}",
            "coincidencias": None,
        }

    juegos: list[dict] = respuesta.get("juegos", [])
    total = respuesta.get("total", 0)

    if total == 0:
        return {
            "ok": False,
            "juego_id": None,
            "nombre_juego": None,
            "mensaje": f"No se encontró ningún juego con el nombre '{texto}' en la biblioteca.",
            "coincidencias": None,
        }

    if total == 1:
        # Un único resultado → lanzar directamente.
        return _lanzar_por_id(juegos[0]["id"])

    # Múltiples resultados → Jarvis decide.
    nombres = [f"• {j['nombre']} ({j.get('consola', '?')})" for j in juegos[:5]]
    return {
        "ok": False,
        "juego_id": None,
        "nombre_juego": None,
        "mensaje": (
            f"Encontré {total} juegos que coinciden con '{texto}'. "
            "¿Cuál querés abrir?\n" + "\n".join(nombres)
        ),
        "coincidencias": juegos[:10],
    }


def buscar_juego(query: str) -> list[dict]:
    """
    Busca juegos en la biblioteca por nombre (insensible a mayúsculas).

    Args:
        query: Texto libre de búsqueda (ej. "mario", "zelda snes").

    Returns:
        Lista de dicts con: id, nombre, consola, portada_url.
        Lista vacía si no hay coincidencias o el servidor no responde.
    """
    respuesta = _get("/biblioteca/juegos", params={"buscar": query.strip(), "limit": 20})
    if "error" in respuesta:
        logger.warning("buscar_juego('%s') falló: %s", query, respuesta.get("detalle"))
        return []
    return respuesta.get("juegos", [])


def listar_favoritos() -> list[dict]:
    """
    Devuelve todos los juegos marcados como favorito.

    Returns:
        Lista de dicts con: id, nombre, consola, portada_url, tiempo_jugado_segundos.
        Lista vacía si no hay favoritos o el servidor no responde.
    """
    respuesta = _get("/biblioteca/juegos", params={"favorito": "true", "limit": 100})
    if "error" in respuesta:
        logger.warning("listar_favoritos() falló: %s", respuesta.get("detalle"))
        return []
    return respuesta.get("juegos", [])


def listar_recientes(limite: int = 10) -> list[dict]:
    """
    Devuelve los últimos juegos abiertos, ordenados por `ultima_vez_abierto` DESC.

    Args:
        limite: Número máximo de resultados (por defecto 10, máximo 50).

    Returns:
        Lista de dicts con: id, nombre, consola, portada_url, ultima_vez_abierto.
        Lista vacía si no hay juegos con historial o el servidor no responde.

    # TODO: agregar endpoint /biblioteca/juegos?orden=recientes en Fase siguiente
    #       para obtener juegos ordenados por ultima_vez_abierto. Por ahora se
    #       filtra en el cliente.
    """
    respuesta = _get("/biblioteca/juegos", params={"limit": min(limite, 50)})
    if "error" in respuesta:
        logger.warning("listar_recientes() falló: %s", respuesta.get("detalle"))
        return []

    juegos = respuesta.get("juegos", [])
    # Filtrar solo los que tienen historial y ordenar localmente.
    con_historial = [j for j in juegos if j.get("ultima_vez_abierto")]
    con_historial.sort(key=lambda j: j["ultima_vez_abierto"], reverse=True)
    return con_historial[:limite]


def consultar_tiempo_jugado(juego_id: int) -> dict:
    """
    Devuelve estadísticas de tiempo para un juego específico.

    Args:
        juego_id: ID entero del juego en la DB.

    Returns:
        {
            "juego_id": int,
            "tiempo_segundos": int,
            "veces_iniciado": int,
            "ultima_sesion": str | None  # ISO 8601
        }
        Dict con "ok": False si el juego no existe o el servidor no responde.
    """
    respuesta = _get(f"/biblioteca/juegos/{juego_id}")
    if "error" in respuesta:
        return {
            "ok": False,
            "juego_id": juego_id,
            "tiempo_segundos": 0,
            "veces_iniciado": 0,
            "ultima_sesion": None,
            "mensaje": respuesta.get("detalle", "Error desconocido"),
        }
    return {
        "ok": True,
        "juego_id": juego_id,
        "tiempo_segundos": respuesta.get("tiempo_jugado_segundos", 0),
        "veces_iniciado": respuesta.get("veces_iniciado", 0),
        "ultima_sesion": respuesta.get("ultima_vez_abierto"),
    }


def obtener_info_juego(juego_id: int) -> dict:
    """
    Devuelve el perfil completo de un juego: metadatos, estadísticas y estado de caché.

    Args:
        juego_id: ID entero del juego en la DB.

    Returns:
        Dict con todos los campos del juego, o dict vacío si no existe.
    """
    respuesta = _get(f"/biblioteca/juegos/{juego_id}")
    if "error" in respuesta:
        logger.warning("obtener_info_juego(%d) falló: %s", juego_id, respuesta.get("detalle"))
        return {}
    return respuesta


def esta_corriendo_gamehub() -> bool:
    """
    Verifica si el servidor GameHub está activo.

    Hace GET /health y espera respuesta en 2 segundos.

    Returns:
        True si el servidor responde, False si no está corriendo.
    """
    try:
        req = urllib.request.Request(GAMEHUB_BASE_URL + "/health", method="GET")
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            return resp.status == 200
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Helpers privados
# ---------------------------------------------------------------------------

def _lanzar_por_id(juego_id: int) -> dict:
    """
    Llama a POST /playback/iniciar/{juego_id} y formatea la respuesta para Jarvis.

    Args:
        juego_id: ID del juego a lanzar.

    Returns:
        {"ok": bool, "juego_id": int | None, "nombre_juego": str | None, "mensaje": str}
    """
    respuesta = _post(f"/playback/iniciar/{juego_id}")

    if respuesta.get("ok"):
        nombre = respuesta.get("nombre_juego", f"Juego #{juego_id}")
        return {
            "ok": True,
            "juego_id": juego_id,
            "nombre_juego": nombre,
            "sesion_id": respuesta.get("sesion_id"),
            "mensaje": f"Iniciando {nombre}...",
        }

    # Mapear códigos de error HTTP a mensajes amigables para Jarvis.
    codigo = respuesta.get("codigo", 0)
    detalle = respuesta.get("detalle", respuesta.get("error", "Error desconocido"))

    if isinstance(detalle, dict):
        # FastAPI puede devolver el detail como dict (ej. error rom_no_cacheado).
        mensaje_voz = detalle.get("mensaje", str(detalle))
    else:
        mensaje_voz = str(detalle)

    if codigo == 404:
        if "ROM" in mensaje_voz or "archivo" in mensaje_voz.lower():
            mensaje_voz = f"No encontré el archivo ROM en disco. ¿Ejecutaste el escaneo de biblioteca?"
        else:
            mensaje_voz = f"No hay ningún juego con id {juego_id} en la biblioteca."
    elif codigo == 409:
        if "rom_no_cacheado" in str(detalle):
            mensaje_voz = "Ese juego está en Google Drive y todavía no fue descargado."
        else:
            mensaje_voz = "Ya hay otro juego corriendo. Cerralo primero."
    elif codigo == 503:
        mensaje_voz = "RetroArch no está instalado o no está configurado correctamente."

    return {
        "ok": False,
        "juego_id": juego_id,
        "nombre_juego": None,
        "mensaje": mensaje_voz,
        "coincidencias": None,
    }
