"""
jarvis_commands.py — Registro central de comandos de Jarvis.

Cada módulo de feature (config_wizard, modo_profesor, gamehub, ajedrez,
etc.) se registra a sí mismo llamando a registrar_comando() al momento de
ser importado. process_command() en jarvis.py llama a despachar() una
sola vez; si algún handler consume el comando, devuelve True y
process_command retorna sin evaluar el resto de su lógica vieja.
"""

from dataclasses import dataclass
from typing import Callable, Optional

@dataclass
class CommandHandler:
    nombre: str
    # intentar(texto_original, texto_lower, contexto) -> bool
    # Debe devolver True SOLO si efectivamente manejó el comando.
    # Si devuelve False (o None), el dispatcher sigue probando otros
    # handlers y, si ninguno matchea, process_command sigue con su
    # flujo normal (fallback al chat libre / lógica legacy).
    intentar: Callable[[str, str, dict], Optional[bool]]
    prioridad: int = 0

_REGISTRO: list[CommandHandler] = []
_NOMBRES_REGISTRADOS: set[str] = set()

def registrar_comando(nombre: str, intentar: Callable, prioridad: int = 0) -> None:
    """Registra un handler. Ignora registros duplicados por nombre
    (protege contra doble-registro si el módulo se importa más de una vez)."""
    if nombre in _NOMBRES_REGISTRADOS:
        return
    _REGISTRO.append(CommandHandler(nombre, intentar, prioridad))
    _NOMBRES_REGISTRADOS.add(nombre)

def despachar(texto: str, texto_lower: str, contexto: dict) -> bool:
    """Recorre los handlers registrados en orden de prioridad (mayor
    primero) y ejecuta el primero que devuelva True. Cualquier excepción
    dentro de un handler se loggea con registrar_error del contexto (si
    está disponible) y se considera el comando como manejado (para no
    caer en el chat libre con un error a medio procesar)."""
    registrar_error_fn = contexto.get("registrar_error")
    for h in sorted(_REGISTRO, key=lambda h: -h.prioridad):
        try:
            if h.intentar(texto, texto_lower, contexto):
                return True
        except Exception as e:
            if registrar_error_fn:
                registrar_error_fn(h.nombre, "despachar", "ejecutar intentar", e)
            else:
                print(f"[jarvis_commands] Error en handler '{h.nombre}': {e}")
            return True
    return False
