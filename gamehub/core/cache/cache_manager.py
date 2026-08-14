"""
gamehub/core/cache/cache_manager.py
=====================================
Gestor del ciclo de vida del caché local de ROMs.

Responsabilidad única:
    Coordinar la descarga bajo demanda de ROMs desde proveedores remotos (Drive),
    mantener el estado `cache_estado` actualizado en la DB, aplicar la política
    de retención (LRU con protección de favoritos/más jugados), y exponer el
    estado del caché para los endpoints de /config/cache/.

Política de retención (LRU con protección):
    Al liberar espacio, los candidatos a eliminar se seleccionan entre todos los
    juegos descargados, excluyendo:
    1. Favoritos marcados (si `cache_proteger_favoritos = true` en configuracion).
    2. Los N juegos con más `tiempo_jugado_segundos` (N configurable).
    De los candidatos restantes, se elimina en orden de `ultimo_acceso` ascendente
    (los menos usados recientemente primero — LRU).

Eventos emitidos por WebSocket (vía callback):
    - descarga_iniciada:  {juego_id, nombre, tamaño_bytes}
    - descarga_progreso:  {juego_id, progreso_pct, bytes_descargados, bytes_totales}
    - descarga_completa:  {juego_id, ruta_local, tamaño_bytes}
    - descarga_error:     {juego_id, mensaje_error}
    - cache_liberado:     {juegos_eliminados: list[int], bytes_liberados}

Diseño de concurrencia:
    `CacheManager` NO es thread-safe en sí mismo. Cada llamada crea su propia
    sesión de DB (via `db_factory`). El thread-safety está garantizado por
    SQLite en modo WAL + el lock externo en `routes_playback.py` para no permitir
    dos descargas simultáneas del mismo juego.
"""

import logging
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from gamehub.db.models import CacheEstado, Configuracion, Juego

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constantes de fallback (si las claves no están en la tabla configuracion)
# ---------------------------------------------------------------------------
_DEFAULTS: dict[str, str] = {
    "cache_max_gb":             "10",
    "cache_max_juegos":         "20",
    "cache_politica":           "lru",
    "cache_proteger_favoritos": "true",
    "cache_proteger_top_n":     "5",        # Proteger los N más jugados.
    "cache_inactividad_dias":   "0",        # 0 = sin expiración por inactividad.
}

# ---------------------------------------------------------------------------
# Lock global: evita descargas concurrentes del mismo juego.
# ---------------------------------------------------------------------------
_descarga_lock = threading.Lock()


class CacheManager:
    """
    Gestiona el ciclo de vida del caché local de ROMs.

    Args:
        db_factory:   Callable que devuelve un context manager de sesión SQLAlchemy
                      (tipicamente `SessionLocal` de database.py).
        cache_dir:    Directorio raíz donde se almacenan los ROMs cacheados.
        notificar:    Callback opcional que recibe un dict y lo envía por WebSocket.
                      La firma es `notificar(mensaje: dict) -> None`.
    """

    def __init__(
        self,
        db_factory: Callable,
        cache_dir: str,
        notificar: Optional[Callable[[dict], None]] = None,
    ) -> None:
        self._db_factory = db_factory
        self._cache_dir = Path(cache_dir)
        self._notificar = notificar or (lambda _: None)
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # API pública principal
    # ------------------------------------------------------------------

    def asegurar_disponible(
        self,
        juego_id: int,
        progreso_callback: Optional[Callable[[int, int, int], None]] = None,
    ) -> str:
        """
        Garantiza que el ROM del juego está en disco local y devuelve su ruta.

        Si el juego es de proveedor local y el archivo existe: devuelve directo.
        Si el juego es de Drive y no está cacheado: descarga, actualiza DB, devuelve ruta.
        Después de cualquier acceso exitoso, llama a `registrar_acceso()`.

        Args:
            juego_id:          ID del juego en la DB.
            progreso_callback: Función opcional que recibe (juego_id, bytes_desc, bytes_total).
                               Si None, usa el notificador WebSocket del manager.

        Returns:
            Ruta absoluta en string al ROM listo para emular.

        Raises:
            FileNotFoundError: Si el ROM local no existe y no es posible descargarlo.
            RuntimeError:      Si la descarga falla por error de red, cuota, etc.
        """
        with self._db_factory() as session:
            juego = self._get_juego_or_raise(session, juego_id)
            proveedor_tipo = juego.proveedor.tipo if juego.proveedor else "local"
            ruta_rom = juego.ruta_rom
            cache = juego.cache_estado

        # Caso 1: Local — verificar que el archivo existe.
        if proveedor_tipo == "local":
            if ruta_rom and Path(ruta_rom).exists():
                self.registrar_acceso(juego_id)
                return ruta_rom
            raise FileNotFoundError(
                f"ROM local de juego_id={juego_id} no encontrado en '{ruta_rom}'. "
                "Ejecutá un nuevo escaneo de biblioteca."
            )

        # Caso 2: Drive — ya cacheado y archivo existe.
        if cache and cache.descargado and ruta_rom and Path(ruta_rom).exists():
            self.registrar_acceso(juego_id)
            return ruta_rom

        # Caso 3: Drive — no cacheado, hay que descargar.
        if proveedor_tipo == "drive":
            return self._descargar_drive(juego_id, progreso_callback)

        # Caso 4: Tipo de proveedor no soportado.
        raise RuntimeError(
            f"Proveedor tipo '{proveedor_tipo}' no soporta descarga bajo demanda. "
            "# TODO: ProveedorNAS — Fase siguiente."
        )

    def registrar_acceso(self, juego_id: int) -> None:
        """
        Actualiza `cache_estado.ultimo_acceso` con la hora actual.

        Llamar cada vez que se inicia un juego, independientemente de si
        se descargó o ya estaba en caché.
        """
        try:
            with self._db_factory() as session:
                cache = session.query(CacheEstado).filter(
                    CacheEstado.juego_id == juego_id
                ).first()
                if cache:
                    cache.ultimo_acceso = datetime.now()
                    session.commit()
                    logger.debug("Acceso registrado para juego_id=%d.", juego_id)
        except Exception as e:
            logger.error("Error al registrar acceso juego_id=%d: %s", juego_id, e)

    def calcular_espacio_usado(self) -> int:
        """
        Suma de `tamaño_bytes` de todos los ROMs actualmente descargados.

        Returns:
            Total en bytes. Devuelve 0 si no hay nada cacheado.
        """
        try:
            with self._db_factory() as session:
                resultado = (
                    session.query(CacheEstado)
                    .filter(CacheEstado.descargado.is_(True))
                    .all()
                )
                return sum(c.tamaño_bytes or 0 for c in resultado)
        except Exception as e:
            logger.error("Error al calcular espacio usado: %s", e)
            return 0

    def liberar_espacio_si_necesario(self) -> int:
        """
        Aplica la política de retención si se superan los límites configurados.

        Lee los límites desde la tabla `configuracion`:
        - `cache_max_gb`: límite de espacio en GB.
        - `cache_max_juegos`: límite de cantidad de juegos en caché.

        Aplica el algoritmo LRU con protección de favoritos y top-N más jugados.

        Returns:
            Bytes efectivamente liberados. 0 si no era necesario liberar.
        """
        config = self._leer_config()
        max_bytes = int(float(config["cache_max_gb"]) * 1024 ** 3)
        max_juegos = int(config["cache_max_juegos"])
        bytes_usados = self.calcular_espacio_usado()

        with self._db_factory() as session:
            total_cacheados = session.query(CacheEstado).filter(
                CacheEstado.descargado.is_(True)
            ).count()

        excede_espacio = bytes_usados > max_bytes
        excede_cantidad = total_cacheados > max_juegos

        if not excede_espacio and not excede_cantidad:
            logger.debug(
                "Caché dentro de límites: %d MB / %d MB, %d / %d juegos.",
                bytes_usados // 1024 ** 2, max_bytes // 1024 ** 2,
                total_cacheados, max_juegos,
            )
            return 0

        logger.info(
            "Límite de caché superado — liberando espacio "
            "(usado: %d MB, máx: %d MB, juegos: %d/%d).",
            bytes_usados // 1024 ** 2, max_bytes // 1024 ** 2,
            total_cacheados, max_juegos,
        )

        # Calcular cuántos bytes hay que liberar para estar bajo el límite.
        bytes_a_liberar = max(0, bytes_usados - max_bytes)
        candidatos = self._obtener_candidatos_lru(config)

        liberados = 0
        juegos_eliminados: list[int] = []

        for juego_id in candidatos:
            if bytes_usados - liberados <= max_bytes and total_cacheados - len(juegos_eliminados) <= max_juegos:
                break
            bytes_rom = self._eliminar_fisico(juego_id)
            liberados += bytes_rom
            juegos_eliminados.append(juego_id)
            logger.info(
                "LRU: eliminado juego_id=%d (%d MB).",
                juego_id, bytes_rom // 1024 ** 2,
            )

        if juegos_eliminados:
            self._notificar({
                "evento": "cache_liberado",
                "juegos_eliminados": juegos_eliminados,
                "bytes_liberados": liberados,
                "timestamp": datetime.now().isoformat(),
            })

        return liberados

    def aplicar_expiración_inactividad(self) -> int:
        """
        Elimina ROMs que no se han usado por más de `cache_inactividad_dias` días.

        Si `cache_inactividad_dias = 0`, no se hace nada (expiración desactivada).

        Returns:
            Cantidad de juegos eliminados por inactividad.
        """
        config = self._leer_config()
        dias = int(config.get("cache_inactividad_dias", "0"))
        if dias == 0:
            return 0

        umbral = datetime.now() - timedelta(days=dias)
        eliminados = 0

        with self._db_factory() as session:
            candidatos = (
                session.query(CacheEstado)
                .filter(
                    CacheEstado.descargado.is_(True),
                    CacheEstado.ultimo_acceso < umbral,
                )
                .all()
            )
            ids = [c.juego_id for c in candidatos]

        for juego_id in ids:
            self._eliminar_fisico(juego_id)
            eliminados += 1
            logger.info("Expiración: juego_id=%d eliminado (inactivo %d+ días).", juego_id, dias)

        return eliminados

    def eliminar_cache(self, juego_id: int) -> int:
        """
        Eliminación manual del ROM de un juego del caché local.

        Elimina el archivo físico, actualiza `cache_estado.descargado=False`.
        Si el juego es favorito, emite un WARNING pero procede igualmente
        (la eliminación manual siempre tiene precedencia).

        Args:
            juego_id: ID del juego.

        Returns:
            Bytes liberados. 0 si el juego no estaba en caché.
        """
        with self._db_factory() as session:
            juego = session.query(Juego).filter(Juego.id == juego_id).first()
            if juego and juego.favorito:
                logger.warning(
                    "Eliminando caché de juego favorito: '%s' (id=%d). "
                    "El usuario solicitó esto explícitamente.",
                    juego.nombre, juego_id,
                )

        return self._eliminar_fisico(juego_id)

    def estado_cache(self) -> dict:
        """
        Resumen del estado actual del caché para el endpoint GET /config/cache/estado.

        Returns:
            {
                "juegos_en_cache": int,
                "bytes_usados": int,
                "bytes_maximos": int,
                "porcentaje_uso": float,
                "politica": str,
                "juegos": list[dict]  — detalles por juego
            }
        """
        config = self._leer_config()
        max_bytes = int(float(config["cache_max_gb"]) * 1024 ** 3)

        juegos_info: list[dict] = []
        bytes_usados = 0

        try:
            with self._db_factory() as session:
                caches = (
                    session.query(CacheEstado)
                    .filter(CacheEstado.descargado.is_(True))
                    .all()
                )
                for c in caches:
                    tamaño = c.tamaño_bytes or 0
                    bytes_usados += tamaño
                    juego = c.juego
                    juegos_info.append({
                        "juego_id": c.juego_id,
                        "nombre": juego.nombre if juego else "?",
                        "consola": juego.consola.nombre if (juego and juego.consola) else None,
                        "tamaño_bytes": tamaño,
                        "tamaño_mb": round(tamaño / 1024 ** 2, 2),
                        "ultimo_acceso": c.ultimo_acceso.isoformat() if c.ultimo_acceso else None,
                        "fecha_descarga": c.fecha_descarga.isoformat() if c.fecha_descarga else None,
                        "favorito": juego.favorito if juego else False,
                    })
        except Exception as e:
            logger.error("Error al obtener estado del caché: %s", e)

        porcentaje = round((bytes_usados / max_bytes * 100) if max_bytes > 0 else 0, 1)

        return {
            "juegos_en_cache": len(juegos_info),
            "bytes_usados": bytes_usados,
            "bytes_maximos": max_bytes,
            "mb_usados": round(bytes_usados / 1024 ** 2, 2),
            "mb_maximos": round(max_bytes / 1024 ** 2, 2),
            "porcentaje_uso": porcentaje,
            "politica": config["cache_politica"],
            "proteger_favoritos": config["cache_proteger_favoritos"] == "true",
            "juegos": sorted(juegos_info, key=lambda j: j["ultimo_acceso"] or "", reverse=True),
        }

    # ------------------------------------------------------------------
    # Descarga desde Drive
    # ------------------------------------------------------------------

    def _descargar_drive(
        self,
        juego_id: int,
        progreso_callback: Optional[Callable[[int, int, int], None]] = None,
    ) -> str:
        """
        Descarga el ROM desde Google Drive a CACHE_DIR.

        Usa `MediaIoBaseDownload` en chunks de 10 MB para no cargar el archivo
        completo en memoria (los ROMs pueden ser varios GB).

        El archivo destino se escribe con sufijo `.tmp` mientras descarga.
        Si la descarga es exitosa, se renombra al nombre final.
        Si falla, el `.tmp` se borra para no dejar basura.

        Args:
            juego_id:          ID del juego.
            progreso_callback: fn(juego_id, bytes_descargados, bytes_totales) → None

        Returns:
            Ruta absoluta del archivo descargado.

        Raises:
            RuntimeError: Si la descarga falla o el proveedor no está disponible.
        """
        # Evitar descargas simultáneas del mismo juego.
        with _descarga_lock:
            return self._descargar_drive_locked(juego_id, progreso_callback)

    def _descargar_drive_locked(
        self,
        juego_id: int,
        progreso_callback: Optional[Callable[[int, int, int], None]] = None,
    ) -> str:
        """Implementación real de la descarga (dentro del lock)."""
        with self._db_factory() as session:
            juego = self._get_juego_or_raise(session, juego_id)
            file_id = juego.id_externo
            nombre = juego.nombre
            proveedor_cfg_json = juego.proveedor.configuracion_json if juego.proveedor else "{}"
            consola_nombre = juego.consola.nombre if juego.consola else "misc"
            extension = Path(juego.ruta_rom or "rom.bin").suffix if juego.ruta_rom else ".bin"
            nombre_archivo_original = juego.ruta_rom or f"{nombre}{extension}"

        if not file_id:
            raise RuntimeError(
                f"El juego '{nombre}' (id={juego_id}) no tiene id_externo (fileId de Drive). "
                "Ejecutá un nuevo escaneo de biblioteca."
            )

        # Preparar directorio de destino por consola.
        consola_slug = _slugify(consola_nombre)
        destino_dir = self._cache_dir / consola_slug
        destino_dir.mkdir(parents=True, exist_ok=True)

        nombre_archivo = Path(nombre_archivo_original).name or f"{_slugify(nombre)}{extension}"
        ruta_final = destino_dir / nombre_archivo
        ruta_tmp = ruta_final.with_suffix(ruta_final.suffix + ".tmp")

        self._notificar({
            "evento": "descarga_iniciada",
            "juego_id": juego_id,
            "nombre": nombre,
            "timestamp": datetime.now().isoformat(),
        })
        logger.info("Iniciando descarga de '%s' (fileId=%s)...", nombre, file_id)

        # Autenticar con Drive y construir el request de descarga.
        try:
            import json as _json
            cfg = _json.loads(proveedor_cfg_json)
            from gamehub.core.scanner.proveedor_drive import ProveedorDrive
            proveedor = ProveedorDrive(
                configuracion=cfg,
                extensiones_validas=[],  # No se usa para descargar.
            )
            service = proveedor._get_service()

            from googleapiclient.http import MediaIoBaseDownload
        except ImportError as e:
            raise RuntimeError(
                "Dependencias de Google Drive no instaladas: "
                "pip install google-api-python-client google-auth-oauthlib"
            ) from e
        except Exception as e:
            raise RuntimeError(f"Error al conectar con Google Drive: {e}") from e

        # Obtener metadatos del archivo para el tamaño total.
        try:
            meta = service.files().get(fileId=file_id, fields="size,name").execute()
            bytes_totales: int = int(meta.get("size", 0))
        except Exception as e:
            logger.warning("No se pudo obtener tamaño del archivo: %s", e)
            bytes_totales = 0

        # Descarga con chunks de 10 MB.
        _CHUNK_SIZE = 10 * 1024 * 1024
        bytes_descargados = 0
        inicio_descarga = time.time()

        try:
            request = service.files().get_media(fileId=file_id)
            with open(ruta_tmp, "wb") as fh:
                downloader = MediaIoBaseDownload(fh, request, chunksize=_CHUNK_SIZE)
                done = False
                while not done:
                    status, done = downloader.next_chunk()
                    if status:
                        bytes_descargados = int(status.resumable_progress)
                        pct = int(status.progress() * 100)
                        # Notificar progreso por WebSocket y callback opcional.
                        self._notificar({
                            "evento": "descarga_progreso",
                            "juego_id": juego_id,
                            "progreso_pct": pct,
                            "bytes_descargados": bytes_descargados,
                            "bytes_totales": bytes_totales,
                            "timestamp": datetime.now().isoformat(),
                        })
                        if progreso_callback:
                            try:
                                progreso_callback(juego_id, bytes_descargados, bytes_totales)
                            except Exception:
                                pass
                        logger.debug("Descarga %s: %d%% (%d MB).", nombre, pct, bytes_descargados // 1024 ** 2)

        except Exception as e:
            # Limpiar archivo parcial.
            if ruta_tmp.exists():
                try:
                    ruta_tmp.unlink()
                    logger.info("Archivo parcial '%s' eliminado tras error.", ruta_tmp)
                except OSError as oe:
                    logger.warning("No se pudo eliminar archivo parcial: %s", oe)

            self._notificar({
                "evento": "descarga_error",
                "juego_id": juego_id,
                "mensaje_error": str(e),
                "timestamp": datetime.now().isoformat(),
            })
            raise RuntimeError(f"Error al descargar '{nombre}' desde Drive: {e}") from e

        # Renombrar .tmp → nombre final.
        try:
            ruta_tmp.rename(ruta_final)
        except OSError as e:
            raise RuntimeError(f"Error al finalizar descarga (rename): {e}") from e

        tamaño_real = ruta_final.stat().st_size
        duracion = time.time() - inicio_descarga
        logger.info(
            "Descarga completada: '%s' → '%s' (%d MB en %.1fs).",
            nombre, ruta_final, tamaño_real // 1024 ** 2, duracion,
        )

        # Actualizar cache_estado en la DB.
        with self._db_factory() as session:
            cache = session.query(CacheEstado).filter(
                CacheEstado.juego_id == juego_id
            ).first()
            if cache is None:
                cache = CacheEstado(juego_id=juego_id)
                session.add(cache)

            cache.descargado = True
            cache.fecha_descarga = datetime.now()
            cache.tamaño_bytes = tamaño_real
            cache.ultimo_acceso = datetime.now()

            # Actualizar ruta_rom en juegos para que el motor pueda encontrarlo.
            juego = session.query(Juego).filter(Juego.id == juego_id).first()
            if juego:
                juego.ruta_rom = str(ruta_final)

            session.commit()

        self._notificar({
            "evento": "descarga_completa",
            "juego_id": juego_id,
            "ruta_local": str(ruta_final),
            "tamaño_bytes": tamaño_real,
            "duracion_segundos": round(duracion, 1),
            "timestamp": datetime.now().isoformat(),
        })

        # Liberar espacio si es necesario después de la descarga.
        self.liberar_espacio_si_necesario()

        return str(ruta_final)

    # ------------------------------------------------------------------
    # Política LRU — candidatos a eliminar
    # ------------------------------------------------------------------

    def _obtener_candidatos_lru(self, config: dict) -> list[int]:
        """
        Devuelve los juego_ids candidatos a eliminar, ordenados por ultimo_acceso ASC.

        Excluye:
        - Favoritos (si cache_proteger_favoritos = true).
        - Los N más jugados (N = cache_proteger_top_n).

        Returns:
            Lista de juego_ids ordenados de menos reciente a más reciente.
        """
        proteger_favoritos = config.get("cache_proteger_favoritos", "true") == "true"
        top_n = int(config.get("cache_proteger_top_n", "5"))

        with self._db_factory() as session:
            # Obtener IDs de los top-N más jugados (para excluirlos).
            top_jugados_query = (
                session.query(Juego.id)
                .join(CacheEstado, CacheEstado.juego_id == Juego.id)
                .filter(CacheEstado.descargado.is_(True))
                .order_by(Juego.tiempo_jugado_segundos.desc())
                .limit(top_n)
                .all()
            )
            top_jugados_ids: set[int] = {row.id for row in top_jugados_query}

            # Obtener todos los descargados como candidatos.
            query = (
                session.query(CacheEstado)
                .join(Juego, Juego.id == CacheEstado.juego_id)
                .filter(CacheEstado.descargado.is_(True))
            )

            if proteger_favoritos:
                query = query.filter(Juego.favorito.is_(False))

            # Ordenar por ultimo_acceso ASC (None primero = más candidato a eliminar).
            candidatos = query.order_by(
                CacheEstado.ultimo_acceso.asc().nullsfirst()
            ).all()

            return [
                c.juego_id for c in candidatos
                if c.juego_id not in top_jugados_ids
            ]

    # ------------------------------------------------------------------
    # Eliminación física
    # ------------------------------------------------------------------

    def _eliminar_fisico(self, juego_id: int) -> int:
        """
        Elimina el archivo ROM del disco y marca cache_estado.descargado=False.

        Args:
            juego_id: ID del juego.

        Returns:
            Bytes liberados (tamaño del archivo eliminado). 0 si no había nada.
        """
        bytes_liberados = 0

        with self._db_factory() as session:
            juego = session.query(Juego).filter(Juego.id == juego_id).first()
            cache = session.query(CacheEstado).filter(
                CacheEstado.juego_id == juego_id
            ).first()

            if not cache or not cache.descargado:
                return 0

            # Eliminar archivo físico.
            ruta_rom = juego.ruta_rom if juego else None
            if ruta_rom:
                ruta = Path(ruta_rom)
                # Solo eliminar si está dentro de CACHE_DIR (no tocar archivos locales del usuario).
                if ruta.exists() and self._cache_dir in ruta.parents:
                    try:
                        bytes_liberados = ruta.stat().st_size
                        ruta.unlink()
                        logger.info("ROM eliminado: '%s' (%d MB).", ruta, bytes_liberados // 1024 ** 2)
                    except OSError as e:
                        logger.warning("No se pudo eliminar '%s': %s", ruta, e)
                else:
                    logger.debug(
                        "ROM '%s' fuera de CACHE_DIR o no existe — no se elimina físicamente.",
                        ruta_rom,
                    )

                # Limpiar ruta_rom en la tabla juegos.
                if juego:
                    juego.ruta_rom = None

            # Actualizar cache_estado.
            bytes_liberados = bytes_liberados or cache.tamaño_bytes or 0
            cache.descargado = False
            cache.fecha_descarga = None
            cache.tamaño_bytes = None
            cache.ultimo_acceso = None

            session.commit()

        return bytes_liberados

    # ------------------------------------------------------------------
    # Lectura de configuración desde la DB
    # ------------------------------------------------------------------

    def _leer_config(self) -> dict[str, str]:
        """Lee las claves de caché desde la tabla `configuracion`, con fallback a _DEFAULTS."""
        config = dict(_DEFAULTS)
        try:
            with self._db_factory() as session:
                filas = session.query(Configuracion).filter(
                    Configuracion.clave.in_(list(_DEFAULTS.keys()))
                ).all()
                for fila in filas:
                    config[fila.clave] = fila.valor
        except Exception as e:
            logger.warning("No se pudo leer configuración de caché: %s — usando defaults.", e)
        return config

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _get_juego_or_raise(session, juego_id: int) -> Juego:
        """Busca el juego en la DB y lanza KeyError si no existe."""
        juego = session.query(Juego).filter(Juego.id == juego_id).first()
        if juego is None:
            raise KeyError(f"Juego id={juego_id} no encontrado en la DB.")
        return juego


def _slugify(texto: str) -> str:
    """Convierte un nombre a slug válido para nombre de carpeta."""
    import re
    slug = texto.lower()
    slug = re.sub(r"[^a-z0-9_\-]", "_", slug)
    slug = re.sub(r"_+", "_", slug).strip("_")
    return slug or "misc"
