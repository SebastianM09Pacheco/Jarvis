"""
gamehub/core/scanner/proveedor_nas.py
======================================
Implementación concreta de ProveedorAlmacenamiento para NAS / recursos SMB.

Responsabilidad única:
    Escanear un recurso compartido de red (NAS, Samba, CIFS) en busca de ROMs
    y descargarlos al caché local antes de la emulación.

Configuración esperada (de proveedores_almacenamiento.configuracion_json):
    {
        "host": "192.168.1.10",
        "share": "roms",
        "usuario": "admin",
        "pass_enc": "<contraseña cifrada>",
        "dominio": ""
    }

Dependencias externas:
    - smbprotocol o impacket (evaluar en fase siguiente)

# TODO: implementar en fase siguiente.
# TODO: definir estrategia de cifrado de credenciales en configuracion_json.
"""

from gamehub.core.scanner.base import ProveedorAlmacenamiento


class ProveedorNAS(ProveedorAlmacenamiento):
    """
    Proveedor de almacenamiento basado en NAS / recurso SMB.

    Ver core/scanner/base.py para la documentación completa del contrato.
    """

    def __init__(self, configuracion: dict) -> None:
        """
        Args:
            configuracion: Dict con claves 'host', 'share', 'usuario', 'pass_enc'.
        """
        # TODO: implementar en fase siguiente.

    def listar_archivos(self) -> list[dict]:
        # TODO: implementar en fase siguiente.
        raise NotImplementedError

    def descargar(self, id: str) -> str:
        # TODO: implementar en fase siguiente.
        raise NotImplementedError

    def esta_en_cache(self, id: str) -> bool:
        # TODO: implementar en fase siguiente.
        raise NotImplementedError

    def eliminar_cache(self, id: str) -> None:
        # TODO: implementar en fase siguiente.
        raise NotImplementedError
