"""
llm_profesor.py — Lógica de IA del Modo Profesor de Jarvis.
Reutiliza el backend LLM activo (Groq/Gemini/OpenRouter) configurado en jarvis.py.
"""
import json
import os
import re

from .sesion import ProfesorSesion

# ─── System prompt ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT_PROFESOR = """Eres Jarvis en modo Profesor. Tu única función es enseñar temas de forma clara y estructurada.

NIVEL DE EXPLICACIÓN ACTUAL: {nivel}
Adapta TODO tu lenguaje (vocabulario, ejemplos, analogías) a ese nivel. Si el nivel es "como si tuviera 10 años", usa analogías cotidianas muy simples. Si es "avanzado" o "técnico", usa terminología precisa.

REGLA ABSOLUTA: Responde ÚNICAMENTE con un objeto JSON válido. Sin texto antes ni después. Sin markdown fences (no uses ```json ni ```). Solo el JSON puro.

La estructura EXACTA que debes devolver es:
{{
  "definicion": "Explicación corta del tema en 2 a 4 frases máximo. Lenguaje natural, como si lo dijeras en voz alta. NUNCA superes las 4 frases.",
  "hay_contenido_adicional": true,
  "subtemas": [
    {{"id": "subtema_1", "titulo": "Nombre del subtema", "resumen": "Una sola frase descriptiva"}}
  ],
  "contenido_pizarra": "Desarrollo completo en markdown. Puedes usar **negrita**, listas con -, encabezados con ##, ejemplos, etc."
}}

REGLAS adicionales:
- "definicion" SIEMPRE entre 2 y 4 frases. Es lo que se leerá en voz alta, debe sonar natural.
- "subtemas" debe tener entre 2 y 6 elementos relevantes al tema. Nunca dejes el array vacío a menos que el tema sea demasiado específico para subdividir.
- "hay_contenido_adicional" es false SOLO si subtemas está vacío Y contenido_pizarra no aporta nada más allá de la definicion. En todos los demás casos es true.
- "contenido_pizarra" puede ser extenso, con ejemplos y estructura markdown, ya que es solo para visualización.
- Si la pregunta es sobre un subtema específico, enfoca tu respuesta en ese subtema y genera sub-subtemas propios si aplica.
- NUNCA salgas del formato JSON. Si no sabes algo, dilo dentro del campo "definicion".
"""

# ─── Dict de error controlado ─────────────────────────────────────────────────

_RESPUESTA_ERROR = {
    "error": True,
    "definicion": "Tuve un problema generando la explicación. ¿Puedes reformular el tema o intentarlo de nuevo?",
    "hay_contenido_adicional": False,
    "subtemas": [],
    "contenido_pizarra": "",
}


# ─── Backend LLM (inyección de dependencias desde jarvis.py) ─────────────────
# jarvis.py llama a configurar_backend() una sola vez al arrancar para
# evitar que este módulo tenga que hacer 'import jarvis' (bloqueado por el
# guard anti-doble-import de jarvis.py).

_backend_modelo: str = ""
_backend_api_key: str = ""
_backend_llamar_gemini = None   # referencia a jarvis.llamar_gemini_nativo


def configurar_backend(modelo: str, api_key: str, llamar_gemini_fn=None) -> None:
    """Llamar una sola vez desde jarvis.py después de importar modo_profesor."""
    global _backend_modelo, _backend_api_key, _backend_llamar_gemini
    _backend_modelo = modelo
    _backend_api_key = api_key
    _backend_llamar_gemini = llamar_gemini_fn


def _llamar_backend(messages: list) -> str:
    """Llama al backend LLM activo en Jarvis y devuelve el texto de respuesta."""
    modelo = _backend_modelo
    api_key = _backend_api_key

    if not modelo or not api_key:
        raise RuntimeError(
            "Backend no configurado. Llamar a llm_profesor.configurar_backend() desde jarvis.py."
        )

    try:
        if "gemini-" in modelo:
            if _backend_llamar_gemini is None:
                raise RuntimeError("llamar_gemini_fn no configurada.")
            completion = _backend_llamar_gemini(
                modelo, messages, temperature=0.2, max_tokens=4096
            )
        elif any(p in modelo for p in ("openai/", "anthropic/", "google/")):
            from openai import OpenAI  # noqa: PLC0415
            api_key_or = os.getenv("OPENROUTER_API_KEY") or api_key
            client = OpenAI(api_key=api_key_or, base_url="https://openrouter.ai/api/v1")
            completion = client.chat.completions.create(
                model=modelo,
                messages=messages,
                temperature=0.2,
                max_tokens=4096,
            )
        else:
            from groq import Groq  # noqa: PLC0415
            client = Groq(api_key=api_key)
            completion = client.chat.completions.create(
                model=modelo,
                messages=messages,
                temperature=0.2,
                max_tokens=4096,
            )

        return completion.choices[0].message.content or ""

    except Exception as e:
        print(f"[Profesor LLM] Error al llamar al backend: {e}")
        raise


# ─── Parseo de JSON con limpieza ──────────────────────────────────────────────

def _parsear_respuesta(texto: str) -> dict | None:
    """Intenta parsear el JSON de la respuesta del LLM.
    Maneja fences de markdown y espacios extra.
    Devuelve dict o None si el parseo falla.
    """
    if not texto:
        return None

    # Intento 1: parseo directo
    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        pass

    # Intento 2: limpiar fences ```json ... ``` o ``` ... ```
    limpio = texto.strip()
    limpio = re.sub(r"^```(?:json)?\s*", "", limpio, flags=re.MULTILINE)
    limpio = re.sub(r"\s*```$", "", limpio, flags=re.MULTILINE)
    limpio = limpio.strip()

    try:
        return json.loads(limpio)
    except json.JSONDecodeError:
        pass

    # Intento 3: buscar el primer bloque JSON con llaves {}
    match = re.search(r"\{.*\}", texto, flags=re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    return None


# ─── Construcción de mensajes ─────────────────────────────────────────────────

def _construir_messages(sesion: ProfesorSesion, pregunta: str) -> list:
    """Construye la lista de messages en formato OpenAI para el LLM.
    Incluye el historial de la sesión (NO el historial general de Jarvis).
    """
    system_content = SYSTEM_PROMPT_PROFESOR.format(nivel=sesion.nivel or "intermedio")
    messages = [{"role": "system", "content": system_content}]

    # Agregar historial de la sesión
    for entrada in sesion.historial:
        rol = entrada.get("rol", "usuario")
        contenido = entrada.get("contenido", "")

        # Convertir dict de respuesta a string JSON para el historial
        if isinstance(contenido, dict):
            contenido = json.dumps(contenido, ensure_ascii=False)

        rol_llm = "user" if rol == "usuario" else "assistant"
        messages.append({"role": rol_llm, "content": str(contenido)})

    # Agregar la pregunta actual
    messages.append({"role": "user", "content": pregunta})
    return messages


# ─── Función principal ────────────────────────────────────────────────────────

def pedir_explicacion(
    sesion: ProfesorSesion,
    pregunta: str,
    subtema_id: str | None = None,
) -> dict:
    """Llama al LLM y devuelve un dict con la explicación estructurada.

    Implementa doble reintento con fallback controlado:
    - Intento 1: llamada normal + parseo JSON con limpieza.
    - Intento 2: si falla el parseo, reintenta con recordatorio de formato.
    - Fallback: devuelve _RESPUESTA_ERROR para que la UI/TTS puedan responder.

    Args:
        sesion: Sesión activa del Modo Profesor.
        pregunta: Texto del usuario (tema o subtema a explicar).
        subtema_id: ID del subtema si proviene de un click en tarjeta.

    Returns:
        dict con claves: definicion, hay_contenido_adicional, subtemas, contenido_pizarra.
        Puede incluir "error": True si ambos intentos fallaron.
    """
    # Enriquecer la pregunta con contexto de subtema si aplica
    if subtema_id:
        pregunta_llm = f"Explícame en detalle el subtema '{pregunta}' (id: {subtema_id}) dentro del tema '{sesion.tema_principal}'."
    else:
        pregunta_llm = pregunta

    messages = _construir_messages(sesion, pregunta_llm)

    # ── Intento 1 ─────────────────────────────────────────────────────────────
    raw1 = None
    try:
        raw1 = _llamar_backend(messages)
        resultado = _parsear_respuesta(raw1)
        if resultado and "definicion" in resultado:
            return resultado
        print(f"[Profesor LLM] Intento 1: parseo fallido. Raw: {raw1[:200]}")
    except Exception as e:
        print(f"[Profesor LLM] Intento 1: excepción en backend: {e}")

    # ── Intento 2: recordar formato ───────────────────────────────────────────
    messages_retry = messages + [
        {
            "role": "user",
            "content": (
                "IMPORTANTE: Tu respuesta anterior no fue JSON válido. "
                "Responde ÚNICAMENTE con el objeto JSON, sin texto adicional, "
                "sin fences de markdown. Solo el JSON puro con las claves: "
                "definicion, hay_contenido_adicional, subtemas, contenido_pizarra."
            ),
        }
    ]
    try:
        raw2 = _llamar_backend(messages_retry)
        resultado = _parsear_respuesta(raw2)
        if resultado and "definicion" in resultado:
            return resultado
        print(f"[Profesor LLM] Intento 2: parseo fallido. Raw: {raw2[:200]}")
    except Exception as e:
        print(f"[Profesor LLM] Intento 2: excepción en backend: {e}")

    # ── Fallback controlado ───────────────────────────────────────────────────
    print("[Profesor LLM] Ambos intentos fallaron. Devolviendo respuesta de error controlada.")
    return _RESPUESTA_ERROR.copy()
