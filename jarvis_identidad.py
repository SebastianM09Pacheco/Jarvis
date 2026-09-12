"""
jarvis_identidad.py -- Arbitracion entre reconocimiento facial y de voz
para decidir un unico trato vigente a usar en las respuestas de Jarvis.

Prioridad: cara > voz. La cara es mas estable, pero requiere que haya
una deteccion reciente y sin ambiguedad (ver jarvis_faceid.py). Si no
hay dato facial vigente (tipo == 'no_disponible' o 'desconocido'), se
usa el resultado de voz como respaldo. Si ninguno de los dos esta
disponible, se usa 'estimado/a' como default neutro.

API publica:
  obtener_trato_actual()   -> str   (forma escrita: puede incluir 'estimado/a')
  obtener_trato_hablado()  -> str   (forma oral: normaliza 'estimado/a' -> 'estimado')
"""

from __future__ import annotations


def obtener_trato_actual() -> str:
    """Devuelve el trato vigente para USO INTERNO (JSON, logica, etc.),
    conservando la forma escrita 'estimado/a' si corresponde. Para
    texto que se va a hablar en voz alta, usar obtener_trato_hablado()."""
    try:
        import jarvis_faceid
        resultado_facial = jarvis_faceid.obtener_resultado_facial()
        if resultado_facial.get("tipo") not in (None, "no_disponible", "desconocido"):
            return resultado_facial.get("trato") or "estimado/a"
    except Exception:
        pass

    try:
        import jarvis_voiceid
        return jarvis_voiceid.obtener_trato_actual()
    except Exception:
        pass

    return "estimado/a"


def obtener_trato_hablado() -> str:
    """Version apta para TTS: 'estimado/a' no se puede pronunciar tal
    cual, se normaliza a 'estimado'. El resto de los tratos (senor,
    caballero, dama) se devuelven sin cambios."""
    trato = obtener_trato_actual()
    if trato == "estimado/a":
        return "estimado"
    return trato
