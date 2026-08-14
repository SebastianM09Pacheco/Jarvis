# GameHub — core/engines/

Este directorio contiene los adaptadores de motores de emulación para GameHub.

## Arquitectura

```
core/engines/
├── base.py              # Interfaz abstracta MotorEmulacion + excepciones
├── engine_retroarch.py  # Adaptador RetroArch CLI (implementado — Fase 3)
├── session_monitor.py   # Monitor de sesión en background (implementado — Fase 3)
└── README.md            # Este archivo
```

## Contrato `MotorEmulacion` (base.py)

Todo motor debe implementar:

| Método | Descripción |
|---|---|
| `iniciar_juego(rom_path, core_hint)` | Lanza la emulación. Almacena la sesión internamente. |
| `detener()` | Termina el proceso. Idempotente. |
| `esta_corriendo()` | Poll no-bloqueante del estado del proceso. |
| `motor_soportado(extension)` | True si el motor puede emular esa extensión. |

## Cómo agregar un nuevo motor

1. Crear `engine_<nombre>.py` heredando de `MotorEmulacion`.
2. Implementar los 4 métodos abstractos.
3. Registrar en `main.py` junto a las condiciones para elegirlo (ej. extensión `.nds` → DeSmuME).
4. Actualizar `EXTENSIONES_SOPORTADAS` si el motor maneja extensiones no cubiertas por RetroArch.

Ejemplo mínimo:

```python
from gamehub.core.engines.base import MotorEmulacion

class EngineDolphin(MotorEmulacion):
    def iniciar_juego(self, rom_path: str, core_hint: str | None = None) -> None:
        ...
    def detener(self) -> None:
        ...
    def esta_corriendo(self) -> bool:
        ...
    def motor_soportado(self, extension: str) -> bool:
        return extension in {"gcm", "iso", "wbfs", "wad", "rvz"}
```

## RetroArch — Configuración avanzada (mejora futura)

### Eliminar el menú de RetroArch completamente

El flag `-L core rom` ya carga el contenido sin pasar por el menú principal.
Sin embargo, si el usuario presiona **F1** o la combinación de hotkey configurada,
el menú de RetroArch (RGUI/XMB/Ozone) puede aparecer sobre el juego.

Para una experiencia completamente "sin RetroArch a la vista", se puede generar
un `retroarch.cfg` personalizado con:

```ini
# Deshabilitar el menú por completo (hotkeys de quick-menu no funcionarán)
menu_driver = "rgui"
menu_enable_widgets = "false"
input_menu_toggle_gamepad_combo = "0"       ; Desactiva L3+R3 para menú
input_menu_toggle = "nul"                   ; Desactiva F1 para menú
pause_nonactive = "false"
```

**Por qué no está implementado:**
- Requiere gestionar rutas de cfg por plataforma y usuario, lo cual agrega
  complejidad no justificada en esta fase.
- El flag `-L` ya provee la experiencia correcta para el 95% de los casos.

**Cómo implementarlo en una fase futura:**
1. En `EngineRetroArch.__init__`, aceptar un parámetro `cfg_path: str | None`.
2. Si `cfg_path` es None, generar un cfg temporal en `tempfile.mkstemp()`.
3. Agregar `--config <cfg_path>` al comando de arranque.
4. Limpiar el cfg temporal en `limpiar_sesion()`.

## Sesión única vs. multi-sesión

`EngineRetroArch` soporta **una sesión activa a la vez** (comportamiento correcto
para un emulador de escritorio de uso personal). Si se intenta iniciar un segundo
juego mientras hay uno activo, se lanza `EmulacionEnProgresoError`.

Para implementar multi-sesión en el futuro:
- Usar un dict `{sesion_id: SesionActiva}` en lugar de `self._sesion`.
- Cada sesión correría en una ventana separada de RetroArch.
- El `SessionMonitor` deberá manejar múltiples hilos.
