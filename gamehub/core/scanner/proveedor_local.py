"""
gamehub/core/scanner/proveedor_local.py
========================================
Implementación concreta de ProveedorAlmacenamiento para carpetas locales.

Responsabilidad única:
    Escanear carpetas del sistema de archivos local en busca de ROMs válidos
    y reportar sus metadatos sin descargar nada (ya están en disco).

Configuración esperada en `proveedores_almacenamiento.configuracion_json`:
    {
        "rutas": ["/home/user/roms", "D:/ROMs/SNES"],
        "recursivo": true
    }

Nota sobre el contrato ABC (`listar_archivos(self) -> list[dict]`):
    El prompt de Fase 2 menciona `listar_archivos(rutas)`, pero la interfaz
    definida en base.py no acepta parámetros. Para mantener LSP, las rutas
    se inyectan en el constructor vía `configuracion["rutas"]`.

Identificador único (`id`) de un archivo local:
    La ruta absoluta POSIX del archivo. Es estable mientras el archivo no se mueva.
    Si el archivo se mueve, el escaneo lo trata como nuevo y el registro anterior
    queda "huérfano" en la DB.
    # TODO: usar hash de contenido para deduplicación exacta en Fase siguiente.
"""

import logging
import os
from pathlib import Path

from gamehub.core.scanner.base import (
    ArchivoNoEncontradoError,
    ProveedorAlmacenamiento,
    ProveedorNoDisponibleError,
)

logger = logging.getLogger(__name__)

# Carpetas del sistema y archivos ocultos que siempre se ignoran.
_DIRECTORIOS_IGNORADOS: frozenset[str] = frozenset({
    ".git", ".svn", "__pycache__", "System Volume Information",
    "$RECYCLE.BIN", "node_modules", ".Spotlight-V100", ".Trashes",
})


class ProveedorLocal(ProveedorAlmacenamiento):
    """
    Proveedor de almacenamiento basado en el sistema de archivos local.

    Attributes:
        rutas:              Lista de carpetas raíz a escanear.
        recursivo:          Si True, desciende recursivamente en subcarpetas.
        extensiones_validas: Set de extensiones a detectar (sin punto, en minúsculas).
    """

    def __init__(self, configuracion: dict, extensiones_validas: list[str]) -> None:
        """
        Args:
            configuracion:       Dict con claves:
                                   "rutas" (list[str]) — obligatorio.
                                   "recursivo" (bool)  — default True.
            extensiones_validas: Extensiones que el escáner debe detectar.
                                 Proviene de la tabla `consolas` en la DB.
        """
        self.rutas: list[str] = configuracion.get("rutas", [])
        self.recursivo: bool = configuracion.get("recursivo", True)
        self.extensiones_validas: frozenset[str] = frozenset(
            e.lower().lstrip(".") for e in extensiones_validas
        )

    # ------------------------------------------------------------------
    # Implementación de ProveedorAlmacenamiento
    # ------------------------------------------------------------------

    def listar_archivos(self) -> list[dict]:
        """
        Escanea todas las `rutas` configuradas y devuelve la lista de ROMs.

        Returns:
            Lista de dicts con claves:
                id         (str)      — Ruta absoluta POSIX (identificador único).
                nombre     (str)      — Nombre del archivo con extensión.
                extension  (str)      — Extensión en minúsculas sin punto.
                tamaño     (int|None) — Tamaño en bytes.
                ruta_local (str)      — Igual que `id` para proveedor local.
                consola    (None)     — Siempre None; scan_service lo resuelve por extensión.
                hash_rapido(str)      — "tamaño:nombre" — no es un hash criptográfico.
                                        # TODO: hash completo si se necesita deduplicación exacta.

        Raises:
            ProveedorNoDisponibleError: Si TODAS las rutas configuradas son inaccesibles.
                                        Si al menos una es válida, continúa y registra warnings.
        """
        if not self.rutas:
            logger.warning("ProveedorLocal: no hay rutas configuradas.")
            return []

        resultados: list[dict] = []
        alguna_accesible = False

        for ruta_str in self.rutas:
            ruta = Path(ruta_str)

            if not ruta.exists():
                logger.warning("Ruta local no encontrada: '%s' — ignorada.", ruta_str)
                continue

            if not ruta.is_dir():
                logger.warning("Ruta local no es un directorio: '%s' — ignorada.", ruta_str)
                continue

            if not os.access(ruta, os.R_OK):
                logger.warning("Sin permiso de lectura en: '%s' — ignorada.", ruta_str)
                continue

            alguna_accesible = True
            archivos_en_ruta = self._escanear_carpeta(ruta)
            logger.debug("  '%s' → %d archivos encontrados.", ruta_str, len(archivos_en_ruta))
            resultados.extend(archivos_en_ruta)

        if not alguna_accesible and self.rutas:
            raise ProveedorNoDisponibleError(
                f"Ninguna de las rutas configuradas es accesible: {self.rutas}"
            )

        # ------------------------------------------------------------------
        # Agrupación de archivos multi-pista (ej. .bin/.cue, .img/.ccd)
        # ------------------------------------------------------------------
        # Agrupamos los archivos encontrados por su directorio y nombre base
        # (sin extensión) para priorizar el archivo índice (ej. .cue) sobre
        # el archivo de datos (ej. .bin) y evitar crear entradas duplicadas
        # en la biblioteca para el mismo juego.
        from collections import defaultdict
        
        # Estructura: grupos[(ruta_carpeta, nombre_base)] = lista_de_resultados
        grupos = defaultdict(list)
        for res in resultados:
            ruta_obj = Path(res["id"])
            clave_grupo = (str(ruta_obj.parent), ruta_obj.stem)
            grupos[clave_grupo].append(res)
            
        resultados_filtrados: list[dict] = []
        for clave, archivos_grupo in grupos.items():
            extensiones_en_grupo = {a["extension"] for a in archivos_grupo}
            
            for archivo in archivos_grupo:
                ext = archivo["extension"]
                
                # Si es un .bin y en el mismo grupo hay un .cue, lo ignoramos.
                if ext == "bin" and "cue" in extensiones_en_grupo:
                    continue
                    
                # Si es un .img y en el mismo grupo hay un .ccd, lo ignoramos.
                if ext == "img" and "ccd" in extensiones_en_grupo:
                    continue
                    
                # Si es un .mdf y en el mismo grupo hay un .mds, lo ignoramos.
                if ext == "mdf" and "mds" in extensiones_en_grupo:
                    continue
                    
                resultados_filtrados.append(archivo)

        return resultados_filtrados

    def descargar(self, id: str) -> str:
        """
        Para el proveedor local, 'descargar' simplemente verifica que el archivo existe
        y devuelve su ruta (no hay transferencia real).

        Args:
            id: Ruta absoluta del archivo (igual que `listar_archivos()[n]["id"]`).

        Returns:
            La misma ruta `id` si el archivo existe.

        Raises:
            ArchivoNoEncontradoError: Si el archivo ya no existe en disco.
        """
        ruta = Path(id)
        if not ruta.exists():
            raise ArchivoNoEncontradoError(
                f"El archivo local ya no existe: '{id}'. "
                "Puede haber sido movido o eliminado. Ejecuta un nuevo escaneo."
            )
        return str(ruta.resolve())

    def esta_en_cache(self, id: str) -> bool:
        """
        Para proveedor local, el archivo está "en caché" si existe en disco.

        Args:
            id: Ruta absoluta del archivo.

        Returns:
            True si el archivo existe y es legible.
        """
        ruta = Path(id)
        return ruta.exists() and ruta.is_file() and os.access(ruta, os.R_OK)

    def eliminar_cache(self, id: str) -> None:
        """
        Para proveedor local, no se elimina nada: los archivos son la fuente original.

        Esta operación es deliberadamente un no-op para no borrar los ROMs del usuario.
        # TODO: si el usuario configura explícitamente una carpeta de caché separada de
        #       la carpeta fuente, esta lógica puede cambiar en Fase siguiente.
        """
        logger.debug(
            "eliminar_cache() en ProveedorLocal no tiene efecto (no se borran archivos locales): '%s'",
            id,
        )

    # ------------------------------------------------------------------
    # Helpers privados
    # ------------------------------------------------------------------

    def _escanear_carpeta(self, carpeta: Path) -> list[dict]:
        """
        Recorre `carpeta` y devuelve un dict por cada ROM válido encontrado.

        Args:
            carpeta: Directorio raíz a escanear.

        Returns:
            Lista de dicts con los campos descritos en `listar_archivos()`.
        """
        resultados: list[dict] = []
        iterador = carpeta.rglob("*") if self.recursivo else carpeta.glob("*")

        for ruta_archivo in iterador:
            # Ignorar directorios.
            if ruta_archivo.is_dir():
                continue

            # Ignorar archivos ocultos (comienzan con punto).
            if ruta_archivo.name.startswith("."):
                continue

            # Ignorar carpetas de sistema en cualquier nivel de la ruta.
            partes = set(ruta_archivo.parts)
            if partes & _DIRECTORIOS_IGNORADOS:
                continue

            extension = ruta_archivo.suffix.lower().lstrip(".")
            if extension not in self.extensiones_validas:
                continue

            if not ruta_archivo.is_file():
                continue

            try:
                tamaño = ruta_archivo.stat().st_size
            except OSError:
                tamaño = None

            ruta_abs = str(ruta_archivo.resolve())

            resultados.append({
                "id":          ruta_abs,          # Identificador único para proveedor local.
                "nombre":      ruta_archivo.name,
                "extension":   extension,
                "tamaño":      tamaño,
                "ruta_local":  ruta_abs,          # Para local, ruta_local == id.
                "consola":     None,               # Resuelto por scan_service.
                "hash_rapido": f"{tamaño}:{ruta_archivo.name}",
                # TODO: hash completo (MD5/SHA256) si se necesita deduplicación exacta.
            })

        return resultados
