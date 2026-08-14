"""
gamehub/api/routes_config.py
=============================
Router FastAPI para gestión de configuración, caché y proveedores.

Responsabilidad única:
    Exponer endpoints para consultar/modificar la configuración de la aplicación,
    gestionar el caché de ROMs, y administrar los proveedores de almacenamiento.

Endpoints implementados en Fase 4:
    GET  /config/cache/estado                — Resumen de uso de caché.
    POST /config/cache/limite                — Actualizar límites de caché.
    POST /config/cache/eliminar/{juego_id}   — Eliminar ROM de caché manualmente.
    POST /config/cache/liberar-ahora         — Disparar limpieza inmediata.

Endpoints planificados (stubs, Fase siguiente):
    GET  /config                             — Todos los parámetros de configuración.
    PUT  /config/{clave}                     — Actualizar un parámetro.
    GET  /config/proveedores                 — Listar proveedores configurados.
    POST /config/proveedores                 — Agregar nuevo proveedor.
    DELETE /config/proveedores/{id}          — Eliminar proveedor.
"""

import json
import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from gamehub.db.database import SessionLocal, get_session
from gamehub.db.models import Configuracion, Juego, ProveedorAlmacenamiento

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/config", tags=["configuración"])


# ---------------------------------------------------------------------------
# Schemas Pydantic
# ---------------------------------------------------------------------------

class EstadoCacheRespuesta(BaseModel):
    """Estado completo del caché de ROMs."""
    juegos_en_cache: int
    bytes_usados: int
    bytes_maximos: int
    mb_usados: float
    mb_maximos: float
    porcentaje_uso: float
    politica: str
    proteger_favoritos: bool
    juegos: list[dict]


class ActualizarLimiteCacheRequest(BaseModel):
    """Body para actualizar límites de caché."""
    cache_max_gb: Optional[float] = Field(None, gt=0, le=2000, description="Límite en GB (ej. 10.5).")
    cache_max_juegos: Optional[int] = Field(None, gt=0, le=10000, description="Número máximo de juegos en caché.")
    cache_proteger_favoritos: Optional[bool] = Field(None, description="Proteger favoritos de la limpieza automática.")
    cache_politica: Optional[str] = Field(None, pattern="^(lru|lfu)$", description="Política de retención: 'lru' o 'lfu'.")
    cache_proteger_top_n: Optional[int] = Field(None, ge=0, le=100, description="Número de juegos más jugados a proteger.")
    cache_inactividad_dias: Optional[int] = Field(None, ge=0, description="Días de inactividad antes de expirar. 0 = desactivado.")


class LiberarAhoraRespuesta(BaseModel):
    """Resultado de la limpieza manual."""
    bytes_liberados: int
    mb_liberados: float
    juegos_eliminados_por_inactividad: int
    mensaje: str


class EliminarCacheRespuesta(BaseModel):
    """Resultado de eliminación manual de un ROM."""
    ok: bool
    juego_id: int
    bytes_liberados: int
    mb_liberados: float
    mensaje: str


# ---------------------------------------------------------------------------
# Dependency helpers
# ---------------------------------------------------------------------------

def _get_cache_manager(request: Request):
    """Dependency: devuelve el CacheManager desde app.state."""
    mgr = getattr(request.app.state, "cache_manager", None)
    if mgr is None:
        raise HTTPException(503, "CacheManager no inicializado.")
    return mgr


def _get_scheduler(request: Request):
    """Dependency: devuelve el CacheScheduler desde app.state."""
    sched = getattr(request.app.state, "cache_scheduler", None)
    if sched is None:
        raise HTTPException(503, "CacheScheduler no inicializado.")
    return sched


# ---------------------------------------------------------------------------
# Endpoints de Caché (implementados en Fase 4)
# ---------------------------------------------------------------------------

@router.get(
    "/cache/estado",
    response_model=EstadoCacheRespuesta,
    summary="Estado del caché de ROMs",
    description=(
        "Devuelve el espacio usado, el límite configurado, el porcentaje de ocupación, "
        "y la lista detallada de todos los ROMs actualmente cacheados en disco."
    ),
)
def get_estado_cache(request: Request) -> EstadoCacheRespuesta:
    cache_manager = _get_cache_manager(request)
    estado = cache_manager.estado_cache()
    return EstadoCacheRespuesta(**estado)


@router.post(
    "/cache/limite",
    summary="Actualizar límites de caché",
    description=(
        "Actualiza uno o más parámetros de configuración del caché en la tabla `configuracion`. "
        "Solo se actualizan los campos que se incluyen en el body (parcial)."
    ),
)
def actualizar_limite_cache(
    body: ActualizarLimiteCacheRequest,
    session: Session = Depends(get_session),
) -> dict:
    actualizados: list[str] = []

    # Mapeo: campo Pydantic → clave en tabla configuracion.
    campos = {
        "cache_max_gb":             body.cache_max_gb,
        "cache_max_juegos":         body.cache_max_juegos,
        "cache_proteger_favoritos": body.cache_proteger_favoritos,
        "cache_politica":           body.cache_politica,
        "cache_proteger_top_n":     body.cache_proteger_top_n,
        "cache_inactividad_dias":   body.cache_inactividad_dias,
    }

    for clave, valor in campos.items():
        if valor is None:
            continue

        # Convertir al tipo string que se almacena en la tabla.
        if isinstance(valor, bool):
            valor_str = "true" if valor else "false"
        elif isinstance(valor, float):
            valor_str = str(valor)
        else:
            valor_str = str(valor)

        fila = session.query(Configuracion).filter(Configuracion.clave == clave).first()
        if fila:
            fila.valor = valor_str
        else:
            session.add(Configuracion(clave=clave, valor=valor_str))
        actualizados.append(clave)

    session.commit()
    logger.info("Configuración de caché actualizada: %s", actualizados)

    return {
        "ok": True,
        "actualizados": actualizados,
        "mensaje": f"{len(actualizados)} parámetro(s) de caché actualizados.",
    }


@router.post(
    "/cache/eliminar/{juego_id}",
    response_model=EliminarCacheRespuesta,
    summary="Eliminar ROM de caché manualmente",
    description=(
        "Elimina el archivo ROM del disco y marca el juego como no cacheado. "
        "Si el juego es favorito, emite un WARNING pero procede igualmente. "
        "Solo elimina archivos dentro de CACHE_DIR; los ROMs de proveedores locales no se tocan."
    ),
)
def eliminar_cache_juego(
    juego_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> EliminarCacheRespuesta:
    # Verificar que el juego existe.
    juego: Optional[Juego] = session.query(Juego).filter(Juego.id == juego_id).first()
    if juego is None:
        raise HTTPException(404, f"Juego id={juego_id} no encontrado.")

    cache_manager = _get_cache_manager(request)
    bytes_liberados = cache_manager.eliminar_cache(juego_id)

    if bytes_liberados == 0:
        return EliminarCacheRespuesta(
            ok=True,
            juego_id=juego_id,
            bytes_liberados=0,
            mb_liberados=0.0,
            mensaje=f"El juego '{juego.nombre}' no estaba en caché.",
        )

    return EliminarCacheRespuesta(
        ok=True,
        juego_id=juego_id,
        bytes_liberados=bytes_liberados,
        mb_liberados=round(bytes_liberados / 1024 ** 2, 2),
        mensaje=f"ROM de '{juego.nombre}' eliminado ({bytes_liberados // 1024 ** 2} MB liberados).",
    )


@router.post(
    "/cache/liberar-ahora",
    response_model=LiberarAhoraRespuesta,
    summary="Forzar limpieza del caché ahora",
    description=(
        "Dispara `liberar_espacio_si_necesario()` y `aplicar_expiración_inactividad()` "
        "de forma inmediata, sin esperar el próximo ciclo del scheduler (cada 30 min). "
        "Útil para liberar espacio manualmente antes de descargar un juego grande."
    ),
)
def liberar_cache_ahora(request: Request) -> LiberarAhoraRespuesta:
    cache_manager = _get_cache_manager(request)
    scheduler = _get_scheduler(request)

    # Ejecutar limpieza de espacio.
    bytes_liberados = cache_manager.liberar_espacio_si_necesario()

    # Ejecutar expiración por inactividad.
    eliminados_inactividad = cache_manager.aplicar_expiración_inactividad()

    return LiberarAhoraRespuesta(
        bytes_liberados=bytes_liberados,
        mb_liberados=round(bytes_liberados / 1024 ** 2, 2),
        juegos_eliminados_por_inactividad=eliminados_inactividad,
        mensaje=(
            f"Limpieza completada: {bytes_liberados // 1024 ** 2} MB liberados, "
            f"{eliminados_inactividad} juego(s) eliminados por inactividad."
        ),
    )


# ---------------------------------------------------------------------------
# Stubs de endpoints planificados (Fase siguiente)
# ---------------------------------------------------------------------------

@router.get(
    "",
    tags=["configuración"],
    summary="Listar toda la configuración",
    description="# TODO: implementar en fase siguiente.",
)
def get_config(session: Session = Depends(get_session)) -> list[dict]:
    """Devuelve todos los pares clave-valor de la tabla configuracion."""
    filas = session.query(Configuracion).order_by(Configuracion.clave).all()
    return [
        {"clave": f.clave, "valor": f.valor, "descripcion": f.descripcion}
        for f in filas
    ]


@router.put(
    "/{clave}",
    tags=["configuración"],
    summary="Actualizar un parámetro",
)
def put_config(
    clave: str,
    valor: str,
    session: Session = Depends(get_session),
) -> dict:
    """Actualiza el valor de una clave de configuración."""
    fila = session.query(Configuracion).filter(Configuracion.clave == clave).first()
    if fila is None:
        raise HTTPException(404, f"Clave de configuración '{clave}' no encontrada.")
    fila.valor = valor
    session.commit()
    return {"ok": True, "clave": clave, "valor": valor}


# ---------------------------------------------------------------------------
# Schemas adicionales para proveedores (Fase 5)
# ---------------------------------------------------------------------------

class ProveedorRequest(BaseModel):
    """Body para crear o editar un proveedor de almacenamiento."""
    tipo: str = Field(..., pattern="^(local|drive|nas)$", description="Tipo: 'local', 'drive' o 'nas'.")
    nombre: str = Field(..., min_length=1, max_length=200, description="Nombre descriptivo del proveedor.")
    configuracion: dict = Field(
        default_factory=dict,
        description=(
            "Configuración específica del tipo. "
            "Local: {\"rutas\": [...], \"recursivo\": true}. "
            "Drive: {\"folder_id\": \"...\", \"credentials_path\": \"...\", \"token_path\": \"...\"}"
        ),
    )


class EditarProveedorRequest(BaseModel):
    """Body para edición parcial de un proveedor."""
    nombre: Optional[str] = Field(None, min_length=1, max_length=200)
    configuracion: Optional[dict] = None
    activo: Optional[bool] = None


# ---------------------------------------------------------------------------
# Endpoints de Proveedores (Fase 5)
# ---------------------------------------------------------------------------

@router.get(
    "/proveedores",
    tags=["proveedores"],
    summary="Listar proveedores de almacenamiento",
    description="Lista todos los proveedores configurados con su estado y configuración.",
)
def get_proveedores(session: Session = Depends(get_session)) -> list[dict]:
    """Lista todos los proveedores configurados."""
    proveedores = session.query(ProveedorAlmacenamiento).order_by(
        ProveedorAlmacenamiento.id
    ).all()
    resultado = []
    for p in proveedores:
        try:
            config = json.loads(p.configuracion_json or "{}")
        except (json.JSONDecodeError, TypeError):
            config = {}
        resultado.append({
            "id": p.id,
            "tipo": p.tipo,
            "nombre": p.nombre,
            "activo": p.activo,
            "configuracion": config,
            "ultimo_scan": p.ultimo_scan.isoformat() if p.ultimo_scan else None,
        })
    return resultado


@router.post(
    "/proveedores",
    tags=["proveedores"],
    status_code=201,
    summary="Agregar nuevo proveedor de almacenamiento",
    description=(
        "Agrega un nuevo proveedor local, Drive o NAS. "
        "Para Drive, usá POST /config/proveedores/drive/autorizar para activar el token OAuth."
    ),
)
def crear_proveedor(
    body: ProveedorRequest,
    session: Session = Depends(get_session),
) -> dict:
    """Crea un nuevo proveedor de almacenamiento."""
    # Validación extra: rutas para local, folder_id para drive
    if body.tipo == "local":
        rutas = body.configuracion.get("rutas", [])
        if not rutas or not isinstance(rutas, list):
            raise HTTPException(
                status_code=422,
                detail="Para proveedores locales, 'configuracion.rutas' debe ser una lista no vacía de rutas.",
            )

    nuevo = ProveedorAlmacenamiento(
        tipo=body.tipo,
        nombre=body.nombre,
        configuracion_json=json.dumps(body.configuracion, ensure_ascii=False),
        activo=True,
    )
    session.add(nuevo)
    session.commit()
    session.refresh(nuevo)
    logger.info(
        "Proveedor creado: id=%d tipo='%s' nombre='%s'.",
        nuevo.id, nuevo.tipo, nuevo.nombre,
    )
    return {
        "ok": True,
        "id": nuevo.id,
        "tipo": nuevo.tipo,
        "nombre": nuevo.nombre,
        "activo": nuevo.activo,
        "mensaje": f"Proveedor '{nuevo.nombre}' (tipo={nuevo.tipo}) creado con id={nuevo.id}.",
    }


@router.put(
    "/proveedores/{proveedor_id}",
    tags=["proveedores"],
    summary="Editar un proveedor de almacenamiento",
    description="Actualiza nombre, configuración y/o estado activo de un proveedor existente.",
)
def editar_proveedor(
    proveedor_id: int,
    body: EditarProveedorRequest,
    session: Session = Depends(get_session),
) -> dict:
    """Edita un proveedor existente."""
    proveedor: Optional[ProveedorAlmacenamiento] = (
        session.query(ProveedorAlmacenamiento)
        .filter(ProveedorAlmacenamiento.id == proveedor_id)
        .first()
    )
    if proveedor is None:
        raise HTTPException(404, f"Proveedor id={proveedor_id} no encontrado.")

    campos: list[str] = []
    if body.nombre is not None:
        proveedor.nombre = body.nombre
        campos.append("nombre")
    if body.configuracion is not None:
        proveedor.configuracion_json = json.dumps(body.configuracion, ensure_ascii=False)
        campos.append("configuracion")
    if body.activo is not None:
        proveedor.activo = body.activo
        campos.append("activo")

    session.commit()
    logger.info("Proveedor id=%d editado: campos=%s.", proveedor_id, campos)
    return {
        "ok": True,
        "id": proveedor.id,
        "nombre": proveedor.nombre,
        "activo": proveedor.activo,
        "campos_actualizados": campos,
        "mensaje": f"Proveedor id={proveedor_id} actualizado.",
    }


@router.delete(
    "/proveedores/{proveedor_id}",
    tags=["proveedores"],
    summary="Desactivar un proveedor de almacenamiento",
    description=(
        "Desactiva el proveedor (soft delete: activo=False). "
        "Los juegos ya escaneados asociados al proveedor NO se eliminan: "
        "se preserva el historial de tiempo_jugado y veces_iniciado."
    ),
)
def eliminar_proveedor(
    proveedor_id: int,
    session: Session = Depends(get_session),
) -> dict:
    """Desactiva un proveedor (no lo elimina de la DB ni borra sus juegos)."""
    proveedor: Optional[ProveedorAlmacenamiento] = (
        session.query(ProveedorAlmacenamiento)
        .filter(ProveedorAlmacenamiento.id == proveedor_id)
        .first()
    )
    if proveedor is None:
        raise HTTPException(404, f"Proveedor id={proveedor_id} no encontrado.")

    if not proveedor.activo:
        return {
            "ok": True,
            "id": proveedor_id,
            "mensaje": f"Proveedor id={proveedor_id} ya estaba inactivo.",
        }

    proveedor.activo = False
    session.commit()
    logger.info("Proveedor id=%d desactivado (soft delete).", proveedor_id)
    return {
        "ok": True,
        "id": proveedor_id,
        "nombre": proveedor.nombre,
        "mensaje": (
            f"Proveedor '{proveedor.nombre}' desactivado. "
            "Sus juegos se conservan en la biblioteca con su historial intacto."
        ),
    }


@router.post(
    "/proveedores/drive/autorizar",
    tags=["proveedores"],
    summary="Iniciar flujo OAuth2 de Google Drive",
    description=(
        "Dispara el flujo de autorización OAuth2 para Google Drive. "
        "Si el token ya es válido, confirma que está activo sin redirigir. "
        "Si no hay token o expiró, devuelve la URL de autorización para pegar en el navegador."
    ),
)
def autorizar_drive(
    session: Session = Depends(get_session),
) -> dict:
    """Inicia o confirma el flujo OAuth2 para Drive."""
    try:
        from gamehub.core.scanner.proveedor_drive import ProveedorDrive
        from gamehub.config import settings as cfg

        # Intentar construir un proveedor Drive con la config por defecto para
        # verificar si el token ya es válido.
        config_default = {
            "credentials_path": cfg.DRIVE_CREDENTIALS_PATH,
            "token_path": cfg.DRIVE_TOKEN_PATH,
        }
        proveedor = ProveedorDrive(configuracion=config_default, extensiones_validas=[])

        # Delegar la verificación / inicio de OAuth al proveedor
        if hasattr(proveedor, "verificar_o_autorizar"):
            resultado = proveedor.verificar_o_autorizar()
            if resultado.get("autorizado"):
                return {"ok": True, "estado": "token_valido", "mensaje": "Token de Drive ya está activo y válido."}
            return {
                "ok": True,
                "estado": "requiere_autorizacion",
                "url_autorizacion": resultado.get("url"),
                "mensaje": "Abrí la URL en el navegador, autorizá el acceso y GameHub guardará el token automáticamente.",
            }

        # Fallback: el proveedor no expone verificar_o_autorizar
        return {
            "ok": True,
            "estado": "no_verificable",
            "mensaje": (
                "El proveedor Drive no expone un endpoint de verificación directo. "
                "Ejecutá el escaneo con un proveedor Drive configurado para disparar el flujo OAuth."
            ),
        }

    except ImportError:
        raise HTTPException(
            503,
            "El módulo de Google Drive no está disponible. "
            "Instalá las dependencias: pip install google-api-python-client google-auth-oauthlib",
        )
    except Exception as exc:
        logger.error("Error en flujo OAuth Drive: %s", exc, exc_info=True)
        raise HTTPException(500, f"Error al iniciar el flujo OAuth: {exc}")
