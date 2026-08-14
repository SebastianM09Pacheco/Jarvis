-- =============================================================================
-- GameHub — Esquema de Base de Datos SQLite
-- Versión: 0.1.0-spec  |  Fase 1 — Solo definición, sin datos de prueba.
-- Motor: SQLite 3.x
-- ORM: Ver db/models.py (SQLAlchemy 2.x)
-- =============================================================================
-- IMPORTANTE: Este archivo es la fuente de verdad del esquema.
-- Los modelos SQLAlchemy en models.py deben mantenerse sincronizados con este DDL.
-- Para migraciones incrementales, usar Alembic (configuración: # TODO Fase siguiente).
-- =============================================================================

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;   -- Write-Ahead Logging para mejor concurrencia.
PRAGMA synchronous = NORMAL; -- Balance entre seguridad y rendimiento.


-- -----------------------------------------------------------------------------
-- TABLA: consolas
-- Catálogo de consolas soportadas por GameHub.
-- Cada consola tiene asociado un core de RetroArch por defecto y las extensiones
-- de archivo que reconoce. Esta tabla puede crecer sin afectar juegos existentes.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS consolas (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre                  TEXT    NOT NULL UNIQUE,
    -- Nombre legible para el usuario (ej. "Super Nintendo Entertainment System")

    core_retroarch          TEXT,
    -- Nombre del core libretro por defecto para esta consola.
    -- Ejemplos: "snes9x_libretro", "mgba_libretro", "pcsx_rearmed_libretro"
    -- NULL si no hay un core predeterminado configurado aún.

    extensiones_soportadas  TEXT    NOT NULL DEFAULT '[]',
    -- JSON array de extensiones en minúsculas, sin punto.
    -- Ejemplo: '["sfc", "smc", "fig", "swc"]'

    icono_url               TEXT,
    -- Ruta relativa o URL al ícono de la consola (para mostrar en la UI).

    color_primario          TEXT,
    -- [Recomendación A] Color HEX primario de la identidad visual de la consola.
    -- Ejemplo: "#8B0000" para NES, "#003087" para PS1.
    -- NULL indica que se usa el tema por defecto.

    color_acento            TEXT
    -- [Recomendación A] Color de acento complementario al primario.
);


-- -----------------------------------------------------------------------------
-- TABLA: proveedores_almacenamiento
-- Fuentes de ROMs configuradas por el usuario.
-- Cada proveedor tiene un tipo (local/drive/nas) y una configuración en JSON.
-- La configuración JSON varía por tipo:
--   local: {"ruta": "/home/user/roms"}
--   drive: {"folder_id": "1Abc...", "token_path": "~/.jarvis/drive_token.json"}
--   nas:   {"host": "192.168.1.10", "share": "roms", "usuario": "...", "pass_enc": "..."}
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS proveedores_almacenamiento (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo                TEXT    NOT NULL CHECK(tipo IN ('local', 'drive', 'nas')),
    nombre              TEXT    NOT NULL,
    -- Nombre amigable definido por el usuario (ej. "Mi NAS del living").

    configuracion_json  TEXT    NOT NULL DEFAULT '{}',
    -- Configuración específica del proveedor serializada como JSON.
    -- Ver descripción de formato arriba.

    activo              INTEGER NOT NULL DEFAULT 1 CHECK(activo IN (0, 1)),
    -- 1 = incluir en el próximo escaneo; 0 = ignorar.

    ultimo_scan         TEXT
    -- Timestamp ISO 8601 del último escaneo exitoso. NULL si nunca se escaneó.
);


-- -----------------------------------------------------------------------------
-- TABLA: juegos
-- Biblioteca central de juegos detectados por el escáner.
-- Un juego puede estar en caché o no; ver tabla cache_estado.
-- Los metadatos (descripción, portada, año) son opcionales y se enriquecen
-- asincrónicamente por metadata_provider.py.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS juegos (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre                  TEXT    NOT NULL,
    consola_id              INTEGER REFERENCES consolas(id) ON DELETE SET NULL,
    año                     INTEGER,
    genero                  TEXT,
    descripcion             TEXT,
    portada_url             TEXT,
    -- URL o ruta local de la imagen de carátula (portrait, ~300x400px).

    fondo_url               TEXT,
    -- URL o ruta local de la imagen de fondo (landscape, ~1280x720px).

    ruta_rom                TEXT,
    -- Ruta absoluta local al archivo ROM.
    -- NULL si el ROM no está en caché y aún no se ha descargado.

    proveedor_id            INTEGER REFERENCES proveedores_almacenamiento(id) ON DELETE SET NULL,
    id_externo              TEXT,
    -- Identificador del archivo en el sistema del proveedor.
    -- Para Drive: el fileId de Google Drive.
    -- Para NAS: la ruta relativa dentro del share.
    -- Para local: la ruta absoluta (puede coincidir con ruta_rom).

    tiempo_jugado_segundos  INTEGER NOT NULL DEFAULT 0,
    veces_iniciado          INTEGER NOT NULL DEFAULT 0,
    ultima_vez_abierto      TEXT,
    -- Timestamp ISO 8601 de la última sesión. NULL si nunca se jugó.

    favorito                INTEGER NOT NULL DEFAULT 0 CHECK(favorito IN (0, 1)),
    fecha_agregado          TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- Índices de búsqueda frecuente:
CREATE INDEX IF NOT EXISTS idx_juegos_nombre      ON juegos(nombre);
CREATE INDEX IF NOT EXISTS idx_juegos_consola     ON juegos(consola_id);
CREATE INDEX IF NOT EXISTS idx_juegos_favorito    ON juegos(favorito);
CREATE INDEX IF NOT EXISTS idx_juegos_ultima_vez  ON juegos(ultima_vez_abierto DESC);


-- -----------------------------------------------------------------------------
-- TABLA: cache_estado
-- Registra si un juego tiene su ROM descargado localmente y metadatos del archivo.
-- Relación 1:1 con juegos (un registro por juego).
-- Esta tabla es la fuente de verdad para el CacheManager.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cache_estado (
    juego_id        INTEGER PRIMARY KEY REFERENCES juegos(id) ON DELETE CASCADE,
    descargado      INTEGER NOT NULL DEFAULT 0 CHECK(descargado IN (0, 1)),
    fecha_descarga  TEXT,
    -- Timestamp ISO 8601 de cuando se descargó. NULL si no está descargado.

    tamaño_bytes    INTEGER,
    -- Tamaño del archivo local. NULL si no está descargado.

    ultimo_acceso   TEXT,
    -- Timestamp ISO 8601 del último acceso al archivo local.
    -- Usado por la política LRU para decidir qué eliminar primero.

    hash_md5        TEXT
    -- Hash MD5 del archivo para verificación de integridad.
    -- NULL si no se calculó (cálculo es opcional para no bloquear la descarga).
);


-- -----------------------------------------------------------------------------
-- TABLA: configuracion
-- Par clave-valor para configuración persistente de la aplicación.
-- Los valores se almacenan como strings; la conversión de tipo es responsabilidad
-- de la capa de aplicación (settings.py).
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS configuracion (
    clave       TEXT PRIMARY KEY,
    valor       TEXT NOT NULL,
    descripcion TEXT
    -- Descripción legible para mostrar en la UI de configuración.
);

-- Valores por defecto de configuración:
INSERT OR IGNORE INTO configuracion (clave, valor, descripcion) VALUES
    ('cache_max_gb',            '10',       'Espacio máximo en GB reservado para caché de ROMs.'),
    ('cache_max_juegos',        '20',       'Número máximo de ROMs en caché simultáneamente.'),
    ('cache_politica',          'lru',      'Política de retención: lru (menos reciente) o lfu (menos frecuente).'),
    ('cache_proteger_favoritos','true',     'Si es true, los favoritos están exentos de la limpieza automática.'),
    ('retroarch_path',          '',         'Ruta absoluta al ejecutable de RetroArch.'),
    ('metadata_proveedor',      'igdb',     'Proveedor de metadatos: igdb, thegamesdb o screenscraper.');


-- -----------------------------------------------------------------------------
-- TABLA: colecciones
-- Agrupaciones personalizadas de juegos creadas por el usuario.
-- Ejemplo: "RPGs que quiero terminar", "Clásicos de SNES".
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS colecciones (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre          TEXT    NOT NULL UNIQUE,
    descripcion     TEXT,
    fecha_creacion  TEXT    NOT NULL DEFAULT (datetime('now'))
);


-- -----------------------------------------------------------------------------
-- TABLA: colecciones_juegos
-- Tabla de unión N:M entre colecciones y juegos.
-- El campo 'orden' permite al usuario reordenar los juegos dentro de una colección.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS colecciones_juegos (
    coleccion_id    INTEGER NOT NULL REFERENCES colecciones(id) ON DELETE CASCADE,
    juego_id        INTEGER NOT NULL REFERENCES juegos(id) ON DELETE CASCADE,
    orden           INTEGER NOT NULL DEFAULT 0,
    -- Posición del juego en la colección (0-indexed). Menor valor = primero.

    PRIMARY KEY (coleccion_id, juego_id)
);

CREATE INDEX IF NOT EXISTS idx_colecciones_juegos_orden ON colecciones_juegos(coleccion_id, orden);


-- =============================================================================
-- [Recomendación B] TABLA: sesiones_juego
-- Registro individual de cada sesión de juego.
-- Permite estadísticas detalladas: historial de actividad, sesión más larga, etc.
-- Esta tabla es OPCIONAL en Fase 1; se incluye el DDL como referencia.
-- =============================================================================
-- CREATE TABLE IF NOT EXISTS sesiones_juego (
--     id              INTEGER PRIMARY KEY AUTOINCREMENT,
--     juego_id        INTEGER NOT NULL REFERENCES juegos(id) ON DELETE CASCADE,
--     inicio          TEXT    NOT NULL,   -- Timestamp ISO 8601 de inicio de sesión.
--     fin             TEXT,               -- Timestamp ISO 8601 de fin. NULL si sigue activa.
--     duracion_seg    INTEGER,            -- Calculado: fin - inicio en segundos.
--     motor_usado     TEXT                -- Nombre del motor empleado (ej. "retroarch").
-- );


-- =============================================================================
-- FIN DEL ESQUEMA
-- Próxima acción: configurar Alembic para migraciones incrementales (Fase siguiente).
-- =============================================================================
