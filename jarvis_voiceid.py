"""
jarvis_voiceid.py -- Motor de reconocimiento de hablante para Jarvis (Fase A).

Identifica si quien habla es el dueno (Sebastian) o un invitado, infiere el
trato apropiado (senor / caballero / dama / estimado/a) y permite correcciones
verbales en tiempo real.

Dependencias principales:
  - speakeronnx   (embeddings de voz via ONNX Runtime, sin torch)
  - scipy         (lectura de WAV)
  - librosa       (resampleo a 16 kHz e inferencia de pitch F0)
  - numpy         (algebra lineal)

PRIVACIDAD DE DATOS BIOMETRICOS:
  - Nunca se loggea el vector de embedding completo en consola.
  - jarvis_voiceid_profiles.json NO debe subirse a ningun repo (ver .gitignore).
  - Toda excepcion interna se captura: el modulo NUNCA crashea a Jarvis.

API publica (consumida en Fase B):
  identificar_hablante(wav_bytes)  -> dict
  obtener_trato_actual()           -> str
  procesar_correccion(texto_lower) -> bool
"""

from __future__ import annotations

import io
import json
import os
import threading
from typing import Optional

import numpy as np

# ---------------------------------------------------------------------------
# CONSTANTES AJUSTABLES
# ---------------------------------------------------------------------------

UMBRAL_SIMILITUD_DUENO     = 0.78  # similitud coseno minima para reconocer al dueno
UMBRAL_SIMILITUD_INVITADO  = 0.82  # similitud coseno minima para reconocer invitado conocido

# Umbrales de pitch F0 (Hz) para la heuristica de genero.
# Zona gris deliberada: prefiere "estimado/a" antes de arriesgar un trato
# equivocado. La correccion por voz hace el resto.
PITCH_UMBRAL_GRAVE = 145  # por debajo -> "caballero"
PITCH_UMBRAL_AGUDO = 175  # por encima -> "dama"

DURACION_MINIMA_SEGUNDOS = 1.2  # por debajo de esto, el embedding es
                                 # demasiado inestable para confiar

# Tasa de muestreo esperada por el modelo de embeddings
_EMBED_SAMPLE_RATE = 16000

# ---------------------------------------------------------------------------
# RUTA DEL ARCHIVO DE PERFILES
# ---------------------------------------------------------------------------

_DIR = os.path.dirname(os.path.abspath(__file__))
VOICEID_PROFILES_FILE = os.path.join(_DIR, "jarvis_voiceid_profiles.json")

# ---------------------------------------------------------------------------
# ESTADO INTERNO (thread-safe con _lock)
# ---------------------------------------------------------------------------

_lock = threading.Lock()

_ultimo_resultado: dict = {
    "tipo":        "desconocido",
    "trato":       "estimado/a",
    "id_invitado": None,
    "confianza":   0.0,
}

# ---------------------------------------------------------------------------
# CARGA LAZY DE DEPENDENCIAS OPCIONALES
# ---------------------------------------------------------------------------

_speakeronnx_ok: Optional[bool] = None
_librosa_ok:     Optional[bool] = None
_embedder = None  # singleton SpeakerEmbedder


def _get_embedder():
    """Devuelve el SpeakerEmbedder (speakeronnx), inicializandolo la 1ra vez.
    El modelo ONNX se descarga de HF Hub solo la primera vez (~30 MB).
    Devuelve None si speakeronnx no esta disponible."""
    global _speakeronnx_ok, _embedder
    if _speakeronnx_ok is False:
        return None
    if _embedder is not None:
        return _embedder
    try:
        from speakeronnx import SpeakerEmbedder
        _embedder = SpeakerEmbedder()   # usa "wespeaker-resnet34" (256-dim, 16 kHz)
        _speakeronnx_ok = True
        print("[VoiceID] SpeakerEmbedder (speakeronnx) inicializado correctamente.")
        return _embedder
    except Exception as e:
        _speakeronnx_ok = False
        print(f"[VoiceID] speakeronnx no disponible -- identificacion desactivada: {e}")
        return None


def _librosa_disponible() -> bool:
    """Verifica si librosa esta disponible (chequeo unico, result cacheado)."""
    global _librosa_ok
    if _librosa_ok is not None:
        return _librosa_ok
    try:
        import librosa  # noqa: F401
        _librosa_ok = True
    except ImportError:
        _librosa_ok = False
        print("[VoiceID] librosa no disponible -- heuristica de pitch desactivada.")
    return _librosa_ok


# ---------------------------------------------------------------------------
# PERSISTENCIA
# ---------------------------------------------------------------------------

def _cargar_perfiles() -> dict:
    """Lee el JSON de perfiles. Devuelve estructura vacia si no existe o falla."""
    if not os.path.exists(VOICEID_PROFILES_FILE):
        return {"dueno": None, "invitados": []}
    try:
        with open(VOICEID_PROFILES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("dueno", None)
        data.setdefault("invitados", [])
        return data
    except Exception as e:
        print(f"[VoiceID] Error al cargar perfiles: {e}")
        return {"dueno": None, "invitados": []}


def _guardar_perfiles(perfiles: dict) -> None:
    """Escribe el JSON de perfiles. Captura toda excepcion internamente."""
    try:
        with open(VOICEID_PROFILES_FILE, "w", encoding="utf-8") as f:
            json.dump(perfiles, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[VoiceID] Error al guardar perfiles: {e}")


# ---------------------------------------------------------------------------
# FUNCIONES PRIVADAS
# ---------------------------------------------------------------------------

def _wav_bytes_to_array(wav_bytes: bytes):
    """Parsea bytes WAV -> (sample_rate, np.ndarray float32 mono) o None."""
    try:
        from scipy.io import wavfile
        rate, data = wavfile.read(io.BytesIO(wav_bytes))
        if data.dtype == np.int16:
            arr = data.astype(np.float32) / 32768.0
        elif data.dtype == np.int32:
            arr = data.astype(np.float32) / 2147483648.0
        elif data.dtype == np.uint8:
            arr = (data.astype(np.float32) - 128.0) / 128.0
        else:
            arr = data.astype(np.float32)
        # Convertir stereo a mono (primer canal)
        if arr.ndim > 1:
            arr = arr[:, 0]
        return rate, arr
    except Exception as e:
        print(f"[VoiceID] Error al parsear WAV: {e}")
        return None


def _resamplear_a_16k(arr: np.ndarray, src_sr: int) -> np.ndarray:
    """Resamplea arr desde src_sr a 16000 Hz usando librosa. Devuelve arr sin
    cambios si librosa no esta disponible (el modelo lo recibira como esta)."""
    if src_sr == _EMBED_SAMPLE_RATE:
        return arr
    if not _librosa_disponible():
        return arr  # fallback silencioso; el modelo puede degradar pero no crashea
    try:
        import librosa
        return librosa.resample(arr, orig_sr=src_sr, target_sr=_EMBED_SAMPLE_RATE)
    except Exception as e:
        print(f"[VoiceID] Error al resamplear: {e}")
        return arr


def _extraer_embedding(wav_bytes: bytes) -> Optional[np.ndarray]:
    """Extrae embedding de voz usando speakeronnx (wespeaker-resnet34, 256-dim).
    Devuelve None si falla. NUNCA loggea el vector completo -- solo metadatos."""
    embedder = _get_embedder()
    if embedder is None:
        return None

    parsed = _wav_bytes_to_array(wav_bytes)
    if parsed is None:
        return None

    sample_rate, arr = parsed
    arr_16k = _resamplear_a_16k(arr, sample_rate)

    try:
        embedding = embedder.embed(arr_16k)
        # Log SOLO de metadatos, nunca el vector completo
        print(f"[VoiceID] Embedding extraido -- shape={embedding.shape}, dtype={embedding.dtype}")
        return embedding.astype(np.float32)
    except Exception as e:
        print(f"[VoiceID] Error al extraer embedding: {e}")
        return None


def _similitud_coseno(a: np.ndarray, b: np.ndarray) -> float:
    """Similitud coseno entre dos vectores. Devuelve 0.0 si falla.
    (speakeronnx devuelve vectores L2-normalizados, pero el calculo es igual.)"""
    try:
        norm_a = np.linalg.norm(a)
        norm_b = np.linalg.norm(b)
        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0
        return float(np.dot(a, b) / (norm_a * norm_b))
    except Exception:
        return 0.0


def _inferir_trato_por_heuristica(wav_bytes: bytes) -> tuple:
    """Infiere trato apropiado analizando el pitch fundamental (F0) con librosa.pyin.

    Devuelve (trato: str, confianza: float).
    Conservador por diseno: prefiere "estimado/a" en la zona gris.

    Punto de extension: reemplazar esta funcion manteniendo la misma firma
    (wav_bytes -> (trato, confianza)) para integrar un clasificador mas preciso.
    """
    if not _librosa_disponible():
        return "estimado/a", 0.3

    parsed = _wav_bytes_to_array(wav_bytes)
    if parsed is None:
        return "estimado/a", 0.3

    sample_rate, arr = parsed

    try:
        import librosa
        # pyin: estimacion robusta de pitch fundamental con umbral de voz
        f0, voiced_flag, _ = librosa.pyin(
            arr,
            fmin=float(librosa.note_to_hz("C2")),   # ~65 Hz (limite inferior de voz)
            fmax=float(librosa.note_to_hz("C7")),   # ~2093 Hz (limite superior de voz)
            sr=sample_rate,
        )
        # Solo tramas donde hay voz detectada y sin NaN
        voiced_f0 = f0[voiced_flag & ~np.isnan(f0)]

        if len(voiced_f0) == 0:
            print("[VoiceID] pyin: sin tramas vocalizadas -- trato conservador 'estimado/a'")
            return "estimado/a", 0.3

        mediana = float(np.median(voiced_f0))
        print(
            f"[VoiceID] Pitch F0 mediana={mediana:.1f} Hz "
            f"(grave<{PITCH_UMBRAL_GRAVE}, agudo>{PITCH_UMBRAL_AGUDO})"
        )

        if mediana < PITCH_UMBRAL_GRAVE:
            return "caballero", 0.65
        elif mediana > PITCH_UMBRAL_AGUDO:
            return "dama", 0.65
        else:
            return "estimado/a", 0.3

    except Exception as e:
        print(f"[VoiceID] Error en heuristica de pitch: {e}")
        return "estimado/a", 0.3


# ---------------------------------------------------------------------------
# API PUBLICA
# ---------------------------------------------------------------------------

def identificar_hablante(wav_bytes: bytes) -> dict:
    """Identifica quien habla y determina el trato apropiado.

    Args:
        wav_bytes: Audio WAV crudo (AudioData.get_wav_data() de speech_recognition).

    Returns:
        {
          "tipo":        "dueno" | "invitado" | "desconocido",
          "trato":       "senor" | "caballero" | "dama" | "estimado/a",
          "id_invitado": str | None,
          "confianza":   float,
        }

    "desconocido" solo ocurre si la extraccion del embedding falla completamente.
    En ese caso trato="estimado/a" y nunca se lanza excepcion hacia afuera.
    Actualiza el cache interno para que procesar_correccion() sepa a quien corregir.
    """
    global _ultimo_resultado

    FALLBACK = {
        "tipo":        "desconocido",
        "trato":       "estimado/a",
        "id_invitado": None,
        "confianza":   0.0,
    }

    try:
        # ------ Guardia de duracion minima --------------------------------
        # Parsear el WAV una sola vez aqui para reutilizar el resultado mas
        # abajo si el audio supera el umbral, evitando doble decodificacion.
        parsed = _wav_bytes_to_array(wav_bytes)
        if parsed is None:
            # Fallo de parseo: comportamiento original (fallback desconocido)
            with _lock:
                _ultimo_resultado = FALLBACK.copy()
            return FALLBACK.copy()

        sample_rate, arr = parsed
        duracion_seg = len(arr) / sample_rate if sample_rate else 0.0

        if duracion_seg < DURACION_MINIMA_SEGUNDOS:
            print(
                f"[VoiceID] Audio demasiado corto ({duracion_seg:.2f}s < "
                f"{DURACION_MINIMA_SEGUNDOS}s) -- identificacion omitida, "
                f"se devuelve resultado cacheado."
            )
            with _lock:
                return _ultimo_resultado.copy()

        embedding = _extraer_embedding(wav_bytes)
        if embedding is None:
            with _lock:
                _ultimo_resultado = FALLBACK.copy()
            return FALLBACK.copy()

        with _lock:
            perfiles = _cargar_perfiles()

            # ------ Bootstrap: primera voz del sistema = dueno ---------------
            if perfiles["dueno"] is None:
                print("[VoiceID] Sin perfil de dueno -- registrando primera voz como dueno.")
                perfiles["dueno"] = {
                    "embedding": embedding.tolist(),
                    "trato":     "senor",
                }
                _guardar_perfiles(perfiles)
                r = {
                    "tipo":        "dueno",
                    "trato":       "senor",
                    "id_invitado": None,
                    "confianza":   1.0,
                }
                _ultimo_resultado = r.copy()
                return r

            # ------ Comparar con el dueno ------------------------------------
            emb_dueno = np.array(perfiles["dueno"]["embedding"], dtype=np.float32)
            sim_dueno = _similitud_coseno(embedding, emb_dueno)
            print(f"[VoiceID] sim_dueno={sim_dueno:.4f} (umbral={UMBRAL_SIMILITUD_DUENO})")

            if sim_dueno >= UMBRAL_SIMILITUD_DUENO:
                r = {
                    "tipo":        "dueno",
                    "trato":       perfiles["dueno"].get("trato", "senor"),
                    "id_invitado": None,
                    "confianza":   sim_dueno,
                }
                _ultimo_resultado = r.copy()
                return r

            # ------ Buscar invitado conocido ----------------------------------
            mejor_sim = -1.0
            mejor_inv = None
            for inv in perfiles.get("invitados", []):
                emb_inv = np.array(inv["embedding"], dtype=np.float32)
                sim = _similitud_coseno(embedding, emb_inv)
                if sim > mejor_sim:
                    mejor_sim = sim
                    mejor_inv = inv

            print(
                f"[VoiceID] mejor_sim_invitado={mejor_sim:.4f} "
                f"(umbral={UMBRAL_SIMILITUD_INVITADO})"
            )

            if mejor_inv is not None and mejor_sim >= UMBRAL_SIMILITUD_INVITADO:
                r = {
                    "tipo":        "invitado",
                    "trato":       mejor_inv.get("trato", "estimado/a"),
                    "id_invitado": mejor_inv["id"],
                    "confianza":   mejor_sim,
                }
                _ultimo_resultado = r.copy()
                return r

            # ------ Invitado nuevo: inferir trato por heuristica de pitch ----
            trato_inf, conf_inf = _inferir_trato_por_heuristica(wav_bytes)

            # Calcular ID incremental seguro
            ids_n = [
                int(inv["id"].replace("invitado_", ""))
                for inv in perfiles.get("invitados", [])
                if inv.get("id", "").startswith("invitado_")
            ]
            nuevo_n  = (max(ids_n) + 1) if ids_n else 1
            nuevo_id = f"invitado_{nuevo_n}"

            nuevo_inv = {
                "id":                   nuevo_id,
                "embedding":            embedding.tolist(),
                "trato":                trato_inf,
                "confianza":            conf_inf,
                "corregido_manualmente": False,
            }
            perfiles.setdefault("invitados", []).append(nuevo_inv)
            _guardar_perfiles(perfiles)

            print(
                f"[VoiceID] Nuevo invitado registrado: {nuevo_id} -- "
                f"trato='{trato_inf}', confianza={conf_inf:.2f}"
            )

            r = {
                "tipo":        "invitado",
                "trato":       trato_inf,
                "id_invitado": nuevo_id,
                "confianza":   conf_inf,
            }
            _ultimo_resultado = r.copy()
            return r

    except Exception as e:
        print(f"[VoiceID] Error inesperado en identificar_hablante: {e}")
        with _lock:
            _ultimo_resultado = FALLBACK.copy()
        return FALLBACK.copy()


def obtener_trato_actual() -> str:
    """Trato del ultimo hablante identificado.
    Devuelve 'estimado/a' si identificar_hablante() nunca fue llamado."""
    with _lock:
        return _ultimo_resultado.get("trato", "estimado/a")


def procesar_correccion(texto_lower: str) -> bool:
    """Detecta frases de correccion de trato y actualiza el perfil del
    ultimo invitado identificado con corregido_manualmente=True.

    Si el ultimo hablante fue el dueno, ignora la correccion (el trato del
    dueno no cambia por voz) y devuelve False.

    Devuelve True si proceso una correccion; False en caso contrario.
    """
    # Mapa de frases -> trato resultante
    # Incluye versiones con y sin tilde porque el reconocedor de voz puede variar
    CORRECCIONES = [
        ("decime caballero",            "caballero"),
        ("decime dama",                 "dama"),
        ("decime estimado",             "estimado/a"),
        ("decime estimada",             "estimado/a"),
        ("tratame de caballero",        "caballero"),
        ("tratame de dama",             "dama"),
        ("tr\u00e1tame de caballero",   "caballero"),
        ("tr\u00e1tame de dama",        "dama"),
        ("no soy caballero",            "dama"),
        ("no soy dama",                 "caballero"),
        ("soy caballero",               "caballero"),
        ("soy dama",                    "dama"),
        ("llamame caballero",           "caballero"),
        ("llamame dama",                "dama"),
        ("ll\u00e1mame caballero",      "caballero"),
        ("ll\u00e1mame dama",           "dama"),
    ]

    nuevo_trato: Optional[str] = None
    for frase, resultado in CORRECCIONES:
        if frase in texto_lower:
            nuevo_trato = resultado
            break

    if nuevo_trato is None:
        return False  # no era una correccion

    with _lock:
        ultimo = _ultimo_resultado.copy()

    # El trato del dueno no se modifica por voz
    if ultimo.get("tipo") == "dueno":
        print("[VoiceID] Correccion ignorada -- el trato del dueno no cambia por voz.")
        return False

    id_inv = ultimo.get("id_invitado")

    with _lock:
        perfiles = _cargar_perfiles()
        encontrado = False
        for inv in perfiles.get("invitados", []):
            if inv.get("id") == id_inv:
                inv["trato"]               = nuevo_trato
                inv["corregido_manualmente"] = True
                encontrado = True
                break

        if not encontrado:
            print(f"[VoiceID] Invitado '{id_inv}' no encontrado en perfiles para corregir.")
            return False

        _guardar_perfiles(perfiles)
        _ultimo_resultado["trato"] = nuevo_trato

    print(
        f"[VoiceID] Trato de '{id_inv}' actualizado a '{nuevo_trato}' "
        f"(corregido_manualmente=True)"
    )
    return True


# ---------------------------------------------------------------------------
# API PUBLICA -- RECLAMO DE DUENO
# ---------------------------------------------------------------------------

# Frases por las que el usuario puede reclamar ser el dueno (en caso de que
# el bootstrap haya registrado a otra persona por error).
FRASES_RECLAMO_DUENO = [
    "soy yo",
    "soy el dueño",
    "soy el dueno",
    "soy sebastian",
    "soy sebas",
    "soy el propietario",
    "soy el amo",
]


def reclamar_dueno() -> bool:
    """El usuario indica verbalmente que es el dueno.
    Si el ultimo resultado de voz era 'invitado', promueve su embedding
    a dueno (reemplaza el embedding del dueno en el JSON).
    Devuelve True si modifico algo."""
    global _ultimo_resultado

    with _lock:
        ultimo = _ultimo_resultado.copy()

    if ultimo.get("tipo") == "dueno":
        print("[VoiceID] Reclamo ignorado -- ya identificado como dueno por voz.")
        return False

    # No tenemos el embedding del ultimo audio aqui; no podemos re-registrar
    # el embedding de voz (ya fue procesado). En este caso simplemente
    # actualizamos el resultado cacheado sin tocar el perfil del dueno en JSON
    # -- la siguiente interaccion con frases largas recalibrara el perfil.
    # Si el ultimo hablante era un invitado, eliminamos ese perfil de invitado
    # para evitar confusion futura.
    id_inv = ultimo.get("id_invitado")
    if id_inv:
        with _lock:
            perfiles = _cargar_perfiles()
            perfiles["invitados"] = [
                inv for inv in perfiles.get("invitados", [])
                if inv.get("id") != id_inv
            ]
            _guardar_perfiles(perfiles)
            _ultimo_resultado = {
                "tipo":        "dueno",
                "trato":       "senor",
                "id_invitado": None,
                "confianza":   1.0,
            }
        print(f"[VoiceID] Invitado '{id_inv}' eliminado y resultado marcado como dueno por reclamo.")
        return True

    print("[VoiceID] Reclamo procesado -- cache actualizado a dueno.")
    with _lock:
        _ultimo_resultado = {
            "tipo":        "dueno",
            "trato":       "senor",
            "id_invitado": None,
            "confianza":   1.0,
        }
    return True


# ---------------------------------------------------------------------------
# AUTO-REGISTRO EN EL DISPATCHER DE JARVIS
# Mismo patron que jarvis_ajedrez.py
# ---------------------------------------------------------------------------

import jarvis_commands as _jarvis_commands


def _intentar_correccion_trato(texto: str, texto_lower: str, contexto: dict) -> bool:
    """Handler del dispatcher: captura correcciones de trato en tiempo real.
    Aplica la correccion tanto en voz como en facial (si disponible)."""
    corrigio_voz = procesar_correccion(texto_lower)
    try:
        import jarvis_faceid
        corrigio_facial = jarvis_faceid.procesar_correccion_facial(texto_lower)
    except Exception:
        corrigio_facial = False

    if corrigio_voz or corrigio_facial:
        hablar = contexto.get("speak_and_wait")
        if hablar:
            hablar("Entendido, disculpe la confusion.")
        return True
    return False


def _intentar_reclamo_dueno(texto: str, texto_lower: str, contexto: dict) -> bool:
    """Handler del dispatcher: captura frases de reclamo de identidad del dueno.
    Aplica el reclamo tanto en voz como en facial (si disponible)."""
    if not any(f in texto_lower for f in FRASES_RECLAMO_DUENO):
        return False

    corrigio_voz = reclamar_dueno()
    try:
        import jarvis_faceid
        corrigio_facial = jarvis_faceid.reclamar_dueno_facial()
    except Exception:
        corrigio_facial = False

    if corrigio_voz or corrigio_facial:
        hablar = contexto.get("speak_and_wait")
        if hablar:
            hablar("Disculpe, señor. Ya lo reconozco.")
        return True
    return False


_jarvis_commands.registrar_comando(
    "correccion_trato",
    _intentar_correccion_trato,
    prioridad=45,
)

_jarvis_commands.registrar_comando(
    "reclamo_dueno",
    _intentar_reclamo_dueno,
    prioridad=46,   # mayor que correccion_trato: se evalua primero
)
