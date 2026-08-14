"""
gamehub/core/scanner/scan_service.py
======================================
Orquestador del proceso de escaneo de biblioteca.

Responsabilidad única:
    Leer los proveedores activos desde la DB, instanciar el proveedor correcto
    para cada uno, llamar a `listar_archivos()`, y hacer upsert de los juegos
    detectados en la tabla `juegos`.

    Este módulo NO descarga ROMs, NO lanza emuladores, y NO scrape metadatos.
    Es el punto de unión entre el mundo de los "archivos disponibles" (proveedores)
    y el mundo de los "juegos conocidos" (base de datos).

Función principal:
    ejecutar_escaneo(session) -> ResumenEscaneo

Flujo por juego detectado:
    1. Buscar en `juegos` por (proveedor_id, id_externo).
    2. Si existe → actualizar nombre/tamaño/ruta_rom si cambiaron.
    3. Si no existe → insertar nuevo Juego + CacheEstado correspondiente.
    4. Juegos en DB que NO aparecen en el escaneo actual: dejar intactos por ahora.
       # TODO: campo 'no_encontrado' / 'oculto' — definir en fase siguiente si se requiere.
       #       No borrar para preservar historial de tiempo_jugado y veces_iniciado.
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from gamehub.core.scanner.base import ProveedorAlmacenamiento as ProveedorABC
from gamehub.core.scanner.base import ProveedorNoDisponibleError
from gamehub.db.models import (
    CacheEstado,
    Consola,
    Juego,
    ProveedorAlmacenamiento as ProveedorModel,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Tipos de resultado
# ---------------------------------------------------------------------------

@dataclass
class ResumenEscaneo:
    """Resumen devuelto por `ejecutar_escaneo()` al finalizar."""
    nuevos: int = 0
    actualizados: int = 0
    no_encontrados: int = 0          # Juegos en DB no vistos en este escaneo.
    errores_proveedor: list[str] = field(default_factory=list)
    duracion_segundos: float = 0.0

    def a_dict(self) -> dict:
        return {
            "nuevos": self.nuevos,
            "actualizados": self.actualizados,
            "no_encontrados": self.no_encontrados,
            "errores_proveedor": self.errores_proveedor,
            "duracion_segundos": round(self.duracion_segundos, 2),
        }


# ---------------------------------------------------------------------------
# Helpers internos
# ---------------------------------------------------------------------------

def _construir_mapa_extensiones(session: Session) -> dict[str, Consola]:
    """
    Lee la tabla `consolas` y devuelve un dict { "sfc": <Consola SNES>, ... }.

    Si una extensión aparece en más de una consola (ej. "bin" en PS1 y Genesis),
    prevalece la primera consola encontrada (orden de id ascendente).
    # TODO: resolver ambigüedad por ruta/carpeta en Fase siguiente.
    """
    mapa: dict[str, Consola] = {}
    for consola in session.query(Consola).order_by(Consola.id).all():
        try:
            extensiones: list[str] = json.loads(consola.extensiones_soportadas)
        except (json.JSONDecodeError, TypeError):
            logger.warning("Consola '%s' tiene extensiones_soportadas malformadas.", consola.nombre)
            continue
        for ext in extensiones:
            ext_limpia = ext.lower().lstrip(".")
            if ext_limpia not in mapa:
                mapa[ext_limpia] = consola
    return mapa


def _limpiar_nombre(nombre_archivo: str) -> str:
    """
    Convierte el nombre de archivo en un nombre de juego legible.

    Ejemplos:
        "Super_Mario_World.sfc"        → "Super Mario World"
        "zelda_a_link_to_the_past.sfc" → "Zelda A Link To The Past"
        "Castlevania (USA).nes"         → "Castlevania (USA)"

    No aplica title-case para preservar siglas como "RPG", "USA", "II".
    # TODO: estrategia de normalización más sofisticada en Fase de metadatos.
    """
    stem = Path(nombre_archivo).stem
    # Reemplazar separadores comunes por espacio.
    nombre = stem.replace("_", " ").replace(".", " ")
    # Colapsar espacios múltiples.
    return " ".join(nombre.split())


def _crear_proveedor(registro: ProveedorModel, extensiones_validas: list[str]) -> ProveedorABC:
    """
    Instancia el proveedor correcto según el tipo del registro de DB.

    Args:
        registro:           Registro de `proveedores_almacenamiento`.
        extensiones_validas: Lista de extensiones que el escáner debe detectar.

    Returns:
        Instancia de ProveedorABC lista para llamar a `listar_archivos()`.

    Raises:
        NotImplementedError: Para proveedores no implementados en esta fase (NAS).
        ValueError: Si el tipo de proveedor es desconocido.
    """
    # Importaciones diferidas para evitar dependencias circulares y cargar
    # las bibliotecas de Drive solo si hay un proveedor Drive configurado.
    if registro.tipo == "local":
        from gamehub.core.scanner.proveedor_local import ProveedorLocal
        config = json.loads(registro.configuracion_json or "{}")
        return ProveedorLocal(configuracion=config, extensiones_validas=extensiones_validas)

    if registro.tipo == "drive":
        from gamehub.core.scanner.proveedor_drive import ProveedorDrive
        config = json.loads(registro.configuracion_json or "{}")
        return ProveedorDrive(configuracion=config, extensiones_validas=extensiones_validas)

    if registro.tipo == "nas":
        # TODO: implementar ProveedorNAS en Fase siguiente.
        raise NotImplementedError(
            f"Proveedor NAS (id={registro.id}, nombre='{registro.nombre}') "
            "no está implementado en esta fase."
        )

    raise ValueError(f"Tipo de proveedor desconocido: '{registro.tipo}'")


def _upsert_juego(
    session: Session,
    archivo: dict,
    consola: Consola,
    proveedor_db: ProveedorModel,
    es_local: bool,
) -> tuple[bool, bool]:
    """
    Inserta o actualiza un juego en la DB a partir de los datos del archivo.

    Args:
        session:      Sesión SQLAlchemy activa.
        archivo:      Dict devuelto por `listar_archivos()`.
        consola:      Objeto Consola al que pertenece el juego.
        proveedor_db: Registro del proveedor en la DB.
        es_local:     True si el ROM ya está en disco (proveedor local).

    Returns:
        (es_nuevo, fue_actualizado): booleans para contabilizar el resumen.
    """
    id_externo: str = archivo["id"]
    nombre_limpio = _limpiar_nombre(archivo["nombre"])
    ruta_local: str | None = archivo.get("ruta_local")

    # --- Buscar registro existente (clave natural: proveedor + id_externo) ---
    juego: Juego | None = (
        session.query(Juego)
        .filter(
            Juego.proveedor_id == proveedor_db.id,
            Juego.id_externo == id_externo,
        )
        .first()
    )

    if juego is not None:
        # Actualizar campos que pueden cambiar entre escaneos.
        changed = False
        if juego.nombre != nombre_limpio:
            juego.nombre = nombre_limpio
            changed = True
        if ruta_local and juego.ruta_rom != ruta_local:
            juego.ruta_rom = ruta_local
            changed = True
        if juego.consola_id != consola.id:
            juego.consola_id = consola.id
            changed = True
        # Actualizar tamaño en cache_estado si cambió.
        tamaño = archivo.get("tamaño")
        if tamaño and juego.cache_estado and juego.cache_estado.tamaño_bytes != tamaño:
            juego.cache_estado.tamaño_bytes = tamaño
            changed = True
        return False, changed

    # --- Insertar nuevo juego ---
    juego = Juego(
        nombre=nombre_limpio,
        consola_id=consola.id,
        ruta_rom=ruta_local,
        proveedor_id=proveedor_db.id,
        id_externo=id_externo,
        fecha_agregado=datetime.now(),
    )
    session.add(juego)
    session.flush()  # Necesario para obtener juego.id antes del commit.

    cache = CacheEstado(
        juego_id=juego.id,
        descargado=es_local,
        fecha_descarga=datetime.now() if es_local else None,
        tamaño_bytes=archivo.get("tamaño"),
        ultimo_acceso=None,
    )
    session.add(cache)
    return True, False


# ---------------------------------------------------------------------------
# Función principal pública
# ---------------------------------------------------------------------------

def ejecutar_escaneo(session: Session) -> ResumenEscaneo:
    """
    Escanea todos los proveedores activos y sincroniza la tabla `juegos`.

    Lee los proveedores desde `proveedores_almacenamiento` (activo=True),
    instancia cada uno, llama a `listar_archivos()`, y hace upsert de cada
    ROM encontrado en la tabla `juegos`.

    Args:
        session: Sesión SQLAlchemy ya abierta. El llamador es responsable
                 de hacer commit/rollback y cerrar la sesión.

    Returns:
        ResumenEscaneo con contadores de nuevos, actualizados y errores.
    """
    inicio = datetime.now()
    resumen = ResumenEscaneo()

    # 1. Construir mapa extensión → Consola desde la DB.
    ext_a_consola = _construir_mapa_extensiones(session)
    if not ext_a_consola:
        logger.warning("No hay consolas configuradas. El escaneo no detectará ningún juego.")
        resumen.duracion_segundos = (datetime.now() - inicio).total_seconds()
        return resumen

    extensiones_validas = list(ext_a_consola.keys())
    logger.debug("Extensiones reconocidas: %s", extensiones_validas)

    # 2. Leer proveedores activos.
    proveedores_db: list[ProveedorModel] = (
        session.query(ProveedorModel)
        .filter(ProveedorModel.activo.is_(True))
        .all()
    )

    if not proveedores_db:
        logger.info("No hay proveedores activos configurados. Agrega uno desde /config/proveedores.")
        resumen.duracion_segundos = (datetime.now() - inicio).total_seconds()
        return resumen

    # 3. Escanear cada proveedor.
    for proveedor_db in proveedores_db:
        logger.info(
            "Escaneando proveedor: '%s' (tipo=%s, id=%d)",
            proveedor_db.nombre, proveedor_db.tipo, proveedor_db.id,
        )

        try:
            proveedor = _crear_proveedor(proveedor_db, extensiones_validas)
        except NotImplementedError as e:
            msg = str(e)
            logger.warning(msg)
            resumen.errores_proveedor.append(msg)
            continue
        except Exception as e:
            msg = f"Error al crear proveedor '{proveedor_db.nombre}': {e}"
            logger.error(msg, exc_info=True)
            resumen.errores_proveedor.append(msg)
            continue

        try:
            archivos = proveedor.listar_archivos()
        except ProveedorNoDisponibleError as e:
            msg = f"Proveedor '{proveedor_db.nombre}' no disponible: {e}"
            logger.error(msg)
            resumen.errores_proveedor.append(msg)
            continue
        except Exception as e:
            msg = f"Error inesperado en proveedor '{proveedor_db.nombre}': {e}"
            logger.error(msg, exc_info=True)
            resumen.errores_proveedor.append(msg)
            continue

        logger.info("  → %d archivos detectados.", len(archivos))
        es_local = proveedor_db.tipo == "local"

        for archivo in archivos:
            ext = archivo.get("extension", "").lower()
            consola = ext_a_consola.get(ext)
            if consola is None:
                # Extensión no registrada en ninguna consola (no debería pasar si
                # el proveedor filtra correctamente, pero es defensivo).
                logger.debug("Extensión '%s' no reconocida — archivo ignorado: %s", ext, archivo.get("nombre"))
                continue

            try:
                es_nuevo, fue_actualizado = _upsert_juego(
                    session, archivo, consola, proveedor_db, es_local
                )
                if es_nuevo:
                    resumen.nuevos += 1
                elif fue_actualizado:
                    resumen.actualizados += 1
            except Exception as e:
                logger.error(
                    "Error al procesar archivo '%s' del proveedor '%s': %s",
                    archivo.get("nombre"), proveedor_db.nombre, e,
                    exc_info=True,
                )

        # Actualizar timestamp de último escaneo exitoso.
        proveedor_db.ultimo_scan = datetime.now()

    # 4. Juegos en DB no vistos en este escaneo.
    # TODO: campo 'no_encontrado' — definir en fase siguiente si se requiere.
    #       Por ahora se cuentan pero no se modifican (preservar historial).
    resumen.no_encontrados = 0  # Placeholder hasta que se implemente el campo.

    session.commit()
    resumen.duracion_segundos = (datetime.now() - inicio).total_seconds()
    logger.info(
        "Escaneo finalizado: %d nuevos, %d actualizados, %d errores en %.2fs.",
        resumen.nuevos, resumen.actualizados,
        len(resumen.errores_proveedor), resumen.duracion_segundos,
    )

    # --- NUEVO (Fase 5): enriquecer juegos nuevos en background ---
    # Solo se lanza si hubo juegos nuevos para no desperdiciar llamadas a la API.
    if resumen.nuevos > 0:
        import threading as _threading
        from gamehub.core.metadata.enrichment_service import enriquecer_pendientes
        from gamehub.db.database import SessionLocal as _SessionLocal
        _threading.Thread(
            target=enriquecer_pendientes,
            args=(_SessionLocal,),
            daemon=True,
            name="gamehub-enrichment",
        ).start()
        logger.info(
            "Enriquecimiento de metadata iniciado en background para %d juego(s) nuevo(s).",
            resumen.nuevos,
        )
    # --- FIN NUEVO (Fase 5) ---

    return resumen
