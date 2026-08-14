"""
sesion.py — Gestión de sesiones del Modo Profesor de Jarvis.
Persistencia 100% JSON, consistente con el resto del proyecto.
"""
import json
import os
import uuid
from datetime import datetime
from dataclasses import dataclass, field, asdict

# Ruta del archivo de sesiones (en el directorio raíz de Jarvis, igual que jarvis_historial.json)
SESIONES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "jarvis_profesor_sesiones.json")


@dataclass
class ProfesorSesion:
    """Representa una sesión activa del Modo Profesor."""
    session_id: str
    tema_principal: str
    nivel: str
    historial: list = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())


# ─── Lectura / escritura del archivo JSON ─────────────────────────────────────

def _leer_todas() -> dict:
    """Lee el archivo de sesiones completo. Devuelve dict vacío ante cualquier error."""
    try:
        with open(SESIONES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def guardar_sesion(sesion: ProfesorSesion) -> None:
    """Persiste la sesión en jarvis_profesor_sesiones.json.
    Lee el archivo, actualiza la entrada correspondiente y reescribe.
    """
    try:
        todas = _leer_todas()
        todas[sesion.session_id] = {
            "session_id": sesion.session_id,
            "tema_principal": sesion.tema_principal,
            "nivel": sesion.nivel,
            "historial": sesion.historial,
            "created_at": sesion.created_at,
            "updated_at": sesion.updated_at,
        }
        with open(SESIONES_FILE, "w", encoding="utf-8") as f:
            json.dump(todas, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[Profesor Sesión] Error al guardar sesión: {e}")


# ─── API pública ───────────────────────────────────────────────────────────────

def nueva_sesion(tema: str, nivel: str) -> ProfesorSesion:
    """Crea una nueva sesión de estudio, la persiste y la devuelve."""
    sesion = ProfesorSesion(
        session_id=str(uuid.uuid4()),
        tema_principal=tema,
        nivel=nivel if nivel else "intermedio",
    )
    guardar_sesion(sesion)
    return sesion


def agregar_mensaje(
    sesion: ProfesorSesion,
    rol: str,
    contenido,
    subtema_id: str | None = None,
) -> None:
    """Agrega un mensaje al historial en memoria y persiste la sesión.

    Args:
        sesion: Sesión activa.
        rol: "usuario" o "jarvis".
        contenido: Texto del usuario, o dict de respuesta de Jarvis.
        subtema_id: ID del subtema si la pregunta fue sobre uno específico.
    """
    entrada = {
        "rol": rol,
        "contenido": contenido,
        "subtema_id": subtema_id,
        "timestamp": datetime.now().isoformat(),
    }
    sesion.historial.append(entrada)
    sesion.updated_at = datetime.now().isoformat()
    guardar_sesion(sesion)


def cargar_sesion(session_id: str) -> ProfesorSesion | None:
    """Carga una sesión por su ID. Devuelve None si no existe."""
    todas = _leer_todas()
    datos = todas.get(session_id)
    if not datos:
        return None
    try:
        return ProfesorSesion(**datos)
    except TypeError as e:
        print(f"[Profesor Sesión] Error al deserializar sesión {session_id}: {e}")
        return None


def cargar_ultima_sesion() -> ProfesorSesion | None:
    """Devuelve la sesión más reciente por updated_at.
    Solo se invoca cuando el usuario pide explícitamente continuar.
    Devuelve None si no hay ninguna sesión guardada.
    """
    todas = _leer_todas()
    if not todas:
        return None
    try:
        datos_reciente = max(todas.values(), key=lambda s: s.get("updated_at", ""))
        return ProfesorSesion(**datos_reciente)
    except (TypeError, ValueError) as e:
        print(f"[Profesor Sesión] Error al cargar última sesión: {e}")
        return None
