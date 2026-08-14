"""
gamehub/core/scanner/base.py
============================
Interfaz abstracta para proveedores de almacenamiento de ROMs.

Responsabilidad única:
    Definir el contrato que todo proveedor de almacenamiento (local, Drive, NAS,
    o cualquier futuro proveedor) debe cumplir. Los consumidores de esta interfaz
    (CacheManager, escáner de biblioteca) dependen únicamente de esta abstracción,
    nunca de las implementaciones concretas.

Implementaciones concretas:
    - proveedor_local.py   — Carpeta local del sistema de archivos.
    - proveedor_drive.py   — Google Drive via OAuth2 (reutiliza flujo de Jarvis).
    - proveedor_nas.py     — NAS / recurso compartido SMB.

Extensión (principio Open/Closed):
    Para agregar un nuevo proveedor:
    1. Crear un nuevo archivo en core/scanner/.
    2. Importar esta clase base y heredar de ProveedorAlmacenamiento.
    3. Implementar los 4 métodos abstractos.
    4. Registrar en config/settings.py.
    Sin modificar ningún archivo existente.

# TODO: Agregar método opcional `verificar_integridad(id) -> bool` en fase siguiente
#       para validar que el archivo en caché no está corrompido.
"""

from abc import ABC, abstractmethod


class ProveedorAlmacenamiento(ABC):
    """
    Interfaz abstracta que deben implementar todos los proveedores de ROMs.

    Ver ARQUITECTURA.md §5 para la documentación completa del contrato.
    """

    @abstractmethod
    def listar_archivos(self) -> list[dict]:
        """
        Devuelve la lista de ROMs disponibles en este proveedor.

        Returns:
            Lista de dicts con claves: id, nombre, extension, tamaño, consola.

        Raises:
            ProveedorNoDisponibleError: Si el proveedor no es accesible.

        # TODO: definir clase de excepción ProveedorNoDisponibleError en fase siguiente.
        """

    @abstractmethod
    def descargar(self, id: str) -> str:
        """
        Descarga el archivo al directorio de caché local.

        Args:
            id: Identificador único del archivo en este proveedor.

        Returns:
            Ruta absoluta local al archivo descargado.

        Raises:
            ArchivoNoEncontradoError: Si el id no existe en el proveedor.
            ErrorDescargaError: Si la transferencia falla.

        # TODO: agregar parámetro de callback de progreso (para WebSocket) en fase siguiente.
        """

    @abstractmethod
    def esta_en_cache(self, id: str) -> bool:
        """
        Indica si el archivo ya está disponible localmente y no necesita descargarse.

        Args:
            id: Identificador único del archivo.

        Returns:
            True si el archivo local es válido y está presente.
        """

    @abstractmethod
    def eliminar_cache(self, id: str) -> None:
        """
        Elimina la copia local del caché (no elimina del proveedor remoto).

        Args:
            id: Identificador único del archivo.

        Operación idempotente: no lanza excepción si el archivo no está en caché.
        """


# ---------------------------------------------------------------------------
# Excepciones del módulo scanner
# ---------------------------------------------------------------------------

class ProveedorNoDisponibleError(Exception):
    """El proveedor de almacenamiento no es accesible (red caída, carpeta desmontada, etc.)."""
    # TODO: agregar código de error y proveedor_id en fase siguiente.


class ArchivoNoEncontradoError(Exception):
    """El archivo solicitado no existe en el proveedor."""
    # TODO: agregar id_externo al mensaje en fase siguiente.


class ErrorDescargaError(Exception):
    """La descarga del archivo falló por un error del proveedor o de red."""
    # TODO: agregar motivo y reintentos realizados en fase siguiente.
