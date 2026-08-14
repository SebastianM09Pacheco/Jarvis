"""
gamehub/api/routes_juego.py
============================
Router FastAPI para operaciones sobre un juego individual.

Responsabilidad única:
    Exponer los endpoints de detalle, edición manual, metadata y favorito
    para un juego específico. No lanza emulación (ver routes_playback.py).

Endpoints implementados en Fase 5:
    GET  /juego/{id}                    — Perfil completo (metadatos + stats + caché).
    PUT  /juego/{id}                    — Edición manual de campos (nombre, año, etc.).
    POST /juego/{id}/metadata/actualizar — Forzar re-consulta de metadata en background.
    POST /juego/{id}/favorito           — Alternar estado de favorito.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from gamehub.db.database import get_session
from gamehub.db.models import CacheEstado, Consola, Juego

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/juego", tags=["juego"])


# ---------------------------------------------------------------------------
# Schemas Pydantic
# ---------------------------------------------------------------------------

class JuegoRespuesta(BaseModel):
    """Perfil completo de un juego."""
    id: int
    nombre: str
    consola: Optional[str]
    año: Optional[int]
    genero: Optional[str]
    descripcion: Optional[str]
    portada_url: Optional[str]
    fondo_url: Optional[str]
    ruta_rom: Optional[str]
    favorito: bool
    tiempo_jugado_segundos: int
    veces_iniciado: int
    ultima_vez_abierto: Optional[str]   # ISO 8601
    en_cache: bool
    tamaño_bytes: Optional[int]


class EditarJuegoRequest(BaseModel):
    """Body para edición manual de metadatos de un juego."""
    nombre: Optional[str] = Field(None, min_length=1, max_length=500)
    descripcion: Optional[str] = Field(None)
    año: Optional[int] = Field(None, ge=1950, le=2100)
    genero: Optional[str] = Field(None, max_length=100)
    portada_url: Optional[str] = Field(None, max_length=1000)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _juego_a_respuesta(juego: Juego) -> JuegoRespuesta:
    """Convierte un modelo ORM Juego al schema de respuesta."""
    cache: Optional[CacheEstado] = juego.cache_estado
    return JuegoRespuesta(
        id=juego.id,
        nombre=juego.nombre,
        consola=juego.consola.nombre if juego.consola else None,
        año=juego.año,
        genero=juego.genero,
        descripcion=juego.descripcion,
        portada_url=juego.portada_url,
        fondo_url=juego.fondo_url,
        ruta_rom=juego.ruta_rom,
        favorito=juego.favorito,
        tiempo_jugado_segundos=juego.tiempo_jugado_segundos,
        veces_iniciado=juego.veces_iniciado,
        ultima_vez_abierto=(
            juego.ultima_vez_abierto.isoformat() if juego.ultima_vez_abierto else None
        ),
        en_cache=cache.descargado if cache else False,
        tamaño_bytes=cache.tamaño_bytes if cache else None,
    )


def _get_juego_o_404(juego_id: int, session: Session) -> Juego:
    """Carga el juego desde la DB o lanza 404."""
    juego: Optional[Juego] = session.query(Juego).filter(Juego.id == juego_id).first()
    if juego is None:
        raise HTTPException(status_code=404, detail=f"Juego id={juego_id} no encontrado.")
    return juego


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get(
    "/{juego_id}",
    response_model=JuegoRespuesta,
    summary="Perfil completo de un juego",
    description=(
        "Devuelve todos los metadatos, estadísticas de juego y estado de caché "
        "para el juego especificado."
    ),
)
def get_juego(
    juego_id: int,
    session: Session = Depends(get_session),
) -> JuegoRespuesta:
    juego = _get_juego_o_404(juego_id, session)
    return _juego_a_respuesta(juego)


@router.put(
    "/{juego_id}",
    response_model=JuegoRespuesta,
    summary="Editar metadatos manualmente",
    description=(
        "Permite al usuario corregir metadatos que el match automático de TheGamesDB "
        "resolvió incorrectamente. Solo se actualizan los campos incluidos en el body."
    ),
)
def editar_juego(
    juego_id: int,
    body: EditarJuegoRequest,
    session: Session = Depends(get_session),
) -> JuegoRespuesta:
    juego = _get_juego_o_404(juego_id, session)

    campos_actualizados = []
    if body.nombre is not None:
        juego.nombre = body.nombre
        campos_actualizados.append("nombre")
    if body.descripcion is not None:
        juego.descripcion = body.descripcion
        campos_actualizados.append("descripcion")
    if body.año is not None:
        juego.año = body.año
        campos_actualizados.append("año")
    if body.genero is not None:
        juego.genero = body.genero
        campos_actualizados.append("genero")
    if body.portada_url is not None:
        juego.portada_url = body.portada_url
        campos_actualizados.append("portada_url")

    session.commit()
    session.refresh(juego)
    logger.info(
        "Juego id=%d editado manualmente: campos actualizados=%s.",
        juego_id, campos_actualizados,
    )
    return _juego_a_respuesta(juego)


@router.post(
    "/{juego_id}/metadata/actualizar",
    summary="Forzar re-consulta de metadata",
    description=(
        "Dispara una re-consulta a TheGamesDB para el juego indicado. "
        "La operación corre en background; la respuesta es inmediata."
    ),
)
def actualizar_metadata(
    juego_id: int,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
) -> dict:
    # Verificar que el juego existe antes de encolar el task.
    _get_juego_o_404(juego_id, session)

    def _tarea_enriquecimiento():
        from gamehub.db.database import SessionLocal
        from gamehub.core.metadata.enrichment_service import enriquecer_juego
        with SessionLocal() as s:
            try:
                ok = enriquecer_juego(juego_id, s)
                s.commit()
                logger.info(
                    "Re-consulta de metadata para juego id=%d: ok=%s.", juego_id, ok
                )
            except Exception as exc:
                s.rollback()
                logger.error(
                    "Error en re-consulta de metadata para juego id=%d: %s", juego_id, exc
                )

    background_tasks.add_task(_tarea_enriquecimiento)
    return {
        "ok": True,
        "juego_id": juego_id,
        "mensaje": (
            f"Re-consulta de metadata para juego id={juego_id} encolada. "
            "Los datos se actualizarán en segundos."
        ),
    }


@router.post(
    "/{juego_id}/favorito",
    response_model=JuegoRespuesta,
    summary="Alternar estado de favorito",
    description="Marca o desmarca el juego como favorito. Retorna el estado actualizado.",
)
def toggle_favorito(
    juego_id: int,
    session: Session = Depends(get_session),
) -> JuegoRespuesta:
    juego = _get_juego_o_404(juego_id, session)
    juego.favorito = not juego.favorito
    session.commit()
    session.refresh(juego)
    estado = "marcado como favorito" if juego.favorito else "desmarcado de favoritos"
    logger.info("Juego id=%d %s.", juego_id, estado)
    return _juego_a_respuesta(juego)
