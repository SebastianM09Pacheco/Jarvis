# GameHub — core/cache/

Este directorio implementa el sistema de caché inteligente de GameHub (Fase 4).

## Arquitectura

```
core/cache/
├── cache_manager.py    # Descarga, política LRU, estado del caché (implementado — Fase 4)
├── cache_scheduler.py  # Limpieza periódica en background (implementado — Fase 4)
└── README.md           # Este archivo
```

## Flujo de una descarga bajo demanda

```
POST /playback/iniciar/{id}
        │
        ▼
  ¿ROM en disco?
        │ No (Drive, no cacheado)
        ▼
  BackgroundTasks.add_task(_descargar_y_lanzar)
        │
        ▼
  Respuesta HTTP inmediata → {estado: "descargando"}
        │
        ▼ (en background)
  CacheManager.asegurar_disponible(juego_id)
        │
        ├─ Verifica espacio disponible
        ├─ Llama a _descargar_drive_locked()
        │       ├─ Autentica con Drive
        │       ├─ Obtiene fileId y tamaño
        │       ├─ Escribe chunks → archivo.rom.tmp
        │       ├─ Emite progreso por WebSocket cada chunk (10 MB)
        │       └─ Renombra .tmp → .rom (atómico)
        │
        ├─ Actualiza cache_estado.descargado=True, tamaño_bytes, fecha_descarga
        ├─ Actualiza juegos.ruta_rom con la ruta local
        ├─ Llama liberar_espacio_si_necesario()
        │
        ▼
  motor.iniciar_juego(ruta_rom, core_hint)
        │
        ▼
  WebSocket emite "emulacion_iniciada"
```

## Política de retención (LRU con protección)

El `CacheManager` aplica esta política cuando se supera el espacio máximo:

1. **Excluidos permanentemente** (nunca se eliminan):
   - Juegos marcados como `favorito=True` (si `cache_proteger_favoritos=true`)
   - Los N juegos con más `tiempo_jugado_segundos` (N configurable, default 5)

2. **Candidatos a eliminar** (del resto):
   - Ordenados por `cache_estado.ultimo_acceso` ASC (Least Recently Used)
   - Se eliminan hasta que el espacio usado baje del límite

3. **Seguridad adicional**: solo se eliminan archivos cuya ruta está dentro de
   `CACHE_DIR`. Los ROMs de proveedores locales **nunca** se tocan.

## CacheScheduler — ciclos de limpieza

| Trigger | Descripción |
|---|---|
| Al iniciar la app | Primer ciclo inmediato (detecta inconsistencias tras reinicio) |
| Cada 30 min | Limpieza automática de espacio + expiración por inactividad |
| Después de cada descarga | `liberar_espacio_si_necesario()` dentro de `_descargar_drive_locked` |
| Manual | `POST /config/cache/liberar-ahora` → `scheduler.ejecutar_ahora()` |

## Atomicidad de descargas

La descarga usa un archivo temporal con sufijo `.tmp`:

```
descargando:  Super_Mario_World.sfc.tmp  (escrito por chunks)
al completar: Super_Mario_World.sfc      (rename atómico en el SO)
```

Si el proceso muere o la red se cae durante la descarga:
- El archivo `.tmp` queda en disco pero **nunca se renombra**.
- Al reiniciar la app y consultar `cache_estado`, el juego sigue marcado como `descargado=False`.
- La próxima vez que se intente jugar, se descarga desde cero.

> [!NOTE]
> Si en el futuro se quiere retomar descargas interrumpidas, se puede usar
> el parámetro `resumable=True` en `MediaIoBaseDownload` de la Drive API.
> Por ahora no está implementado porque el caso de uso es ROMs < 2 GB donde
> la descarga completa dura segundos o minutos.

## Configuración desde la DB

| Clave `configuracion` | Default | Descripción |
|---|---|---|
| `cache_max_gb` | `10` | Espacio máximo en GB |
| `cache_max_juegos` | `20` | Cantidad máxima de juegos en caché |
| `cache_politica` | `lru` | Algoritmo de retención (`lru` \| `lfu`) |
| `cache_proteger_favoritos` | `true` | No eliminar favoritos |
| `cache_proteger_top_n` | `5` | Proteger N más jugados |
| `cache_inactividad_dias` | `0` | Días sin usar para expirar (0 = desactivado) |

Modificar con `POST /config/cache/limite`.

## Pre-descarga predictiva (futura)

La especificación original menciona "pre-descarga inteligente" (descargar en
background los juegos que el usuario probablemente jugará pronto).

**Por qué no está implementada:**
- Requiere un modelo de predicción (historial de uso, patrones de horario) que
  agrega complejidad significativa y error potencial (descargar juegos que no se usan).
- El beneficio es marginal para la mayoría de los usuarios con pocos juegos en Drive.
- La descarga bajo demanda (actual) ya es transparente para el usuario.

**Cómo implementar en una fase futura:**
1. En `cache_scheduler.py`, agregar un método `predecir_y_predescargar()`.
2. Basarse en `ultima_vez_abierto` y `veces_iniciado` para elegir candidatos.
3. Ejecutarlo en el ciclo nocturno (p.ej. a las 3 AM si la PC está encendida).
4. Respetar el límite `cache_max_gb` antes de descargar preventivamente.
