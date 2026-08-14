"""
gamehub/core/metadata/metadata_provider.py
============================================
Proveedor de metadatos para enriquecer la información de los juegos.

Responsabilidad única:
    Obtener carátulas, descripción, año, género y otras propiedades de un juego
    consultando TheGamesDB (API pública, gratuita).

Proveedor activo en Fase 5: TheGamesDB
    - API key simple (sin OAuth), variable de entorno: THEGAMESDB_API_KEY
    - Documentación: https://api.thegamesdb.net/
    - Cobertura fuerte en consolas retro (el mismo catálogo que usa LaunchBox/Playnite).

Modo deshabilitado:
    Si THEGAMESDB_API_KEY no está configurada, `TheGamesDBProvider.disponible` es False.
    Las llamadas a `buscar_metadata()` retornan None silenciosamente.
    El resto de GameHub sigue funcionando normalmente — el escaneo no se bloquea.

Rate limiting:
    Si la API devuelve HTTP 429, se espera 5 s y se reintenta una vez.
    Si vuelve a fallar, el juego queda sin metadata y el escaneo continúa.

# TODO: agregar ScreenScraper como fallback (mejor cobertura retro latinoamericana).
# TODO: implementar caché local de respuestas para evitar consultas duplicadas.
"""

from __future__ import annotations

import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

_THEGAMESDB_BASE = "https://api.thegamesdb.net/v1"
_HTTP_TIMEOUT = 10.0          # segundos — la API puede ser lenta
_RATE_LIMIT_WAIT = 5.0        # segundos de espera en caso de 429

# Mapeo de nombres de consola GameHub → platform_id de TheGamesDB.
# Lista completa: https://api.thegamesdb.net/v1/Platforms
# Se usa como filtro opcional para mejorar la precisión de los resultados.
_CONSOLA_A_PLATFORM: dict[str, int] = {
    # Nintendo
    "super nintendo": 6,
    "snes": 6,
    "nes": 7,
    "game boy": 4,
    "game boy color": 41,
    "game boy advance": 5,
    "nintendo 64": 3,
    "nintendo ds": 8,
    "gamecube": 2,
    "wii": 9,
    # Sega
    "sega genesis": 18,
    "mega drive": 18,
    "sega saturn": 17,
    "dreamcast": 16,
    "sega master system": 35,
    "game gear": 20,
    # Sony
    "playstation": 10,
    "ps1": 10,
    "psx": 10,
    "playstation 2": 11,
    "ps2": 11,
    "playstation portable": 13,
    "psp": 13,
    # Atari
    "atari 2600": 22,
    "atari 7800": 26,
    # Arcade
    "arcade": 23,
    "mame": 23,
    # PC
    "pc": 1,
}


# ---------------------------------------------------------------------------
# Dataclass de resultado
# ---------------------------------------------------------------------------

@dataclass
class MetadataResult:
    """Resultado normalizado de una consulta de metadatos."""

    nombre: str
    año: Optional[int] = None
    genero: Optional[str] = None
    descripcion: Optional[str] = None
    portada_url: Optional[str] = None          # URL remota de la imagen de portada
    fondo_url: Optional[str] = None            # URL remota de la imagen de fondo/banner
    desarrollador: Optional[str] = None
    portada_local: Optional[str] = None        # Ruta local después de descargar
    fondo_local: Optional[str] = None          # Ruta local después de descargar


# ---------------------------------------------------------------------------
# Proveedor TheGamesDB
# ---------------------------------------------------------------------------

class TheGamesDBProvider:
    """
    Proveedor de metadatos usando TheGamesDB API v1.

    Args:
        api_key: Clave de API obtenida en https://forums.thegamesdb.net/viewforum.php?f=10
                 Si es None o vacía, el proveedor opera en modo deshabilitado.
    """

    def __init__(self, api_key: Optional[str] = None) -> None:
        self._api_key = api_key or ""
        self.disponible: bool = bool(self._api_key.strip())
        if not self.disponible:
            logger.info(
                "TheGamesDBProvider: THEGAMESDB_API_KEY no configurada. "
                "El enriquecimiento de metadatos está deshabilitado. "
                "Agrega la clave en el archivo .env para activarlo."
            )

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------

    def buscar_metadata(self, nombre_juego: str, consola: str = "") -> Optional[MetadataResult]:
        """
        Busca metadatos de un juego por nombre y consola.

        Args:
            nombre_juego: Nombre del juego (puede ser aproximado).
            consola:      Nombre de la consola (ej. "Super Nintendo"). Opcional.

        Returns:
            MetadataResult con los campos disponibles, o None si no se encontró
            resultado o el proveedor está deshabilitado.
        """
        if not self.disponible:
            return None

        platform_id = self._resolver_platform_id(consola)
        params: dict = {
            "apikey": self._api_key,
            "name": nombre_juego,
            "fields": "overview,genres,rating,publishers,developers",
            "include": "boxart",
            "filter[platform]": str(platform_id) if platform_id else "",
        }
        # Eliminar parámetros vacíos
        params = {k: v for k, v in params.items() if v}

        datos = self._get("/Games/ByGameName", params)
        if datos is None:
            return None

        juegos = datos.get("data", {}).get("games", [])
        if not juegos:
            logger.debug(
                "TheGamesDB: sin resultados para '%s' (consola='%s').",
                nombre_juego, consola,
            )
            return None

        # Tomar el primer resultado (el más relevante según la API).
        juego = juegos[0]
        include = datos.get("include", {})

        return self._parsear_resultado(juego, include)

    def descargar_portada(self, url: str, destino: str) -> Optional[str]:
        """
        Descarga una imagen desde `url` y la guarda en `destino`.

        Args:
            url:     URL remota de la imagen.
            destino: Ruta local donde guardar el archivo.

        Returns:
            Ruta local del archivo guardado, o None si la descarga falló.
        """
        if not url:
            return None
        try:
            Path(destino).parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(url, destino)
            logger.debug("Imagen descargada: %s → %s", url, destino)
            return destino
        except Exception as exc:
            logger.warning("Error al descargar imagen '%s': %s", url, exc)
            return None

    # ------------------------------------------------------------------
    # Helpers privados
    # ------------------------------------------------------------------

    def _resolver_platform_id(self, consola: str) -> Optional[int]:
        """Convierte el nombre de consola a su ID en TheGamesDB."""
        if not consola:
            return None
        consola_lower = consola.lower().strip()
        # Búsqueda exacta primero
        if consola_lower in _CONSOLA_A_PLATFORM:
            return _CONSOLA_A_PLATFORM[consola_lower]
        # Búsqueda parcial como fallback
        for clave, pid in _CONSOLA_A_PLATFORM.items():
            if clave in consola_lower or consola_lower in clave:
                return pid
        return None

    def _parsear_resultado(self, juego: dict, include: dict) -> MetadataResult:
        """Convierte el dict de la API al dataclass MetadataResult."""
        juego_id = juego.get("id")
        nombre = juego.get("game_title", "")

        # Año de lanzamiento (viene como "YYYY-MM-DD" o "YYYY")
        año = None
        release_date = juego.get("release_date", "")
        if release_date and len(release_date) >= 4:
            try:
                año = int(release_date[:4])
            except ValueError:
                pass

        # Géneros (IDs; la API no los expande en este endpoint sin campos extra)
        genero = None
        generos_lista = juego.get("genres")
        if isinstance(generos_lista, list) and generos_lista:
            # TheGamesDB devuelve IDs de género; usar el nombre si está en include
            genres_map = include.get("genres", {})
            if genres_map and str(generos_lista[0]) in genres_map:
                genero = genres_map[str(generos_lista[0])].get("genre", "")
            else:
                # Fallback: al menos tenemos el ID, dejar vacío
                genero = None

        descripcion = juego.get("overview") or None

        # Imágenes (vienen en include.boxart)
        portada_url = None
        fondo_url = None
        boxart_data = include.get("boxart", {})
        base_url_obj = boxart_data.get("base_url", {})
        base_url = base_url_obj.get("original", "") if base_url_obj else ""
        datos_imagenes = boxart_data.get("data", {})
        imagenes_juego: list = datos_imagenes.get(str(juego_id), []) if juego_id else []

        for img in imagenes_juego:
            tipo = img.get("type", "")
            lado = img.get("side", "")
            filename = img.get("filename", "")
            if not filename:
                continue
            url = base_url + filename if base_url else filename
            if tipo == "boxart" and lado == "front" and portada_url is None:
                portada_url = url
            elif tipo in ("fanart", "banner", "screenshot") and fondo_url is None:
                fondo_url = url

        return MetadataResult(
            nombre=nombre,
            año=año,
            genero=genero,
            descripcion=descripcion,
            portada_url=portada_url,
            fondo_url=fondo_url,
        )

    def _get(self, endpoint: str, params: dict, _retry: bool = True) -> Optional[dict]:
        """
        GET al endpoint de TheGamesDB. Maneja rate limiting (429) con un reintento.

        Returns:
            Dict JSON parseado, o None en caso de error irrecuperable.
        """
        url = _THEGAMESDB_BASE + endpoint + "?" + urllib.parse.urlencode(params)
        try:
            req = urllib.request.Request(url, method="GET")
            req.add_header("Accept", "application/json")
            with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and _retry:
                logger.warning(
                    "TheGamesDB: rate limit alcanzado. Esperando %.0fs y reintentando...",
                    _RATE_LIMIT_WAIT,
                )
                time.sleep(_RATE_LIMIT_WAIT)
                return self._get(endpoint, params, _retry=False)
            logger.warning("TheGamesDB HTTP %d para '%s'.", exc.code, endpoint)
            return None
        except urllib.error.URLError as exc:
            logger.warning("TheGamesDB: no se pudo conectar — %s.", exc.reason)
            return None
        except Exception as exc:
            logger.error("TheGamesDB: error inesperado — %s.", exc, exc_info=True)
            return None


# ---------------------------------------------------------------------------
# Instancia global (singleton lazy) — usada por enrichment_service
# ---------------------------------------------------------------------------

_instancia: Optional[TheGamesDBProvider] = None


def get_provider() -> TheGamesDBProvider:
    """
    Retorna (o crea) la instancia global del proveedor TheGamesDB.

    La API key se lee desde la variable de entorno THEGAMESDB_API_KEY.
    Si no está configurada, el proveedor se devuelve en modo deshabilitado.
    """
    global _instancia
    if _instancia is None:
        api_key = os.getenv("THEGAMESDB_API_KEY", "")
        _instancia = TheGamesDBProvider(api_key=api_key)
    return _instancia


# ---------------------------------------------------------------------------
# Clase pública legada (mantiene compatibilidad con la firma del stub de Fase 1)
# ---------------------------------------------------------------------------

class MetadataProvider:
    """
    Fachada de compatibilidad con el stub de Fase 1.

    Delega en TheGamesDBProvider internamente.
    Se mantiene para que cualquier código que importara MetadataProvider siga funcionando.
    """

    def __init__(self, proveedor: str = "thegamesdb", api_key: Optional[str] = None) -> None:
        self._proveedor = TheGamesDBProvider(api_key=api_key or os.getenv("THEGAMESDB_API_KEY", ""))
        self.disponible = self._proveedor.disponible

    def buscar_metadatos(self, nombre: str, consola: str = "") -> Optional[dict]:
        """Compatibilidad con la firma del stub de Fase 1."""
        resultado = self._proveedor.buscar_metadata(nombre, consola)
        if resultado is None:
            return None
        return {
            "nombre": resultado.nombre,
            "año": resultado.año,
            "genero": resultado.genero,
            "descripcion": resultado.descripcion,
            "portada_url": resultado.portada_url,
            "fondo_url": resultado.fondo_url,
        }

    def descargar_portada(self, url: str, destino: str) -> Optional[str]:
        """Compatibilidad con la firma del stub de Fase 1."""
        return self._proveedor.descargar_portada(url, destino)
