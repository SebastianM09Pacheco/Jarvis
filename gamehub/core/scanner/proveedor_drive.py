"""
gamehub/core/scanner/proveedor_drive.py
========================================
Implementación concreta de ProveedorAlmacenamiento para Google Drive.

Responsabilidad única:
    Listar archivos ROM disponibles en una carpeta de Google Drive del usuario,
    reutilizando el flujo de autenticación OAuth2 de Jarvis (mismo par
    credentials.json / token.json, mismo proceso de refresh automático).
    En esta fase, SOLO se listan metadatos: NO se descarga ningún contenido.

Configuración esperada en `proveedores_almacenamiento.configuracion_json`:
    {
        "folder_id":       "1AbcXyzFolderIdDeGoogleDrive",
        "credentials_path": "C:/Users/usuario/.jarvis/credentials.json",
        "token_path":       "C:/Users/usuario/.jarvis/token_drive.json"
    }

Notas de autenticación:
    - Cada instalación/usuario usa su propio token.json.
    - El scope drive.readonly es suficiente para listar y descargar archivos.
    - Si token.json no existe o está expirado:
        * Se llama a InstalledAppFlow.run_local_server() que abre el navegador.
        * Una vez autorizado, el token se guarda en `token_path` para futuros usos.
    - Esto es correcto para una aplicación de escritorio personal (mismo flujo que Jarvis).

Dependencias externas (instalar en el entorno de Jarvis/GameHub):
    pip install google-api-python-client google-auth-oauthlib google-auth-httplib2

Identificador único (`id`) de un archivo en Drive:
    El `fileId` de Google Drive. Es estable mientras el archivo no sea eliminado.
"""

import logging
from pathlib import Path

from gamehub.core.scanner.base import (
    ArchivoNoEncontradoError,
    ErrorDescargaError,
    ProveedorAlmacenamiento,
    ProveedorNoDisponibleError,
)
from gamehub.config.settings import CACHE_DIR

logger = logging.getLogger(__name__)

# Scopes de solo lectura: suficiente para listar archivos y descargarlos.
_SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]

# Número máximo de resultados por página en la Drive API.
_PAGE_SIZE = 1000


class ProveedorDrive(ProveedorAlmacenamiento):
    """
    Proveedor de almacenamiento basado en Google Drive.

    Attributes:
        folder_id:           ID de la carpeta de Drive a escanear.
        credentials_path:    Ruta a credentials.json (client secrets de Google Cloud).
        token_path:          Ruta a token.json (token OAuth2 guardado por usuario).
        extensiones_validas: Set de extensiones que el escáner detecta.
        _service:            Cliente autenticado de la Drive API (lazy-initialized).
    """

    def __init__(self, configuracion: dict, extensiones_validas: list[str]) -> None:
        """
        Args:
            configuracion:       Dict con claves:
                                   "folder_id"        (str) — obligatorio.
                                   "credentials_path" (str) — obligatorio.
                                   "token_path"       (str) — obligatorio.
            extensiones_validas: Extensiones que el escáner debe detectar.
        """
        self.folder_id: str = configuracion.get("folder_id", "")
        self.credentials_path: str = configuracion.get("credentials_path", "")
        self.token_path: str = configuracion.get("token_path", "")
        self.extensiones_validas: frozenset[str] = frozenset(
            e.lower().lstrip(".") for e in extensiones_validas
        )
        self._service = None  # Inicialización lazy en _get_service().

        if not self.folder_id:
            logger.warning("ProveedorDrive: 'folder_id' no configurado.")
        if not self.credentials_path:
            logger.warning("ProveedorDrive: 'credentials_path' no configurado.")

    # ------------------------------------------------------------------
    # Autenticación (OAuth2, patrón idéntico al de Jarvis)
    # ------------------------------------------------------------------

    def _get_service(self):
        """
        Devuelve un cliente autenticado de la Google Drive API v3.

        La primera llamada realiza el flujo OAuth2 completo si no hay token guardado.
        Las llamadas subsiguientes usan el token cacheado (con refresh automático si expira).

        Returns:
            Objeto `Resource` de googleapiclient listo para llamadas a la API.

        Raises:
            ProveedorNoDisponibleError: Si las credenciales no existen o el flujo falla.
        """
        if self._service is not None:
            return self._service

        # Importación diferida: solo se carga si hay un proveedor Drive configurado.
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as e:
            raise ProveedorNoDisponibleError(
                "Dependencias de Google Drive no instaladas. "
                "Ejecuta: pip install google-api-python-client google-auth-oauthlib google-auth-httplib2"
            ) from e

        creds: Credentials | None = None
        token_path = Path(self.token_path)
        credentials_path = Path(self.credentials_path)

        # 1. Intentar cargar token existente.
        if token_path.exists():
            try:
                creds = Credentials.from_authorized_user_file(str(token_path), _SCOPES)
            except Exception as e:
                logger.warning("Token de Drive inválido o corrupto (%s), se solicitará nuevo.", e)
                creds = None

        # 2. Refrescar si está expirado y hay refresh_token disponible.
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                logger.debug("Token de Drive refrescado exitosamente.")
            except Exception as e:
                logger.warning("Fallo al refrescar token de Drive (%s), se solicitará nuevo.", e)
                creds = None

        # 3. Si no hay credenciales válidas, ejecutar el flujo OAuth2 (abre el navegador).
        if not creds or not creds.valid:
            if not credentials_path.exists():
                raise ProveedorNoDisponibleError(
                    f"Archivo de credenciales no encontrado: '{self.credentials_path}'. "
                    "Descárgalo desde Google Cloud Console (OAuth 2.0 client ID → Desktop app)."
                )
            try:
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(credentials_path), _SCOPES
                )
                # run_local_server abre el navegador y espera el callback.
                # port=0 → el OS asigna un puerto libre.
                creds = flow.run_local_server(port=0)
                logger.info("Autorización de Google Drive completada exitosamente.")
            except Exception as e:
                raise ProveedorNoDisponibleError(
                    f"Fallo en el flujo de autorización de Google Drive: {e}"
                ) from e

        # 4. Guardar el token para la próxima vez.
        try:
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(creds.to_json())
            logger.debug("Token de Drive guardado en: '%s'", token_path)
        except Exception as e:
            logger.warning("No se pudo guardar el token de Drive: %s", e)

        try:
            self._service = build("drive", "v3", credentials=creds)
        except Exception as e:
            raise ProveedorNoDisponibleError(f"No se pudo construir el cliente de Drive API: {e}") from e

        return self._service

    # ------------------------------------------------------------------
    # Implementación de ProveedorAlmacenamiento
    # ------------------------------------------------------------------

    def listar_archivos(self) -> list[dict]:
        """
        Lista los archivos de ROM en la carpeta de Drive configurada.

        Solo recupera metadatos (nombre, tamaño, mimeType, fileId).
        NO descarga ningún contenido en esta fase.

        Returns:
            Lista de dicts con claves:
                id         (str)      — fileId de Google Drive (identificador único).
                nombre     (str)      — Nombre del archivo en Drive.
                extension  (str)      — Extensión en minúsculas sin punto.
                tamaño     (int|None) — Tamaño en bytes (puede ser None en Drive).
                ruta_local (None)     — Siempre None; el ROM no está descargado.
                consola    (None)     — Siempre None; scan_service lo resuelve.

        Raises:
            ProveedorNoDisponibleError: Si la autenticación falla o hay error de red.
        """
        if not self.folder_id:
            raise ProveedorNoDisponibleError(
                "ProveedorDrive: 'folder_id' no configurado. "
                "Edita el proveedor desde /config/proveedores."
            )

        try:
            service = self._get_service()
        except ProveedorNoDisponibleError:
            raise
        except Exception as e:
            raise ProveedorNoDisponibleError(f"Error al conectar con Google Drive: {e}") from e

        resultados: list[dict] = []
        page_token: str | None = None

        # Query: archivos directamente en la carpeta (no subcarpetas).
        # Para incluir subcarpetas de Drive: # TODO — definir en Fase siguiente.
        query = f"'{self.folder_id}' in parents and trashed = false and mimeType != 'application/vnd.google-apps.folder'"

        try:
            while True:
                kwargs: dict = {
                    "q": query,
                    "fields": "nextPageToken, files(id, name, size, mimeType, modifiedTime)",
                    "pageSize": _PAGE_SIZE,
                }
                if page_token:
                    kwargs["pageToken"] = page_token

                response = service.files().list(**kwargs).execute()
                archivos_pagina: list[dict] = response.get("files", [])

                for archivo in archivos_pagina:
                    nombre: str = archivo.get("name", "")
                    extension = Path(nombre).suffix.lower().lstrip(".")

                    if extension not in self.extensiones_validas:
                        continue

                    tamaño_str: str | None = archivo.get("size")
                    tamaño: int | None = int(tamaño_str) if tamaño_str else None

                    resultados.append({
                        "id":        archivo["id"],
                        "nombre":    nombre,
                        "extension": extension,
                        "tamaño":    tamaño,
                        "ruta_local": None,   # Aún no descargado.
                        "consola":   None,
                    })

                page_token = response.get("nextPageToken")
                if not page_token:
                    break

        except Exception as e:
            raise ProveedorNoDisponibleError(
                f"Error al listar archivos en Drive (folder_id='{self.folder_id}'): {e}"
            ) from e

        logger.info(
            "ProveedorDrive: %d ROMs encontrados en folder_id='%s'.",
            len(resultados), self.folder_id,
        )
        return resultados

    def descargar(self, id: str) -> str:
        """
        Descarga el archivo de Drive al directorio de caché local.

        Implementado en Fase 4 vía CacheManager.

        La lógica real de descarga (MediaIoBaseDownload, manejo de progreso,
        limpieza de archivos parciales) está centralizada en
        `core/cache/cache_manager._descargar_drive_locked()` para evitar duplicación.

        Este método es el punto de entrada del contrato ProveedorAlmacenamiento.
        En la práctica, `routes_playback.py` llama a `CacheManager.asegurar_disponible()`
        que internamente construye el proveedor y llama a `_descargar_drive_locked()`.
        Este método directo es útil para llamadas desde código externo que tenga
        acceso al proveedor pero no al manager.

        Args:
            id: fileId del archivo en Google Drive (= `listar_archivos()[n]["id"]`).

        Returns:
            Ruta absoluta local del archivo descargado.

        Raises:
            ProveedorNoDisponibleError: Si la autenticación falla o hay error de red.
            ErrorDescargaError:         Si la descarga falla o el archivo es inaccesible.
        """
        try:
            from googleapiclient.http import MediaIoBaseDownload
        except ImportError as e:
            raise ProveedorNoDisponibleError(
                "Dependencias de Google Drive no instaladas: "
                "pip install google-api-python-client google-auth-oauthlib"
            ) from e

        import tempfile
        from pathlib import Path as _Path
        from gamehub.config.settings import CACHE_DIR

        # Obtener metadatos del archivo para determinar el nombre y tamaño.
        try:
            service = self._get_service()
            meta = service.files().get(fileId=id, fields="name,size").execute()
        except Exception as e:
            raise ProveedorNoDisponibleError(
                f"Error al obtener metadatos del archivo fileId='{id}': {e}"
            ) from e

        nombre_archivo: str = meta.get("name", f"{id}.rom")
        tamaño_total: int = int(meta.get("size", 0))

        destino_dir = _Path(CACHE_DIR)
        destino_dir.mkdir(parents=True, exist_ok=True)
        ruta_final = destino_dir / nombre_archivo
        ruta_tmp = ruta_final.with_suffix(ruta_final.suffix + ".tmp")

        _CHUNK_SIZE = 10 * 1024 * 1024  # 10 MB por chunk.

        try:
            request = service.files().get_media(fileId=id)
            with open(ruta_tmp, "wb") as fh:
                downloader = MediaIoBaseDownload(fh, request, chunksize=_CHUNK_SIZE)
                done = False
                while not done:
                    _, done = downloader.next_chunk()
        except Exception as e:
            # Limpiar archivo parcial.
            if ruta_tmp.exists():
                try:
                    ruta_tmp.unlink()
                except OSError:
                    pass
            raise ErrorDescargaError(
                f"Descarga interrumpida para fileId='{id}': {e}"
            ) from e

        try:
            ruta_tmp.rename(ruta_final)
        except OSError as e:
            raise ErrorDescargaError(f"No se pudo finalizar la descarga (rename): {e}") from e

        logger.info("Descarga directa completada: '%s' → '%s'.", nombre_archivo, ruta_final)
        return str(ruta_final)


    def esta_en_cache(self, id: str) -> bool:
        """
        Verifica si el archivo de Drive ya está descargado localmente.

        Busca en el directorio CACHE_DIR cualquier archivo cuyo nombre comience
        con `drive_{id}.` (patrón establecido para futuras descargas).

        Args:
            id: fileId del archivo en Google Drive.

        Returns:
            True si se encuentra el archivo cacheado en disco.
        """
        cache_dir = Path(CACHE_DIR)
        if not cache_dir.exists():
            return False

        # Buscar archivo con el patrón esperado para descargas de Drive.
        patron = f"drive_{id}.*"
        coincidencias = list(cache_dir.glob(patron))
        return len(coincidencias) > 0

    def eliminar_cache(self, id: str) -> None:
        """
        Elimina el archivo local cacheado de un ROM de Drive.

        Args:
            id: fileId del archivo en Google Drive.

        Operación idempotente: si el archivo no está en caché, no lanza excepción.
        """
        cache_dir = Path(CACHE_DIR)
        if not cache_dir.exists():
            return

        patron = f"drive_{id}.*"
        for archivo_cache in cache_dir.glob(patron):
            try:
                archivo_cache.unlink()
                logger.info("Cache eliminado: '%s'", archivo_cache)
            except OSError as e:
                logger.warning("No se pudo eliminar cache '%s': %s", archivo_cache, e)
