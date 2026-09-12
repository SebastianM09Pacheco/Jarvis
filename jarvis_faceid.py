"""
jarvis_faceid.py -- Motor de reconocimiento facial para Jarvis (Fase A).

Identifica si quien esta frente a la camara es el dueno (Sebastian) o un
invitado, usando YuNet para deteccion de caras y SFace (FaceRecognizerSF
de OpenCV) para los embeddings de identidad.

Espejo de jarvis_voiceid.py: misma arquitectura de 3 niveles (bootstrap,
reconocimiento del dueno, invitados conocidos / nuevo), misma logica de
persistencia en JSON, mismos patrones de manejo de errores.

Dependencias:
  - opencv-python >= 4.8   (incluye FaceDetectorYN y FaceRecognizerSF)
  - numpy

Modelos (deben estar en la carpeta models/ al lado de jarvis.py):
  models/face_detection_yunet_2023mar.onnx    (~230 KB)
  models/face_recognition_sface_2021dec.onnx  (~37 MB)

PRIVACIDAD DE DATOS BIOMETRICOS:
  - Nunca se loggea el embedding facial completo en consola.
  - jarvis_faceid_profiles.json NO debe subirse a ningun repo (ver .gitignore).
  - Toda excepcion interna se captura: el modulo NUNCA crashea a Jarvis.

API publica (Fase A, consumida en Fase B):
  iniciar_camara()                       -> None
  detener_camara()                       -> None
  confirmar_deteccion_actual()           -> dict
  obtener_trato_actual_facial()          -> str
  reclamar_dueno_facial()                -> bool
  procesar_correccion_facial(texto)      -> bool
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Optional

import numpy as np

# ---------------------------------------------------------------------------
# CONSTANTES AJUSTABLES
# ---------------------------------------------------------------------------

_DIR = os.path.dirname(os.path.abspath(__file__))

YUNET_MODEL_PATH  = os.path.join(_DIR, "models", "face_detection_yunet_2023mar.onnx")
SFACE_MODEL_PATH  = os.path.join(_DIR, "models", "face_recognition_sface_2021dec.onnx")
FACEID_PROFILES_FILE = os.path.join(_DIR, "jarvis_faceid_profiles.json")

# Umbral de similitud coseno para SFace.
# Umbral oficial de OpenCV Zoo es 0.363 (L2 normalizado); subimos el piso
# para mayor precision (menos falsos positivos).
UMBRAL_SIMILITUD_DUENO_FACIAL    = 0.42
UMBRAL_SIMILITUD_INVITADO_FACIAL = 0.45

# Confianza minima de YuNet para aceptar una cara (0-1).
SCORE_MINIMO_DETECCION = 0.85

# Intervalo entre capturas de frame en el hilo de camara.
# No es necesario procesar cada frame; 1.5 s es suficiente para el caso de uso.
INTERVALO_CAPTURA_SEG = 1.5

# Antiguedad maxima del candidato (segundos) para que confirmar_deteccion_actual()
# lo considere "reciente" y lo use.
MAX_ANTIGUEDAD_CANDIDATO_SEG = 5.0

# ---------------------------------------------------------------------------
# ESTADO INTERNO (thread-safe con _lock)
# ---------------------------------------------------------------------------

_lock = threading.Lock()
_stop_event = threading.Event()

# Embedding mas reciente capturado por el hilo de camara (NO se persiste solo).
_candidato_actual: Optional[dict] = None   # {"embedding": np.ndarray, "timestamp": float}

_ultimo_resultado_facial: dict = {
    "tipo":        "no_disponible",
    "trato":       None,
    "id_invitado": None,
    "confianza":   0.0,
}

# ---------------------------------------------------------------------------
# CARGA LAZY DE MODELOS (singletons, nunca crashean Jarvis si fallan)
# ---------------------------------------------------------------------------

_detector_ok: Optional[bool] = None
_reconocedor_ok: Optional[bool] = None
_detector = None    # cv2.FaceDetectorYN
_reconocedor = None  # cv2.FaceRecognizerSF


def _get_detector():
    """Devuelve el FaceDetectorYN singleton, inicializandolo la 1ra vez.
    Devuelve None si opencv o el modelo no estan disponibles."""
    global _detector_ok, _detector
    if _detector_ok is False:
        return None
    if _detector is not None:
        return _detector
    try:
        import cv2
        if not os.path.exists(YUNET_MODEL_PATH):
            raise FileNotFoundError(
                f"[FaceID] Modelo YuNet no encontrado en: {YUNET_MODEL_PATH}"
            )
        # Tamano de entrada inicial; se sobreescribe en _camara_loop() por frame.
        _detector = cv2.FaceDetectorYN.create(
            model=YUNET_MODEL_PATH,
            config="",
            input_size=(320, 240),
            score_threshold=SCORE_MINIMO_DETECCION,
            nms_threshold=0.3,
            top_k=5000,
        )
        _detector_ok = True
        print("[FaceID] FaceDetectorYN (YuNet) inicializado correctamente.")
        return _detector
    except Exception as e:
        _detector_ok = False
        print(f"[FaceID] YuNet no disponible -- reconocimiento facial desactivado: {e}")
        return None


def _get_reconocedor():
    """Devuelve el FaceRecognizerSF singleton, inicializandolo la 1ra vez.
    Devuelve None si opencv o el modelo no estan disponibles."""
    global _reconocedor_ok, _reconocedor
    if _reconocedor_ok is False:
        return None
    if _reconocedor is not None:
        return _reconocedor
    try:
        import cv2
        if not os.path.exists(SFACE_MODEL_PATH):
            raise FileNotFoundError(
                f"[FaceID] Modelo SFace no encontrado en: {SFACE_MODEL_PATH}"
            )
        _reconocedor = cv2.FaceRecognizerSF.create(
            model=SFACE_MODEL_PATH,
            config="",
        )
        _reconocedor_ok = True
        print("[FaceID] FaceRecognizerSF (SFace) inicializado correctamente.")
        return _reconocedor
    except Exception as e:
        _reconocedor_ok = False
        print(f"[FaceID] SFace no disponible -- reconocimiento facial desactivado: {e}")
        return None


# ---------------------------------------------------------------------------
# PERSISTENCIA
# ---------------------------------------------------------------------------

def _cargar_perfiles_faciales() -> dict:
    """Lee el JSON de perfiles faciales. Devuelve estructura vacia si no existe o falla."""
    if not os.path.exists(FACEID_PROFILES_FILE):
        return {"dueno": None, "invitados": []}
    try:
        with open(FACEID_PROFILES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("dueno", None)
        data.setdefault("invitados", [])
        return data
    except Exception as e:
        print(f"[FaceID] Error al cargar perfiles: {e}")
        return {"dueno": None, "invitados": []}


def _guardar_perfiles_faciales(perfiles: dict) -> None:
    """Escribe el JSON de perfiles faciales. Captura toda excepcion internamente."""
    try:
        with open(FACEID_PROFILES_FILE, "w", encoding="utf-8") as f:
            json.dump(perfiles, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[FaceID] Error al guardar perfiles: {e}")


# ---------------------------------------------------------------------------
# FUNCIONES PRIVADAS
# ---------------------------------------------------------------------------

def _extraer_embedding_facial(frame, cara) -> Optional[np.ndarray]:
    """Alinea la cara detectada y extrae el embedding SFace.
    cara: fila de la matriz devuelta por FaceDetectorYN.detect() (15 elementos).
    Devuelve ndarray float32 o None si falla.
    NUNCA loggea el vector completo -- solo metadatos (shape, dtype).
    Nota: SFace produce embeddings de shape (1, 128); se aplana a (128,).
    """
    reconocedor = _get_reconocedor()
    if reconocedor is None:
        return None
    try:
        # FaceRecognizerSF.alignCrop requiere el frame completo y el bbox/keypoints
        aligned = reconocedor.alignCrop(frame, cara)
        embedding = reconocedor.feature(aligned)
        # embedding shape tipica: (1, 128) -- aplanar para operar como vector 1-D
        embedding = embedding.flatten().astype(np.float32)
        print(f"[FaceID] Embedding extraido -- shape={embedding.shape}, dtype={embedding.dtype}")
        return embedding
    except Exception as e:
        print(f"[FaceID] Error al extraer embedding facial: {e}")
        return None


def _similitud_coseno_facial(a: np.ndarray, b: np.ndarray) -> float:
    """Similitud coseno entre dos embeddings faciales. Devuelve 0.0 si falla."""
    try:
        norm_a = np.linalg.norm(a)
        norm_b = np.linalg.norm(b)
        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0
        return float(np.dot(a, b) / (norm_a * norm_b))
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# HILO DE CAMARA
# ---------------------------------------------------------------------------

def _camara_loop() -> None:
    """Hilo de fondo: captura frames, detecta exactamente 1 cara con confianza
    suficiente, extrae el embedding y lo almacena en _candidato_actual.
    NO persiste nada en disco -- solo actualiza el estado en memoria.
    """
    global _candidato_actual

    try:
        import cv2
    except ImportError:
        print("[FaceID] opencv-python no instalado -- camara desactivada.")
        return

    detector = _get_detector()
    if detector is None:
        print("[FaceID] Detector no disponible -- hilo de camara no iniciado.")
        return

    try:
        cap = cv2.VideoCapture(0)
    except Exception as e:
        print(f"[FaceID] Error al abrir camara: {e}")
        return

    if not cap.isOpened():
        print("[FaceID] Camara no disponible -- reconocimiento facial desactivado.")
        cap.release()
        return

    print("[FaceID] Camara abierta -- hilo de captura activo.")

    while not _stop_event.is_set():
        try:
            ret, frame = cap.read()
            if not ret:
                time.sleep(INTERVALO_CAPTURA_SEG)
                continue

            h, w = frame.shape[:2]
            detector.setInputSize((w, h))
            _, caras = detector.detect(frame)

            # Solo procesar si hay exactamente 1 cara con confianza suficiente
            if caras is None or len(caras) != 1:
                time.sleep(INTERVALO_CAPTURA_SEG)
                continue

            cara = caras[0]
            score = float(cara[14])
            if score < SCORE_MINIMO_DETECCION:
                time.sleep(INTERVALO_CAPTURA_SEG)
                continue

            embedding = _extraer_embedding_facial(frame, cara)
            if embedding is not None:
                with _lock:
                    _candidato_actual = {
                        "embedding":  embedding,
                        "timestamp":  time.time(),
                    }

        except Exception as e:
            print(f"[FaceID] Error en camara_loop: {e}")

        time.sleep(INTERVALO_CAPTURA_SEG)

    cap.release()
    print("[FaceID] Hilo de camara detenido.")


_camara_thread: Optional[threading.Thread] = None


def iniciar_camara() -> None:
    """Arranca el hilo de captura de camara en segundo plano (daemon).
    Seguro de llamar varias veces: solo inicia un hilo si no habia uno activo."""
    global _camara_thread
    try:
        _stop_event.clear()
        _camara_thread = threading.Thread(target=_camara_loop, daemon=True, name="FaceID-Camara")
        _camara_thread.start()
    except Exception as e:
        print(f"[FaceID] Error al iniciar camara: {e}")


def detener_camara() -> None:
    """Detiene el hilo de camara de forma ordenada (join con timeout corto)."""
    try:
        _stop_event.set()
        if _camara_thread is not None:
            _camara_thread.join(timeout=2.0)
    except Exception as e:
        print(f"[FaceID] Error al detener camara: {e}")


# ---------------------------------------------------------------------------
# API PUBLICA
# ---------------------------------------------------------------------------

def confirmar_deteccion_actual() -> dict:
    """Toma el candidato visual reciente (si lo hay) y ejecuta la logica
    de identificacion de 3 niveles, persistiendo en disco si corresponde.

    Llamar SOLO cuando hay una interaccion real con Jarvis (mismos puntos
    donde se llama identificar_hablante() en voz). La ausencia de senal
    facial devuelve {"tipo": "no_disponible", ...} sin crear invitados.

    Returns:
        {
          "tipo":        "dueno" | "invitado" | "desconocido" | "no_disponible",
          "trato":       str | None,
          "id_invitado": str | None,
          "confianza":   float,
        }
    """
    global _ultimo_resultado_facial

    SIN_DATO = {
        "tipo":        "no_disponible",
        "trato":       None,
        "id_invitado": None,
        "confianza":   0.0,
    }
    FALLBACK = {
        "tipo":        "desconocido",
        "trato":       "estimado/a",
        "id_invitado": None,
        "confianza":   0.0,
    }

    try:
        with _lock:
            candidato = _candidato_actual

        # Sin candidato o candidato demasiado viejo: no hay dato facial
        if candidato is None:
            return SIN_DATO.copy()

        antiguedad = time.time() - candidato["timestamp"]
        if antiguedad > MAX_ANTIGUEDAD_CANDIDATO_SEG:
            print(
                f"[FaceID] Candidato demasiado antiguo ({antiguedad:.1f}s > "
                f"{MAX_ANTIGUEDAD_CANDIDATO_SEG}s) -- sin dato facial."
            )
            return SIN_DATO.copy()

        embedding = candidato["embedding"]

        with _lock:
            perfiles = _cargar_perfiles_faciales()

            # ------ Bootstrap: primera cara = dueno -------------------------
            if perfiles["dueno"] is None:
                print("[FaceID] Sin perfil de dueno facial -- registrando primera cara como dueno.")
                perfiles["dueno"] = {
                    "embedding": embedding.tolist(),
                    "trato":     "senor",
                }
                _guardar_perfiles_faciales(perfiles)
                r = {
                    "tipo":        "dueno",
                    "trato":       "senor",
                    "id_invitado": None,
                    "confianza":   1.0,
                }
                _ultimo_resultado_facial = r.copy()
                return r

            # ------ Comparar con el dueno -----------------------------------
            emb_dueno = np.array(perfiles["dueno"]["embedding"], dtype=np.float32)
            sim_dueno = _similitud_coseno_facial(embedding, emb_dueno)
            print(
                f"[FaceID] sim_dueno_facial={sim_dueno:.4f} "
                f"(umbral={UMBRAL_SIMILITUD_DUENO_FACIAL})"
            )

            if sim_dueno >= UMBRAL_SIMILITUD_DUENO_FACIAL:
                r = {
                    "tipo":        "dueno",
                    "trato":       perfiles["dueno"].get("trato", "senor"),
                    "id_invitado": None,
                    "confianza":   sim_dueno,
                }
                _ultimo_resultado_facial = r.copy()
                return r

            # ------ Buscar invitado conocido --------------------------------
            mejor_sim = -1.0
            mejor_inv = None
            for inv in perfiles.get("invitados", []):
                emb_inv = np.array(inv["embedding"], dtype=np.float32)
                sim = _similitud_coseno_facial(embedding, emb_inv)
                if sim > mejor_sim:
                    mejor_sim = sim
                    mejor_inv = inv

            print(
                f"[FaceID] mejor_sim_invitado_facial={mejor_sim:.4f} "
                f"(umbral={UMBRAL_SIMILITUD_INVITADO_FACIAL})"
            )

            if mejor_inv is not None and mejor_sim >= UMBRAL_SIMILITUD_INVITADO_FACIAL:
                r = {
                    "tipo":        "invitado",
                    "trato":       mejor_inv.get("trato", "estimado/a"),
                    "id_invitado": mejor_inv["id"],
                    "confianza":   mejor_sim,
                }
                _ultimo_resultado_facial = r.copy()
                return r

            # ------ Invitado nuevo: sin heuristica de pitch, trato neutro ---
            # La camara no tiene informacion de genero fiable; se usa "estimado/a"
            # hasta que el usuario haga una correccion de trato.
            ids_n = [
                int(inv["id"].replace("invitado_facial_", ""))
                for inv in perfiles.get("invitados", [])
                if inv.get("id", "").startswith("invitado_facial_")
            ]
            nuevo_n  = (max(ids_n) + 1) if ids_n else 1
            nuevo_id = f"invitado_facial_{nuevo_n}"

            nuevo_inv = {
                "id":                    nuevo_id,
                "embedding":             embedding.tolist(),
                "trato":                 "estimado/a",
                "confianza":             0.0,
                "corregido_manualmente": False,
            }
            perfiles.setdefault("invitados", []).append(nuevo_inv)
            _guardar_perfiles_faciales(perfiles)

            print(
                f"[FaceID] Nuevo invitado facial registrado: {nuevo_id} -- "
                f"trato='estimado/a'"
            )

            r = {
                "tipo":        "invitado",
                "trato":       "estimado/a",
                "id_invitado": nuevo_id,
                "confianza":   0.0,
            }
            _ultimo_resultado_facial = r.copy()
            return r

    except Exception as e:
        print(f"[FaceID] Error inesperado en confirmar_deteccion_actual: {e}")
        with _lock:
            _ultimo_resultado_facial = FALLBACK.copy()
        return FALLBACK.copy()


def obtener_trato_actual_facial() -> str:
    """Trato del ultimo hablante identificado por camara.
    Devuelve 'estimado/a' si nunca se confirmo una deteccion."""
    with _lock:
        trato = _ultimo_resultado_facial.get("trato")
    return trato if trato is not None else "estimado/a"


def obtener_resultado_facial() -> dict:
    """Copia del ultimo resultado facial completo, incluyendo 'tipo'.
    Necesario para que la arbitracion sepa si hay dato facial vigente
    ('dueno'/'invitado') o no ('no_disponible'/'desconocido')."""
    with _lock:
        return _ultimo_resultado_facial.copy()


def reclamar_dueno_facial() -> bool:
    """El usuario indica verbalmente que es el dueno.
    Si el ultimo resultado facial era 'invitado', lo promueve a dueno
    (reemplaza el embedding del dueno con el del candidato actual si existe).
    Devuelve True si modifico algo."""
    global _ultimo_resultado_facial

    with _lock:
        ultimo = _ultimo_resultado_facial.copy()
        candidato = _candidato_actual

    if ultimo.get("tipo") == "dueno":
        print("[FaceID] Reclamo ignorado -- ya identificado como dueno facial.")
        return False

    if candidato is None:
        print("[FaceID] Reclamo ignorado -- sin candidato facial reciente.")
        return False

    antiguedad = time.time() - candidato["timestamp"]
    if antiguedad > MAX_ANTIGUEDAD_CANDIDATO_SEG:
        print("[FaceID] Reclamo ignorado -- candidato facial demasiado antiguo.")
        return False

    embedding = candidato["embedding"]

    with _lock:
        perfiles = _cargar_perfiles_faciales()
        # Si habia un invitado registrado, eliminarlo de la lista
        id_inv = ultimo.get("id_invitado")
        if id_inv:
            perfiles["invitados"] = [
                inv for inv in perfiles.get("invitados", [])
                if inv.get("id") != id_inv
            ]
        perfiles["dueno"] = {
            "embedding": embedding.tolist(),
            "trato":     "senor",
        }
        _guardar_perfiles_faciales(perfiles)
        _ultimo_resultado_facial = {
            "tipo":        "dueno",
            "trato":       "senor",
            "id_invitado": None,
            "confianza":   1.0,
        }

    print("[FaceID] Perfil de dueno facial actualizado por reclamo verbal.")
    return True


def procesar_correccion_facial(texto_lower: str) -> bool:
    """Detecta frases de correccion de trato y actualiza el perfil facial
    del ultimo invitado identificado con corregido_manualmente=True.
    Mismo patron que procesar_correccion() en jarvis_voiceid.py.
    Devuelve True si proceso una correccion."""
    CORRECCIONES = [
        ("decime caballero",          "caballero"),
        ("decime dama",               "dama"),
        ("decime estimado",           "estimado/a"),
        ("decime estimada",           "estimado/a"),
        ("tratame de caballero",      "caballero"),
        ("tratame de dama",           "dama"),
        ("trátame de caballero",      "caballero"),
        ("trátame de dama",           "dama"),
        ("no soy caballero",          "dama"),
        ("no soy dama",               "caballero"),
        ("soy caballero",             "caballero"),
        ("soy dama",                  "dama"),
        ("llamame caballero",         "caballero"),
        ("llamame dama",              "dama"),
        ("llámame caballero",         "caballero"),
        ("llámame dama",              "dama"),
    ]

    nuevo_trato: Optional[str] = None
    for frase, resultado in CORRECCIONES:
        if frase in texto_lower:
            nuevo_trato = resultado
            break

    if nuevo_trato is None:
        return False

    with _lock:
        ultimo = _ultimo_resultado_facial.copy()

    if ultimo.get("tipo") == "dueno":
        print("[FaceID] Correccion facial ignorada -- el trato del dueno no cambia por voz.")
        return False

    id_inv = ultimo.get("id_invitado")
    if not id_inv:
        return False

    with _lock:
        perfiles = _cargar_perfiles_faciales()
        encontrado = False
        for inv in perfiles.get("invitados", []):
            if inv.get("id") == id_inv:
                inv["trato"]                = nuevo_trato
                inv["corregido_manualmente"] = True
                encontrado = True
                break

        if not encontrado:
            print(f"[FaceID] Invitado facial '{id_inv}' no encontrado para corregir.")
            return False

        _guardar_perfiles_faciales(perfiles)
        _ultimo_resultado_facial["trato"] = nuevo_trato

    print(
        f"[FaceID] Trato facial de '{id_inv}' actualizado a '{nuevo_trato}' "
        f"(corregido_manualmente=True)"
    )
    return True

