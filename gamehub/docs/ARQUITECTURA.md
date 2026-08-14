# GameHub — Documento de Arquitectura Técnica (Fase 1)

> **Estado:** Especificación aprobada — sin implementación.  
> **Versión:** 0.1.0-spec  
> **Fecha:** 2026-08-01  
> **Autor:** Definido por el usuario; documentado por Antigravity.

---

## 1. Resumen Ejecutivo

GameHub es un **centro de emulación con identidad propia** que vive como módulo independiente dentro del ecosistema Jarvis. A diferencia de lanzar directamente RetroArch (o cualquier otro emulador), GameHub expone una interfaz unificada —visual y programática— que convierte la experiencia de jugar un ROM en algo equivalente a usar una plataforma de streaming: el usuario busca, selecciona y juega; el motor de emulación queda completamente oculto.

### Filosofía central

| Concepto | Descripción |
|---|---|
| **Comando directo** | El usuario lanza GameHub desde Jarvis con una instrucción natural (`"juega Mario"`, `"abre mi biblioteca"`). No toca configuraciones de emuladores. |
| **Interfaz completa** | GameHub presenta una UI cinematográfica (carrusel, carátulas, metadatos) servida por el propio proceso FastAPI, sin depender de interfaces de terceros. |
| **Motor intercambiable** | RetroArch es el motor inicial, pero cualquier emulador (mGBA, PCSX2, Dolphin, PPSSPP, DuckStation) puede añadirse implementando una interfaz abstracta. El resto del sistema no cambia. |
| **Almacenamiento desacoplado** | Los ROMs pueden venir de una carpeta local, Google Drive (con la misma autenticación OAuth2 que ya usa Jarvis), un NAS o cualquier proveedor que implemente la interfaz `ProveedorAlmacenamiento`. |
| **Caché inteligente** | GameHub descarga ROMs bajo demanda y gestiona el espacio en disco automáticamente, priorizando favoritos y títulos recientes. |

---

## 2. Principios de Arquitectura

GameHub aplica los cinco principios SOLID de forma deliberada. A continuación se mapea cada principio a una decisión concreta de diseño:

### S — Single Responsibility Principle (Responsabilidad Única)

Cada módulo tiene **una sola razón para cambiar**:

| Módulo | Responsabilidad única |
|---|---|
| `api/routes_biblioteca.py` | Exponer endpoints de búsqueda y listado de juegos. Si cambia el contrato de la API, solo este archivo se toca. |
| `core/cache/cache_manager.py` | Gestionar el ciclo de vida del caché local. Si cambia la política de retención, solo este archivo se toca. |
| `core/metadata/metadata_provider.py` | Obtener metadatos externos (carátulas, año, género). Si cambia el proveedor (IGDB → MobyGames), solo este archivo se toca. |
| `db/models.py` | Definir el esquema de persistencia. Si la DB migra de SQLite a PostgreSQL, solo los modelos y la cadena de conexión cambian. |

### O — Open/Closed Principle (Abierto/Cerrado)

El sistema está **abierto para extensión, cerrado para modificación**:

- Para añadir un nuevo emulador (e.g. Dolphin), se crea `core/engines/engine_dolphin.py` que implementa `MotorEmulacion`. **Ningún archivo existente se modifica.**
- Para añadir un nuevo proveedor de ROMs (e.g. OneDrive), se crea `core/scanner/proveedor_onedrive.py` que implementa `ProveedorAlmacenamiento`. **Ningún archivo existente se modifica.**
- Los routers de FastAPI descubren dinámicamente los proveedores y motores registrados.

### L — Liskov Substitution Principle (Sustitución de Liskov)

Cualquier implementación concreta de `MotorEmulacion` o `ProveedorAlmacenamiento` debe ser **sustituible** por otra sin que el código consumidor lo note:

- `engine_retroarch.py` y (futuro) `engine_dolphin.py` implementan exactamente la misma interfaz. `cache_manager.py` llama a `motor.iniciar_juego(ruta, hint)` sin saber cuál motor está activo.
- `proveedor_local.py` y `proveedor_drive.py` implementan exactamente `listar_archivos()`, `descargar(id)`, etc. El escáner de biblioteca no sabe de dónde vienen los archivos.

### I — Interface Segregation Principle (Segregación de Interfaz)

Las interfaces son **mínimas y enfocadas**. No existe una única clase "Emulador" con 20 métodos:

- `MotorEmulacion`: 4 métodos (iniciar, detener, estado, soporte).
- `ProveedorAlmacenamiento`: 4 métodos (listar, descargar, cache, eliminar).
- Los metadatos se obtienen por un proveedor separado; los motores no necesitan saber de metadatos.

### D — Dependency Inversion Principle (Inversión de Dependencias)

Los módulos de alto nivel (`api/`, `core/cache/`) dependen de **abstracciones**, no de implementaciones concretas:

- `cache_manager.py` recibe un `ProveedorAlmacenamiento` por inyección de dependencia. No hace `import proveedor_drive`.
- `routes_playback.py` recibe un `MotorEmulacion` activo. No hace `import engine_retroarch`.
- La configuración del motor y proveedor activos se inyecta desde `config/settings.py` al iniciar FastAPI.

---

## 3. Diagrama de Capas

```
┌─────────────────────────────────────────────────────────────────┐
│  JARVIS (jarvis.py — proceso separado, ~5.400 líneas, Tkinter)  │
│                                                                   │
│   jarvis.py  ──────────────►  integration/jarvis_bridge.py      │
│                              (llamadas HTTP locales a FastAPI)   │
└───────────────────────────────────────┬─────────────────────────┘
                                        │ HTTP / WebSocket (localhost)
                                        ▼
┌─────────────────────────────────────────────────────────────────┐
│  FRONTEND (pywebview — ventana nativa del SO)                   │
│                                                                   │
│   index.html + CSS (Tailwind CDN) + JS mínimo                   │
│   WebSocket ◄──► FastAPI /ws/estado                             │
└───────────────────────────────────────┬─────────────────────────┘
                                        │ sirve archivos estáticos
                                        ▼
┌─────────────────────────────────────────────────────────────────┐
│  API LAYER  —  FastAPI (api/)                                   │
│                                                                   │
│  ┌────────────────┐  ┌─────────────────┐  ┌──────────────────┐  │
│  │routes_biblioteca│  │  routes_juego   │  │routes_playback   │  │
│  │  GET /juegos   │  │ GET /juego/{id} │  │POST /jugar/{id}  │  │
│  │  GET /buscar   │  │POST /favorito   │  │POST /detener     │  │
│  └────────────────┘  └─────────────────┘  │ WS  /ws/estado   │  │
│  ┌──────────────────────────────────────┐  └──────────────────┘  │
│  │           routes_config             │                         │
│  │  GET/POST /config                   │                         │
│  └──────────────────────────────────────┘                        │
└───────────────────────────────────────┬─────────────────────────┘
                                        │
                                        ▼
┌─────────────────────────────────────────────────────────────────┐
│  CORE LAYER  (core/)                                            │
│                                                                   │
│  ┌──────────────┐  ┌──────────────┐  ┌────────────────────────┐ │
│  │   scanner/   │  │   engines/   │  │       cache/           │ │
│  │  ProveedorABC│  │ MotorEmulABC │  │   CacheManager         │ │
│  │  - local     │  │ - retroarch  │  │   (descarga, libera)   │ │
│  │  - drive     │  │ - (futuro)   │  └────────────────────────┘ │
│  │  - nas       │  └──────────────┘  ┌────────────────────────┐ │
│  └──────────────┘                    │      metadata/         │ │
│                                      │  MetadataProvider      │ │
│                                      │  (carátulas, géneros)  │ │
│                                      └────────────────────────┘ │
└──────────────────────┬──────────────────────────────────────────┘
                       │
          ┌────────────┴────────────┐
          ▼                         ▼
┌──────────────────┐    ┌────────────────────────────────────────┐
│  DB LAYER        │    │  PROVEEDORES EXTERNOS                  │
│  (db/)           │    │                                        │
│  SQLite          │    │  • Carpeta local (filesystem)          │
│  SQLAlchemy ORM  │    │  • Google Drive (OAuth2 de Jarvis)     │
│  models.py       │    │  • NAS / SMB                           │
│  schema.sql      │    │  • # TODO: más en fases siguientes     │
└──────────────────┘    └────────────────────────────────────────┘
```

---

## 4. Contrato de la Interfaz `MotorEmulacion`

> **Archivo:** `core/engines/base.py`  
> **Tipo:** Clase Abstracta (ABC de Python)

```python
class MotorEmulacion(ABC):

    @abstractmethod
    def iniciar_juego(self, rom_path: str, core_hint: str | None = None) -> None:
        """
        Lanza el juego especificado usando el motor de emulación concreto.

        Args:
            rom_path:   Ruta absoluta al archivo ROM en el sistema de archivos local.
                        El motor asume que el archivo ya está descargado y disponible.
            core_hint:  Identificador opcional del core/plugin preferido (ej. "snes9x_libretro").
                        Si es None, el motor debe elegir el core por defecto para la extensión.

        Raises:
            MotorNoDisponibleError: Si el ejecutable del motor no está instalado o es inaccesible.
            ROMNoSoportadaError:    Si la extensión del archivo no es compatible con este motor.
            EmulacionEnProgresoError: Si ya hay un juego corriendo en esta instancia.
        """

    @abstractmethod
    def detener(self) -> None:
        """
        Detiene la sesión de emulación activa de forma ordenada.

        Si no hay ninguna sesión activa, no lanza excepción (operación idempotente).
        Debe garantizar que el proceso del emulador finaliza antes de retornar.
        """

    @abstractmethod
    def esta_corriendo(self) -> bool:
        """
        Informa si hay actualmente una sesión de emulación en progreso.

        Returns:
            True si el proceso del emulador está activo; False en caso contrario.
        """

    @abstractmethod
    def motor_soportado(self, extension: str) -> bool:
        """
        Indica si este motor puede emular ROMs con la extensión dada.

        Args:
            extension: Extensión del archivo sin punto, en minúsculas (ej. "sfc", "gb", "iso").

        Returns:
            True si el motor tiene soporte nativo o vía core para esa extensión; False si no.
        """
```

---

## 5. Contrato de la Interfaz `ProveedorAlmacenamiento`

> **Archivo:** `core/scanner/base.py`  
> **Tipo:** Clase Abstracta (ABC de Python)

```python
class ProveedorAlmacenamiento(ABC):

    @abstractmethod
    def listar_archivos(self) -> list[dict]:
        """
        Devuelve la lista de ROMs disponibles en este proveedor.

        Returns:
            Lista de diccionarios con al menos las claves:
              - "id":         Identificador único del archivo en este proveedor.
              - "nombre":     Nombre del archivo (ej. "Super Mario World.sfc").
              - "extension":  Extensión en minúsculas sin punto (ej. "sfc").
              - "tamaño":     Tamaño en bytes (int), o None si desconocido.
              - "consola":    Nombre de la consola inferida o None.

        Raises:
            ProveedorNoDisponibleError: Si el proveedor no es accesible (sin red, sin montaje, etc.).
        """

    @abstractmethod
    def descargar(self, id: str) -> str:
        """
        Descarga (o copia) el archivo identificado por `id` al directorio de caché local.

        Args:
            id: Identificador único del archivo, tal como lo devuelve `listar_archivos()`.

        Returns:
            Ruta absoluta local al archivo ya disponible en disco.

        Raises:
            ArchivoNoEncontradoError: Si el `id` no existe en el proveedor.
            ErrorDescargaError:       Si la transferencia falla por cualquier motivo.
        """

    @abstractmethod
    def esta_en_cache(self, id: str) -> bool:
        """
        Consulta si el archivo ya existe en el caché local y no necesita descargarse.

        Args:
            id: Identificador único del archivo.

        Returns:
            True si el archivo local está presente y es válido (no corrompido); False si no.
        """

    @abstractmethod
    def eliminar_cache(self, id: str) -> None:
        """
        Elimina el archivo local del caché para liberar espacio en disco.

        Args:
            id: Identificador único del archivo.

        Si el archivo no estaba en caché, la operación es idempotente (no lanza excepción).
        No elimina el archivo del proveedor remoto; solo borra la copia local.
        """
```

---

## 6. Esquema de Base de Datos

> Los modelos SQLAlchemy completos están en `db/models.py`.  
> El DDL equivalente está en `db/schema.sql`.

### Tabla: `consolas`

| Columna | Tipo | Descripción |
|---|---|---|
| `id` | INTEGER PK | Identificador interno. |
| `nombre` | TEXT UNIQUE NOT NULL | Nombre amigable (ej. "Super Nintendo"). |
| `core_retroarch` | TEXT | Nombre del core libretro por defecto (ej. "snes9x_libretro"). |
| `extensiones_soportadas` | TEXT | JSON array de extensiones (ej. `["sfc","smc","fig"]`). |
| `icono_url` | TEXT | URL o ruta local del ícono de la consola. |

### Tabla: `juegos`

| Columna | Tipo | Descripción |
|---|---|---|
| `id` | INTEGER PK | Identificador interno. |
| `nombre` | TEXT NOT NULL | Nombre del juego. |
| `consola_id` | INTEGER FK → consolas | Consola a la que pertenece. |
| `año` | INTEGER | Año de lanzamiento. |
| `genero` | TEXT | Género principal (ej. "RPG", "Plataformas"). |
| `descripcion` | TEXT | Descripción del juego (obtenida de metadata). |
| `portada_url` | TEXT | URL o ruta local de la imagen de carátula (portrait). |
| `fondo_url` | TEXT | URL o ruta local de la imagen de fondo (landscape). |
| `ruta_rom` | TEXT | Ruta local al archivo ROM (puede ser NULL si no está en caché). |
| `proveedor_id` | INTEGER FK → proveedores_almacenamiento | Proveedor de origen del ROM. |
| `id_externo` | TEXT | ID del archivo en el proveedor (para descarga bajo demanda). |
| `tiempo_jugado_segundos` | INTEGER DEFAULT 0 | Acumulado de tiempo de sesiones. |
| `veces_iniciado` | INTEGER DEFAULT 0 | Contador de veces que se lanzó el juego. |
| `ultima_vez_abierto` | DATETIME | Timestamp de la última sesión. |
| `favorito` | BOOLEAN DEFAULT FALSE | Marcado como favorito por el usuario. |
| `fecha_agregado` | DATETIME DEFAULT NOW | Cuando fue escaneado/agregado a la biblioteca. |

### Tabla: `proveedores_almacenamiento`

| Columna | Tipo | Descripción |
|---|---|---|
| `id` | INTEGER PK | Identificador interno. |
| `tipo` | TEXT NOT NULL | Tipo de proveedor: `"local"`, `"drive"`, `"nas"`. |
| `nombre` | TEXT | Nombre amigable dado por el usuario (ej. "Mi NAS de casa"). |
| `configuracion_json` | TEXT | JSON con parámetros específicos del proveedor (rutas, credenciales, host). |
| `activo` | BOOLEAN DEFAULT TRUE | Si el proveedor debe incluirse en el escaneo. |
| `ultimo_scan` | DATETIME | Última vez que se escaneó exitosamente. |

### Tabla: `cache_estado`

| Columna | Tipo | Descripción |
|---|---|---|
| `juego_id` | INTEGER PK FK → juegos | Referencia al juego. |
| `descargado` | BOOLEAN DEFAULT FALSE | Si el archivo ROM está disponible localmente. |
| `fecha_descarga` | DATETIME | Cuándo se descargó la copia local. |
| `tamaño_bytes` | INTEGER | Tamaño del archivo en disco. |
| `ultimo_acceso` | DATETIME | Última vez que se abrió desde caché (para política LRU). |
| `hash_md5` | TEXT | Hash MD5 para verificación de integridad (opcional). |

### Tabla: `configuracion`

| Columna | Tipo | Descripción |
|---|---|---|
| `clave` | TEXT PK | Nombre del parámetro (ej. `"cache_max_gb"`). |
| `valor` | TEXT | Valor serializado como string. |
| `descripcion` | TEXT | Descripción legible para UI de configuración. |

**Entradas predefinidas:**

| clave | valor por defecto | descripción |
|---|---|---|
| `cache_max_gb` | `"10"` | Espacio máximo reservado para caché de ROMs. |
| `cache_max_juegos` | `"20"` | Número máximo de juegos en caché simultáneamente. |
| `cache_politica` | `"lru"` | Política de retención: `lru` (menos reciente), `lfu` (menos frecuente). |
| `cache_proteger_favoritos` | `"true"` | Si los favoritos están exentos de la limpieza automática. |
| `retroarch_path` | `""` | Ruta al ejecutable de RetroArch. |
| `metadata_proveedor` | `"igdb"` | Proveedor de metadatos: `igdb`, `thegamesdb`, `screenscraper`. |

### Tabla: `colecciones`

| Columna | Tipo | Descripción |
|---|---|---|
| `id` | INTEGER PK | Identificador interno. |
| `nombre` | TEXT UNIQUE NOT NULL | Nombre de la colección (ej. "RPGs favoritos"). |
| `descripcion` | TEXT | Descripción opcional. |
| `fecha_creacion` | DATETIME DEFAULT NOW | Cuándo fue creada. |

### Tabla: `colecciones_juegos` (tabla de unión)

| Columna | Tipo | Descripción |
|---|---|---|
| `coleccion_id` | INTEGER FK → colecciones | Referencia a la colección. |
| `juego_id` | INTEGER FK → juegos | Referencia al juego. |
| `orden` | INTEGER | Posición del juego dentro de la colección (para reordenar). |
| PRIMARY KEY | `(coleccion_id, juego_id)` | Clave compuesta para evitar duplicados. |

---

## 7. Política de Caché Inteligente

### Objetivo

Mantener en disco local solo los ROMs que el usuario tiene mayor probabilidad de jugar, dentro de un límite de espacio configurable (`cache_max_gb`).

### Reglas de retención (por orden de prioridad)

1. **Protección de favoritos:** Si `configuracion.cache_proteger_favoritos = true`, los juegos marcados como favorito nunca son eliminados automáticamente del caché, incluso si el espacio está al límite.

2. **Protección por frecuencia:** Los N juegos más jugados (por `veces_iniciado`) tienen protección secundaria. Si hay espacio suficiente para mantenerlos junto a los favoritos, se conservan.

3. **Limpieza por antigüedad de acceso (LRU):** Cuando el caché supera `cache_max_gb` o `cache_max_juegos`, se identifican los juegos con `cache_estado.ultimo_acceso` más antiguo y se eliminan primero, siempre respetando las reglas 1 y 2.

4. **Limpieza por frecuencia (LFU) — alternativa:** Si `cache_politica = "lfu"`, en lugar de basarse en `ultimo_acceso`, se ordenan los candidatos por `veces_iniciado` ascendente y se eliminan los de menor uso.

### Ciclo de decisión al lanzar un juego

```
Usuario selecciona juego
        │
        ▼
¿ROM disponible en caché local?
 ├─ SÍ → Lanzar directamente
 └─ NO → ¿Hay espacio disponible?
              ├─ SÍ → Descargar desde proveedor → Lanzar
              └─ NO → Aplicar política de liberación
                           │
                           ▼
                    Liberar ROMs candidatos (LRU/LFU)
                           │
                           ▼
                    ¿Liberación exitosa?
                     ├─ SÍ → Descargar → Lanzar
                     └─ NO → Notificar al usuario (no hay espacio suficiente)
```

### Progreso en tiempo real

El proceso de descarga emitirá eventos vía WebSocket (`/ws/estado`) con la estructura:

```json
{
  "evento": "descarga_progreso",
  "juego_id": 42,
  "porcentaje": 67,
  "bytes_descargados": 10485760,
  "bytes_totales": 15728640
}
```

---

## 8. API Expuesta a Jarvis (`integration/jarvis_bridge.py`)

Este módulo es el punto de entrada para que `jarvis.py` interactúe con GameHub sin conocer los detalles de FastAPI o la DB. Todas las funciones realizan llamadas HTTP al servidor FastAPI local.

```python
def abrir_juego(nombre_o_id: str | int) -> dict:
    """
    Busca el juego por nombre (fuzzy) o ID y lanza la emulación.

    Args:
        nombre_o_id: Nombre del juego (string, búsqueda difusa) o ID entero exacto.

    Returns:
        dict con: {"ok": bool, "juego_id": int, "mensaje": str}

    Ejemplo de uso desde jarvis.py:
        resultado = abrir_juego("Super Mario World")
    """

def buscar_juego(query: str) -> list[dict]:
    """
    Busca juegos en la biblioteca por nombre, género o consola.

    Args:
        query: Texto libre de búsqueda.

    Returns:
        Lista de dicts con campos resumidos: id, nombre, consola, portada_url.
    """

def listar_favoritos() -> list[dict]:
    """
    Devuelve todos los juegos marcados como favorito.

    Returns:
        Lista de dicts con: id, nombre, consola, portada_url, tiempo_jugado_segundos.
    """

def listar_recientes(limite: int = 10) -> list[dict]:
    """
    Devuelve los juegos abiertos recientemente, ordenados por `ultima_vez_abierto` DESC.

    Args:
        limite: Número máximo de resultados. Por defecto 10.

    Returns:
        Lista de dicts con: id, nombre, consola, portada_url, ultima_vez_abierto.
    """

def consultar_tiempo_jugado(juego_id: int) -> dict:
    """
    Devuelve estadísticas de tiempo para un juego específico.

    Args:
        juego_id: ID entero del juego en la DB.

    Returns:
        dict con: {"juego_id": int, "tiempo_segundos": int, "veces_iniciado": int,
                   "ultima_sesion": str (ISO 8601)}
    """

def obtener_info_juego(juego_id: int) -> dict:
    """
    Devuelve el perfil completo de un juego: metadatos, estadísticas y estado de caché.

    Args:
        juego_id: ID entero del juego en la DB.

    Returns:
        dict con todos los campos de la tabla `juegos` más `en_cache: bool`.
    """
```

---

## 9. Flujo UX — Estados de la Interfaz

### 9.1 Pantalla Principal (biblioteca cargada)

El usuario ve un carrusel horizontal con las carátulas de sus juegos, distribuidas por consola o colección. El juego central ocupa el foco visual (escalado mayor, sombra pronunciada, título visible). Los laterales están a escala reducida y en ligero desenfoque.

- **Navegación:** Teclas de flecha / gamepad / clic.
- **Información contextual:** Al centrar un juego, aparecen en overlay: nombre, año, género, tiempo jugado, botón "Jugar".
- **Accesos rápidos:** Barra superior con filtros (Todos / Favoritos / Recientes / por Consola).

### 9.2 Biblioteca Vacía (primera vez)

Si no hay juegos en la DB, se muestra una pantalla de bienvenida con:

1. Mensaje explicativo ("Agrega una fuente de ROMs para empezar").
2. Botón "Configurar almacenamiento" que abre el panel de configuración.
3. Enlace visual a las opciones: Carpeta local / Google Drive / NAS.

### 9.3 Error — ROM no encontrada

Si el proveedor ya no tiene el archivo (`ArchivoNoEncontradoError`):

1. Overlay con icono de advertencia y mensaje: "No se pudo acceder a este juego. El archivo podría haber sido movido o eliminado."
2. Opciones: "Reintentar" / "Eliminar de mi biblioteca" / "Cancelar".
3. Se **nunca** lanza una excepción sin capturar hacia el usuario final.

### 9.4 Descarga en Progreso

Cuando el usuario selecciona un juego que no está en caché:

1. La carátula del juego muestra un overlay de progreso (barra circular animada, porcentaje).
2. El botón "Jugar" cambia a estado deshabilitado.
3. Los datos de progreso llegan por WebSocket (`/ws/estado`).
4. Al completar, la animación de progreso desaparece y el juego se lanza automáticamente.
5. El usuario puede cancelar la descarga con un botón "Cancelar" visible durante el proceso.

### 9.5 Transición entre Juegos del Carrusel

Al navegar entre juegos:

1. La carátula central hace una transición de escala (shrink → move → grow en el nuevo centro).
2. El fondo de la pantalla (imagen de fondo del juego) hace un crossfade suave (~300ms).
3. La información contextual (nombre, año, género) hace un fade-out/fade-in sincronizado.
4. Todo el movimiento usa `transition` CSS para mantener 60fps sin JavaScript pesado.

### 9.6 Confirmación de Eliminación de Caché

Si el usuario solicita liberar espacio manual o el sistema propone eliminar un ROM cacheado:

1. Aparece un modal de confirmación: "¿Eliminar la copia local de [nombre]? Podrás descargarlo de nuevo desde [proveedor]."
2. El modal muestra el espacio que se liberará.
3. Confirmación requiere clic explícito en "Eliminar" (botón rojo). "Cancelar" cierra sin acción.
4. Los favoritos muestran una advertencia adicional si están configurados como protegidos.

---

## 10. Roadmap de Motores Futuros

Gracias al patrón adaptador definido en la sección 4, agregar un nuevo emulador requiere exactamente estos pasos, **sin modificar ningún archivo existente**:

### Pasos para añadir un nuevo motor (ejemplo: mGBA)

1. **Crear** `core/engines/engine_mgba.py`
2. **Importar** la clase base: `from core.engines.base import MotorEmulacion`
3. **Implementar** los 4 métodos abstractos:
   - `iniciar_juego()`: Invocar el proceso `mgba` con los argumentos correctos.
   - `detener()`: Terminar el proceso.
   - `esta_corriendo()`: Consultar si el proceso está vivo.
   - `motor_soportado()`: Retornar `True` para `["gb", "gbc", "gba"]`.
4. **Registrar** en `config/settings.py` el motor para las consolas correspondientes.
5. **Reiniciar** el servidor FastAPI. El motor queda disponible automáticamente.

### Motores planificados

| Motor | Consolas objetivo | Prioridad |
|---|---|---|
| RetroArch (libretro) | SNES, NES, GB/GBC/GBA, Genesis, N64, PS1, MAME, y más | **Fase 2 — inicial** |
| mGBA | Game Boy Advance (mejor precisión que libretro/mgba_libretro) | Alta |
| PCSX2 | PlayStation 2 | Media |
| Dolphin | GameCube, Wii | Media |
| PPSSPP | PlayStation Portable | Media |
| DuckStation | PlayStation 1 (mejor compatibilidad que RetroArch en algunos títulos) | Baja |
| Ryujinx / Yuzu fork | Nintendo Switch | # TODO: evaluar legalidad y soporte |

---

## 11. Justificación del Stack Tecnológico

### FastAPI (Backend / API)

FastAPI es el stack elegido para la migración del reproductor de música de Jarvis (pywebview + FastAPI) y para el panel de servidores de juegos ya en desarrollo. Mantener un único patrón de backend entre proyectos reduce drásticamente la curva de mantenimiento: los mismos patrones de routers, dependencias, WebSockets y modelos Pydantic aplican en todos los módulos.

### SQLite + SQLAlchemy (Base de Datos)

SQLite elimina la necesidad de un servidor de base de datos separado, ideal para una aplicación de escritorio personal. SQLAlchemy provee un ORM maduro con migraciones (Alembic), tipado estático y soporte para futuros cambios de motor de DB si el proyecto escala. Este mismo stack ya está en uso en el panel de servidores de Jarvis.

### pywebview + HTML/CSS/JS (Frontend)

Tkinter no permite las animaciones fluidas, el glassmorphism ni las transiciones cinematográficas que requiere GameHub. pywebview abre una ventana nativa del sistema operativo con un motor de navegador real (WebKit/Chromium), sirviendo la UI desde FastAPI. Este patrón coincide con la migración ya decidida para el Modo Spotify, lo que significa que ambas UIs (música y juegos) comparten la misma arquitectura de frontend y pueden compartir componentes CSS.

### Tailwind CSS

Tailwind CSS vía CDN permite desarrollo rápido de UI con clases utilitarias sin sacrificar el diseño premium. Es coherente con el stack del panel de servidores (Jinja2 + Tailwind) y no requiere Node.js en producción si se usa el CDN. Para la build final se puede sustituir por un archivo CSS purificado.

### CSS Transitions/Keyframes + JS Mínimo

Se evitan frameworks pesados (React, Vue, Svelte) porque GameHub es una única ventana pywebview sin routing complejo. Las animaciones del carrusel se implementarán primero con CSS puro; si los efectos de perspectiva 3D del carrusel cinematográfico requieren cálculos de posición dinámica, se evaluará añadir una librería liviana (Alpine.js o vanilla JS con ~100 líneas).

### WebSocket vía FastAPI

Para el progreso de descarga en tiempo real y el estado del emulador (corriendo/detenido), HTTP polling es inadecuado. WebSocket nativo de FastAPI cubre este caso con el mismo patrón ya propuesto para `/estado` en el reproductor de música.

---

## 12. Recomendaciones Adicionales

> Las siguientes secciones contienen propuestas de mejora de Antigravity. Son **recomendaciones**, no requisitos de esta fase.

### Recomendación A: Sistema de temas visuales por consola

Cada consola podría tener una paleta de colores y un fondo de pantalla característico (por ejemplo: morado/gris para PS1, rojo brillante para NES, plateado para N64). Al navegar por el carrusel, el tema visual de fondo podría transicionar suavemente entre consolas, creando una experiencia inmersiva sin trabajo adicional del usuario.

**Impacto en DB:** Añadir `color_primario`, `color_acento` a la tabla `consolas`.

### Recomendación B: Sesiones de juego con timestamps

En lugar de solo acumular `tiempo_jugado_segundos`, registrar cada sesión individualmente en una tabla `sesiones_juego` (juego_id, inicio, fin, duracion_segundos). Esto permitiría gráficas de actividad tipo "GitHub contribution graph" y estadísticas más ricas.

**Impacto en DB:** Nueva tabla `sesiones_juego`. Compatible sin breaking changes.

### Recomendación C: Estado de guardado en la nube

Los save states de RetroArch pueden sincronizarse automáticamente con Google Drive (usando el mismo flujo OAuth2 de Jarvis). Si el usuario juega desde otra máquina o reinstala el sistema, recupera su progreso sin pérdida.

**Impacto en módulos:** Nueva sección en `core/` para sync de save states. Sin impacto en el contrato de `MotorEmulacion`.

### Recomendación D: Modo "Kodi / TV" 

Una variante de la UI optimizada para pantallas de TV con resolución 1080p/4K y navegación solo con gamepad o control remoto. Misma arquitectura, diferente CSS. Se puede implementar como una ruta alternativa (`/tv`) en el mismo servidor FastAPI.

### Recomendación E: Notificaciones push a Jarvis

Cuando un juego termina (proceso del emulador cierra), GameHub podría notificar a Jarvis via HTTP POST para que registre el evento en el log del asistente y actualice el tiempo jugado sin necesidad de polling. Esto mantiene la coherencia entre los módulos.

---

## Glosario

| Término | Definición |
|---|---|
| **ROM** | Archivo de imagen de un cartucho o disco de videojuego. |
| **Core** | Plugin de emulación para RetroArch (formato libretro). |
| **Caché** | Copia local de un ROM descargado desde un proveedor remoto. |
| **Proveedor** | Fuente de almacenamiento de ROMs: local, Drive, NAS, etc. |
| **Motor** | Proceso emulador externo que GameHub controla (RetroArch, mGBA, etc.). |
| **Carrusel** | Componente UI que muestra los juegos de forma deslizable y centrada. |
| **LRU** | Least Recently Used — política de eliminación del caché menos accedido. |
| **LFU** | Least Frequently Used — política de eliminación del caché menos usado. |

---

*Fin del documento de arquitectura — Fase 1*
