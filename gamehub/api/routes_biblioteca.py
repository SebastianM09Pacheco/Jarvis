"""
gamehub/api/routes_biblioteca.py
=================================
Router FastAPI para operaciones sobre la biblioteca de juegos.

Responsabilidad única:
    Exponer los endpoints de consulta, exploración y escaneo de la biblioteca.
    Toda la lógica de negocio (escaneo, upsert) está en core/scanner/scan_service.py.
    Toda la persistencia usa los modelos de db/models.py vía sesión inyectada.

Endpoints:
    POST /biblioteca/escanear          — Dispara escaneo en background.
    GET  /biblioteca/escanear/estado   — Estado del último escaneo.
    GET  /biblioteca/juegos            — Lista paginada con filtros.
    GET  /biblioteca/consolas          — Lista consolas con conteo de juegos.
"""

import logging
import threading
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from gamehub.core.scanner.scan_service import ResumenEscaneo, ejecutar_escaneo
from gamehub.db.database import SessionLocal, get_session
from gamehub.db.models import (
    CacheEstado,
    Consola,
    Juego,
    ProveedorAlmacenamiento as ProveedorModel,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/biblioteca", tags=["biblioteca"])

# ---------------------------------------------------------------------------
# Estado en memoria del escaneo en progreso.
# Thread-safe para acceso concurrente desde BackgroundTasks + requests HTTP.
# TODO: migrar a Redis o DB para soporte multi-proceso en Fase siguiente.
# ---------------------------------------------------------------------------
_scan_lock = threading.Lock()
_scan_estado: dict = {
    "en_progreso": False,
    "iniciado_en": None,
    "ultimo_resultado": None,
    "ultimo_error": None,
}


# ---------------------------------------------------------------------------
# Schemas Pydantic de respuesta
# ---------------------------------------------------------------------------

class JuegoResumen(BaseModel):
    """Representación resumida de un juego para listados."""
    id: int
    nombre: str
    consola: Optional[str]
    consola_id: Optional[int]
    portada_url: Optional[str]
    favorito: bool
    tiempo_jugado_segundos: int
    ultima_vez_abierto: Optional[datetime]
    en_cache: bool
    proveedor_tipo: Optional[str]

    model_config = {"from_attributes": True}


class ConsolaConConteo(BaseModel):
    """Consola con el total de juegos en biblioteca."""
    id: int
    nombre: str
    core_retroarch: Optional[str]
    color_primario: Optional[str]
    total_juegos: int

    model_config = {"from_attributes": True}


class EscaneoRespuesta(BaseModel):
    """Respuesta inmediata al disparar un escaneo."""
    mensaje: str
    estado: str


class EstadoEscaneo(BaseModel):
    """Estado actual del proceso de escaneo."""
    en_progreso: bool
    iniciado_en: Optional[datetime]
    ultimo_resultado: Optional[dict]
    ultimo_error: Optional[str]


class ListaJuegosRespuesta(BaseModel):
    """Respuesta paginada de la lista de juegos."""
    total: int
    skip: int
    limit: int
    juegos: list[JuegoResumen]


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

def _juego_a_schema(juego: Juego) -> JuegoResumen:
    """Convierte un modelo Juego de SQLAlchemy a JuegoResumen Pydantic."""
    en_cache = (
        juego.cache_estado.descargado
        if juego.cache_estado is not None
        else False
    )
    proveedor_tipo = juego.proveedor.tipo if juego.proveedor else None
    consola_nombre = juego.consola.nombre if juego.consola else None

    return JuegoResumen(
        id=juego.id,
        nombre=juego.nombre,
        consola=consola_nombre,
        consola_id=juego.consola_id,
        portada_url=juego.portada_url,
        favorito=juego.favorito,
        tiempo_jugado_segundos=juego.tiempo_jugado_segundos,
        ultima_vez_abierto=juego.ultima_vez_abierto,
        en_cache=en_cache,
        proveedor_tipo=proveedor_tipo,
    )


def _background_escaneo() -> None:
    """
    Tarea de background: crea su propia sesión y ejecuta el escaneo completo.

    No usa la sesión del request HTTP porque ésta ya estaría cerrada cuando
    BackgroundTasks la ejecuta (FastAPI cierra el request context antes).
    """
    with _scan_lock:
        _scan_estado["en_progreso"] = True
        _scan_estado["iniciado_en"] = datetime.now()
        _scan_estado["ultimo_error"] = None

    try:
        with SessionLocal() as session:
            resumen: ResumenEscaneo = ejecutar_escaneo(session)

        with _scan_lock:
            _scan_estado["ultimo_resultado"] = resumen.a_dict()

        logger.info("Escaneo en background completado: %s", resumen.a_dict())

    except Exception as e:
        logger.error("Error en escaneo de background: %s", e, exc_info=True)
        with _scan_lock:
            _scan_estado["ultimo_error"] = str(e)

    finally:
        with _scan_lock:
            _scan_estado["en_progreso"] = False


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post(
    "/escanear",
    response_model=EscaneoRespuesta,
    summary="Disparar escaneo de biblioteca",
    description=(
        "Inicia un escaneo de todos los proveedores activos en background. "
        "Devuelve inmediatamente. Consultar /biblioteca/escanear/estado para el progreso."
    ),
)
def escanear_biblioteca(background_tasks: BackgroundTasks) -> EscaneoRespuesta:
    with _scan_lock:
        if _scan_estado["en_progreso"]:
            raise HTTPException(
                status_code=409,
                detail="Ya hay un escaneo en progreso. Esperá a que termine antes de iniciar otro.",
            )

    background_tasks.add_task(_background_escaneo)
    return EscaneoRespuesta(
        mensaje="Escaneo iniciado. Los resultados estarán disponibles en /biblioteca/escanear/estado.",
        estado="en_progreso",
    )


@router.get(
    "/escanear/estado",
    response_model=EstadoEscaneo,
    summary="Estado del último escaneo",
    description="Consulta si hay un escaneo en progreso y el resultado del último escaneo.",
)
def estado_escaneo() -> EstadoEscaneo:
    with _scan_lock:
        return EstadoEscaneo(
            en_progreso=_scan_estado["en_progreso"],
            iniciado_en=_scan_estado["iniciado_en"],
            ultimo_resultado=_scan_estado["ultimo_resultado"],
            ultimo_error=_scan_estado["ultimo_error"],
        )


@router.get(
    "/juegos",
    response_model=ListaJuegosRespuesta,
    summary="Listar juegos de la biblioteca",
    description=(
        "Devuelve la lista paginada de juegos con filtros opcionales por consola, "
        "favorito, proveedor y búsqueda por texto en nombre."
    ),
)
def listar_juegos(
    session: Session = Depends(get_session),
    skip: int = Query(default=0, ge=0, description="Número de registros a saltear (paginación)."),
    limit: int = Query(default=50, ge=1, le=200, description="Máximo de registros a devolver."),
    consola_id: Optional[int] = Query(default=None, description="Filtrar por ID de consola."),
    favorito: Optional[bool] = Query(default=None, description="Filtrar por estado de favorito."),
    proveedor_id: Optional[int] = Query(default=None, description="Filtrar por ID de proveedor."),
    buscar: Optional[str] = Query(
        default=None,
        min_length=1,
        max_length=100,
        description="Búsqueda de texto en nombre del juego (insensible a mayúsculas).",
    ),
) -> ListaJuegosRespuesta:
    query = session.query(Juego)

    # Aplicar filtros
    if consola_id is not None:
        query = query.filter(Juego.consola_id == consola_id)
    if favorito is not None:
        query = query.filter(Juego.favorito.is_(favorito))
    if proveedor_id is not None:
        query = query.filter(Juego.proveedor_id == proveedor_id)
    if buscar:
        # ilike es case-insensitive en SQLite con la configuración por defecto.
        query = query.filter(Juego.nombre.ilike(f"%{buscar}%"))

    # Ordenar por nombre por defecto.
    query = query.order_by(Juego.nombre)

    total = query.count()
    juegos = query.offset(skip).limit(limit).all()

    return ListaJuegosRespuesta(
        total=total,
        skip=skip,
        limit=limit,
        juegos=[_juego_a_schema(j) for j in juegos],
    )


@router.get(
    "/consolas",
    response_model=list[ConsolaConConteo],
    summary="Listar consolas con conteo de juegos",
    description="Devuelve todas las consolas configuradas junto con el número de juegos en biblioteca.",
)
def listar_consolas(session: Session = Depends(get_session)) -> list[ConsolaConConteo]:
    # Subconsulta: conteo de juegos por consola.
    # LEFT JOIN para incluir consolas sin juegos (conteo = 0).
    resultados = (
        session.query(
            Consola,
            func.count(Juego.id).label("total_juegos"),
        )
        .outerjoin(Juego, Juego.consola_id == Consola.id)
        .group_by(Consola.id)
        .order_by(Consola.nombre)
        .all()
    )

    return [
        ConsolaConConteo(
            id=consola.id,
            nombre=consola.nombre,
            core_retroarch=consola.core_retroarch,
            color_primario=consola.color_primario,
            total_juegos=total,
        )
        for consola, total in resultados
    ]
