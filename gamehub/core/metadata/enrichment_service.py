"""
gamehub/core/metadata/enrichment_service.py
=============================================
Servicio de enriquecimiento de metadatos.

Responsabilidad única:
    Orquestar la consulta a TheGamesDB y la actualización de los campos de un
    juego en la base de datos. No conoce la lógica de escaneo ni de la API REST.

Funciones principales:
    enriquecer_juego(juego_id, session) -> bool
        Enriquece un juego puntual ya existente en la DB.

    enriquecer_pendientes(db_factory) -> dict
        Escanea todos los juegos sin metadata y los enriquece de a uno
        con una pequeña pausa para no saturar la API.

Las imágenes descargadas se guardan en:
    gamehub/data/media/{juego_id}/portada.{ext}
    gamehub/data/media/{juego_id}/fondo.{ext}

La ruta local queda guardada en juegos.portada_url / juegos.fondo_url,
reemplazando la URL remota — así la UI carga offline y rápido.

# TODO: agregar soporte de fallback a ScreenScraper si TheGamesDB no tiene datos.
# TODO: implementar caché de respuestas JSON para evitar hits repetidos.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable, Optional

from sqlalchemy.orm import Session

from gamehub.core.metadata.metadata_provider import MetadataResult, get_provider
from gamehub.db.models import Consola, Juego

logger = logging.getLogger(__name__)

# Pausa entre llamadas consecutivas a la API (segundos).
# TheGamesDB no publica un rate limit exacto; 0.5 s es conservador y seguro.
_PAUSA_ENTRE_LLAMADAS: float = 0.5

# Directorio base donde se guardan las imágenes locales.
_MEDIA_DIR = Path(__file__).parent.parent.parent / "data" / "media"


# ---------------------------------------------------------------------------
# Función pública: enriquecer un juego puntual
# ---------------------------------------------------------------------------

def enriquecer_juego(juego_id: int, session: Session) -> bool:
    """
    Consulta TheGamesDB para el juego indicado y actualiza sus campos en la DB.

    Descarga las imágenes a `gamehub/data/media/{juego_id}/` y guarda las rutas
    locales en `juegos.portada_url` / `juegos.fondo_url`.

    Args:
        juego_id: ID del juego en la tabla `juegos`.
        session:  Sesión SQLAlchemy ya abierta. El llamador hace commit/rollback.

    Returns:
        True  → se encontraron y aplicaron metadatos.
        False → no hay resultado (TheGamesDB no tiene el juego o está sin key).
    """
    juego: Optional[Juego] = session.query(Juego).filter(Juego.id == juego_id).first()
    if juego is None:
        logger.warning("enriquecer_juego: juego_id=%d no encontrado en la DB.", juego_id)
        return False

    consola: Optional[Consola] = juego.consola
    nombre_consola = consola.nombre if consola else ""

    provider = get_provider()
    if not provider.disponible:
        return False

    logger.debug(
        "Buscando metadata para '%s' (consola='%s')...", juego.nombre, nombre_consola
    )

    try:
        resultado: Optional[MetadataResult] = provider.buscar_metadata(
            juego.nombre, nombre_consola
        )
    except Exception as exc:
        logger.error(
            "Error al consultar TheGamesDB para '%s': %s", juego.nombre, exc, exc_info=True
        )
        return False

    if resultado is None:
        logger.debug("Sin resultados de TheGamesDB para '%s'.", juego.nombre)
        return False

    # --- Descargar imágenes localmente ---
    media_dir = _MEDIA_DIR / str(juego_id)
    media_dir.mkdir(parents=True, exist_ok=True)

    portada_local = None
    if resultado.portada_url:
        ext = _ext_desde_url(resultado.portada_url)
        destino = str(media_dir / f"portada{ext}")
        portada_local = provider.descargar_portada(resultado.portada_url, destino)

    fondo_local = None
    if resultado.fondo_url:
        ext = _ext_desde_url(resultado.fondo_url)
        destino = str(media_dir / f"fondo{ext}")
        fondo_local = provider.descargar_portada(resultado.fondo_url, destino)

    # --- Actualizar campos en la DB ---
    if resultado.descripcion:
        juego.descripcion = resultado.descripcion
    if resultado.año and juego.año is None:
        juego.año = resultado.año
    if resultado.genero and juego.genero is None:
        juego.genero = resultado.genero
    if portada_local:
        juego.portada_url = portada_local
    elif resultado.portada_url and not juego.portada_url:
        # Guardar URL remota como fallback si la descarga falló
        juego.portada_url = resultado.portada_url
    if fondo_local:
        juego.fondo_url = fondo_local
    elif resultado.fondo_url and not juego.fondo_url:
        juego.fondo_url = resultado.fondo_url

    session.flush()
    logger.info(
        "Metadata aplicada a '%s' (id=%d): año=%s, género=%s.",
        juego.nombre, juego_id, resultado.año, resultado.genero,
    )
    return True


# ---------------------------------------------------------------------------
# Función pública: enriquecer todos los juegos pendientes
# ---------------------------------------------------------------------------

def enriquecer_pendientes(db_factory: Callable[[], Session]) -> dict:
    """
    Recorre todos los juegos sin descripción y los enriquece de a uno.

    Diseñado para ejecutarse en un hilo de background (ve scan_service.py).
    Usa su propia sesión de DB para no bloquear otras operaciones.

    Args:
        db_factory: Callable que retorna una nueva sesión SQLAlchemy (ej. SessionLocal).

    Returns:
        {
            "enriquecidos": int,   — juegos que recibieron metadata.
            "sin_datos": int,      — juegos consultados pero sin resultado.
            "errores": int,        — juegos que fallaron por excepción.
        }
    """
    provider = get_provider()
    if not provider.disponible:
        logger.info("enriquecer_pendientes: TheGamesDB no configurado, se omite.")
        return {"enriquecidos": 0, "sin_datos": 0, "errores": 0}

    enriquecidos = 0
    sin_datos = 0
    errores = 0

    try:
        session: Session = db_factory()
    except Exception as exc:
        logger.error("enriquecer_pendientes: no se pudo abrir sesión DB: %s", exc)
        return {"enriquecidos": 0, "sin_datos": 0, "errores": 1}

    try:
        pendientes: list[Juego] = (
            session.query(Juego)
            .filter(Juego.descripcion.is_(None))
            .order_by(Juego.fecha_agregado.desc())
            .all()
        )

        logger.info(
            "enriquecer_pendientes: %d juego(s) sin metadata encontrados.", len(pendientes)
        )

        for juego in pendientes:
            try:
                ok = enriquecer_juego(juego.id, session)
                session.commit()
                if ok:
                    enriquecidos += 1
                else:
                    sin_datos += 1
            except Exception as exc:
                session.rollback()
                errores += 1
                logger.error(
                    "Error al enriquecer juego id=%d ('%s'): %s",
                    juego.id, juego.nombre, exc, exc_info=True,
                )
            finally:
                time.sleep(_PAUSA_ENTRE_LLAMADAS)

    finally:
        session.close()

    logger.info(
        "enriquecer_pendientes completado: %d enriquecidos, %d sin datos, %d errores.",
        enriquecidos, sin_datos, errores,
    )
    return {"enriquecidos": enriquecidos, "sin_datos": sin_datos, "errores": errores}


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

def _ext_desde_url(url: str) -> str:
    """Extrae la extensión de archivo de una URL (ej. '.jpg'). Default '.jpg'."""
    try:
        path = url.split("?")[0]   # Quitar query string
        suffix = Path(path).suffix
        return suffix if suffix in {".jpg", ".jpeg", ".png", ".webp", ".gif"} else ".jpg"
    except Exception:
        return ".jpg"
