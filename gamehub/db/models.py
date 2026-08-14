"""
gamehub/db/models.py
====================
Modelos SQLAlchemy 2.x para GameHub.

Responsabilidad única: definir la estructura de persistencia de datos.
Este módulo NO contiene lógica de negocio, consultas complejas ni reglas de validación.
Toda la lógica de acceso a datos debe vivir en los módulos de core/ o en los routers de api/.

Sincronización: mantener este archivo coherente con db/schema.sql.
Migraciones: # TODO: configurar Alembic en fase siguiente.

Dependencias:
    pip install sqlalchemy
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

# pyrefly: ignore [missing-import]
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
# pyrefly: ignore [missing-import]
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# ---------------------------------------------------------------------------
# Base declarativa — todas las tablas heredan de aquí.
# ---------------------------------------------------------------------------

class Base(DeclarativeBase):
    """Clase base de la que heredan todos los modelos de GameHub."""
    pass


# ---------------------------------------------------------------------------
# Modelo: Consola
# ---------------------------------------------------------------------------

class Consola(Base):
    """
    Catálogo de consolas soportadas por GameHub.

    Tabla: consolas
    Relaciones:
        - juegos (one-to-many): Una consola tiene muchos juegos.

    Notas:
        - extensiones_soportadas se almacena como JSON string; la deserialización
          es responsabilidad de la capa de servicio.
        - color_primario y color_acento son opcionales (Recomendación A del doc).
    """

    __tablename__ = "consolas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    core_retroarch: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    extensiones_soportadas: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    icono_url: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    color_primario: Mapped[Optional[str]] = mapped_column(String(7), nullable=True)
    color_acento: Mapped[Optional[str]] = mapped_column(String(7), nullable=True)

    # Relaciones
    juegos: Mapped[list["Juego"]] = relationship(
        "Juego",
        back_populates="consola",
        lazy="select",
    )

    def __repr__(self) -> str:
        return f"<Consola id={self.id} nombre={self.nombre!r}>"


# ---------------------------------------------------------------------------
# Modelo: ProveedorAlmacenamiento
# ---------------------------------------------------------------------------

class ProveedorAlmacenamiento(Base):
    """
    Fuentes de ROMs configuradas por el usuario.

    Tabla: proveedores_almacenamiento
    Relaciones:
        - juegos (one-to-many): Un proveedor puede tener muchos juegos asociados.

    Notas:
        - configuracion_json almacena un dict serializado. La estructura exacta
          depende del tipo de proveedor (ver core/scanner/ para cada implementación).
        - Las credenciales sensibles (contraseñas, tokens) deben ser almacenadas
          cifradas o como referencia a un archivo externo, nunca en texto plano.
          # TODO: definir estrategia de cifrado en fase siguiente.
    """

    __tablename__ = "proveedores_almacenamiento"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tipo: Mapped[str] = mapped_column(String, nullable=False)
    nombre: Mapped[str] = mapped_column(String, nullable=False)
    configuracion_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    ultimo_scan: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    __table_args__ = (
        CheckConstraint("tipo IN ('local', 'drive', 'nas')", name="ck_proveedor_tipo"),
    )

    # Relaciones
    juegos: Mapped[list["Juego"]] = relationship(
        "Juego",
        back_populates="proveedor",
        lazy="select",
    )

    def __repr__(self) -> str:
        return f"<ProveedorAlmacenamiento id={self.id} tipo={self.tipo!r} nombre={self.nombre!r}>"


# ---------------------------------------------------------------------------
# Modelo: Juego
# ---------------------------------------------------------------------------

class Juego(Base):
    """
    Biblioteca central de juegos detectados por el escáner.

    Tabla: juegos
    Relaciones:
        - consola (many-to-one): El juego pertenece a una consola.
        - proveedor (many-to-one): El juego proviene de un proveedor de almacenamiento.
        - cache_estado (one-to-one): Estado de caché del ROM de este juego.
        - colecciones (many-to-many): El juego puede pertenecer a muchas colecciones.

    Notas:
        - ruta_rom puede ser NULL si el ROM no está en caché local.
        - El campo id_externo es el identificador en el sistema del proveedor
          (ej. fileId de Google Drive, ruta relativa en NAS).
        - tiempo_jugado_segundos y veces_iniciado son contadores acumulativos.
          Para historial por sesión, ver Recomendación B en ARQUITECTURA.md.
    """

    __tablename__ = "juegos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String, nullable=False)
    consola_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("consolas.id", ondelete="SET NULL"), nullable=True
    )
    año: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    genero: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    descripcion: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    portada_url: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    fondo_url: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    ruta_rom: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    proveedor_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("proveedores_almacenamiento.id", ondelete="SET NULL"), nullable=True
    )
    id_externo: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    tiempo_jugado_segundos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    veces_iniciado: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ultima_vez_abierto: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    favorito: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fecha_agregado: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=func.now()
    )

    __table_args__ = (
        Index("idx_juegos_nombre", "nombre"),
        Index("idx_juegos_consola", "consola_id"),
        Index("idx_juegos_favorito", "favorito"),
        Index("idx_juegos_ultima_vez", "ultima_vez_abierto"),
    )

    # Relaciones
    consola: Mapped[Optional["Consola"]] = relationship(
        "Consola",
        back_populates="juegos",
        lazy="select",
    )
    proveedor: Mapped[Optional["ProveedorAlmacenamiento"]] = relationship(
        "ProveedorAlmacenamiento",
        back_populates="juegos",
        lazy="select",
    )
    cache_estado: Mapped[Optional["CacheEstado"]] = relationship(
        "CacheEstado",
        back_populates="juego",
        uselist=False,
        cascade="all, delete-orphan",
        lazy="select",
    )
    colecciones_juegos: Mapped[list["ColeccionJuego"]] = relationship(
        "ColeccionJuego",
        back_populates="juego",
        cascade="all, delete-orphan",
        lazy="select",
    )

    def __repr__(self) -> str:
        return f"<Juego id={self.id} nombre={self.nombre!r}>"


# ---------------------------------------------------------------------------
# Modelo: CacheEstado
# ---------------------------------------------------------------------------

class CacheEstado(Base):
    """
    Estado de caché de un ROM individual.

    Tabla: cache_estado
    Relaciones:
        - juego (one-to-one): El estado de caché pertenece a un juego.

    Responsabilidad: Es la fuente de verdad para el CacheManager.
    El CacheManager lee y escribe esta tabla para decidir qué ROMs descargar
    o eliminar según la política configurada.

    Notas:
        - ultimo_acceso se actualiza cada vez que el ROM se abre.
        - hash_md5 es opcional; su cálculo no debe bloquear el lanzamiento del juego.
    """

    __tablename__ = "cache_estado"

    juego_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("juegos.id", ondelete="CASCADE"), primary_key=True
    )
    descargado: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fecha_descarga: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    tamaño_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    ultimo_acceso: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    hash_md5: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    # Relaciones
    juego: Mapped["Juego"] = relationship(
        "Juego",
        back_populates="cache_estado",
    )

    def __repr__(self) -> str:
        return f"<CacheEstado juego_id={self.juego_id} descargado={self.descargado}>"


# ---------------------------------------------------------------------------
# Modelo: Configuracion
# ---------------------------------------------------------------------------

class Configuracion(Base):
    """
    Par clave-valor para configuración persistente de la aplicación.

    Tabla: configuracion
    Notas:
        - Los valores se almacenan como strings.
        - La conversión de tipo (str → int/bool/float) es responsabilidad
          de config/settings.py, que actúa como capa de tipado sobre esta tabla.
        - Las claves predefinidas y sus valores por defecto están en db/schema.sql.
    """

    __tablename__ = "configuracion"

    clave: Mapped[str] = mapped_column(String, primary_key=True)
    valor: Mapped[str] = mapped_column(Text, nullable=False)
    descripcion: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return f"<Configuracion clave={self.clave!r} valor={self.valor!r}>"


# ---------------------------------------------------------------------------
# Modelo: Coleccion
# ---------------------------------------------------------------------------

class Coleccion(Base):
    """
    Agrupación personalizada de juegos creada por el usuario.

    Tabla: colecciones
    Relaciones:
        - colecciones_juegos (one-to-many): Una colección contiene muchos juegos (vía tabla de unión).

    Notas:
        - Los nombres de colecciones son únicos por usuario.
        - El orden de los juegos dentro de la colección se gestiona en ColeccionJuego.orden.
    """

    __tablename__ = "colecciones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    descripcion: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    fecha_creacion: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=func.now())

    # Relaciones
    colecciones_juegos: Mapped[list["ColeccionJuego"]] = relationship(
        "ColeccionJuego",
        back_populates="coleccion",
        cascade="all, delete-orphan",
        order_by="ColeccionJuego.orden",
        lazy="select",
    )

    def __repr__(self) -> str:
        return f"<Coleccion id={self.id} nombre={self.nombre!r}>"


# ---------------------------------------------------------------------------
# Modelo: ColeccionJuego (tabla de unión N:M)
# ---------------------------------------------------------------------------

class ColeccionJuego(Base):
    """
    Tabla de unión entre Coleccion y Juego.

    Tabla: colecciones_juegos
    Permite que un juego pertenezca a múltiples colecciones y que cada
    aparición en una colección tenga un orden personalizable.

    Relaciones:
        - coleccion (many-to-one): La colección a la que pertenece esta entrada.
        - juego (many-to-one): El juego referenciado por esta entrada.
    """

    __tablename__ = "colecciones_juegos"

    coleccion_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("colecciones.id", ondelete="CASCADE"), primary_key=True
    )
    juego_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("juegos.id", ondelete="CASCADE"), primary_key=True
    )
    orden: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        Index("idx_colecciones_juegos_orden", "coleccion_id", "orden"),
    )

    # Relaciones
    coleccion: Mapped["Coleccion"] = relationship(
        "Coleccion",
        back_populates="colecciones_juegos",
    )
    juego: Mapped["Juego"] = relationship(
        "Juego",
        back_populates="colecciones_juegos",
    )

    def __repr__(self) -> str:
        return f"<ColeccionJuego coleccion_id={self.coleccion_id} juego_id={self.juego_id}>"
