from asyncio import windows_utils
import asyncio.proactor_events as _pev

# ── Workaround: Python bug bpo-39232 ────────────────────────────────────────
# On Windows, _ProactorBasePipeTransport.__del__ calls _warn() whose __repr__
# raises ValueError("I/O operation on closed pipe"). Python prints this as an
# "Exception ignored in" traceback that cannot be caught with warnings.filter.
# The fix is to wrap __del__ so the ValueError is swallowed silently.
_orig_del = _pev._ProactorBasePipeTransport.__del__

def _patched_del(self):
    try:
        _orig_del(self)
    except Exception:
        pass

_pev._ProactorBasePipeTransport.__del__ = _patched_del
# ────────────────────────────────────────────────────────────────────────────

import os
import re
import sys
import json
import time
import random
import queue
import datetime
import threading
import subprocess
import tkinter as tk
from tkinter import scrolledtext

import pyttsx3
import requests
import psutil
import pyautogui
import webbrowser
import urllib.parse
import urllib.request

from groq import Groq
import speech_recognition as sr
from dotenv import load_dotenv

import dateparser
from dateparser.search import search_dates
import wikipedia
import pytz
try:
    import jarvis_ajedrez
    JARVIS_AJEDREZ_DISPONIBLE = True
except ImportError:
    JARVIS_AJEDREZ_DISPONIBLE = False
    print("[Aviso]: jarvis_ajedrez no está disponible. El módulo de ajedrez no funcionará.")

# --- NUEVO (Fase 5): GameHub ---
try:
    from gamehub.integration.gamehub_client import (
        gh_abrir_juego,
        gh_buscar_juego,
        gh_listar_favoritos,
        gh_abrir_interfaz_completa,
    )
    GAMEHUB_DISPONIBLE = True
except ImportError:
    GAMEHUB_DISPONIBLE = False
    print("[Aviso]: gamehub no está disponible. Los comandos de GameHub no funcionarán.")
# --- FIN NUEVO (Fase 5) ---
# --- NUEVO: Modo Profesor ---
try:
    from modo_profesor.ui_pizarra import abrir_modo_profesor
    MODO_PROFESOR_DISPONIBLE = True
except ImportError:
    MODO_PROFESOR_DISPONIBLE = False
    print("[Aviso]: modo_profesor no disponible. Comandos del Modo Profesor desactivados.")
# --- FIN NUEVO: Modo Profesor ---

# --- Discord Rich Presence ---
try:
    from discord_presence import RichPresenceManager
    DISCORD_PRESENCE_DISPONIBLE = True
except ImportError:
    DISCORD_PRESENCE_DISPONIBLE = False
# --- FIN Discord Rich Presence ---

# Dependencias para control de volumen en Windows
from ctypes import cast, POINTER
from comtypes import CLSCTX_ALL
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

try:
    import win32gui
    import win32con
    PYWIN32_DISPONIBLE = True
except ImportError:
    PYWIN32_DISPONIBLE = False
    print("[Aviso]: pywin32 no está instalado. Instálalo con: pip install pywin32")

# ==========================================
# 1. CONFIGURACIÓN INICIAL Y VARIABLES
# ==========================================
# Cargar variables de entorno desde un archivo .env si existe
load_dotenv()

API_KEY = os.getenv("GROQ_API_KEY") 
NEWS_API_KEY = os.getenv("NEWS_API_KEY", "TU_NEWS_API_KEY")
# Clave de la API de YouTube v3 para obtener información de playlists y videos. Configurar en el archivo .env
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY")

# Constantes para la ejecución de Brave
BRAVE_EXE = os.getenv("BRAVE_EXE", r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe")

MODELO_IA = "groq/compound-mini"
PIPER_VOICE_MODEL = os.getenv("PIPER_VOICE_MODEL", "es_AR-daniela-high.onnx")
DISCORD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "TU_CLIENT_ID_AQUI")
PIPER_DISPONIBLE = False
_piper_voice = None
try:
    from piper import PiperVoice
    import sounddevice as sd
    if os.path.exists(PIPER_VOICE_MODEL):
        _piper_voice = PiperVoice.load(PIPER_VOICE_MODEL)
        PIPER_DISPONIBLE = True
        print("[Voz]: Piper TTS cargado correctamente.")
    else:
        print(f"[Aviso]: No se encontró el modelo de voz Piper en '{PIPER_VOICE_MODEL}'. Se usará pyttsx3 como respaldo.")
except ImportError:
    print("[Aviso]: piper-tts o sounddevice no están instalados. Se usará pyttsx3 como respaldo. Instala con: pip install piper-tts sounddevice")


def _piper_hablar(text):
    """Sintetiza y reproduce audio con Piper en streaming (chunk por chunk) para mínima latencia."""
    global stop_speaking_flag
    stream = None
    try:
        for chunk in _piper_voice.synthesize(text):
            if stop_speaking_flag:
                break
            if stream is None:
                stream = sd.RawOutputStream(
                    samplerate=chunk.sample_rate,
                    channels=chunk.sample_channels,
                    dtype='int16'
                )
                stream.start()
            stream.write(chunk.audio_int16_bytes)
    finally:
        if stream is not None:
            stream.stop()
            stream.close()



_default_system_prompt = (
    "Eres Jarvis, un asistente de IA muy avanzado estilo Iron Man. "
    "Eres educado, directo e inteligente. "
    "IMPORTANTE: Da tus respuestas en texto plano sin asteriscos ni markdown. "
    "Tienes acceso al historial de interacciones, incluyendo comandos locales "
    "(clima, hora, alarmas) que ya has respondido. Úsalas si el usuario pregunta algo relacionado. "
    "CRÍTICO: Si no estás 100% seguro de una fecha, nombre propio, estadística o dato histórico "
    "específico, responde exactamente: 'No tengo certeza de ese dato específico, señor. "
    "Le recomiendo verificarlo.' Nunca inventes fechas, nombres, cifras ni datos concretos "
    "aunque suenen plausibles."
)

# Leer desde archivo externo si existe (para poder editarlo sin tocar el código)
SYSTEM_PROMPT = _default_system_prompt
if os.path.exists("jarvis_system_prompt.txt"):
    try:
        with open("jarvis_system_prompt.txt", "r", encoding="utf-8") as f:
            SYSTEM_PROMPT = f.read().strip()
    except Exception:
        pass

is_listening_active = True
is_speaking = False
zona_horaria_actual = pytz.timezone("America/Santo_Domingo")
formato_12h = True
alarma_sonando = False
chat_history = []
speak_queue = queue.Queue()
stop_speaking_flag = False
_ui_queue = queue.Queue()  # Cola thread-safe para actualizar la UI desde hilos secundarios

CHAT_HISTORY_FILE = "jarvis_historial.json"
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "jarvisNotification-seba")
CALENDAR_FILE = "jarvis_calendar.json"
modo_radio_activo = False

# ==========================================
# FUNCIONALIDAD 1 — SISTEMA DE MEMORIA DE ERRORES
# ==========================================
# Activar el failsafe de pyautogui siempre (mover el cursor a la esquina
# superior-izquierda aborta cualquier operación de pyautogui)
pyautogui.FAILSAFE = True

JARVIS_MEMORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jarvis_memory.json")

def registrar_error(funcionalidad, tarea, accion_fallida, error, porque="ninguna"):
    """Registra un error en jarvis_memory.json, manteniendo un máximo de 100 entradas."""
    try:
        if os.path.exists(JARVIS_MEMORY_FILE):
            with open(JARVIS_MEMORY_FILE, "r", encoding="utf-8") as f:
                memoria = json.load(f)
        else:
            memoria = {"errores": []}

        nuevo_error = {
            "fecha": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "funcionalidad": str(funcionalidad),
            "tarea": str(tarea),
            "accion_fallida": str(accion_fallida),
            "error": str(error),
            "porque": str(porque),
            "solucion_intentada": "ninguna"
        }
        memoria["errores"].append(nuevo_error)
        # Limitar a los últimos 100 errores
        memoria["errores"] = memoria["errores"][-100:]

        with open(JARVIS_MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(memoria, f, ensure_ascii=False, indent=2)
    except Exception as mem_exc:
        print(f"[Error registrar_error]: {mem_exc}")


def registrar_exito(funcionalidad, tarea, pasos, descripcion="ninguna"):
    """Registra una tarea completada exitosamente en jarvis_memory.json, manteniendo un máximo de 100 entradas."""
    try:
        if os.path.exists(JARVIS_MEMORY_FILE):
            with open(JARVIS_MEMORY_FILE, "r", encoding="utf-8") as f:
                memoria = json.load(f)
        else:
            memoria = {"errores": [], "exitos": []}

        if "exitos" not in memoria:
            memoria["exitos"] = []

        nuevo_exito = {
            "fecha": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "funcionalidad": str(funcionalidad),
            "tarea": str(tarea),
            "pasos": pasos,
            "descripcion": str(descripcion)
        }
        memoria["exitos"].append(nuevo_exito)
        # Limitar a los últimos 100 éxitos
        memoria["exitos"] = memoria["exitos"][-100:]

        with open(JARVIS_MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(memoria, f, ensure_ascii=False, indent=2)
    except Exception as mem_exc:
        print(f"[Error registrar_exito]: {mem_exc}")




WALLPAPER_ENGINE_EXE = os.getenv("WALLPAPER_ENGINE_EXE", r"C:\Program Files (x86)\Steam\steamapps\common\wallpaper_engine\wallpaper32.exe")

MODOS = {
    "judas": {
        "frase": "Activando el protocolo Judas. Preparado para lo peor, señor.",
        # El ID de la carpeta de workshop debes reemplazarlo con el del fondo exacto de Judas
        "wallpaper": r"C:\Program Files (x86)\Steam\steamapps\workshop\content\431960\3008513803\project.json"
    },
    "radio": {
        "frase": "",
        "mix_por_dia": {
            0: "https://www.youtube.com/watch?v=6ACl8s_tBzE&list=PLzsneJIDvK6p9epd5-NXAROkEEBbWroQW",
            1: "https://www.youtube.com/watch?v=6ACl8s_tBzE&list=PLzsneJIDvK6p9epd5-NXAROkEEBbWroQW",
            2: "https://www.youtube.com/watch?v=6ACl8s_tBzE&list=PLzsneJIDvK6p9epd5-NXAROkEEBbWroQW",
            3: "https://www.youtube.com/watch?v=6ACl8s_tBzE&list=PLzsneJIDvK6p9epd5-NXAROkEEBbWroQW",
            4: "https://www.youtube.com/watch?v=6ACl8s_tBzE&list=PLzsneJIDvK6p9epd5-NXAROkEEBbWroQW",
            5: "https://www.youtube.com/watch?v=wgvqiH7iCRo&list=PLzsneJIDvK6qasxfnn4rFFHdUBORCcvda",
            6: "https://www.youtube.com/watch?v=wgvqiH7iCRo&list=PLzsneJIDvK6qasxfnn4rFFHdUBORCcvda"
        }
    }
}

# Cargar historial guardado al iniciar
if os.path.exists(CHAT_HISTORY_FILE):
    try:
        with open(CHAT_HISTORY_FILE, "r", encoding="utf-8") as f:
            chat_history = json.load(f)
            # Limpiar historial si tiene el formato antiguo de Gemini
            if chat_history and "parts" in chat_history[0]:
                chat_history = []
    except Exception as e:
        print(f"[Aviso]: No se pudo cargar el historial anterior ({e})")

# ==========================================
# 2. MOTOR DE VOZ (TEXT-TO-SPEECH)
# ==========================================
def stop_jarvis_speaking():
    global stop_speaking_flag, is_speaking
    if not is_speaking:
        speak_queue.put("No estaba hablando jefe.")
        return
        
    stop_speaking_flag = True
    while not speak_queue.empty():
        try:
            speak_queue.get_nowait()
            speak_queue.task_done()
        except queue.Empty:
            break
    speak_queue.put("parando... disculpe.")

def speaker_thread_func():
    """Hilo encargado de reproducir voz secuencialmente sin bloquear la UI"""
    global is_speaking, stop_speaking_flag
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception as e:
        pass

    while True:
        text = speak_queue.get()
        stop_speaking_flag = False
        try:
            is_speaking = True
            try:
                if 'set_indicator' in globals(): set_indicator("speaking")
            except Exception:
                pass

            if PIPER_DISPONIBLE:
                _piper_hablar(text)
            else:
                # Respaldo: pyttsx3 (se usa solo si Piper no está disponible)
                # Inicialización statless por cada frase para evitar errores de loop en memoria
                engine = pyttsx3.init()
                voces_espanol = [v for v in engine.getProperty('voices') if 'spanish' in v.name.lower() or 'es_' in v.id.lower() or 'es-' in v.id.lower()]
                voz_seleccionada = next((v.id for v in voces_espanol if any(n in v.name.lower() for n in ['pablo', 'raul', 'david'])), voces_espanol[-1].id if voces_espanol else None)

                if voz_seleccionada: engine.setProperty('voice', voz_seleccionada)
                engine.setProperty('rate', 160)

                engine.say(text)
                engine.runAndWait()

                # Forzar limpieza
                del engine

        except Exception as e:
            print(f"[Error de Voz TTS]: {e}")
        finally:
            is_speaking = False
            try:
                if 'set_indicator' in globals(): set_indicator("idle" if is_listening_active else "off")
            except Exception:
                pass
            speak_queue.task_done()

threading.Thread(target=speaker_thread_func, daemon=True).start()

last_save_time = time.time()
def auto_save_history():
    global last_save_time, chat_history
    if time.time() - last_save_time > 300: # 5 minutos
        if len(chat_history) > 50:
            chat_history = chat_history[-50:]
        try:
            with open(CHAT_HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(chat_history, f, ensure_ascii=False, indent=4)
        except Exception as e:
            pass
        last_save_time = time.time()

def speak_and_wait(text):
    """Muestra el texto en pantalla y encola el audio de forma asíncrona (el nombre se mantiene por compatibilidad)."""
    append_to_chat("JARVIS", text)
    if 'telegram_reply' in globals() and globals().get('current_telegram_chat_id'): telegram_reply(globals()['current_telegram_chat_id'], text)
    
    global chat_history
    chat_history.append({"role": "assistant", "content": text})
    auto_save_history()
    
    clean_text = text.replace('*', '').replace('#', '').replace('_', '').replace('`', '').replace('~', '')
    clean_text = clean_text.replace('"', '').replace("'", '').replace('[', '').replace(']', '')
    
    # Control de volumen para el Modo Radio
    if modo_radio_activo:
        volumenes_anteriores = {}
        try:
            # Guardar el volumen actual y atenuar Brave/Chrome/Edge al 20%
            volumenes_anteriores = atenuar_volumen_navegadores(0.2)
        except Exception as e:
            # Si falla el control de volumen, Jarvis continúa hablando sin interrumpirse
            print(f"[Error control volumen - Radio]: {e}")
            
        # Esperar 0.5 segundos para una transición natural
        time.sleep(0.5)
        
        # Encolar el texto para hablar
        speak_queue.put(clean_text)
        
        # Esperar a que comience a hablar (con un tiempo de espera de seguridad de 2 segundos)
        start_wait = time.time()
        while not is_speaking and (time.time() - start_wait) < 2.0:
            time.sleep(0.05)
            
        # Con timeout de seguridad de 30 segundos:
        timeout_habla = time.time() + 30
        while is_speaking and time.time() < timeout_habla:
            time.sleep(0.05)
            
        # Esperar 0.5 segundos más tras finalizar el habla
        time.sleep(0.5)
        
        # Restaurar el nivel de volumen original de los navegadores
        if volumenes_anteriores:
            try:
                restaurar_volumen_navegadores(volumenes_anteriores)
            except Exception as e:
                print(f"[Error control volumen - Radio]: {e}")
    else:
        # Reproducir voz de forma estándar si el modo radio no está activo
        speak_queue.put(clean_text)

# ==========================================
# 3. HABILIDADES LOCALES / HERRAMIENTAS
# ==========================================
def play_on_youtube(song):
    """Busca una canción en YouTube y reproduce el primer video."""
    try:
        url = f"https://www.youtube.com/results?q={urllib.parse.quote(song)}"
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        response = requests.get(url, headers=headers, timeout=5)
        match = re.search(r'\"\/watch\?v=([a-zA-Z0-9_-]{11})', response.text)
        if match:
            video_url = "https://www.youtube.com/watch?v=" + match.group(1)
            webbrowser.open(video_url)
            return True
        else:
            webbrowser.open(url)
            return True
    except Exception as e:
        print(f"[Error YouTube]: {e}")
        return False

def get_weather(city):
    """Consulta el clima usando la API gratuita de Open-Meteo con detalles diarios"""
    try:
        geo_url = f"https://geocoding-api.open-meteo.com/v1/search?name={city}&count=1&language=es&format=json"
        geo_res = requests.get(geo_url, timeout=5).json()
        
        if not geo_res.get("results"):
            return f"No pude encontrar la ubicación de {city}."
            
        lat = geo_res["results"][0]["latitude"]
        lon = geo_res["results"][0]["longitude"]
        city_name = geo_res["results"][0].get("name", city)
        
        weather_url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current_weather=true&daily=temperature_2m_max,temperature_2m_min&timezone=auto"
        weather_res = requests.get(weather_url, timeout=5).json()
        
        temp = weather_res["current_weather"]["temperature"]
        code = weather_res["current_weather"].get("weathercode", 0)
        
        # Mapeo simple de WMO Weather interpretation codes
        condiciones = {
            0: "cielo despejado",
            1: "principalmente despejado", 2: "parcialmente nublado", 3: "nublado",
            45: "niebla", 48: "niebla escarchada",
            51: "llovizna ligera", 53: "llovizna moderada", 55: "llovizna densa",
            61: "lluvia leve", 63: "lluvia moderada", 65: "lluvia fuerte",
            71: "nieve ligera", 73: "nieve moderada", 75: "nieve fuerte",
            80: "chubascos leves", 81: "chubascos moderados", 82: "chubascos violentos",
            95: "tormenta", 96: "tormenta con granizo ligero", 99: "tormenta con granizo fuerte"
        }
        
        desc = condiciones.get(code, "condiciones variables")
        is_day = weather_res["current_weather"].get("is_day", 1)
        momento = "día" if is_day else "noche"
        
        try:
            temp_max = weather_res["daily"]["temperature_2m_max"][0]
            temp_min = weather_res["daily"]["temperature_2m_min"][0]
            extra_info = f" La máxima prevista para hoy es de {temp_max} y la mínima de {temp_min} grados."
        except Exception:
            extra_info = ""
            
        return f"El clima actual en {city_name} es de {temp} grados Celsius con {desc}, y es de {momento}.{extra_info}"
        
    except Exception as e:
        print(f"[Error Clima]: {e}")
        return "Ocurrió un error inesperado al consultar el clima."

def check_battery():
    """Verifica y retorna hablada el estado de la batería usando psutil"""
    battery = psutil.sensors_battery()
    if battery is None:
        speak_and_wait("Señor, no logro detectar una batería en este dispositivo.")
    else:
        estado = "se está cargando" if battery.power_plugged else "no está conectada a la corriente"
        speak_and_wait(f"Señor, la batería está al {battery.percent} por ciento y actualmente {estado}.")

def change_volume(action):
    """Sube, baja, silencia, maximiza o establece un porcentaje específico de volumen usando pycaw"""
    try:
        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        volume = cast(interface, POINTER(IAudioEndpointVolume))
        current = volume.GetMasterVolumeLevelScalar()
        
        if isinstance(action, int):
            level = max(0.0, min(1.0, action / 100.0))
            volume.SetMasterVolumeLevelScalar(level, None)
            speak_and_wait(f"Volumen establecido al {action} por ciento.")
        elif action == "subir":
            volume.SetMasterVolumeLevelScalar(min(1.0, current + 0.1), None)
            speak_and_wait("Volumen alzado, señor.")
        elif action == "bajar":
            volume.SetMasterVolumeLevelScalar(max(0.0, current - 0.1), None)
            speak_and_wait("Volumen disminuido.")
        elif action == "max":
            volume.SetMasterVolumeLevelScalar(1.0, None)
            speak_and_wait("Volumen al máximo nivel.")
        elif action == "silenciar":
            volume.SetMasterVolumeLevelScalar(0.0, None)
            speak_and_wait("Audio silenciado, señor.")
    except Exception as e:
        print(f"[Error Volumen]: {e}")
        speak_and_wait("Hubo un problema al intentar modificar el volumen.")

def take_screenshot():
    """Toma una captura de pantalla y la guarda en el escritorio"""
    try:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        filename = f"jarvis_captura_{timestamp}.png"
        filepath = os.path.join(os.path.expanduser('~'), 'Desktop', filename)
        pyautogui.screenshot(filepath)
        speak_and_wait(f"Captura de pantalla efectuada. Fue guardada en su escritorio como {filename}.")
    except Exception as e:
        print(f"[Error Captura]: {e}")
        speak_and_wait("Ocurrió un problema al intentar tomar la captura de pantalla.")

def read_news():
    """Lee las 3 noticias principales usando NewsAPI"""
    if not NEWS_API_KEY or "TU_NEWS" in NEWS_API_KEY:
        speak_and_wait("Señor, no he detectado su clave de API de noticias en el archivo punto env. Por favor configúrela primero.")
        return
        
    try:
        # Usamos el endpoint everything con una búsqueda general en español para asegurar resultados,
        # y añadimos un User-Agent ya que NewsAPI bloquea las peticiones de Python por defecto.
        url = f"https://newsapi.org/v2/everything?q=noticias OR mundo OR tecnología&language=es&sortBy=publishedAt&apiKey={NEWS_API_KEY}"
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
        res = requests.get(url, headers=headers, timeout=5).json()
        
        if res.get("status") == "ok":
            articulos = res.get("articles", [])[:3]
            if not articulos:
                speak_and_wait("No encontré titulares relevantes en este momento.")
                return
                
            speak_and_wait("Aquí están los enfoques principales de las noticias de hoy, señor:")
            for i, articulo in enumerate(articulos):
                speak_and_wait(f"Titular {i+1}: {articulo.get('title', 'Sin título')}.")
        else:
            speak_and_wait("Los servidores de noticias rechazaron la petición. Verifique su clave de acceso.")
    except Exception as e:
        print(f"[Error Noticias]: {e}")
        speak_and_wait("Ocurrió un error en mis bases de datos al buscar las noticias.")

def llamar_gemini_nativo(model_name, messages, temperature=0.7, max_tokens=None):
    """
    Función adaptadora nativa para usar modelos de Gemini (google-generativeai)
    con la misma estructura de entrada y salida esperada para OpenAI/Groq.
    """
    import google.generativeai as genai
    from PIL import Image
    import io
    import base64
    
    gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GROQ_API_KEY")
    genai.configure(api_key=gemini_key)
    
    contents = []
    system_instruction = None
    
    for m in messages:
        role = m.get("role")
        content = m.get("content")
        
        if role == "system":
            system_instruction = content
            continue
            
        gemini_role = "user" if role == "user" else "model"
        
        parts = []
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for part in content:
                if part.get("type") == "text":
                    parts.append(part.get("text", ""))
                elif part.get("type") == "image_url":
                    img_url = part.get("image_url", {}).get("url", "")
                    if img_url.startswith("data:image"):
                        try:
                            header, encoded = img_url.split(",", 1)
                            img_data = base64.b64decode(encoded)
                            img = Image.open(io.BytesIO(img_data))
                            parts.append(img)
                        except Exception as _ie:
                            print(f"[Gemini Adaptador] Error al procesar imagen: {_ie}")
        
        contents.append({
            "role": gemini_role,
            "parts": parts
        })
        
    config = {}
    if temperature is not None:
        config["temperature"] = temperature
    if max_tokens is not None:
        config["max_output_tokens"] = max_tokens
        
    pure_model = model_name
    if pure_model.startswith("models/"):
        pure_model = pure_model[7:]
        
    model = genai.GenerativeModel(
        model_name=pure_model,
        generation_config=config,
        system_instruction=system_instruction
    )
    
    response = model.generate_content(contents)
    
    class MessageMock:
        def __init__(self, content):
            self.content = content
            self.refusal = None
            
    class ChoiceMock:
        def __init__(self, content):
            self.message = MessageMock(content)
            self.finish_reason = "stop"
            
    class CompletionMock:
        def __init__(self, content):
            self.choices = [ChoiceMock(content)]
            
    return CompletionMock(response.text)


def ask_groq(text):
    """Llama a la API de Groq, llevando el contexto general de la charla."""
    global chat_history
    if len(chat_history) > 10:
        chat_history = chat_history[-10:]

    try:
        if not ("gemini-" in MODELO_IA):
            if not API_KEY or "TU_API_KEY" in API_KEY:
                speak_and_wait("Señor, no identifico la API Key de Groq en su archivo entorno. Por favor revíselo.")
                return

        # --- FUNCIONALIDAD 1: Inyectar los últimos errores en el system prompt (limitado) ---
        system_con_errores = SYSTEM_PROMPT
        try:
            if os.path.exists(JARVIS_MEMORY_FILE):
                with open(JARVIS_MEMORY_FILE, "r", encoding="utf-8") as _mf:
                    _memoria = json.load(_mf)
                _ultimos_errores = _memoria.get("errores", [])[-3:]  # Solo los 3 más recientes
                if _ultimos_errores:
                    _resumen = "; ".join(
                        f"[{e['fecha']}] {e['funcionalidad']}: {e['error'][:200]}"  # Max 200 chars por error
                        for e in _ultimos_errores
                    )
                    system_con_errores += (
                        f"\n\nErrores recientes: {_resumen}"
                    )
        except Exception:
            pass  # Si falla la lectura de memoria, continuar con el prompt normal
        # -------------------------------------------------------------------------

        # Inyectar fecha y hora actual para que el LLM pueda responder preguntas de tiempo
        meses_es = ["enero","febrero","marzo","abril","mayo","junio","julio","agosto","septiembre","octubre","noviembre","diciembre"]
        _ahora = datetime.datetime.now(zona_horaria_actual)
        _fmt = "%#I:%M %p" if formato_12h else "%H:%M"
        _ctx_tiempo = (
            f"Fecha y hora actuales: {_ahora.day} de {meses_es[_ahora.month-1]} de {_ahora.year}, "
            f"{_ahora.strftime(_fmt)}."
        )
        messages = [
            {"role": "system", "content": system_con_errores + "\n" + _ctx_tiempo}
        ] + chat_history
        
        if "gemini-" in MODELO_IA:
            completion = llamar_gemini_nativo(MODELO_IA, messages, temperature=0.7, max_tokens=1024)
        elif MODELO_IA.startswith("groq/"):  # Modelos nativos de Groq (ej: groq/compound)
            client = Groq(api_key=API_KEY)
            completion = client.chat.completions.create(
                model=MODELO_IA,
                messages=messages,
                temperature=0.7,
                max_tokens=1024,
                user="sebastian_pc"
            )
        elif "/" in MODELO_IA:  # Otros modelos con proveedor/modelo → OpenRouter
            from openai import OpenAI
            api_key_or = os.getenv("OPENROUTER_API_KEY") or API_KEY
            client = OpenAI(api_key=api_key_or, base_url="https://openrouter.ai/api/v1")
            completion = client.chat.completions.create(
                model=MODELO_IA,
                messages=messages,
                temperature=0.7,
                max_tokens=1024,
                user="sebastian_pc"
            )
        else:
            client = Groq(api_key=API_KEY)
            completion = client.chat.completions.create(
                model=MODELO_IA,
                messages=messages,
                temperature=0.7,
                max_tokens=1024,
                user="sebastian_pc"
            )
            
        if not hasattr(completion.choices[0].message, 'refusal'):
            completion.choices[0].message.refusal = None
        if completion.choices[0].message.refusal:
            speak_and_wait("Lo siento señor, he tenido que declinar esa solicitud debido a mis directivas de seguridad.")
            return
        else:
            reply = completion.choices[0].message.content
        # --- Filtrar razonamiento interno antes de hablar ---
        import re
        # 1. Eliminar bloques <think>...</think>
        reply = re.sub(r'<think>.*?</think>', '', reply, flags=re.DOTALL)
        # 2. Eliminar secciones "Pensamiento:" / "Thinking:" al inicio (hasta línea en blanco)
        reply = re.sub(
            r'^(Pensamiento|Thinking|Razonamiento|Chain of thought)[:\s].*?(?=\n\s*\n|\Z)',
            '', reply, flags=re.DOTALL | re.IGNORECASE
        )
        reply = reply.strip()
        # Si quedó vacío (solo era razonamiento), pedir al modelo una respuesta directa
        if not reply:
            reply = "Entendido, señor."
        speak_and_wait(reply)
    except Exception as e:
        print(f"[Error IA]: {e}")
        registrar_error("ask_groq", text, "client.chat.completions.create", str(e))
        speak_and_wait("Mis sistemas cognitivos están fallando. Posiblemente deba verificar mi conexión a la red o su clave de acceso.")

# --- SISTEMA DE CALENDARIO Y NOTIFICACIONES ---
def enviar_notificacion(titulo, mensaje, prioridad="high"):
    try:
        requests.post(
            f"https://ntfy.sh/{NTFY_TOPIC}",
            data=mensaje.encode('utf-8'),
            headers={"Title": titulo, "Priority": prioridad, "Tags": "alarm,clock"},
            timeout=5
        )
    except Exception:
        pass  # Si falla el envío, no pasa nada

def obtener_ruta_navegador():
    """Busca en el sistema de archivos rutas comunes de navegadores para lanzarlos en modo app."""
    import os
    rutas = [
        # Brave
        r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"),
        # Chrome
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        # Edge
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"
    ]
    for r in rutas:
        if os.path.exists(r):
            return r
    return None

def cerrar_ventana_video(titulo_video):
    """Cierra todas las instancias de Brave para limpiar antes del siguiente video."""
    try:
        subprocess.run(["taskkill", "/f", "/im", "brave.exe"], capture_output=True)
        time.sleep(1)
    except Exception as e:
        print(f"[Error cerrando Brave]: {e}")

def atenuar_volumen_navegadores(level):
    """Atenúa el volumen de Brave, Chrome y Edge al nivel especificado y devuelve sus volúmenes anteriores."""
    volumenes_anteriores = {}
    try:
        from pycaw.pycaw import AudioUtilities, ISimpleAudioVolume
        sessions = AudioUtilities.GetAllSessions()
        for session in sessions:
            if session.Process:
                p_name = session.Process.name().lower()
                if p_name in ["brave.exe", "chrome.exe", "msedge.exe"]:
                    volume = session._ctl.QueryInterface(ISimpleAudioVolume)
                    volumenes_anteriores[p_name] = volume.GetMasterVolume()
                    volume.SetMasterVolume(level, None)
    except Exception as e:
        print(f"[Error atenuando volumen del navegador]: {e}")
    return volumenes_anteriores

def restaurar_volumen_navegadores(volumenes_anteriores):
    """Restaura el volumen de los navegadores a sus niveles originales."""
    if not volumenes_anteriores:
        return
    try:
        from pycaw.pycaw import AudioUtilities, ISimpleAudioVolume
        sessions = AudioUtilities.GetAllSessions()
        for session in sessions:
            if session.Process:
                p_name = session.Process.name().lower()
                if p_name in volumenes_anteriores:
                    volume = session._ctl.QueryInterface(ISimpleAudioVolume)
                    volume.SetMasterVolume(volumenes_anteriores[p_name], None)
    except Exception as e:
        print(f"[Error restaurando volumen del navegador]: {e}")

def obtener_canciones_playlist(playlist_id):
    """Obtiene los videos de una playlist de YouTube y sus duraciones utilizando la API v3."""
    try:
        import googleapiclient.discovery
        
        # Construir el cliente de la API de YouTube
        youtube = googleapiclient.discovery.build("youtube", "v3", developerKey=YOUTUBE_API_KEY)
        
        video_items = []
        next_page_token = None
        
        # Obtener todos los elementos de la playlist (paginando si es necesario)
        while True:
            request = youtube.playlistItems().list(
                part="snippet,contentDetails",
                playlistId=playlist_id,
                maxResults=50,
                pageToken=next_page_token
            )
            response = request.execute()
            
            for item in response.get("items", []):
                video_id = item["contentDetails"]["videoId"]
                title = item["snippet"]["title"]
                video_items.append((video_id, title))
                
            next_page_token = response.get("nextPageToken")
            if not next_page_token:
                break
                
        results = []
        # Obtener las duraciones de los videos en lotes de 50 para optimizar llamadas
        for i in range(0, len(video_items), 50):
            chunk = video_items[i:i+50]
            video_ids = [item[0] for item in chunk]
            
            req = youtube.videos().list(
                part="contentDetails",
                id=",".join(video_ids)
            )
            resp = req.execute()
            
            durations = {}
            for video_detail in resp.get("items", []):
                vid_id = video_detail["id"]
                iso_duration = video_detail["contentDetails"]["duration"]
                
                # Parser manual de duración ISO 8601 a segundos
                hours = 0
                minutes = 0
                seconds = 0
                
                match_hours = re.search(r'(\d+)H', iso_duration)
                match_minutes = re.search(r'(\d+)M', iso_duration)
                match_seconds = re.search(r'(\d+)S', iso_duration)
                
                if match_hours:
                    hours = int(match_hours.group(1))
                if match_minutes:
                    minutes = int(match_minutes.group(1))
                if match_seconds:
                    seconds = int(match_seconds.group(1))
                    
                durations[vid_id] = hours * 3600 + minutes * 60 + seconds
                
            for video_id, title in chunk:
                duracion_segundos = durations.get(video_id, 0)
                results.append((video_id, title, duracion_segundos))
                
        return results
        
    except Exception as e:
        print(f"[Error YouTube API]: {e}")
        speak_and_wait("Señor, ha ocurrido un error al conectar con la API de YouTube. No he podido recuperar la lista de reproducción.")
        return []

titulo_radio_actual = None

def hilo_radio():
    """Hilo secundario que maneja la reproducción de la playlist y actúa de locutor entre canciones."""
    global titulo_radio_actual
    try:
        # Obtener el playlist_id de la URL del día actual
        dia_num = datetime.datetime.now().weekday()
        url = MODOS["radio"]["mix_por_dia"].get(dia_num)
        if not url:
            print("[Modo Radio]: No hay URL configurada para el día de hoy.")
            return
            
        match = re.search(r'[&?]list=([^&]+)', url)
        if not match:
            print("[Modo Radio]: No se pudo extraer el playlist ID de la URL.")
            return
            
        playlist_id = match.group(1)
        
        # Obtener las canciones de la playlist
        canciones = obtener_canciones_playlist(playlist_id)
        if not canciones:
            # Si obtener_canciones_playlist falló, la función interna ya avisó por voz y salimos
            return
            
        titulo_anterior = None
        ruta_nav = obtener_ruta_navegador()
        
        while modo_radio_activo:
            for idx, song in enumerate(canciones):
                if not modo_radio_activo:
                    return
                    
                video_id, titulo, duracion_segundos = song
                titulo_radio_actual = titulo
                
                # Validar que el ID de video sea seguro para evitar inyección de comandos en subprocess
                if not re.match(r"^[a-zA-Z0-9_-]{11}$", video_id):
                    print(f"[Error de Seguridad]: ID de video no válido detectado: {video_id}")
                    continue
                
                # Cerrar la canción anterior antes de reproducir la nueva
                if titulo_anterior:
                    cerrar_ventana_video(titulo_anterior)
                    time.sleep(0.5)
                
                song_url = f"https://www.youtube.com/watch?v={video_id}"
                
                # Abrir la canción actual en el navegador Brave con el perfil real del usuario
                if os.path.exists(BRAVE_EXE):
                    subprocess.Popen([  # nosemgrep
                        BRAVE_EXE,
                        "--profile-directory=Default",
                        song_url
                    ])
                else:
                    webbrowser.open_new(song_url)
                
                # Minimizar la ventana del navegador (Brave/Chrome/etc.) en segundo plano tras abrirse
                if not PYWIN32_DISPONIBLE:
                    pass  # Sin pywin32, simplemente no minimizamos
                else:
                    try:
                        time.sleep(1.5)
                        def enum_handler(hwnd, extra):
                            title = win32gui.GetWindowText(hwnd).lower()
                            busqueda = re.sub(r'[^a-zA-Z0-9\s]', '', titulo).lower().strip()[:15]
                            if (busqueda and busqueda in title) or "youtube" in title or "brave" in title:
                                win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
                        win32gui.EnumWindows(enum_handler, None)
                    except Exception as e:
                        print(f"[Error minimizando navegador]: {e}")
                
                # Esperar la duración de la canción chequeando modo_radio_activo cada 1 segundo para una respuesta rápida
                tiempo_transcurrido = 0
                while tiempo_transcurrido < duracion_segundos:
                    if not modo_radio_activo:
                        cerrar_ventana_video(titulo)
                        return
                    time.sleep(min(1, duracion_segundos - tiempo_transcurrido))
                    tiempo_transcurrido += 1
                    
                # Si el modo radio sigue activo al terminar la canción, hablar
                if not modo_radio_activo:
                    cerrar_ventana_video(titulo)
                    return
                    
                # Registrar el título actual para cerrarlo antes de la siguiente canción
                titulo_anterior = titulo
                
                # Elegir la frase del locutor
                if idx == len(canciones) - 1:
                    frase = "Hemos llegado al final de la lista, señor. Pero Radio Jarvis nunca para, volvemos desde el principio."
                else:
                    siguiente_cancion = canciones[idx + 1][1]
                    fmt = "%#I:%M %p" if formato_12h else "%H:%M"
                    hora_actual = datetime.datetime.now(zona_horaria_actual).strftime(fmt)
                    
                    frases_emision = [
                        f"Eso fue una joya. Ahora pasamos con {siguiente_cancion}. No cambie el dial, señor.",
                        f"Son las {hora_actual} y esto es Radio Jarvis. Le traemos {siguiente_cancion}.",
                        f"Desde los estudios de Radio Jarvis, ahora suena {siguiente_cancion}.",
                        f"No se mueva de ahí. Lo que viene es {siguiente_cancion}.",
                        f"Señor, el algoritmo ha seleccionado {siguiente_cancion}. Que lo disfrute.",
                        f"Y continuamos. Ahora le traemos {siguiente_cancion} en Radio Jarvis."
                    ]
                    frase = random.choice(frases_emision)
                    
                # Hablar
                speak_and_wait(frase)
                        
    except Exception as e:
        print(f"[Error Hilo Radio]: {e}")
    finally:
        if titulo_radio_actual:
            cerrar_ventana_video(titulo_radio_actual)
            titulo_radio_actual = None

def activar_modo(nombre_modo):
    modo = MODOS.get(nombre_modo.lower())
    if not modo:
        speak_and_wait(f"Lo siento, señor. No tengo configurado el perfil llamado {nombre_modo}.")
        return

    global modo_radio_activo, titulo_radio_actual
    # Desactivar la radio si estaba activa y se selecciona otro modo
    if modo_radio_activo and nombre_modo.lower() != "radio":
        modo_radio_activo = False
        if titulo_radio_actual:
            cerrar_ventana_video(titulo_radio_actual)
            titulo_radio_actual = None

    mix_por_dia = modo.get("mix_por_dia")
    if mix_por_dia:
        try:
            # Verificación de YOUTUBE_API_KEY para el modo radio
            if nombre_modo.lower() == "radio":
                if modo_radio_activo:
                    speak_and_wait("Señor, el modo radio ya se encuentra activo.")
                    return
                if not YOUTUBE_API_KEY:
                    speak_and_wait("Señor, no encuentro la clave de YouTube en el archivo de configuración. El modo radio no puede iniciarse.")
                    return
            
            dia_num = datetime.datetime.now().weekday()
            url = mix_por_dia.get(dia_num)
            
            dias_semana = {
                0: "lunes", 1: "martes", 2: "miércoles", 3: "jueves",
                4: "viernes", 5: "sábado", 6: "domingo"
            }
            dia_actual = dias_semana.get(dia_num, "día")
            
            frases_activacion = [
                f"Buenas, buenas. Aquí su servidor Jarvis, acompañándole en este {dia_actual}. Que disfrute la música, señor.",
                "Encendiendo los transmisores. Esto es Radio Jarvis, en el aire para usted.",
                "Bienvenido a Radio Jarvis, la única estación donde la IA pone el ritmo."
            ]
            
            speak_and_wait(random.choice(frases_activacion))
            
            # En la versión de la API de YouTube, el hilo_radio() abrirá los videos de forma ordenada uno por uno.
            # Por lo tanto, no abrimos la URL de la playlist completa aquí para evitar pestañas duplicadas.
            
            modo_radio_activo = True
            threading.Thread(target=hilo_radio, daemon=True).start()
            return
        except Exception as e:
            print(f"[Error Modo Radio]: {e}")
            speak_and_wait("Hubo un error al intentar iniciar el modo radio, señor.")
            return

    frase = modo.get("frase", f"Activando protocolo {nombre_modo}.")
    speak_and_wait(frase)

    vol = modo.get("volume")
    if vol:
        change_volume(vol)
        
    cmd_programa = modo.get("programa")
    if cmd_programa:
        try:
            subprocess.Popen(cmd_programa)
        except Exception as e:
            print(f"[Error Programa]: {e}")

    wallpaper = modo.get("wallpaper")
    if wallpaper:
        try:
            comando_wp = [WALLPAPER_ENGINE_EXE, "-control", "openWallpaper", "-file", wallpaper]
            subprocess.Popen(comando_wp)  # nosemgrep
        except Exception as e:
            print(f"[Error Wallpaper]: {e}")
            
    musica = modo.get("music")
    if musica:
        play_on_youtube(musica)

def cargar_eventos():
    if os.path.exists(CALENDAR_FILE):
        try:
            with open(CALENDAR_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []

def guardar_eventos(eventos):
    try:
        with open(CALENDAR_FILE, "w", encoding="utf-8") as f:
            json.dump(eventos, f, ensure_ascii=False, indent=4)
    except Exception as e:
        print(f"[Error JSON Calendario]: {e}")

def revisar_eventos():
    """Hilo de revisión con threading sin bloquear Jarvis. Revisa cada 30 segundos."""
    while True:
        eventos = cargar_eventos()
        ahora = datetime.datetime.now()
        modificado = False
        
        for evento in eventos:
            if evento.get('avisado'):
                continue
                
            try:
                fecha_evento = datetime.datetime.fromisoformat(evento['fecha_hora'])
                diferencia = (fecha_evento - ahora).total_seconds()
                
                # Avisar cuando falten 5 minutos (escala de 0 a 330 segundos)
                if 0 < diferencia <= 330:
                    mensaje = f"Señor, le recuerdo que en 5 minutos tiene programado: {evento['nombre']}."
                    speak_and_wait(mensaje)
                    enviar_notificacion("Recordatorio de Jarvis", mensaje)
                    
                    evento['avisado'] = True
                    modificado = True
                    
                    recurrente = evento.get('recurrente', 'ninguno')
                    if recurrente == 'diario':
                        nuevo_evento = evento.copy()
                        nuevo_evento['fecha_hora'] = (fecha_evento + datetime.timedelta(days=1)).isoformat()
                        nuevo_evento['avisado'] = False
                        eventos.append(nuevo_evento)
                    elif recurrente == 'semanal':
                        nuevo_evento = evento.copy()
                        nuevo_evento['fecha_hora'] = (fecha_evento + datetime.timedelta(days=7)).isoformat()
                        nuevo_evento['avisado'] = False
                        eventos.append(nuevo_evento)
                        
                elif diferencia < 0:
                    evento['avisado'] = True
                    modificado = True
                    
                    recurrente = evento.get('recurrente', 'ninguno')
                    if recurrente == 'diario':
                        nuevo_evento = evento.copy()
                        nuevo_evento['fecha_hora'] = (fecha_evento + datetime.timedelta(days=1)).isoformat()
                        nuevo_evento['avisado'] = False
                        eventos.append(nuevo_evento)
                    elif recurrente == 'semanal':
                        nuevo_evento = evento.copy()
                        nuevo_evento['fecha_hora'] = (fecha_evento + datetime.timedelta(days=7)).isoformat()
                        nuevo_evento['avisado'] = False
                        eventos.append(nuevo_evento)
                    
            except Exception as e:
                print(f"[Error revisando evento] {e}")
                
        if modificado:
            guardar_eventos(eventos)
            
        time.sleep(30)

def agregar_evento(texto_comando):
    texto = texto_comando.replace("jarvis", "").strip()
    
    for prefijo in ["agrega", "agrégame", "agregar", "añade", "añádeme", "añadir", "recuérdame", "recuerdame", "recordar", "recordarme", "pon", "poner", "programa", "programar", "una ", "un "]:
        if texto.lower().startswith(prefijo):
            texto = texto[len(prefijo):].strip()
            
    recurrente = "ninguno"
    if "todos los días" in texto.lower() or "cada día" in texto.lower() or "diario" in texto.lower():
        recurrente = "diario"
        texto = re.sub(r'todos los días|cada día|diario', '', texto, flags=re.IGNORECASE).strip()
    elif "todas las semanas" in texto.lower() or "cada semana" in texto.lower() or "semanal" in texto.lower():
        recurrente = "semanal"
        texto = re.sub(r'todas las semanas|cada semana|semanal', '', texto, flags=re.IGNORECASE).strip()

    fechas_encontradas = search_dates(texto, languages=['es'])
    
    if not fechas_encontradas:
        match_horas = re.search(r'en\s+(\d+)\s*hora', texto.lower())
        if match_horas:
            horas = int(match_horas.group(1))
            fecha_parseada = datetime.datetime.now() + datetime.timedelta(hours=horas)
            texto_fecha = match_horas.group(0)
        else:
            speak_and_wait("Lo siento, no pude entender para cuándo configurar la fecha del evento.")
            return
    else:
        texto_fecha, fecha_parseada = fechas_encontradas[-1]
    
    if fecha_parseada < datetime.datetime.now():
        if (datetime.datetime.now() - fecha_parseada).days > 0:
            fecha_parseada += datetime.timedelta(days=7)
        else:
            fecha_parseada += datetime.timedelta(days=1)
            
    nombre_evento = texto.replace(texto_fecha, "").strip()
    for suff in [" el", " al", " a", " para", " en", " a las", " para las", " el dia"]:
        if nombre_evento.endswith(suff):
            nombre_evento = nombre_evento[:-len(suff)]
            
    if not nombre_evento:
        nombre_evento = "Evento programado"
    
    evento = {
        "nombre": nombre_evento.capitalize(),
        "fecha_hora": fecha_parseada.isoformat(),
        "recurrente": recurrente,
        "avisado": False
    }
    
    eventos = cargar_eventos()
    eventos.append(evento)
    guardar_eventos(eventos)
    
    fecha_bonita = fecha_parseada.strftime("%d/%m/%Y a las %H:%M")
    speak_and_wait(f"He programado la actividad: {evento['nombre']}, para el {fecha_bonita}.")

def eliminar_evento(texto_comando):
    texto = texto_comando.lower().replace("cancela", "").replace("elimina", "").replace("mi ", "").replace("el ", "").replace("la ", "").replace("reunión", "").replace("reunion", "").replace("evento", "").strip()
    
    eventos = cargar_eventos()
    eventos_filtrados = []
    eliminado = False
    
    for evento in eventos:
        if not eliminado and (texto in evento["nombre"].lower() or texto in evento["fecha_hora"].lower()):
            eliminado = True
            continue
        eventos_filtrados.append(evento)
        
    if eliminado:
        guardar_eventos(eventos_filtrados)
        speak_and_wait("El evento ha sido cancelado y removido exitosamente de su agenda, señor.")
    else:
        speak_and_wait("No logré ubicar ningún evento con esa descripción que pueda cancelar.")

def leer_eventos_hoy(texto_comando):
    eventos = cargar_eventos()
    ahora = datetime.datetime.now()
    
    if "mañana" in texto_comando:
        inicio = ahora + datetime.timedelta(days=1)
        inicio = inicio.replace(hour=0, minute=0, second=0)
        fin = inicio.replace(hour=23, minute=59, second=59)
        rango_nombre = "mañana"
    elif "semana" in texto_comando:
        inicio = ahora.replace(hour=0, minute=0, second=0)
        fin = inicio + datetime.timedelta(days=7)
        rango_nombre = "los próximos siete días"
    else:
        inicio = ahora.replace(hour=0, minute=0, second=0)
        fin = inicio.replace(hour=23, minute=59, second=59)
        rango_nombre = "el día de hoy"
        
    eventos_rango = []
    for evento in eventos:
        try:
            fe = datetime.datetime.fromisoformat(evento["fecha_hora"])
            if inicio <= fe <= fin:
                eventos_rango.append((fe, evento["nombre"]))
        except Exception:
            pass
            
    if not eventos_rango:
        speak_and_wait(f"Buenas noticias señor, su agenda está completamente libre para {rango_nombre}.")
        return
        
    eventos_rango.sort(key=lambda x: x[0])
    eventos_futuros = [e for e in eventos_rango if e[0] > ahora or "semana" in texto_comando or "mañana" in texto_comando]
    
    if not eventos_futuros and rango_nombre == "el día de hoy":
        speak_and_wait(f"Los eventos que tenía para hoy ya concluyeron. Su agenda actual está libre, señor.")
        return
        
    speak_and_wait(f"Señor, para {rango_nombre} tiene programado lo siguiente:")
    for fecha, nombre in eventos_futuros:
        hora_str = fecha.strftime("%H:%M")
        if "semana" in texto_comando:
            meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
            dia_str = f"el día {fecha.day} de {meses[fecha.month-1]} "
        else:
            dia_str = ""
        speak_and_wait(f"{dia_str}a las {hora_str}: {nombre}.")

def cuanto_falta_evento(texto_comando):
    eventos = cargar_eventos()
    ahora = datetime.datetime.now()
    
    eventos_futuros = []
    for evento in eventos:
        try:
            fe = datetime.datetime.fromisoformat(evento["fecha_hora"])
            if fe > ahora:
                eventos_futuros.append((fe, evento["nombre"]))
        except Exception:
            pass
            
    if not eventos_futuros:
        speak_and_wait("No tiene ninguna alarma ni evento programado para el futuro, señor.")
        return
        
    eventos_futuros.sort(key=lambda x: x[0])
    
    evento_objetivo = None
    if "alarma" in texto_comando:
        for fe, nombre in eventos_futuros:
            if "alarma" in nombre.lower():
                evento_objetivo = (fe, nombre)
                break
    
    if not evento_objetivo:
        evento_objetivo = eventos_futuros[0]
        
    fecha_obj, nombre_obj = evento_objetivo
    diferencia = fecha_obj - ahora
    
    dias = diferencia.days
    segundos = diferencia.seconds
    horas = segundos // 3600
    minutos = (segundos % 3600) // 60
    
    partes = []
    if dias > 0:
        partes.append(f"{dias} día" if dias == 1 else f"{dias} días")
    if horas > 0:
        partes.append(f"{horas} hora" if horas == 1 else f"{horas} horas")
    if minutos > 0:
        partes.append(f"{minutos} minuto" if minutos == 1 else f"{minutos} minutos")
    
    tiempo_str = " y ".join(partes) if partes else "menos de un minuto"
    
    speak_and_wait(f"Para la actividad '{nombre_obj}', faltan exactamente {tiempo_str}, señor.")

def log_actividad(texto):
    """Guarda cada comando en un archivo de log con fecha y hora."""
    try:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        with open("jarvis_log.txt", "a", encoding="utf-8") as f:
            f.write(f"[{timestamp}] USUARIO: {texto}\n")
    except Exception as e:
        print(f"[Error de Log]: {e}")

def apagar_pc(minutos):
    try:
        segundos = int(minutos) * 60
        subprocess.run(["shutdown", "/s", "/t", str(segundos)], check=True)
        if segundos == 0:
            speak_and_wait("Apagando el sistema de inmediato, señor.")
        else:
            speak_and_wait(f"Sistema programado para apagarse en {minutos} minutos, señor.")
    except Exception as e:
        speak_and_wait("Error al intentar programar el apagado del sistema.")

def reiniciar_pc():
    try:
        speak_and_wait("Reiniciando el sistema, señor.")
        subprocess.run(["shutdown", "/r", "/t", "5"], check=True)
    except Exception as e:
        speak_and_wait("Error al intentar reiniciar el sistema.")

def suspender_pc():
    try:
        speak_and_wait("Entrando en modo de suspensión, señor.")
        subprocess.run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], check=True)
    except Exception as e:
        speak_and_wait("Error al intentar suspender el sistema.")

def ver_procesos():
    try:
        procesos = []
        for proc in psutil.process_iter(['name', 'memory_percent']):
            try:
                if proc.info['memory_percent'] is not None:
                    procesos.append(proc.info)
            except Exception:
                pass
        procesos.sort(key=lambda p: p['memory_percent'], reverse=True)
        top_5 = procesos[:5]
        
        nombres = [p['name'] for p in top_5]
        speak_and_wait("Los procesos que más memoria consumen actualmente son: " + ", ".join(nombres))
    except Exception as e:
        speak_and_wait("Error al intentar leer los procesos del sistema.")

def cerrar_proceso(nombre):
    alias_procesos = {
        "explorador de archivos": "explorer",
        "el explorador": "explorer",
        "archivos": "explorer",
        "carpetas": "explorer",
        "brave": "brave",
        "brake": "brave",
        "chrome": "chrome",
        "edge": "msedge",
        "navegador": "brave",
        "discord": "discord",
        "spotify": "spotify",
        "calculadora": "calculator",
        "bloc de notas": "notepad"
    }
    
    nombre_busqueda = alias_procesos.get(nombre.lower().strip(), nombre.lower().strip())
    
    try:
        cerrados = 0
        errores_permiso = 0
        for proc in psutil.process_iter(['name']):
            try:
                if proc.info['name'] and nombre_busqueda in proc.info['name'].lower():
                    proc.kill()
                    cerrados += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                errores_permiso += 1
                
        if cerrados > 0:
            speak_and_wait(f"He cerrado {nombre}, señor. Se terminaron {cerrados} instancias.")
        elif errores_permiso > 0:
            speak_and_wait(f"Encontré {nombre}, pero el sistema me denegó los permisos para forzar su cierre. Intente ejecutarme como Administrador.")
        else:
            speak_and_wait(f"No encontré ningún proceso activo llamado {nombre}.")
    except Exception as e:
        speak_and_wait(f"Ocurrió un error general al intentar cerrar {nombre}.")

def buscar_archivo(nombre):
    speak_and_wait(f"Iniciando búsqueda de {nombre} en sus documentos y escritorio.")
    rutas = [os.path.join(os.path.expanduser('~'), 'Desktop'), os.path.join(os.path.expanduser('~'), 'Documents')]
    encontrados = []
    
    try:
        for ruta in rutas:
            for root_dir, dirs, files in os.walk(ruta):
                for file in files:
                    if nombre.lower() in file.lower():
                        encontrados.append(os.path.join(root_dir, file))
                if len(encontrados) >= 3:
                    break
            if len(encontrados) >= 3:
                break
                
        if encontrados:
            speak_and_wait("He encontrado los siguientes archivos: ")
            for i, arch in enumerate(encontrados[:3]):
                speak_and_wait(f"Opción {i+1}: {os.path.basename(arch)}")
            speak_and_wait("Procedo a abrir el primer resultado.")
            os.startfile(encontrados[0])
        else:
            speak_and_wait(f"No logré encontrar ningún archivo con el nombre {nombre}.")
    except Exception as e:
        speak_and_wait("Ocurrió un error durante la búsqueda de archivos.")

def cargar_tareas():
    if os.path.exists("jarvis_tareas.json"):
        try:
            with open("jarvis_tareas.json", "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []

def guardar_tareas(tareas):
    try:
        with open("jarvis_tareas.json", "w", encoding="utf-8") as f:
            json.dump(tareas, f, ensure_ascii=False, indent=4)
    except Exception as e:
        print(f"[Error Tareas]: {e}")

def agregar_tarea(texto):
    try:
        tareas = cargar_tareas()
        tareas.append({"tarea": texto.capitalize(), "completada": False})
        guardar_tareas(tareas)
        speak_and_wait(f"He añadido '{texto}' a su lista de tareas pendientes.")
    except Exception as e:
        speak_and_wait("Hubo un error al guardar la tarea.")

def leer_tareas():
    try:
        tareas = cargar_tareas()
        pendientes = [t['tarea'] for t in tareas if not t.get('completada')]
        if pendientes:
            speak_and_wait("Señor, tiene las siguientes tareas pendientes:")
            for t in pendientes:
                speak_and_wait(t)
        else:
            speak_and_wait("Su lista de tareas está completamente vacía, señor.")
    except Exception as e:
        speak_and_wait("Error al leer sus tareas.")

def completar_tarea(texto):
    try:
        tareas = cargar_tareas()
        modificado = False
        for t in tareas:
            if not t.get('completada') and texto.lower() in t['tarea'].lower():
                t['completada'] = True
                modificado = True
                speak_and_wait(f"Excelente. He marcado '{t['tarea']}' como completada.")
                break
        if modificado:
            guardar_tareas(tareas)
        else:
            speak_and_wait("No encontré ninguna tarea pendiente que coincida con esa descripción.")
    except Exception as e:
        speak_and_wait("Error al actualizar la lista de tareas.")

def iniciar_pomodoro(minutos):
    try:
        mins = int(minutos)
        speak_and_wait(f"Iniciando temporizador de enfoque de {mins} minutos. Que sea productivo, señor.")
        
        def pomodoro_worker(m):
            time.sleep(m * 60)
            mensaje = f"Señor, su bloque de trabajo de {m} minutos ha finalizado. Es momento de un descanso."
            speak_and_wait(mensaje)
            try:
                requests.post(
                    f"https://ntfy.sh/{NTFY_TOPIC}",
                    data=mensaje.encode('utf-8'),
                    headers={"Title": "Pomodoro Finalizado", "Priority": "high", "Tags": "tomato"},
                    timeout=5
                )
            except Exception:
                pass
                
        threading.Thread(target=pomodoro_worker, args=(mins,), daemon=True).start()
    except Exception as e:
        speak_and_wait("Error al configurar el temporizador Pomodoro.")

def agregar_nota(texto):
    try:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        with open("jarvis_notas.txt", "a", encoding="utf-8") as f:
            f.write(f"[{timestamp}] {texto.capitalize()}\n")
        speak_and_wait("Nota guardada exitosamente, señor.")
    except Exception as e:
        speak_and_wait("Error al intentar guardar su nota.")

def leer_notas():
    try:
        if os.path.exists("jarvis_notas.txt"):
            with open("jarvis_notas.txt", "r", encoding="utf-8") as f:
                notas = f.readlines()
            if notas:
                speak_and_wait("Aquí están sus anotaciones recientes:")
                for nota in notas[-3:]: 
                    speak_and_wait(nota.strip())
            else:
                speak_and_wait("Su libreta de notas está vacía.")
        else:
            speak_and_wait("Aún no ha creado ninguna nota, señor.")
    except Exception as e:
        speak_and_wait("Error al leer sus anotaciones.")

def buscar_wikipedia(termino):
    try:
        wikipedia.set_lang("es")
        speak_and_wait(f"Buscando información sobre {termino} en mis bases de datos...")
        resumen = wikipedia.summary(termino, sentences=2)
        speak_and_wait(resumen)
    except wikipedia.exceptions.DisambiguationError as e:
        speak_and_wait("El término es ambiguo y tiene varios significados. Por favor, sea más específico.")
    except wikipedia.exceptions.PageError:
        speak_and_wait("No encontré información sobre eso en los registros de Wikipedia.")
    except Exception as e:
        speak_and_wait("Ocurrió un error al consultar la enciclopedia libre.")

def get_crypto_price(moneda):
    try:
        mapeo = {
            "bitcoin": "bitcoin", "btc": "bitcoin",
            "ethereum": "ethereum", "eth": "ethereum",
            "dogecoin": "dogecoin", "doge": "dogecoin",
            "solana": "solana", "sol": "solana",
            "cardano": "cardano", "ada": "cardano"
        }
        
        id_moneda = mapeo.get(moneda.lower(), moneda.lower())
        url = f"https://api.coingecko.com/api/v3/simple/price?ids={id_moneda}&vs_currencies=usd"
        res = requests.get(url, timeout=5).json()
        
        if id_moneda in res:
            precio = res[id_moneda]["usd"]
            speak_and_wait(f"Actualmente, el valor de {moneda} es de {precio} dólares.")
        else:
            speak_and_wait(f"No pude localizar el precio para la criptomoneda {moneda}.")
    except Exception as e:
        speak_and_wait("Hubo un problema de conexión al verificar los mercados de criptomonedas.")

def get_exchange_rate():
    try:
        url = "https://api.exchangerate-api.com/v4/latest/USD"
        res = requests.get(url, timeout=5).json()
        
        euro = res["rates"].get("EUR", 0)
        dop = res["rates"].get("DOP", 0)
        
        speak_and_wait(f"Señor, el tipo de cambio actual es: 1 Dólar estadounidense equivale a {euro} Euros, y a {dop} Pesos Dominicanos.")
    except Exception as e:
        speak_and_wait("No pude conectar con los servidores de tipo de cambio financiero.")

def buscar_en_google(query):
    try:
        speak_and_wait(f"Buscando {query} en Google.")
        url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
        webbrowser.open(url)
    except Exception as e:
        speak_and_wait("Hubo un error al intentar abrir el navegador web.")

# Mapa compartido de zonas horarias
_MAPEO_ZONAS = {
    "españa": "Europe/Madrid", "madrid": "Europe/Madrid",
    "méxico": "America/Mexico_City", "mexico": "America/Mexico_City",
    "argentina": "America/Argentina/Buenos_Aires", "buenos aires": "America/Argentina/Buenos_Aires",
    "colombia": "America/Bogota", "bogotá": "America/Bogota", "bogota": "America/Bogota",
    "chile": "America/Santiago", "santiago": "America/Santiago",
    "perú": "America/Lima", "peru": "America/Lima", "lima": "America/Lima",
    "venezuela": "America/Caracas", "caracas": "America/Caracas",
    "republica dominicana": "America/Santo_Domingo", "república dominicana": "America/Santo_Domingo",
    "santo domingo": "America/Santo_Domingo", "santo doming": "America/Santo_Domingo", "dominicana": "America/Santo_Domingo",
    "san pedro de macoris": "America/Santo_Domingo", "san pedro de macorís": "America/Santo_Domingo",
    "santiago de los caballeros": "America/Santo_Domingo", "la romana": "America/Santo_Domingo", "puerto plata": "America/Santo_Domingo",
    "estados unidos": "America/New_York", "nueva york": "America/New_York", "miami": "America/New_York",
    "londres": "Europe/London", "inglaterra": "Europe/London",
    "japon": "Asia/Tokyo", "japón": "Asia/Tokyo", "tokio": "Asia/Tokyo",
    "china": "Asia/Shanghai", "pekin": "Asia/Shanghai", "pekín": "Asia/Shanghai"
}

def cambiar_zona_horaria(lugar):
    global zona_horaria_actual
    lugar_lower = lugar.lower()
    for clave, valor in _MAPEO_ZONAS.items():
        if clave in lugar_lower:
            zona_horaria_actual = pytz.timezone(valor)
            speak_and_wait(f"He cambiado la zona horaria del reloj a {clave.title()}.")
            return
    speak_and_wait(f"No logré encontrar la zona horaria para {lugar} en mi base de datos principal.")

def mostrar_hora_en_lugar(lugar):
    """Muestra la hora en un lugar sin cambiar la zona horaria global del reloj."""
    lugar_lower = lugar.lower()
    for clave, valor in _MAPEO_ZONAS.items():
        if clave in lugar_lower:
            tz = pytz.timezone(valor)
            fmt = "%#I:%M %p" if formato_12h else "%H:%M"
            hora_str = datetime.datetime.now(tz).strftime(fmt)
            speak_and_wait(f"Señor, en {clave.title()} son las {hora_str}.")
            return
    speak_and_wait(f"No logré encontrar la zona horaria para {lugar} en mi base de datos principal.")

# ==========================================
# GITHUB — SUBIR CÓDIGO AL REPOSITORIO
# ==========================================
def subir_a_github(mensaje_commit=None):
    """Sube el código de Jarvis a GitHub usando el token del .env.
    Solo funciona si GITHUB_TOKEN y GITHUB_REPO están configurados."""
    github_token = os.getenv("GITHUB_TOKEN")
    github_repo  = os.getenv("GITHUB_REPO")

    if not github_token or not github_repo:
        speak_and_wait(
            "No encontré las credenciales de GitHub en el archivo de configuración. "
            "Asegúrese de agregar GITHUB_TOKEN y GITHUB_REPO al archivo .env, señor."
        )
        return

    # Mensaje de commit automático con fecha y hora
    if not mensaje_commit:
        ahora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        mensaje_commit = f"Actualización automática de Jarvis — {ahora}"

    speak_and_wait("Iniciando sincronización con GitHub. Un momento, señor.")

    repo_dir = os.path.dirname(os.path.abspath(__file__))

    # URL autenticada: https://token@github.com/usuario/repo.git
    remote_url = f"https://{github_token}@github.com/{github_repo}.git"

    comandos = [
        ["git", "-C", repo_dir, "add", "."],
        ["git", "-C", repo_dir, "commit", "-m", mensaje_commit],
        ["git", "-C", repo_dir, "push", remote_url, "HEAD:main"],
    ]

    try:
        for cmd in comandos:
            resultado = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60
            )
            # "nothing to commit" no es un error real
            if resultado.returncode != 0 and "nothing to commit" not in resultado.stdout:
                # Si es el push y falla por rama, intentar con 'master'
                if "push" in cmd and "HEAD:main" in cmd:
                    cmd[-1] = "HEAD:master"
                    resultado = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        timeout=60
                    )
                if resultado.returncode != 0:
                    print(f"[GitHub Error]: {resultado.stderr.strip()}")
                    speak_and_wait(
                        "Ocurrió un error al subir el código a GitHub. "
                        "Revise la consola para más detalles, señor."
                    )
                    return

        speak_and_wait(
            f"Código subido correctamente a GitHub. Commit: {mensaje_commit}. "
            "Sincronización completada, señor."
        )
        print(f"[GitHub]: Push exitoso → {github_repo} | {mensaje_commit}")

    except subprocess.TimeoutExpired:
        speak_and_wait("El tiempo de espera para conectar con GitHub se agotó. Verifique su conexión, señor.")
    except FileNotFoundError:
        speak_and_wait(
            "Git no está instalado o no se encontró en el sistema. "
            "Instálelo desde git-scm.com, señor."
        )
    except Exception as e:
        speak_and_wait("Ocurrió un error inesperado al intentar sincronizar con GitHub.")
        print(f"[GitHub Error inesperado]: {e}")


# ==========================================
# 4. PROCESAMIENTO DE COMANDOS
# ==========================================
def _extraer_tema_profesor(text):
    """Extrae el tema de estudio eliminando disparadores de voz."""
    disparadores = [
        r"(?:explicame|explícame)\s+(?:el|la|los|las|sobre|acerca de)?\s*",
        r"(?:que|qué) (?:es|son)\s+",
        r"(?:quiero aprender|hablame|háblame) (?:sobre|de|acerca de)?\s*",
        r"(?:enseniate|enséñame|enseñame) (?:sobre|acerca de)?\s*",
        r"(?:explica el tema|modo profesor|modo estudio|abre el modo profesor)\s*",
    ]
    resultado = text.lower()
    for patron in disparadores:
        resultado = re.sub(patron, '', resultado, flags=re.IGNORECASE)
    resultado = re.sub(
        r"\s*(basico|avanzado|intermedio|simple|tecnico|como si tuviera \d+ anos?)\s*$",
        '', resultado, flags=re.IGNORECASE
    ).strip()
    return resultado if resultado else text.strip()


def _extraer_nivel_profesor(text):
    """Detecta el nivel de explicacion. Devuelve texto libre o 'intermedio'."""
    t = text.lower()
    m = re.search(r'como si tuviera (\d+) a', t)
    if m:
        return f'como si tuviera {m.group(1)} anos'
    if any(p in t for p in ['muy facil', 'super simple', 'para ninos']):
        return 'muy basico'
    if any(p in t for p in ['basico', 'simple', 'sencillo', 'facil']):
        return 'basico'
    if any(p in t for p in ['avanzado', 'tecnico', 'experto', 'profundo']):
        return 'avanzado'
    return 'intermedio'


def process_command(text):
    """Analiza la frase para identificar comandos locales. Si no detecta nada particular, usa la IA."""
    text_lower = text.lower()
    
    # 1. LOG DE ACTIVIDAD
    log_actividad(text)

    # 2. CONTROLES DE DESACTIVACIÓN / DETENCIÓN URGENTES (Radio, Alarma, Apagar/Silenciar/Ocultar Jarvis)
    if any(cmd in text_lower for cmd in ["basta", "cállate", "callate", "silencio", "skipeo", "stop", "para de hablar"]):
        stop_jarvis_speaking()
        return

    global modo_radio_activo, titulo_radio_actual
    if any(cmd in text_lower for cmd in ["sal del modo radio", "apaga la radio", "cierra la radio"]):
        try:
            if modo_radio_activo:
                modo_radio_activo = False
                
                # Cerrar la ventana de video de forma inmediata
                if titulo_radio_actual:
                    cerrar_ventana_video(titulo_radio_actual)
                    titulo_radio_actual = None
                frases_despedida = [
                    "Radio Jarvis se despide por ahora. Fue un placer acompañarle, señor.",
                    "Apagando transmisores. Hasta la próxima emisión, señor."
                ]
                speak_and_wait(random.choice(frases_despedida))
            else:
                speak_and_wait("La radio no se encuentra activa en este momento, señor.")
            return
        except Exception as e:
            print(f"[Error Apagar Radio]: {e}")
            return

    global alarma_sonando
    if alarma_sonando and any(frase in text_lower for frase in ["ya escuché", "ya escuche", "apaga la alarma", "detén la alarma", "deten la alarma", "para la alarma", "ya te escuché"]):
        alarma_sonando = False
        speak_and_wait("Alarma desactivada, señor.")
        return

    # -- SISTEMA DE CONTROL DE JARVIS --
    if text_lower in ["apágate", "apagate", "apagar", "ciérrate", "cierrate", "desconéctate", "desconectate"]:
        speak_and_wait("Entendido, señor. Apagando sistemas principales. Hasta la próxima.")
        def delay_shutdown():
            time.sleep(2)
            root.after(0, on_closing)
        threading.Thread(target=delay_shutdown).start()
        return

    if text_lower in ["no escuches", "deja de escuchar", "silencia el micrófono", "silencia el microfono"]:
        speak_and_wait("Micrófono desactivado, señor. Puede reactivarlo haciendo clic en mi interfaz visual.")
        if is_listening_active:
            root.after(0, toggle_mic)
        return

    if text_lower in ["ocúltate", "ocultate", "esconde la interfaz", "escóndete", "escondete"]:
        speak_and_wait("Minimizando interfaz visual, señor.")
        root.after(0, root.withdraw)
        return

    if text_lower in ["muéstrate", "muestrate", "muestra la interfaz", "aparece"]:
        root.after(0, root.deiconify)
        speak_and_wait("Interfaz restaurada, a su disposición.")
        return

    # --- NUEVO (Fase 5): GameHub — detección rápida de "abre GameHub" ---
    frases_gamehub_interfaz = [
        "abre gamehub", "abrí gamehub", "abrir gamehub",
        "abre game hub", "abrir game hub",
        "modo gamehub", "modo game hub",
        "gamehub", "game hub",
        "abre la biblioteca de juegos", "abrir biblioteca de juegos",
    ]
    if GAMEHUB_DISPONIBLE and any(frase in text_lower for frase in frases_gamehub_interfaz):
        threading.Thread(target=_hilo_gamehub_interfaz, daemon=True).start()
        return
    # --- FIN NUEVO (Fase 5) ---

    # --- GITHUB: SUBIR CÓDIGO ---
    frases_github = [
        "sube el código a github", "sube el codigo a github",
        "subir código a github", "subir codigo a github",
        "push a github", "sube jarvis a github",
        "actualiza github", "actualizar github",
        "sincroniza con github", "sincronizar con github",
        "sube los cambios a github", "commit y push",
    ]
    if any(frase in text_lower for frase in frases_github):
        # Extraer mensaje de commit personalizado si el usuario lo indicó
        # Ej: "sube el código a github con mensaje: arreglé el bug del volumen"
        msg_match = re.search(r'(?:con mensaje[:\s]+|mensaje[:\s]+)(.+)', text_lower)
        mensaje_custom = msg_match.group(1).strip() if msg_match else None
        threading.Thread(target=subir_a_github, args=(mensaje_custom,), daemon=True).start()
        return
    # --- FIN GITHUB ---

    # --- MODO PROFESOR ---
    frases_profesor = [
        "modo profesor", "modo estudio",
        "explicame", "explícame",
        "que es ", "qué es ",
        "quiero aprender",
        "enseñame", "enséñame",
        "explica el tema",
        "abre el modo profesor",
        "hablame de", "háblame de",
    ]
    if MODO_PROFESOR_DISPONIBLE and any(f in text_lower for f in frases_profesor):
        tema  = _extraer_tema_profesor(text)
        nivel = _extraer_nivel_profesor(text)
        root.after(0, lambda: abrir_modo_profesor(tema, nivel))
        return
    # --- FIN MODO PROFESOR ---


    frases_spotify = [
        "modo spotify", "reproductor spotify", "abrir spotify", "spotify",
        "reproductor de musica", "reproductor de música", "musica spotify", "música spotify"
    ]
    if any(frase in text_lower for frase in frases_spotify):
        root.after(0, abrir_modo_spotify)
        return

    frases_yt_drive = [
        "descargador youtube", "youtube a drive", "descargar youtube",
        "bajar youtube", "mp3 de youtube", "audio de youtube",
        "subir youtube a drive", "youtube drive", "descarga de youtube",
        "descargar audio", "bajar audio", "abre el descargador"
    ]
    if any(frase in text_lower for frase in frases_yt_drive):
        root.after(0, abrir_descargador_youtube)
        return

    # 5. CONTROL DE MODOS
    if "modo" in text_lower:
        partes = text_lower.split("modo")
        nombre_modo = partes[-1].strip()
        activar_modo(nombre_modo)
        return
    
    if any(p in text_lower for p in ["apaga el pc", "apagar el pc", "apaga la pc", "apagar la pc", "apaga la computadora", "apagar la computadora", "apaga el computador", "apagar el computador", "apaga el ordenador", "apagar el ordenador"]):
        match = re.search(r'en\s+(\d+)\s*minuto', text_lower)
        if match:
            apagar_pc(match.group(1))
        else:
            apagar_pc("0")
        return
        
    if any(p in text_lower for p in ["reinicia el pc", "reiniciar el pc", "reinicia la pc", "reiniciar la pc", "reinicia la computadora", "reiniciar la computadora", "reinicia el computador", "reiniciar el computador", "reinicia el ordenador", "reiniciar el ordenador"]):
        reiniciar_pc()
        return
        
    if any(p in text_lower for p in ["suspende el pc", "suspender el pc", "suspende la pc", "suspender la pc", "suspende la computadora", "suspender la computadora", "suspende el computador", "suspender el computador", "suspende el ordenador", "suspender el ordenador", "modo suspensión", "modo suspension"]):
        suspender_pc()
        return
        
    if "qué procesos" in text_lower or "que procesos" in text_lower or "qué está consumiendo" in text_lower or "procesos activos" in text_lower:
        ver_procesos()
        return
        
    match_cierra = re.search(r'(?:cierra|sierra|cerrar|eliminar)\s+(?:el\s+|la\s+|los\s+|las\s+)?([a-zA-Z0-9_áéíóúñ\s.-]+)', text_lower)
    if match_cierra and "interfaz" not in text_lower:
        cerrar_proceso(match_cierra.group(1).strip())
        return
        
    match_archivo = re.search(r'(?:busca el archivo|encuentra el archivo)\s+(.+)', text_lower)
    if match_archivo:
        buscar_archivo(match_archivo.group(1).strip())
        return
        
    match_tarea = re.search(r'(?:agrégame a mi lista|añade a mi lista|agrega una tarea|añade una tarea|nueva tarea)\s+(.+)', text_lower)
    if match_tarea:
        agregar_tarea(match_tarea.group(1).strip())
        return
        
    if "léeme mis tareas" in text_lower or "leeme mis tareas" in text_lower or "qué tengo pendiente" in text_lower:
        leer_tareas()
        return
        
    match_completada = re.search(r'(?:marca como completada|ya hice)\s+(.+)', text_lower)
    if match_completada:
        completar_tarea(match_completada.group(1).strip())
        return
        
    match_pomodoro = re.search(r'(?:pomodoro|temporizador de trabajo)\s*(?:de)?\s*(\d+)', text_lower)
    if match_pomodoro:
        iniciar_pomodoro(match_pomodoro.group(1))
        return
        
    match_nota = re.search(r'(?:anota|toma nota|guarda esto)[:\s]+(.+)', text_lower)
    if match_nota:
        agregar_nota(match_nota.group(1).strip())
        return
        
    if "léeme mis notas" in text_lower or "leeme mis notas" in text_lower or "qué tengo anotado" in text_lower:
        leer_notas()
        return
        
    match_wiki = re.search(r'(?:explícame qué es|explicame que es|qué es|que es|búscame en wikipedia)\s+(.+)', text_lower)
    if match_wiki and not "hora es" in text_lower and not "día es" in text_lower:
        buscar_wikipedia(match_wiki.group(1).strip())
        return
        
    match_cripto = re.search(r'(?:cuánto vale el|cuanto vale el|precio del|precio de la)\s+([a-zA-Z]+)', text_lower)
    if match_cripto:
        get_crypto_price(match_cripto.group(1).strip())
        return
        
    if "a cuánto está el dólar" in text_lower or "tipo de cambio" in text_lower:
        get_exchange_rate()
        return
        
    match_google = re.search(r'(?:busca en google|googlea)\s+(.+)', text_lower)
    if match_google:
        buscar_en_google(match_google.group(1).strip())
        return
        
    # Consultar hora en un lugar específico (SIN cambiar zona global)
    match_hora_lugar = re.search(
        r'(?:dime la hora|qu[eé] hora es|cu[aá]nto son las|hora actual)\s+(?:en|de)\s+(.+)',
        text_lower
    )
    if match_hora_lugar and "formato" not in text_lower:
        mostrar_hora_en_lugar(match_hora_lugar.group(1).strip())
        return

    # Cambiar zona horaria global (solo cuando se pide explícitamente)
    match_zona = re.search(
        r'(?:cambi(?:a|ar)\s+la\s+zona\s+horaria|cambi(?:a|ar)\s+el\s+reloj|pon\s+la\s+hora)\s+(?:a|de|en)\s+(.+)',
        text_lower
    )
    if match_zona and "formato" not in text_lower:
        cambiar_zona_horaria(match_zona.group(1).strip())
        return
        
    match_formato = re.search(r'(?:cambia|pon|usa)\s*(?:el)?\s*formato\s*(?:del reloj|de la hora|de hora)?\s*(?:a)?\s*(12|24)', text_lower)
    if match_formato:
        global formato_12h
        if "12" in match_formato.group(1):
            formato_12h = True
            speak_and_wait("He cambiado el formato de reloj a 12 horas.")
        else:
            formato_12h = False
            speak_and_wait("He cambiado el formato de reloj a 24 horas.")
        return
    
    
    # (El sistema de control de Jarvis fue reubicado al inicio de process_command para dar prioridad al Modo Agente)

    
    # -- 1. HORA Y FECHA (Local) --
    if re.search(r'(?:qu[eé] hora[s]? (?:es|son)|dime la hora|la hora es|me dices la hora|d[ií]me qu[eé] hora|cu[aá]nto[s]? son)', text_lower):
        fmt = "%#I:%M %p" if formato_12h else "%H:%M"
        hora_str = datetime.datetime.now(zona_horaria_actual).strftime(fmt)
        speak_and_wait(f"Señor, son exactamente las {hora_str}.")
        return
        
    if "qué día es" in text_lower or "que dia es" in text_lower or "fecha" in text_lower:
        meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
        hoy = datetime.datetime.now()
        fecha_str = f"{hoy.day} de {meses[hoy.month - 1]} del {hoy.year}"
        speak_and_wait(f"Hoy es {fecha_str}, señor.")
        return
        
    # -- 2. ESTADO DE LA BATERÍA --
    if "batería" in text_lower or "bateria" in text_lower:
        check_battery()
        return
        
    # -- AYUDA --
    if text_lower in ["qué puedes hacer", "que puedes hacer", "ayuda", "dime qué puedes hacer", "qué sabes hacer", "dime tus comandos", "cuáles son tus comandos", "cuales son tus comandos"]:
        ayuda_texto = (
            "Señor, he recopilado todos mis protocolos actuales. Los categoricé de la siguiente manera: "
            "Primero, Control del Sistema: puede decirme 'apaga', 'reinicia' o 'suspende el PC', 'cierra' programas, "
            "'cambia el volumen', 'qué procesos' consumen memoria, y 'captura de pantalla'. "
            "Segundo, Productividad: 'agrega' o 'léeme' tareas y notas, 'agrega' eventos a la agenda o 'qué tengo hoy', "
            "configurar una 'alarma' o un 'pomodoro de equis minutos'. "
            "Tercero, Navegación y Búsqueda: 'abre' cualquier página web o aplicación, 'busca el archivo' en su computadora, "
            "'busca en Google', o 'reproduce' música en YouTube o Spotify. "
            "Cuarto, Información: 'qué hora o día es', 'batería', 'clima en una ciudad', 'noticias' del día, "
            "'precio de criptomonedas' o el 'tipo de cambio', y 'explícame qué es' para buscar en Wikipedia. "
            "Quinto, Entretenimiento y Modos: jugar 'ajedrez' por comandos de voz, o activar perfiles como el 'modo judas'. "
            "Finalmente, mi propio control: 'apágate', 'silencia el micrófono', o 'oculta la interfaz'. "
            "Recuerde que más allá de estos comandos predefinidos, puede conversar conmigo con naturalidad gracias a mi inteligencia artificial."
        )
        speak_and_wait(ayuda_texto)
        return
        
    # -- PORTAPAPELES --
    if "portapapeles" in text_lower and ("qué hay" in text_lower or "que hay" in text_lower or "lee" in text_lower):
        try:
            texto_clip = root.clipboard_get()
            if texto_clip:
                speak_and_wait(f"En su portapapeles tiene el siguiente texto: {texto_clip}")
            else:
                speak_and_wait("Su portapapeles está vacío o no contiene texto, señor.")
        except tk.TclError:
            speak_and_wait("Su portapapeles está vacío o no contiene texto reconocible.")
        return
        
    # -- 3. CONTROL DE VOLUMEN --
    match_vol_percent = re.search(r'volumen.*?(\d+)\s*(?:por ciento|%)', text_lower)
    if match_vol_percent:
        change_volume(int(match_vol_percent.group(1)))
        return
    if "sube el volumen" in text_lower or "subir volumen" in text_lower or "más audio" in text_lower:
        change_volume("subir")
        return
    if "baja el volumen" in text_lower or "bajar volumen" in text_lower or "menos audio" in text_lower:
        change_volume("bajar")
        return
    if "volumen al máximo" in text_lower or "volumen máximo" in text_lower:
        change_volume("max")
        return
    if "silencia" in text_lower or "mutea" in text_lower or "apaga el audio" in text_lower:
        change_volume("silenciar")
        return
        
    # -- 4. CAPTURA DE PANTALLA --
    if "captura de pantalla" in text_lower or "toma una captura" in text_lower or "screenshot" in text_lower:
        take_screenshot()
        return
        
    # -- 5. NOTICIAS DEL DÍA --
    if "noticias" in text_lower or "qué pasó hoy" in text_lower or "que paso hoy" in text_lower:
        read_news()
        return


    # -- 6. VISOR DE GMAIL (debe ir ANTES del bloque genérico "abre") --
    frases_gmail = [
        "abre mi correo", "abre el correo", "muestra mi gmail", "muestra el gmail",
        "revisa mis emails", "revisa los emails", "ver correos", "ver mis correos",
        "abre gmail", "abrir gmail", "mostrar correos", "mostrar gmail",
        "bandeja de entrada", "mis mensajes", "ver mensajes", "correo electronico",
        "correo electr\u00f3nico", "abrir correo"
    ]
    if any(frase in text_lower for frase in frases_gmail):
        root.after(0, abrir_visor_gmail)
        return




    # --- NUEVO (Fase 5): GameHub — intercepción de "abre [juego]" antes del handler genérico ---
    if GAMEHUB_DISPONIBLE:
        resultado_gh = manejar_comando_gamehub(text_lower)
        if resultado_gh is not None:  # None = "no era comando de GameHub, seguir"
            return
    # --- FIN NUEVO (Fase 5) ---

    if "abre" in text_lower or "abrir" in text_lower:
        palabras = text_lower.split("abre") if "abre" in text_lower else text_lower.split("abrir")
        target = palabras[-1].strip()
        
        # Limpiar el target de artículos y cortesías
        target_clean = target
        for prefijo in ["el ", "la ", "los ", "las ", "un ", "una "]:
            if target_clean.lower().startswith(prefijo):
                target_clean = target_clean[len(prefijo):].strip()
        for sufijo in [" por favor", " porfavor"]:
            if target_clean.lower().endswith(sufijo):
                target_clean = target_clean[:-len(sufijo)].strip()
        
        # Apps del sistema y software local
        apps_locales = {
            "bloc de notas": "notepad.exe",
            "notepad": "notepad.exe",
            "calculadora": "calc.exe",
            "calc": "calc.exe",
            "navegador": "http://www.google.com",
            "google": "http://www.google.com",
            "chrome": "http://www.google.com",
            "steam": "steam://open/main",
            "discord": "cmd /c start discord://",
            "spotify": "spotify:",
            "epic games": "com.epicgames.launcher://",
            "antigravity": "cmd /c start antigravity",
            "visual studio": "code",
            "vs code": "code",
            "explorador": "explorer.exe",
            "archivos": "explorer.exe",
            "administrador de tareas": "taskmgr.exe",
            "task manager": "taskmgr.exe",
            "powershell": "powershell.exe",
            "consola": "cmd.exe"
        }
        
        for app, comm in apps_locales.items():
            if app in target_clean:
                speak_and_wait(f"Iniciando {app}.")
                if "://" in comm or "http" in comm or comm.startswith("spotify:"):
                    if "cmd" in comm: os.system(comm)
                    else: webbrowser.open(comm)
                elif "cmd" in comm: os.system(comm)
                else: subprocess.Popen(comm)
                return
            
        # Sitios web populares
        sitios_web = {
            "instagram": "instagram.com", "twitter": "x.com", "x": "x.com",
            "tiktok": "tiktok.com", "facebook": "facebook.com", "youtube": "youtube.com",
            "whatsapp": "web.whatsapp.com", "twitch": "twitch.tv", "netflix": "netflix.com",
            "amazon": "amazon.com", "spotify": "open.spotify.com", "reddit": "reddit.com",
            "chatgpt": "chatgpt.com", "github": "github.com", "correo": "mail.google.com",
            "gmail": "mail.google.com", "linkedin": "linkedin.com"
        }
        
        for nombre, url in sitios_web.items():
            if nombre in target_clean:
                speak_and_wait(f"Abriendo {nombre}.")
                webbrowser.open(f"https://{url}")
                return
                
        # Buscar en accesos directos locales (Juegos y Apps dinámicas)
        rutas_busqueda = [
            os.path.join(os.path.expanduser('~'), 'Desktop'),
            r"C:\Users\Public\Desktop",
            os.path.join(os.path.expanduser('~'), 'AppData', 'Roaming', 'Microsoft', 'Windows', 'Start Menu', 'Programs'),
            r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs"
        ]
        
        for ruta in rutas_busqueda:
            if not os.path.exists(ruta): continue
            for root_dir, dirs, files in os.walk(ruta):
                for file in files:
                    if file.endswith(('.lnk', '.url')) and target_clean.lower() in file.lower():
                        ruta_acceso = os.path.join(root_dir, file)
                        nombre_limpio = os.path.splitext(file)[0]
                        speak_and_wait(f"Iniciando {nombre_limpio}, señor.")
                        try:
                            os.startfile(ruta_acceso)
                            return
                        except Exception as e:
                            speak_and_wait(f"Hubo un problema al intentar iniciar {nombre_limpio}.")
                            return
                            
        speak_and_wait(f"No logré encontrar ningún juego o aplicación llamado {target_clean} en sus accesos directos.")
        return
            
    # -- 7. CLIMA REAL EN CIUDAD --
    if "clima" in text_lower and "en " in text_lower:
        partes = text_lower.split("en ")
        ciudad = partes[-1].strip().replace("?", "").replace("¿", "").replace(".", "")
        speak_and_wait(f"Verificando datos meteorológicos en {ciudad}...")
        info_clima = get_weather(ciudad)
        speak_and_wait(info_clima)
        return
        
    # -- 8. RECORDATORIO CON TEXTO Y ALARMA SENCILLA --
    # Buscar recordatorio específico (ej. "recuérdame sacar la basura en 5 minutos")
    match_reminder = re.search(r'(?:recuérdame|recuerdame|recordarme)\s+(.*?)\s+(?:en|dentro de)\s+(\d+)\s*(minuto|minutos|hora|horas|segundo|segundos)', text_lower)
    # Buscar alarma genérica (ej. "alarma en 10 minutos")
    match_alarma = re.search(r'(?:alarma)[^\d]+(\d+)\s*(minuto|minutos|hora|horas|segundo|segundos)', text_lower)
    
    if match_reminder or match_alarma:
        if match_reminder:
            texto_recordar = match_reminder.group(1).strip()
            cantidad = int(match_reminder.group(2))
            unidad = match_reminder.group(3)
        else:
            texto_recordar = None
            cantidad = int(match_alarma.group(1))
            unidad = match_alarma.group(2)
            
        segundos_totales = cantidad
        if "minuto" in unidad: segundos_totales *= 60
        elif "hora" in unidad: segundos_totales *= 3600
            
        speak_and_wait(f"Entendido, señor. Programado en mis sistemas para dentro de {cantidad} {unidad}.")
        
        def reminder_worker(texto, timeout_secs):
            time.sleep(timeout_secs)
            global alarma_sonando
            alarma_sonando = True
            
            if texto:
                speak_and_wait(f"Señor, atención. Le recuerdo que es momento de: {texto}.")
            else:
                speak_and_wait("Señor, atención. Su alarma programada acaba de llegar a término.")
                
            def alarm_sound_loop():
                global is_speaking
                while is_speaking:
                    time.sleep(0.5)
                try:
                    import winsound
                    while alarma_sonando:
                        winsound.Beep(900, 600)
                        time.sleep(0.4)
                except Exception:
                    pass
            threading.Thread(target=alarm_sound_loop, daemon=True).start()
            
        threading.Thread(target=reminder_worker, args=(texto_recordar, segundos_totales), daemon=True).start()
        return

    # -- 9. REPRODUCIR MÚSICA (YOUTUBE O SPOTIFY) --
    triggers_musica_exactos = ["youtube", "spotify", "reproduce", "reproducir", "quiero escuchar"]
    triggers_musica_palabra = ["pon", "ponme"]  # Solo como palabra completa para evitar falsos positivos
    _hit_musica = (
        any(t in text_lower for t in triggers_musica_exactos) or
        any(re.search(r'\b' + t + r'\b', text_lower) for t in triggers_musica_palabra)
    )
    if _hit_musica:
        plataforma = "Spotify" if "spotify" in text_lower else "YouTube"
        palabras_a_eliminar = ["reproduce", "reproducir", "pon", "ponme", "busca", "buscar", "quiero escuchar", "en youtube", "youtube", "en spotify", "spotify", "por favor", "la cancion", "la canción"]
        cancion = text_lower
        for p in palabras_a_eliminar:
            cancion = cancion.replace(p, "")
        cancion = cancion.strip()
        
        if cancion:
            respuestas = [
                f"Buena elección, señor. Buscando {cancion} en {plataforma}.",
                f"Excelente gusto musical. Reproduciendo {cancion} en {plataforma}.",
                f"En seguida, señor. Preparando {cancion} en {plataforma}.",
                f"Como usted ordene. Buscando {cancion} en {plataforma}."
            ]
            speak_and_wait(random.choice(respuestas))
            if plataforma == "Spotify":
                webbrowser.open(f"spotify:search:{urllib.parse.quote(cancion)}")
            else:
                exito = play_on_youtube(cancion)
                if not exito:
                    speak_and_wait("Lo siento, hubo un problema al intentar abrir YouTube.")
            return

    # -- 11. SISTEMA DE CALENDARIO Y EVENTOS --
    if "cancela" in text_lower or "elimina" in text_lower:
        if "reunión" in text_lower or "reunion" in text_lower or "evento" in text_lower or "recordatorio" in text_lower:
            eliminar_evento(text_lower)
            return

    if "qué tengo" in text_lower or "que tengo" in text_lower or "cuáles son mis alarmas" in text_lower or "cuales son mis alarmas" in text_lower:
        leer_eventos_hoy(text_lower)
        return

    if "cuánto falta" in text_lower or "cuanto falta" in text_lower or "cuándo es" in text_lower or "cuando es" in text_lower:
        cuanto_falta_evento(text_lower)
        return

    if "agrega" in text_lower or "añade" in text_lower or ("recuérdame" in text_lower and "todos los días" in text_lower) or ("recuerdame" in text_lower and "todos los días" in text_lower):
        if not match_reminder: 
            agregar_evento(text_lower)
            return

    # -- 12. AJEDREZ --
    if JARVIS_AJEDREZ_DISPONIBLE and "ajedrez" in text_lower and any(w in text_lower for w in ["juga", "jugu", "abre", "quier", "inicia", "pon"]):
        jarvis_ajedrez.iniciar_ajedrez(root, speak_and_wait)
        return
    if JARVIS_AJEDREZ_DISPONIBLE and text_lower in ["me rindo", "me doy por vencido"] and jarvis_ajedrez.instancia_ajedrez:
        jarvis_ajedrez.rendirse_ajedrez()
        return
    if JARVIS_AJEDREZ_DISPONIBLE and text_lower in ["nueva partida", "reinicia el ajedrez"] and jarvis_ajedrez.instancia_ajedrez:
        jarvis_ajedrez.nueva_partida_ajedrez()
        return
    if JARVIS_AJEDREZ_DISPONIBLE and text_lower in ["cierra el ajedrez", "cerrar el ajedrez", "cierra ajedrez"] and jarvis_ajedrez.instancia_ajedrez:
        jarvis_ajedrez.cerrar_ajedrez()
        return
    match_dif = re.search(r'dificultad\s+(fácil|facil|media|medio|difícil|dificil)', text_lower)
    if JARVIS_AJEDREZ_DISPONIBLE and match_dif and jarvis_ajedrez.instancia_ajedrez:
        dif = match_dif.group(1).lower()
        if dif in ["fácil", "facil"]: jarvis_ajedrez.cambiar_dificultad("facil")
        elif dif in ["media", "medio"]: jarvis_ajedrez.cambiar_dificultad("medio")
        elif dif in ["difícil", "dificil"]: jarvis_ajedrez.cambiar_dificultad("dificil")
        return

    # -- 13. SISTEMA DE MODOS (PERFILES) --
    # --- FUNCIONALIDAD 1: comandos de voz para memoria de errores ---
    if "qué errores has tenido" in text_lower or "que errores has tenido" in text_lower:
        try:
            if os.path.exists(JARVIS_MEMORY_FILE):
                with open(JARVIS_MEMORY_FILE, "r", encoding="utf-8") as _mf:
                    _mem = json.load(_mf)
                _errores = _mem.get("errores", [])[-5:]
                if _errores:
                    speak_and_wait(f"Señor, estos son mis últimos {len(_errores)} errores registrados:")
                    for _e in _errores:
                        speak_and_wait(f"Fecha: {_e['fecha']}. Función: {_e['funcionalidad']}. Acción: {_e['accion_fallida']}. Error: {_e['error']}.")
                else:
                    speak_and_wait("No tengo errores registrados en mi memoria, señor.")
            else:
                speak_and_wait("Mi archivo de memoria de errores no existe aún, señor.")
        except Exception as _eme:
            print(f"[Error leyendo memoria]: {_eme}")
            speak_and_wait("No pude leer mi memoria de errores, señor.")
        return

    if "borra tu memoria de errores" in text_lower or "borrar memoria de errores" in text_lower:
        try:
            with open(JARVIS_MEMORY_FILE, "w", encoding="utf-8") as _mf:
                json.dump({"errores": []}, _mf, ensure_ascii=False, indent=2)
            speak_and_wait("Memoria de errores eliminada por completo, señor. Empezamos desde cero.")
        except Exception as _eme:
            print(f"[Error borrando memoria]: {_eme}")
            speak_and_wait("No pude borrar la memoria de errores, señor.")
        return
    # ---------------------------------------------------------------

    # -- 11. FALLBACK A JARVIS IA (Groq Cerebro) --
    # (El modo agente y activación conversacional fue reubicado al inicio de process_command)
    ask_groq(text)

# ==========================================
# 5. BUCLE CONSTANTE DE MICRÓFONO
# ==========================================

# --- NUEVO (Fase 5): GameHub — funciones de integración ---

def _hilo_gamehub_interfaz():
    """
    Hilo auxiliar: levanta GameHub y abre el navegador.
    Se lanza desde process_command con threading.Thread para no bloquear la UI.
    """
    speak_and_wait("Iniciando GameHub, señor. Un momento.")
    resultado = gh_abrir_interfaz_completa()
    speak_and_wait(resultado.get("mensaje", "GameHub listo."))


def manejar_comando_gamehub(text_lower: str):
    """
    Interpreta comandos de voz relacionados con GameHub.

    Detecta dos patrones:
    1. "abre [nombre de juego]" → buscar en la biblioteca y lanzar.
    2. (El caso "abre gamehub" ya es interceptado antes de llegar aquí.)

    Args:
        text_lower: Texto del comando ya en minúsculas.

    Returns:
        True  → el comando fue manejado (hacer return en process_command).
        None  → no era un comando de GameHub (process_command sigue con su flujo).
    """
    # Solo actuar si hay un "abre" o "abrir" con texto posterior.
    if "abre" not in text_lower and "abrir" not in text_lower:
        return None

    # Extraer el nombre del juego: lo que sigue después de "abre" / "abrir".
    if "abre" in text_lower:
        partes = text_lower.split("abre", 1)
    else:
        partes = text_lower.split("abrir", 1)

    nombre_candidato = partes[-1].strip()

    # Limpiar artículos y cortesías (igual que el handler genérico de jarvis.py).
    for prefijo in ["el ", "la ", "los ", "las ", "un ", "una "]:
        if nombre_candidato.startswith(prefijo):
            nombre_candidato = nombre_candidato[len(prefijo):].strip()
    for sufijo in [" por favor", " porfavor"]:
        if nombre_candidato.endswith(sufijo):
            nombre_candidato = nombre_candidato[:-len(sufijo)].strip()

    if not nombre_candidato or len(nombre_candidato) < 2:
        return None

    # Intentar encontrar el juego en GameHub.
    resultado = gh_abrir_juego(nombre_candidato)

    if resultado.get("ok"):
        # Juego encontrado y lanzado exitosamente.
        speak_and_wait(resultado.get("mensaje", f"Iniciando {nombre_candidato}."))
        return True

    error = resultado.get("error", "")
    coincidencias = resultado.get("coincidencias")

    # Sin conexión al servidor.
    if error == "servidor_no_disponible":
        speak_and_wait(resultado.get("mensaje", "No pude conectar con GameHub."))
        return True

    # Múltiples coincidencias → leer opciones y esperar aclaración del usuario.
    if coincidencias and len(coincidencias) > 1:
        nombres = ", ".join(
            f"{i + 1}: {j.get('nombre', '?')}" for i, j in enumerate(coincidencias[:5])
        )
        speak_and_wait(
            f"Encontré {len(coincidencias)} juegos que coinciden con '{nombre_candidato}'. "
            f"¿Cuál querés? {nombres}. Decime el número o el nombre completo."
        )
        return True

    # Sin resultados en GameHub → no interceptar; dejar que el handler genérico siga.
    # (Puede ser una app local, sitio web, etc.)
    return None

# --- FIN NUEVO (Fase 5) ---


def listen_loop():

    """Hilo encargado de usar SpeechRecognition. Espera 'Jarvis' para activar escucha profunda."""
    r = sr.Recognizer()
    
    with sr.Microphone() as source:
        if is_listening_active: set_indicator("idle")
        print("[Sistema]: Ajustando ruido ambiente...")
        r.adjust_for_ambient_noise(source, duration=1.5)
        r.dynamic_energy_threshold = True
        print(f"[Sistema]: Nivel de energía ajustado a {r.energy_threshold}. Escuchando...")
        
        while True:
            if not is_listening_active or is_speaking:
                time.sleep(0.5)
                continue
                
            try:
                set_indicator("idle")
                audio = r.listen(source, timeout=2, phrase_time_limit=8)
                
                try:
                    text = r.recognize_google(audio, language="es-419").lower()
                    print(f"[🎙️ Micrófono escuchó]: {text}")
                except sr.UnknownValueError:
                    continue 
                except sr.RequestError as e:
                    print(f"[Error de Reconocimiento]: {e}")
                    continue
                
                wake_words = ["jarvis", "yarvis", "harvis", "charlis", "service", "yolbys", "yarbis", "jarbis", "jarlis", "yarlis", "jarlvi", "jarlvie"]
                if any(w in text for w in wake_words):
                    comando_extra = text
                    for w in wake_words:
                        comando_extra = comando_extra.replace(w, "")
                    comando_extra = comando_extra.strip()
                    
                    if len(comando_extra) > 3:
                        set_indicator("processing")
                        append_to_chat("USUARIO", text)
                        chat_history.append({"role": "user", "content": text})
                        process_command(comando_extra)
                    else:
                        print("[Jarvis]: Microfono abierto, esperando pregunta...")
                        set_indicator("listening")
                        try:
                            comando_audio = r.listen(source, timeout=5, phrase_time_limit=15)
                            set_indicator("processing")
                            comando_text = r.recognize_google(comando_audio, language="es-419").lower()
                            
                            if comando_text:
                                append_to_chat("USUARIO", comando_text)
                                chat_history.append({"role": "user", "content": comando_text})
                                process_command(comando_text)
                                
                        except sr.WaitTimeoutError:
                            print("[Jarvis]: Microfono cerrado: Sin audio captado.")
                        except sr.UnknownValueError:
                            print("[Jarvis]: Microfono cerrado: No se entendió la pregunta.")
                    
            except sr.WaitTimeoutError:
                continue 
            except Exception as e:
                print(f"[Error de Audio]: {e}")
                time.sleep(1)

# ==========================================
# 6. INTERFAZ GRÁFICA SCI-FI (TKINTER)
# ==========================================
import math

root = tk.Tk()
root.title("SISTEMA JARVIS")
root.geometry("350x400") 
COLOR_TRANS = "#000001"
root.configure(bg=COLOR_TRANS)
root.overrideredirect(True) 
root.wm_attributes("-transparentcolor", COLOR_TRANS) 
root.wm_attributes("-topmost", True) 

def _process_ui_queue():
    """Consume _ui_queue desde el hilo principal de Tkinter de forma thread-safe.
    Los hilos secundarios (speaker_thread, etc.) ponen callbacks en _ui_queue;
    esta función los ejecuta en el hilo correcto cada 50ms.
    """
    try:
        while not _ui_queue.empty():
            fn = _ui_queue.get_nowait()
            fn()
    except Exception:
        pass
    root.after(50, _process_ui_queue)

root.after(50, _process_ui_queue)

canvas = tk.Canvas(root, width=350, height=350, bg=COLOR_TRANS, highlightthickness=0)
canvas.pack(pady=(10, 0))

# HUD Elements
center_x, center_y = 175, 160
hud_radius = 85

# Outer rings
canvas.create_oval(center_x-hud_radius-20, center_y-hud_radius-20, center_x+hud_radius+20, center_y+hud_radius+20, outline="#003344", width=2)
canvas.create_oval(center_x-hud_radius-8, center_y-hud_radius-8, center_x+hud_radius+8, center_y+hud_radius+8, outline="#0088cc", width=1, dash=(4, 4))

# Inner filled circle
status_circle = canvas.create_oval(center_x-hud_radius, center_y-hud_radius, center_x+hud_radius, center_y+hud_radius, fill="#001122", outline="#0055ff", width=3)

# Animated arcs
arc_outer = canvas.create_arc(center_x-hud_radius-30, center_y-hud_radius-30, center_x+hud_radius+30, center_y+hud_radius+30, start=0, extent=60, outline="#00ffcc", width=3, style=tk.ARC)
arc_inner = canvas.create_arc(center_x-hud_radius+15, center_y-hud_radius+15, center_x+hud_radius-15, center_y+hud_radius-15, start=180, extent=90, outline="#0055ff", width=4, style=tk.ARC)

# Labels
lbl_status = tk.Label(root, text="SISTEMA EN LÍNEA", font=("Consolas", 10, "bold"), bg=COLOR_TRANS, fg="#00e5ff")
lbl_status.place(x=center_x, y=center_y, anchor="center")

lbl_subtitle = tk.Label(root, text="", font=("Consolas", 11), bg=COLOR_TRANS, fg="#aaeeff", wraplength=320, justify=tk.CENTER)
lbl_subtitle.pack(pady=5)

lbl_reloj = tk.Label(root, text="00:00:00", font=("Consolas", 14, "bold"), bg=COLOR_TRANS, fg="#00e5ff")
lbl_reloj.place(x=175, y=25, anchor="center")

lbl_mini_historial = tk.Label(root, text="", font=("Consolas", 8), bg=COLOR_TRANS, fg="#888888", wraplength=320, justify=tk.CENTER)
lbl_mini_historial.place(x=175, y=340, anchor="center")

def update_reloj():
    if 'lbl_reloj' in globals() and lbl_reloj.winfo_exists():
        ahora = datetime.datetime.now(zona_horaria_actual)
        fmt = "%#I:%M:%S %p" if formato_12h else "%H:%M:%S"
        lbl_reloj.configure(text=ahora.strftime(fmt))
    root.after(1000, update_reloj)
update_reloj()

animation_angle = 0
pulse_dir = 1
pulse_val = 1.0
current_state = "idle"

def animate_hud():
    global animation_angle, pulse_dir, pulse_val, current_state
    
    if current_state != "off" and 'canvas' in globals() and canvas.winfo_exists():
        animation_angle = (animation_angle + 3) % 360
        canvas.itemconfig(arc_outer, start=animation_angle)
        canvas.itemconfig(arc_inner, start=360-animation_angle)
        
        pulse_val += 0.05 * pulse_dir
        if pulse_val >= 1.5: pulse_dir = -1
        elif pulse_val <= 0.5: pulse_dir = 1
        
        # Breathing effect
        offset = int(5 * pulse_val)
        if current_state == "idle":
            canvas.coords(status_circle, center_x-hud_radius-offset/2, center_y-hud_radius-offset/2, center_x+hud_radius+offset/2, center_y+hud_radius+offset/2)
        elif current_state == "listening":
            canvas.coords(status_circle, center_x-hud_radius-offset, center_y-hud_radius-offset, center_x+hud_radius+offset, center_y+hud_radius+offset)
            
    root.after(50, animate_hud)

animate_hud()

typewriter_text = ""
typewriter_idx = 0

def type_text():
    global typewriter_idx
    if typewriter_idx < len(typewriter_text):
        if 'lbl_subtitle' in globals() and lbl_subtitle.winfo_exists():
            lbl_subtitle.configure(text=typewriter_text[:typewriter_idx+1])
            typewriter_idx += 1
            root.after(30, type_text)

def append_to_chat(sender, text):
    global typewriter_text, typewriter_idx
    print(f"[{sender}]: {text}")
    
    # Mantener el mini historial
    global chat_history
    historial_reciente = ""
    if len(chat_history) >= 2:
        usr_msg = chat_history[-2]['content']
        jar_msg = chat_history[-1]['content']
        usr_cortado = usr_msg[:35] + "..." if len(usr_msg) > 35 else usr_msg
        jar_cortado = jar_msg[:45] + "..." if len(jar_msg) > 45 else jar_msg
        historial_reciente = f"Usr: {usr_cortado}\nJarvis: {jar_cortado}"
    
    def update_lbl():
        global typewriter_text, typewriter_idx
        if 'lbl_subtitle' in globals() and lbl_subtitle.winfo_exists():
            color = "#00e5ff" if sender == "JARVIS" else "#00ff88"
            lbl_subtitle.configure(fg=color)
            typewriter_text = text
            typewriter_idx = 0
            type_text()
            
        if 'lbl_mini_historial' in globals() and lbl_mini_historial.winfo_exists():
            lbl_mini_historial.configure(text=historial_reciente)
            
    def clear_lbl():
        if 'lbl_subtitle' in globals() and lbl_subtitle.winfo_exists():
            if lbl_subtitle.cget("text") == text:
                lbl_subtitle.configure(text="")
                
    if 'root' in globals():
        root.after(0, update_lbl)
        root.after(10000, clear_lbl)

def set_indicator(state):
    global current_state
    current_state = state
    if 'root' not in globals() or 'canvas' not in globals(): return
    def update_ui():
        try:
            if state == "off":
                canvas.itemconfig(status_circle, fill="#111111", outline="#333333")
                lbl_status.configure(text="SISTEMA APAGADO", fg="#555555")
            elif state == "idle":
                canvas.itemconfig(status_circle, fill="#001122", outline="#0055ff")
                lbl_status.configure(text="MODO ESPERA", fg="#0055ff")
            elif state == "listening":
                canvas.itemconfig(status_circle, fill="#002233", outline="#00e5ff")
                lbl_status.configure(text="ESCUCHANDO...", fg="#00e5ff")
            elif state == "processing":
                canvas.itemconfig(status_circle, fill="#330011", outline="#ff0055")
                lbl_status.configure(text="PROCESANDO...", fg="#ff0055")
            elif state == "speaking":
                canvas.itemconfig(status_circle, fill="#003344", outline="#00ffcc")
                lbl_status.configure(text="RESPONDIENDO", fg="#00ffcc")
        except Exception:
            pass
    # Ponemos update_ui en la cola de UI thread-safe para que el hilo principal
    # la ejecute. _ui_queue es consumida por _process_ui_queue() que corre en el
    # hilo principal via root.after(). Esto evita el RuntimeError de tkinter
    # cuando set_indicator se llama desde un hilo secundario (p.ej. speaker_thread).
    _ui_queue.put(update_ui)

def toggle_mic():
    global is_listening_active
    is_listening_active = not is_listening_active
    if is_listening_active: set_indicator("idle")
    else: set_indicator("off")

def on_closing():
    """Ejecuta cierre ordenado del software general y guarda el historial"""
    global is_listening_active, chat_history, modo_radio_activo, titulo_radio_actual
    is_listening_active = False
    modo_radio_activo = False
    
    # Detener Rich Presence de Discord (limpia la activity del perfil)
    if _discord_presence is not None:
        _discord_presence.detener()

    # Cerrar la ventana de video si la radio estaba reproduciendo algo
    if titulo_radio_actual:
        cerrar_ventana_video(titulo_radio_actual)
        titulo_radio_actual = None
        
    if len(chat_history) > 50:
        chat_history = chat_history[-50:]
    try:
        with open(CHAT_HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(chat_history, f, ensure_ascii=False, indent=4)
        print("[Jarvis]: Historial de conversación guardado en memoria central.")
    except Exception as e:
        print(f"[Aviso]: No se pudo guardar el historial ({e})")
        
    root.destroy()
    sys.exit()

drag_data = {"x": 0, "y": 0, "moved": False}

def button_press(event):
    drag_data["x"], drag_data["y"], drag_data["moved"] = event.x, event.y, False

def drag_motion(event):
    drag_data["moved"] = True
    root.geometry(f"+{root.winfo_x() + (event.x - drag_data['x'])}+{root.winfo_y() + (event.y - drag_data['y'])}")

def button_release(event):
    if not drag_data["moved"]: toggle_mic()

canvas.bind("<ButtonPress-1>", button_press)
canvas.bind("<B1-Motion>", drag_motion)
canvas.bind("<ButtonRelease-1>", button_release)
canvas.bind("<Button-3>", lambda e: on_closing())
root.protocol("WM_DELETE_WINDOW", on_closing)

# ==========================================
# 8. SISTEMA DE BOT DE TELEGRAM
# ==========================================
import pydub
from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import Updater, CommandHandler, MessageHandler, Filters, CallbackContext, CallbackQueryHandler

# ===========================================================
# DEPENDENCIAS PARA EL SISTEMA DE CONVERSIÓN DE ARCHIVOS
# Instalar con:
#   pip install docx2pdf pdf2docx pymupdf Pillow
#
# NOTA WORD→PDF: docx2pdf usa Microsoft Word (COM) en Windows.
# Si no tienes Word instalado, instala LibreOffice y añade su
# carpeta bin/ al PATH del sistema (soffice.exe).
# NOTA PPT→PDF: usa LibreOffice headless. Si no está instalado,
# la conversión de .pptx devolverá un error amigable al usuario.
# ===========================================================
try:
    import docx2pdf as _docx2pdf_mod
    DOCX2PDF_DISPONIBLE = True
except ImportError:
    DOCX2PDF_DISPONIBLE = False

try:
    from pdf2docx import Converter as _Pdf2DocxConverter
    PDF2DOCX_DISPONIBLE = True
except ImportError:
    PDF2DOCX_DISPONIBLE = False

try:
    import fitz as _fitz  # PyMuPDF
    PYMUPDF_DISPONIBLE = True
except ImportError:
    PYMUPDF_DISPONIBLE = False

try:
    from PIL import Image as _PILImage
    PIL_DISPONIBLE = True
except ImportError:
    PIL_DISPONIBLE = False

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_ALLOWED_ID = os.getenv("TELEGRAM_ALLOWED_ID")

current_telegram_chat_id = None
telegram_bot_instance = None

def telegram_reply(chat_id, texto):
    """Envia mensajes de respuesta de vuelta al usuario en Telegram"""
    try:
        if telegram_bot_instance and texto and str(texto).strip():
            telegram_bot_instance.send_message(chat_id=chat_id, text=str(texto).strip())
    except Exception as e:
        print(f"[Error Telegram Reply]: {e}")

def check_auth(update: Update) -> bool:
    """Verifica que el usuario de Telegram sea el dueño autorizado"""
    try:
        if str(update.effective_user.id) != str(TELEGRAM_ALLOWED_ID):
            update.message.reply_text("Acceso denegado. Este sistema es privado.")
            return False
        return True
    except Exception as e:
        print(f"[Error de Autenticación]: {e}")
        return False

def telegram_cmd_start(update: Update, context: CallbackContext):
    """Maneja el comando /start"""
    try:
        if not check_auth(update): return
        update.message.reply_text("Sistema Jarvis0officialBot en línea, señor. ¿En qué puedo ayudarle?")
    except Exception as e:
        print(f"[Error Comando Start]: {e}")

def telegram_cmd_hora(update: Update, context: CallbackContext):
    """Maneja el comando /hora"""
    try:
        if not check_auth(update): return
        global current_telegram_chat_id
        current_telegram_chat_id = update.message.chat_id
        process_command("qué hora es")
    except Exception as e:
        print(f"[Error Comando Hora]: {e}")
    finally:
        current_telegram_chat_id = None

def telegram_cmd_clima(update: Update, context: CallbackContext):
    """Maneja el comando /clima"""
    try:
        if not check_auth(update): return
        global current_telegram_chat_id
        current_telegram_chat_id = update.message.chat_id
        if context.args:
            ciudad = " ".join(context.args)
            process_command(f"clima en {ciudad}")
        else:
            update.message.reply_text("Por favor indique una ciudad. Ejemplo: /clima Madrid")
    except Exception as e:
        print(f"[Error Comando Clima]: {e}")
    finally:
        current_telegram_chat_id = None

def telegram_cmd_bateria(update: Update, context: CallbackContext):
    """Maneja el comando /bateria"""
    try:
        if not check_auth(update): return
        global current_telegram_chat_id
        current_telegram_chat_id = update.message.chat_id
        process_command("batería")
    except Exception as e:
        print(f"[Error Comando Bateria]: {e}")
    finally:
        current_telegram_chat_id = None

def telegram_cmd_tareas(update: Update, context: CallbackContext):
    """Maneja el comando /tareas"""
    try:
        if not check_auth(update): return
        global current_telegram_chat_id
        current_telegram_chat_id = update.message.chat_id
        process_command("léeme mis tareas")
    except Exception as e:
        print(f"[Error Comando Tareas]: {e}")
    finally:
        current_telegram_chat_id = None

def telegram_cmd_notas(update: Update, context: CallbackContext):
    """Maneja el comando /notas"""
    try:
        if not check_auth(update): return
        global current_telegram_chat_id
        current_telegram_chat_id = update.message.chat_id
        process_command("léeme mis notas")
    except Exception as e:
        print(f"[Error Comando Notas]: {e}")
    finally:
        current_telegram_chat_id = None

def telegram_cmd_agenda(update: Update, context: CallbackContext):
    """Maneja el comando /agenda"""
    try:
        if not check_auth(update): return
        global current_telegram_chat_id
        current_telegram_chat_id = update.message.chat_id
        process_command("qué tengo hoy")
    except Exception as e:
        print(f"[Error Comando Agenda]: {e}")
    finally:
        current_telegram_chat_id = None

def telegram_cmd_ayuda(update: Update, context: CallbackContext):
    """Maneja el comando /ayuda"""
    try:
        if not check_auth(update): return
        global current_telegram_chat_id
        current_telegram_chat_id = update.message.chat_id
        process_command("ayuda")
    except Exception as e:
        print(f"[Error Comando Ayuda]: {e}")
    finally:
        current_telegram_chat_id = None

def telegram_handle_text(update: Update, context: CallbackContext):
    """Procesa los mensajes de texto normales y los manda al cerebro de Jarvis"""
    try:
        if not check_auth(update): return
        global current_telegram_chat_id
        current_telegram_chat_id = update.message.chat_id
        texto = update.message.text.lower()
        
        # Bloquea comandos que actúan sobre la PC física
        if any(cmd in texto for cmd in ["apaga el pc", "reinicia el pc", "suspende el pc", "volumen", "captura de pantalla", "abre", "cierra", "silencia"]):
            update.message.reply_text("Lo siento señor, esa función solo está disponible desde la PC.")
        else:
            chat_history.append({"role": "user", "content": update.message.text})
            process_command(texto)
            
        
    except Exception as e:
        print(f"[Error procesando Texto Telegram]: {e}")
    finally:
        current_telegram_chat_id = None

def telegram_handle_voice(update: Update, context: CallbackContext):
    """Recibe notas de voz, las descarga, convierte a WAV y transcribe"""
    try:
        if not check_auth(update): return
        global current_telegram_chat_id
        current_telegram_chat_id = update.message.chat_id
        
        # Descargar nota de voz
        file = update.message.voice.get_file()
        file.download("jarvis_temp_voice.ogg")
        
        # Convertir a formato WAV usando Pydub
        audio = pydub.AudioSegment.from_ogg("jarvis_temp_voice.ogg")
        audio.export("jarvis_temp_voice.wav", format="wav")
        
        # Transcribir con speech_recognition
        r = sr.Recognizer()
        with sr.AudioFile("jarvis_temp_voice.wav") as source:
            audio_data = r.record(source)
            texto = r.recognize_google(audio_data, language="es-ES").lower()
            
        update.message.reply_text(f"🎙️ Transcripción: {texto}")
        
        # Bloquea comandos físicos y procesa el resto
        if any(cmd in texto for cmd in ["apaga el pc", "reinicia el pc", "suspende el pc", "volumen", "captura de pantalla", "abre", "cierra", "silencia"]):
            update.message.reply_text("Lo siento señor, esa función solo está disponible desde la PC.")
        else:
            chat_history.append({"role": "user", "content": texto})
            process_command(texto)
            
    except sr.UnknownValueError:
        update.message.reply_text("No pude entender el audio, señor.")
    except Exception as e:
        update.message.reply_text(f"Ocurrió un error al procesar su nota de voz, señor.")
        print(f"[Error procesando Voz Telegram]: {e}")
    finally:
        current_telegram_chat_id = None

def telegram_handle_photo(update: Update, context: CallbackContext):
    """Recibe una foto enviada directamente en Telegram y muestra botones de conversión inline."""
    try:
        if not check_auth(update): return

        # Telegram envía la foto en múltiples resoluciones; elegimos la de mayor calidad (última)
        foto = update.message.photo[-1]
        file_id = foto.file_id

        # Las fotos enviadas por Telegram siempre se comprimen a JPEG
        nombre_original = "imagen_telegram.jpg"
        ext = ".jpg"

        # Verificar tamaño (file_size puede ser None en fotos antiguas de la API)
        if foto.file_size and foto.file_size > _MAX_FILE_BYTES:
            update.message.reply_text(
                f"❌ La imagen es demasiado grande ({foto.file_size // (1024*1024)} MB). "
                f"El límite es de 20 MB."
            )
            return

        # Guardar metadatos en user_data para el callback posterior
        context.user_data["conv_file_id"]  = file_id
        context.user_data["conv_filename"] = nombre_original
        context.user_data["conv_ext"]      = ext

        teclado = _get_conversion_buttons(ext, file_id)
        update.message.reply_text(
            "🖼️ Imagen recibida. Seleccione el formato de conversión:",
            reply_markup=teclado
        )

    except Exception as e:
        print(f"[Error procesando Foto Telegram]: {e}")
        try:
            update.message.reply_text("❌ Ocurrió un error al procesar la imagen. Por favor intente nuevamente.")
        except Exception:
            pass

# ==========================================
# SISTEMA DE CONVERSIÓN DE ARCHIVOS (TELEGRAM)
# ==========================================

# Directorio temporal para archivos de conversión
_CONV_TEMP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jarvis_conversiones_temp")
os.makedirs(_CONV_TEMP_DIR, exist_ok=True)

# Mapa de extensiones soportadas → lista de (callback_data, texto_botón)
_CONV_OPCIONES = {
    ".docx": [
        ("conv_docx_pdf",  "📄 Convertir a PDF"),
        ("conv_docx_txt",  "📝 Convertir a TXT"),
    ],
    ".doc": [
        ("conv_docx_pdf",  "📄 Convertir a PDF"),
        ("conv_docx_txt",  "📝 Convertir a TXT"),
    ],
    ".pdf": [
        ("conv_pdf_docx",  "📝 Convertir a Word"),
        ("conv_pdf_imgs",  "🖼️ Convertir a imágenes"),
        ("conv_pdf_txt",   "📃 Extraer texto"),
    ],
    ".pptx": [
        ("conv_pptx_pdf",  "📄 Convertir a PDF"),
    ],
    ".ppt": [
        ("conv_pptx_pdf",  "📄 Convertir a PDF"),
    ],
    ".jpg": [
        ("conv_img_pdf",   "📄 Convertir a PDF"),
        ("conv_img_png",   "🔄 Convertir a PNG"),
        ("conv_img_webp",  "🔄 Convertir a WEBP"),
    ],
    ".jpeg": [
        ("conv_img_pdf",   "📄 Convertir a PDF"),
        ("conv_img_png",   "🔄 Convertir a PNG"),
        ("conv_img_webp",  "🔄 Convertir a WEBP"),
    ],
    ".png": [
        ("conv_img_pdf",   "📄 Convertir a PDF"),
        ("conv_img_jpg",   "🔄 Convertir a JPG"),
        ("conv_img_webp",  "🔄 Convertir a WEBP"),
    ],
    ".webp": [
        ("conv_img_pdf",   "📄 Convertir a PDF"),
        ("conv_img_jpg",   "🔄 Convertir a JPG"),
        ("conv_img_png",   "🔄 Convertir a PNG"),
    ],
    ".bmp": [
        ("conv_img_pdf",   "📄 Convertir a PDF"),
        ("conv_img_jpg",   "🔄 Convertir a JPG"),
        ("conv_img_png",   "🔄 Convertir a PNG"),
    ],
}

# Tamaño máximo aceptado para conversión (20 MB)
_MAX_FILE_BYTES = 20 * 1024 * 1024


def _get_conversion_buttons(ext: str, file_id: str) -> InlineKeyboardMarkup:
    """Genera un teclado inline con los botones de conversión para la extensión dada."""
    opciones = _CONV_OPCIONES.get(ext.lower(), [])
    # El callback_data incluye el file_id para poder recuperar el archivo después
    # Formato: conv_<tipo>|<file_id>
    # Telegram limita callback_data a 64 bytes, así que usamos solo los primeros 40 chars del file_id
    short_id = file_id[:40]
    botones = [
        [InlineKeyboardButton(texto, callback_data=f"{cb}|{short_id}")]
        for cb, texto in opciones
    ]
    return InlineKeyboardMarkup(botones)


def _hacer_conversion(ruta_entrada: str, tipo_conversion: str, nombre_original: str) -> list:
    """
    Realiza la conversión del archivo indicado.
    Devuelve una lista de rutas de archivos resultantes.
    Lanza RuntimeError con mensaje en español si algo falla.
    """
    base = os.path.splitext(os.path.basename(nombre_original))[0]
    salidas = []

    try:
        # --- WORD → PDF ---
        if tipo_conversion == "conv_docx_pdf":
            if not DOCX2PDF_DISPONIBLE:
                raise RuntimeError("La librería docx2pdf no está instalada. Ejecute: pip install docx2pdf")
            ruta_salida = os.path.join(_CONV_TEMP_DIR, f"{base}_convertido.pdf")
            _docx2pdf_mod.convert(ruta_entrada, ruta_salida)
            salidas.append(ruta_salida)

        # --- WORD → TXT ---
        elif tipo_conversion == "conv_docx_txt":
            try:
                from docx import Document as _DocxDoc
            except ImportError:
                raise RuntimeError("La librería python-docx no está instalada. Ejecute: pip install python-docx")
            doc = _DocxDoc(ruta_entrada)
            texto_extraido = "\n".join([p.text for p in doc.paragraphs if p.text.strip()])
            ruta_salida = os.path.join(_CONV_TEMP_DIR, f"{base}_convertido.txt")
            with open(ruta_salida, "w", encoding="utf-8") as f:
                f.write(texto_extraido)
            salidas.append(ruta_salida)

        # --- PDF → WORD ---
        elif tipo_conversion == "conv_pdf_docx":
            if not PDF2DOCX_DISPONIBLE:
                raise RuntimeError("La librería pdf2docx no está instalada. Ejecute: pip install pdf2docx")
            ruta_salida = os.path.join(_CONV_TEMP_DIR, f"{base}_convertido.docx")
            conv = _Pdf2DocxConverter(ruta_entrada)
            conv.convert(ruta_salida, start=0, end=None)
            conv.close()
            salidas.append(ruta_salida)

        # --- PDF → IMÁGENES (una por página) ---
        elif tipo_conversion == "conv_pdf_imgs":
            if not PYMUPDF_DISPONIBLE:
                raise RuntimeError("La librería PyMuPDF no está instalada. Ejecute: pip install pymupdf")
            doc_pdf = _fitz.open(ruta_entrada)
            if doc_pdf.page_count > 20:
                raise RuntimeError(f"El PDF tiene {doc_pdf.page_count} páginas. Por seguridad solo se procesan hasta 20 páginas.")
            for i, pagina in enumerate(doc_pdf):
                mat = _fitz.Matrix(2.0, 2.0)  # 2x zoom = ~150 DPI
                pix = pagina.get_pixmap(matrix=mat)
                ruta_img = os.path.join(_CONV_TEMP_DIR, f"{base}_pagina_{i+1:03d}.png")
                pix.save(ruta_img)
                salidas.append(ruta_img)
            doc_pdf.close()

        # --- PDF → TXT ---
        elif tipo_conversion == "conv_pdf_txt":
            if not PYMUPDF_DISPONIBLE:
                raise RuntimeError("La librería PyMuPDF no está instalada. Ejecute: pip install pymupdf")
            doc_pdf = _fitz.open(ruta_entrada)
            texto_completo = ""
            for pagina in doc_pdf:
                texto_completo += pagina.get_text()
            doc_pdf.close()
            ruta_salida = os.path.join(_CONV_TEMP_DIR, f"{base}_texto.txt")
            with open(ruta_salida, "w", encoding="utf-8") as f:
                f.write(texto_completo)
            salidas.append(ruta_salida)

        # --- POWERPOINT → PDF (vía LibreOffice headless) ---
        elif tipo_conversion == "conv_pptx_pdf":
            # Intentar con LibreOffice headless (multiplataforma)
            rutas_libreoffice = [
                r"C:\Program Files\LibreOffice\program\soffice.exe",
                r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
                "soffice",  # Si está en PATH
            ]
            soffice_exe = None
            for ruta_lo in rutas_libreoffice:
                if ruta_lo == "soffice":
                    try:
                        resultado_check = subprocess.run(["soffice", "--version"], capture_output=True, timeout=5)
                        if resultado_check.returncode == 0:
                            soffice_exe = "soffice"
                            break
                    except Exception:
                        pass
                elif os.path.exists(ruta_lo):
                    soffice_exe = ruta_lo
                    break

            if not soffice_exe:
                # Intentar con docx2pdf como último recurso (funciona si Word está instalado)
                if DOCX2PDF_DISPONIBLE:
                    ruta_salida = os.path.join(_CONV_TEMP_DIR, f"{base}_convertido.pdf")
                    _docx2pdf_mod.convert(ruta_entrada, ruta_salida)
                    salidas.append(ruta_salida)
                else:
                    raise RuntimeError(
                        "Para convertir PowerPoint a PDF se necesita LibreOffice instalado. "
                        "Descárguelo gratis en: https://www.libreoffice.org/download/"
                    )
            else:
                resultado = subprocess.run(
                    [soffice_exe, "--headless", "--convert-to", "pdf",
                     "--outdir", _CONV_TEMP_DIR, ruta_entrada],
                    capture_output=True, timeout=60
                )
                if resultado.returncode != 0:
                    raise RuntimeError("LibreOffice no pudo convertir el archivo. Verifique que el archivo no esté dañado.")
                # LibreOffice guarda el PDF con el mismo nombre base
                ruta_salida = os.path.join(_CONV_TEMP_DIR, f"{os.path.splitext(os.path.basename(ruta_entrada))[0]}.pdf")
                if not os.path.exists(ruta_salida):
                    raise RuntimeError("La conversión finalizó pero no se encontró el archivo resultante.")
                salidas.append(ruta_salida)

        # --- IMAGEN → PDF ---
        elif tipo_conversion == "conv_img_pdf":
            if not PIL_DISPONIBLE:
                raise RuntimeError("La librería Pillow no está instalada. Ejecute: pip install Pillow")
            img = _PILImage.open(ruta_entrada).convert("RGB")
            ruta_salida = os.path.join(_CONV_TEMP_DIR, f"{base}_convertido.pdf")
            img.save(ruta_salida, "PDF", resolution=150.0)
            salidas.append(ruta_salida)

        # --- IMAGEN → JPG ---
        elif tipo_conversion == "conv_img_jpg":
            if not PIL_DISPONIBLE:
                raise RuntimeError("La librería Pillow no está instalada. Ejecute: pip install Pillow")
            img = _PILImage.open(ruta_entrada).convert("RGB")
            ruta_salida = os.path.join(_CONV_TEMP_DIR, f"{base}_convertido.jpg")
            img.save(ruta_salida, "JPEG", quality=92)
            salidas.append(ruta_salida)

        # --- IMAGEN → PNG ---
        elif tipo_conversion == "conv_img_png":
            if not PIL_DISPONIBLE:
                raise RuntimeError("La librería Pillow no está instalada. Ejecute: pip install Pillow")
            img = _PILImage.open(ruta_entrada)
            ruta_salida = os.path.join(_CONV_TEMP_DIR, f"{base}_convertido.png")
            img.save(ruta_salida, "PNG")
            salidas.append(ruta_salida)

        # --- IMAGEN → WEBP ---
        elif tipo_conversion == "conv_img_webp":
            if not PIL_DISPONIBLE:
                raise RuntimeError("La librería Pillow no está instalada. Ejecute: pip install Pillow")
            img = _PILImage.open(ruta_entrada)
            ruta_salida = os.path.join(_CONV_TEMP_DIR, f"{base}_convertido.webp")
            img.save(ruta_salida, "WEBP", quality=88)
            salidas.append(ruta_salida)

        else:
            raise RuntimeError(f"Tipo de conversión desconocido: {tipo_conversion}")

    except RuntimeError:
        raise  # Re-lanzar errores de negocio sin envolver
    except Exception as e:
        raise RuntimeError(f"Error inesperado durante la conversión: {e}")

    if not salidas:
        raise RuntimeError("La conversión no produjo ningún archivo de salida.")

    return salidas


def telegram_handle_document(update: Update, context: CallbackContext):
    """Recibe un documento, detecta su tipo y muestra botones de conversión inline."""
    try:
        if not check_auth(update): return

        doc = update.message.document
        nombre_original = doc.file_name or "archivo"
        ext = os.path.splitext(nombre_original)[1].lower()

        # Verificar si el tipo está soportado
        if ext not in _CONV_OPCIONES:
            update.message.reply_text(
                f"❌ El tipo de archivo *{ext or 'desconocido'}* no está soportado para conversión.\n\n"
                f"Tipos soportados: Word (.docx), PDF, PowerPoint (.pptx), "
                f"imágenes (.jpg, .png, .webp, .bmp)",
                parse_mode="Markdown"
            )
            return

        # Verificar tamaño
        if doc.file_size and doc.file_size > _MAX_FILE_BYTES:
            update.message.reply_text(
                f"❌ El archivo es demasiado grande ({doc.file_size // (1024*1024)} MB). "
                f"El límite es de 20 MB."
            )
            return

        # Guardar metadatos en user_data para el callback posterior
        file_id = doc.file_id
        context.user_data["conv_file_id"] = file_id
        context.user_data["conv_filename"] = nombre_original
        context.user_data["conv_ext"] = ext

        teclado = _get_conversion_buttons(ext, file_id)
        update.message.reply_text(
            f"📁 Archivo recibido: *{nombre_original}*\n"
            f"Seleccione el formato de conversión:",
            reply_markup=teclado,
            parse_mode="Markdown"
        )

    except Exception as e:
        print(f"[Error Documento Telegram]: {e}")
        try:
            update.message.reply_text("❌ Ocurrió un error al procesar el archivo. Por favor intente nuevamente.")
        except Exception:
            pass


def telegram_handle_conversion_callback(update: Update, context: CallbackContext):
    """Procesa el botón inline presionado por el usuario y realiza la conversión."""
    query = update.callback_query
    ruta_entrada = None
    archivos_salida = []

    try:
        # Verificar autenticación usando el usuario del callback
        if str(query.from_user.id) != str(TELEGRAM_ALLOWED_ID):
            query.answer("Acceso denegado.")
            return

        query.answer()  # Confirmar recepción del callback a Telegram

        # Parsear callback_data: formato "conv_<tipo>|<short_file_id>"
        datos = query.data.split("|")
        tipo_conversion = datos[0]

        # Recuperar metadatos del archivo (guardados cuando llegó el documento)
        file_id = context.user_data.get("conv_file_id", "")
        nombre_original = context.user_data.get("conv_filename", "archivo")
        ext = context.user_data.get("conv_ext", "")

        if not file_id:
            query.edit_message_text("❌ No se encontró el archivo original. Por favor envíe el archivo nuevamente.")
            return

        # Mostrar mensaje de estado mientras se convierte
        query.edit_message_text(f"⚙️ Convirtiendo *{nombre_original}*, un momento...\n_(esto puede tardar unos segundos)_", parse_mode="Markdown")

        # Descargar el archivo original a la carpeta temporal
        tg_file = context.bot.get_file(file_id)
        extension_entrada = os.path.splitext(nombre_original)[1]
        ruta_entrada = os.path.join(_CONV_TEMP_DIR, f"entrada_{query.from_user.id}{extension_entrada}")
        tg_file.download(ruta_entrada)

        # Realizar la conversión
        archivos_salida = _hacer_conversion(ruta_entrada, tipo_conversion, nombre_original)

        # Enviar el/los archivos resultantes
        chat_id = query.message.chat_id
        if len(archivos_salida) == 1:
            with open(archivos_salida[0], "rb") as f:
                context.bot.send_document(
                    chat_id=chat_id,
                    document=f,
                    filename=os.path.basename(archivos_salida[0]),
                    caption=f"✅ Conversión completada: *{os.path.basename(archivos_salida[0])}*",
                    parse_mode="Markdown"
                )
            query.edit_message_text(f"✅ ¡Listo! Archivo convertido enviado correctamente.")
        else:
            # Múltiples archivos (ej. PDF → imágenes)
            query.edit_message_text(f"✅ Conversión completada. Enviando {len(archivos_salida)} archivo(s)...")
            for ruta_img in archivos_salida:
                with open(ruta_img, "rb") as f:
                    context.bot.send_document(
                        chat_id=chat_id,
                        document=f,
                        filename=os.path.basename(ruta_img)
                    )

    except RuntimeError as e:
        # Error de negocio con mensaje descriptivo
        mensaje_error = f"❌ Error en la conversión: {e}"
        print(f"[Error Conversión Telegram]: {e}")
        try:
            query.edit_message_text(mensaje_error)
        except Exception:
            pass
    except Exception as e:
        print(f"[Error inesperado Conversión Telegram]: {e}")
        try:
            query.edit_message_text("❌ Ocurrió un error inesperado durante la conversión. Por favor intente nuevamente.")
        except Exception:
            pass
    finally:
        # Limpiar archivos temporales
        try:
            if ruta_entrada and os.path.exists(ruta_entrada):
                os.remove(ruta_entrada)
            for ruta in archivos_salida:
                if os.path.exists(ruta):
                    os.remove(ruta)
        except Exception as e:
            print(f"[Aviso limpieza temp]: {e}")


def start_telegram_bot():
    """Inicializa el bot y se mantiene en segundo plano de forma no bloqueante"""
    global telegram_bot_instance
    try:
        # Suprimir logs de error de red inofensivos de telegram (Connection aborted, etc.)
        import logging
        logging.getLogger("telegram").setLevel(logging.CRITICAL)
        
        if not TELEGRAM_TOKEN or not TELEGRAM_ALLOWED_ID:
            speak_and_wait("Señor, el bot de Telegram no tiene credenciales en el archivo punto env. Iniciando sin bot.")
            return
            
        updater = Updater(TELEGRAM_TOKEN, use_context=True)
        dp = updater.dispatcher
        telegram_bot_instance = updater.bot
        
        # Asignar comandos rápidos
        dp.add_handler(CommandHandler("start", telegram_cmd_start))
        dp.add_handler(CommandHandler("hora", telegram_cmd_hora))
        dp.add_handler(CommandHandler("clima", telegram_cmd_clima))
        dp.add_handler(CommandHandler("bateria", telegram_cmd_bateria))
        dp.add_handler(CommandHandler("tareas", telegram_cmd_tareas))
        dp.add_handler(CommandHandler("notas", telegram_cmd_notas))
        dp.add_handler(CommandHandler("agenda", telegram_cmd_agenda))
        dp.add_handler(CommandHandler("ayuda", telegram_cmd_ayuda))
        
        # Asignar manejo de multimedia y texto
        dp.add_handler(MessageHandler(Filters.text & ~Filters.command, telegram_handle_text))
        dp.add_handler(MessageHandler(Filters.voice, telegram_handle_voice))
        dp.add_handler(MessageHandler(Filters.photo, telegram_handle_photo))
        dp.add_handler(MessageHandler(Filters.document, telegram_handle_document))

        # Handler de botones inline para el sistema de conversión de archivos
        dp.add_handler(CallbackQueryHandler(telegram_handle_conversion_callback, pattern=r'^conv_'))
        
        # Iniciar polling en background (propio de la librería)
        updater.start_polling()
        print("[Telegram] Bot de Telegram iniciado exitosamente en segundo plano.")
        
    except Exception as e:
        print(f"[Error Inicio Telegram]: {e}")
        speak_and_wait("Señor, hubo un fallo crítico al intentar iniciar el bot de Telegram. Los sistemas principales seguirán operando con normalidad.")

# ==========================================
# VISOR DE GMAIL INTEGRADO
# ==========================================

# Buscar credentials.json considerando doble extensión accidental
_GMAIL_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_GMAIL_CREDENTIALS = None
for _cred_name in ["credentials.json", "credentials.json.json"]:
    _cred_path = os.path.join(_GMAIL_BASE_DIR, _cred_name)
    if os.path.exists(_cred_path):
        _GMAIL_CREDENTIALS = _cred_path
        break

_GMAIL_TOKEN = os.path.join(_GMAIL_BASE_DIR, "token.json")
_GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def _gmail_obtener_servicio():
    """Autentica con OAuth2 y devuelve el servicio de la Gmail API. Lanza excepción si algo falla."""
    if not _GMAIL_CREDENTIALS:
        raise FileNotFoundError(
            "No se encontró credentials.json en la carpeta de Jarvis.\n"
            "Descárgalo desde Google Cloud Console y colócalo aquí."
        )

    try:
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.transport.requests import Request
        import googleapiclient.discovery
    except ImportError as e:
        raise ImportError(
            f"Faltan dependencias de Gmail: {e}\n"
            "Instala con: pip install google-auth-oauthlib google-api-python-client"
        )

    creds = None
    if os.path.exists(_GMAIL_TOKEN):
        try:
            creds = Credentials.from_authorized_user_file(_GMAIL_TOKEN, _GMAIL_SCOPES)
        except Exception:
            creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None

        if not creds:
            flow = InstalledAppFlow.from_client_secrets_file(_GMAIL_CREDENTIALS, _GMAIL_SCOPES)
            creds = flow.run_local_server(port=0)

        with open(_GMAIL_TOKEN, "w") as token_file:
            token_file.write(creds.to_json())

    service = googleapiclient.discovery.build("gmail", "v1", credentials=creds)
    return service


def _gmail_obtener_mensajes(service, max_results=20):
    """Obtiene los últimos N mensajes de la bandeja de entrada."""
    resultado = service.users().messages().list(
        userId="me", labelIds=["INBOX"], maxResults=max_results
    ).execute()
    mensajes_ids = resultado.get("messages", [])

    mensajes = []
    for msg_ref in mensajes_ids:
        try:
            msg = service.users().messages().get(
                userId="me", id=msg_ref["id"], format="full"
            ).execute()

            headers = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
            remitente = headers.get("From", "(sin remitente)")
            asunto = headers.get("Subject", "(sin asunto)")
            fecha_raw = headers.get("Date", "")

            # Extraer hora legible
            try:
                import email.utils
                parsed_date = email.utils.parsedate(fecha_raw)
                if parsed_date:
                    dt = datetime.datetime(*parsed_date[:6])
                    hora = dt.strftime("%d/%m %H:%M")
                else:
                    hora = fecha_raw[:16] if fecha_raw else ""
            except Exception:
                hora = fecha_raw[:16] if fecha_raw else ""

            # Limpiar nombre del remitente (quitar email entre <>)
            remitente_clean = re.sub(r'<[^>]+>', '', remitente).strip().strip('"')
            if not remitente_clean:
                remitente_clean = remitente

            # Extraer cuerpo del correo
            cuerpo = _gmail_extraer_cuerpo(msg.get("payload", {}))

            mensajes.append({
                "id": msg_ref["id"],
                "remitente": remitente_clean[:40],
                "asunto": asunto,
                "hora": hora,
                "cuerpo": cuerpo
            })
        except Exception as e:
            print(f"[Gmail] Error leyendo mensaje {msg_ref['id']}: {e}")
            continue

    return mensajes


def _gmail_extraer_cuerpo(payload):
    """Extrae el texto plano del cuerpo de un mensaje de Gmail de forma recursiva."""
    import base64

    mime_type = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data", "")

    if body_data and mime_type == "text/plain":
        try:
            texto = base64.urlsafe_b64decode(body_data + "==").decode("utf-8", errors="replace")
            return texto.strip()
        except Exception:
            pass

    partes = payload.get("parts", [])
    texto_plano = None
    texto_html = None

    for parte in partes:
        resultado = _gmail_extraer_cuerpo(parte)
        if resultado:
            if parte.get("mimeType") == "text/plain":
                texto_plano = resultado
            elif parte.get("mimeType") == "text/html":
                texto_html = resultado
            elif not texto_plano:
                texto_plano = resultado

    if texto_plano:
        return texto_plano
    if texto_html:
        # Quitar tags HTML básicos
        limpio = re.sub(r'<[^>]+>', ' ', texto_html)
        limpio = re.sub(r'&nbsp;', ' ', limpio)
        limpio = re.sub(r'&amp;', '&', limpio)
        limpio = re.sub(r'&lt;', '<', limpio)
        limpio = re.sub(r'&gt;', '>', limpio)
        limpio = re.sub(r'\s+', ' ', limpio).strip()
        return limpio

    return "[Sin contenido]"


def abrir_visor_gmail():
    """Abre la ventana gráfica del visor de Gmail con estética HUD sci-fi."""
    speak_and_wait("Abriendo el sistema de correo, señor.")

    # Colores del HUD Jarvis
    COLOR_BG       = "#0a0a0a"
    COLOR_CYAN     = "#00e5ff"
    COLOR_AZUL     = "#0055ff"
    COLOR_AZUL_OSC = "#001a3a"
    COLOR_BORDE    = "#003366"
    COLOR_TEXTO    = "#c0e8ff"
    COLOR_SEL_BG   = "#002244"
    COLOR_BTN      = "#003355"
    COLOR_BTN_HOV  = "#004477"
    FUENTE_TITULO  = ("Consolas", 13, "bold")
    FUENTE_LISTA   = ("Consolas", 9)
    FUENTE_CUERPO  = ("Consolas", 10)
    FUENTE_BTN     = ("Consolas", 9, "bold")

    win = tk.Toplevel()
    win.title("JARVIS — SISTEMA DE CORREO")
    win.geometry("1150x680")
    win.configure(bg=COLOR_BG)
    win.resizable(True, True)

    # ── Título ──────────────────────────────────────────────────────────
    frame_titulo = tk.Frame(win, bg=COLOR_BG)
    frame_titulo.pack(fill=tk.X, padx=15, pady=(12, 0))

    lbl_titulo = tk.Label(
        frame_titulo,
        text="▌ JARVIS — SISTEMA DE CORREO ELECTRÓNICO",
        font=FUENTE_TITULO,
        bg=COLOR_BG,
        fg=COLOR_CYAN,
        anchor="w"
    )
    lbl_titulo.pack(side=tk.LEFT)

    lbl_estado = tk.Label(
        frame_titulo,
        text="● CONECTANDO...",
        font=("Consolas", 9),
        bg=COLOR_BG,
        fg="#ffaa00"
    )
    lbl_estado.pack(side=tk.RIGHT)

    # Línea separadora
    tk.Frame(win, bg=COLOR_AZUL, height=1).pack(fill=tk.X, padx=15, pady=(4, 8))

    # ── Botones superiores ───────────────────────────────────────────────
    frame_botones = tk.Frame(win, bg=COLOR_BG)
    frame_botones.pack(fill=tk.X, padx=15, pady=(0, 8))

    estado_mensajes = {"lista": [], "seleccionado": None, "servicio": None}

    def _estilo_btn(btn):
        btn.configure(bg=COLOR_BTN, fg=COLOR_CYAN, font=FUENTE_BTN,
                      relief=tk.FLAT, bd=0, padx=12, pady=5, cursor="hand2")
        btn.bind("<Enter>", lambda e: btn.configure(bg=COLOR_BTN_HOV))
        btn.bind("<Leave>", lambda e: btn.configure(bg=COLOR_BTN))

    # ── Panel principal dividido ─────────────────────────────────────────
    frame_main = tk.Frame(win, bg=COLOR_BG)
    frame_main.pack(fill=tk.BOTH, expand=True, padx=15, pady=(0, 10))

    # Panel izquierdo: lista de correos
    frame_izq = tk.Frame(frame_main, bg=COLOR_BORDE, bd=1)
    frame_izq.pack(side=tk.LEFT, fill=tk.BOTH, padx=(0, 8))

    lbl_lista_tit = tk.Label(
        frame_izq,
        text=" BANDEJA DE ENTRADA ",
        font=("Consolas", 9, "bold"),
        bg=COLOR_AZUL,
        fg=COLOR_CYAN,
        anchor="w"
    )
    lbl_lista_tit.pack(fill=tk.X)

    # Listbox con scrollbar
    frame_lb = tk.Frame(frame_izq, bg=COLOR_BG)
    frame_lb.pack(fill=tk.BOTH, expand=True)

    scrollbar_lista = tk.Scrollbar(frame_lb, orient=tk.VERTICAL, bg=COLOR_BG, troughcolor=COLOR_AZUL_OSC)
    scrollbar_lista.pack(side=tk.RIGHT, fill=tk.Y)

    listbox = tk.Listbox(
        frame_lb,
        font=("Consolas", 9),
        bg=COLOR_BG,
        fg=COLOR_TEXTO,
        selectbackground=COLOR_SEL_BG,
        selectforeground=COLOR_CYAN,
        activestyle="none",
        highlightbackground=COLOR_BORDE,
        highlightcolor=COLOR_CYAN,
        highlightthickness=1,
        relief=tk.FLAT,
        bd=0,
        width=44,
        yscrollcommand=scrollbar_lista.set
    )
    listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scrollbar_lista.config(command=listbox.yview)

    # Panel derecho: cuerpo del correo
    frame_der = tk.Frame(frame_main, bg=COLOR_BORDE, bd=1)
    frame_der.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    lbl_cuerpo_tit = tk.Label(
        frame_der,
        text=" CONTENIDO DEL MENSAJE ",
        font=("Consolas", 9, "bold"),
        bg=COLOR_AZUL,
        fg=COLOR_CYAN,
        anchor="w"
    )
    lbl_cuerpo_tit.pack(fill=tk.X)

    # Asunto del correo seleccionado
    lbl_asunto = tk.Label(
        frame_der,
        text="",
        font=("Consolas", 10, "bold"),
        bg=COLOR_AZUL_OSC,
        fg=COLOR_CYAN,
        anchor="w",
        wraplength=680,
        justify=tk.LEFT,
        padx=8,
        pady=5
    )
    lbl_asunto.pack(fill=tk.X)

    lbl_meta = tk.Label(
        frame_der,
        text="",
        font=("Consolas", 8),
        bg=COLOR_AZUL_OSC,
        fg="#5599bb",
        anchor="w",
        padx=8,
        pady=2
    )
    lbl_meta.pack(fill=tk.X)

    tk.Frame(frame_der, bg=COLOR_AZUL, height=1).pack(fill=tk.X)

    # ScrolledText para el cuerpo
    frame_cuerpo_scroll = tk.Frame(frame_der, bg=COLOR_BG)
    frame_cuerpo_scroll.pack(fill=tk.BOTH, expand=True)

    txt_cuerpo = tk.Text(
        frame_cuerpo_scroll,
        font=FUENTE_CUERPO,
        bg=COLOR_BG,
        fg=COLOR_TEXTO,
        insertbackground=COLOR_CYAN,
        selectbackground=COLOR_SEL_BG,
        selectforeground=COLOR_CYAN,
        relief=tk.FLAT,
        bd=0,
        wrap=tk.WORD,
        padx=10,
        pady=8,
        state=tk.DISABLED
    )
    scrollbar_cuerpo = tk.Scrollbar(frame_cuerpo_scroll, orient=tk.VERTICAL,
                                    bg=COLOR_BG, troughcolor=COLOR_AZUL_OSC)
    scrollbar_cuerpo.pack(side=tk.RIGHT, fill=tk.Y)
    txt_cuerpo.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scrollbar_cuerpo.config(command=txt_cuerpo.yview)
    txt_cuerpo.config(yscrollcommand=scrollbar_cuerpo.set)

    # ── Funciones internas ───────────────────────────────────────────────
    def _mostrar_cuerpo(msg):
        """Muestra el correo seleccionado en el panel derecho."""
        estado_mensajes["seleccionado"] = msg
        lbl_asunto.configure(text=f"  {msg['asunto']}")
        lbl_meta.configure(text=f"  De: {msg['remitente']}    {msg['hora']}")
        txt_cuerpo.configure(state=tk.NORMAL)
        txt_cuerpo.delete("1.0", tk.END)
        cuerpo = msg["cuerpo"] if msg["cuerpo"] else "[Sin contenido]"
        txt_cuerpo.insert(tk.END, cuerpo)
        txt_cuerpo.configure(state=tk.DISABLED)
        txt_cuerpo.yview_moveto(0)

    def _on_seleccion(event):
        """Callback al hacer clic en un correo de la lista."""
        sel = listbox.curselection()
        if sel:
            idx = sel[0]
            if 0 <= idx < len(estado_mensajes["lista"]):
                _mostrar_cuerpo(estado_mensajes["lista"][idx])

    listbox.bind("<<ListboxSelect>>", _on_seleccion)

    def _poblar_lista(mensajes):
        """Rellena el Listbox con los correos obtenidos."""
        listbox.delete(0, tk.END)
        estado_mensajes["lista"] = mensajes
        for msg in mensajes:
            remitente = msg["remitente"][:25].ljust(26)
            asunto = msg["asunto"][:28] if msg["asunto"] else "(sin asunto)"
            asunto = asunto[:28].ljust(29)
            hora = msg["hora"]
            listbox.insert(tk.END, f" {remitente} {asunto} {hora}")

    def _cargar_correos(primer_carga=False):
        """Obtiene los correos en un hilo y actualiza la UI."""
        lbl_estado.configure(text="● CARGANDO...", fg="#ffaa00")
        if primer_carga:
            listbox.delete(0, tk.END)
            listbox.insert(tk.END, "  Conectando con Gmail API...")

        def _worker():
            try:
                if estado_mensajes["servicio"] is None:
                    estado_mensajes["servicio"] = _gmail_obtener_servicio()
                mensajes = _gmail_obtener_mensajes(estado_mensajes["servicio"])
                win.after(0, lambda: _on_carga_exitosa(mensajes))
            except Exception as e:
                win.after(0, lambda err=str(e): _on_error_carga(err))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_carga_exitosa(mensajes):
        lbl_estado.configure(text="● EN LÍNEA", fg="#00ff88")
        _poblar_lista(mensajes)
        if mensajes:
            listbox.selection_set(0)
            _mostrar_cuerpo(mensajes[0])
        else:
            lbl_asunto.configure(text="  Sin mensajes en la bandeja de entrada")
            lbl_meta.configure(text="")

    def _on_error_carga(error_msg):
        lbl_estado.configure(text="● ERROR", fg="#ff3333")
        listbox.delete(0, tk.END)
        listbox.insert(tk.END, "  ERROR AL CONECTAR")
        lbl_asunto.configure(text="  Error de conexión")
        lbl_meta.configure(text="")
        txt_cuerpo.configure(state=tk.NORMAL)
        txt_cuerpo.delete("1.0", tk.END)
        txt_cuerpo.insert(tk.END,
            f"No se pudo conectar con Gmail.\n\nDetalle del error:\n{error_msg}\n\n"
            "Verifique que:\n"
            "  • credentials.json esté en la carpeta de Jarvis\n"
            "  • La Gmail API esté habilitada en Google Cloud\n"
            "  • Tenga conexión a internet"
        )
        txt_cuerpo.configure(state=tk.DISABLED)

    def _actualizar():
        """Botón Actualizar: fuerza recarga de correos."""
        estado_mensajes["seleccionado"] = None
        lbl_asunto.configure(text="")
        lbl_meta.configure(text="")
        txt_cuerpo.configure(state=tk.NORMAL)
        txt_cuerpo.delete("1.0", tk.END)
        txt_cuerpo.configure(state=tk.DISABLED)
        _cargar_correos()

    def _leer_en_voz_alta():
        """Lee el asunto y cuerpo del correo seleccionado con speak_and_wait."""
        msg = estado_mensajes.get("seleccionado")
        if not msg:
            speak_and_wait("No hay ningún correo seleccionado, señor.")
            return
        asunto_voz = msg["asunto"] if msg["asunto"] else "sin asunto"
        cuerpo_voz = msg["cuerpo"] if msg["cuerpo"] else "sin contenido"
        # Truncar para no leer correos kilométricos
        cuerpo_voz = cuerpo_voz[:800]
        texto_lectura = f"Correo de {msg['remitente']}. Asunto: {asunto_voz}. Contenido: {cuerpo_voz}"
        threading.Thread(target=speak_and_wait, args=(texto_lectura,), daemon=True).start()

    # Crear botones ahora que las funciones están definidas
    btn_actualizar = tk.Button(frame_botones, text="🔄  ACTUALIZAR", command=_actualizar)
    _estilo_btn(btn_actualizar)
    btn_actualizar.pack(side=tk.LEFT, padx=(0, 8))

    btn_leer = tk.Button(frame_botones, text="🔊  LEER EN VOZ ALTA", command=_leer_en_voz_alta)
    _estilo_btn(btn_leer)
    btn_leer.pack(side=tk.LEFT, padx=(0, 8))

    # Iniciar carga
    _cargar_correos(primer_carga=True)



# ==========================================
# MÓDULO: YOUTUBE → MP3 → GOOGLE DRIVE
# ==========================================
# Variables de entorno requeridas en .env:
#   DRIVE_FOLDER_ID  → ID de la carpeta destino en Drive
#   FFMPEG_PATH      → Ruta a ffmpeg.exe (opcional si está en PATH)
# Credenciales: usa el mismo credentials.json del directorio
# Token separado: token_drive.json (no sobreescribe el de Gmail)
#
# Dependencias:
#   pip install yt-dlp google-api-python-client google-auth-oauthlib
# ==========================================

DRIVE_FOLDER_ID   = os.getenv("DRIVE_FOLDER_ID", "")
FFMPEG_PATH       = os.getenv("FFMPEG_PATH", "")

# Ruta a la carpeta temporal de descargas de Jarvis
_YT_TEMP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jarvis_yt_temp")

# Token de Drive separado del de Gmail para no invalidarlo
_DRIVE_TOKEN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "token_drive.json")
_DRIVE_SCOPES     = ["https://www.googleapis.com/auth/drive.file"]


def _yt_obtener_drive_service():
    """
    Autentica con OAuth2 y devuelve el servicio de Google Drive API v3.
    Usa token_drive.json para no interferir con el token de Gmail.
    Lanza excepción descriptiva si faltan dependencias o credenciales.
    """
    try:
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.transport.requests import Request
        import googleapiclient.discovery
    except ImportError as e:
        raise ImportError(
            f"Falta una dependencia de Drive API: {e}\n"
            "Instala con: pip install google-api-python-client google-auth-oauthlib"
        )

    # Buscar credentials.json (soporta doble extensión accidental)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    cred_path = None
    for nombre in ["credentials.json", "credentials.json.json"]:
        ruta = os.path.join(base_dir, nombre)
        if os.path.exists(ruta):
            cred_path = ruta
            break

    if not cred_path:
        raise FileNotFoundError(
            "No se encontró credentials.json en la carpeta de Jarvis.\n"
            "Descárgalo desde Google Cloud Console (APIs & Services → Credentials)."
        )

    creds = None

    # Intentar cargar token existente
    if os.path.exists(_DRIVE_TOKEN_PATH):
        try:
            creds = Credentials.from_authorized_user_file(_DRIVE_TOKEN_PATH, _DRIVE_SCOPES)
        except Exception:
            creds = None

    # Refrescar o lanzar flujo OAuth si no hay credenciales válidas
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None

        if not creds:
            flow = InstalledAppFlow.from_client_secrets_file(cred_path, _DRIVE_SCOPES)
            creds = flow.run_local_server(port=0)

        with open(_DRIVE_TOKEN_PATH, "w") as tf:
            tf.write(creds.to_json())

    service = googleapiclient.discovery.build("drive", "v3", credentials=creds)
    return service


def _yt_descargar_mp3(url, carpeta_destino, on_status, noplaylist=True):
    """
    Descarga el audio de una URL de YouTube y lo convierte a MP3 192kbps.
    Devuelve la ruta al archivo .mp3 o None si falla.
    on_status(msg) se invoca para reportar progreso.
    """
    try:
        import yt_dlp
    except ImportError:
        on_status("❌ ERROR: yt-dlp no está instalado. Ejecuta: pip install yt-dlp")
        return None

    os.makedirs(carpeta_destino, exist_ok=True)

    # Plantilla de salida: título del video como nombre de archivo
    output_template = os.path.join(carpeta_destino, "%(title)s.%(ext)s")

    # Hook de progreso de descarga: reporta % y velocidad en el log
    _ultimo_reporte = {"pct": -1}

    def _progress_hook(d):
        if d.get("status") == "downloading":
            pct_raw   = d.get("_percent_str", "").strip()
            speed_raw = d.get("_speed_str", "").strip()
            eta_raw   = d.get("_eta_str", "").strip()
            try:
                pct_num = float(pct_raw.replace("%", ""))
                if pct_num - _ultimo_reporte["pct"] >= 10:
                    _ultimo_reporte["pct"] = pct_num
                    on_status(f"      {pct_raw}  |  {speed_raw}  |  ETA {eta_raw}")
            except Exception:
                pass
        elif d.get("status") == "finished":
            _ultimo_reporte["pct"] = -1   # reset para el siguiente video
            on_status("   [100%] Descarga completa — iniciando conversion FFmpeg...")

    # Hook de postprocesado: reporta estado de la conversion FFmpeg
    def _postprocessor_hook(d):
        if d.get("status") == "started":
            nombre = os.path.basename(d.get("info_dict", {}).get("filepath", "") or "")
            on_status(f"   [FFmpeg] Convirtiendo a MP3: {nombre[:50]}")
        elif d.get("status") == "finished":
            on_status("   [FFmpeg] Conversion completada.")

    ydl_opts = {
        # Cadena de formatos con fallback progresivo
        "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best",
        "outtmpl": output_template,
        "ignoreerrors": True,
        "quiet": True,
        "no_warnings": True,
        # IMPORTANTE: noplaylist se recibe como parametro desde la UI
        "noplaylist": noplaylist,
        # En Windows, concurrent > 1 causa WinError 32 (archivo bloqueado por ffprobe)
        "concurrent_fragment_downloads": 1,
        "socket_timeout": 30,

        # Cliente Android: accede a streams de audio sin restricciones del cliente web
        "extractor_args": {
            "youtube": {
                "player_client": ["android", "web"],
            }
        },
        "progress_hooks": [_progress_hook],
        "postprocessor_hooks": [_postprocessor_hook],
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }],
        **({"ffmpeg_location": FFMPEG_PATH} if FFMPEG_PATH else {}),
    }

    archivos_antes = set(
        f for f in os.listdir(carpeta_destino) if f.endswith(".mp3")
    )

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if info is None:
                on_status(f"⚠️  No se pudo obtener información de: {url[:60]}")
                return None
            titulo = info.get("title", "Audio descargado")
    except Exception as e:
        on_status(f"⚠️  Error descargando {url[:60]}: {e}")
        return None

    # Detectar el archivo MP3 recién creado
    archivos_despues = set(
        f for f in os.listdir(carpeta_destino) if f.endswith(".mp3")
    )
    nuevos = archivos_despues - archivos_antes

    if not nuevos:
        # yt-dlp puede normalizar el nombre; buscar por modificación reciente
        candidatos = sorted(
            [os.path.join(carpeta_destino, f) for f in os.listdir(carpeta_destino) if f.endswith(".mp3")],
            key=os.path.getmtime, reverse=True
        )
        ruta_mp3 = candidatos[0] if candidatos else None
    else:
        ruta_mp3 = os.path.join(carpeta_destino, next(iter(nuevos)))

    if ruta_mp3 and os.path.exists(ruta_mp3):
        nombre_archivo = os.path.basename(ruta_mp3)
        on_status(f"✅  Descargado: {nombre_archivo[:55]}")
        return ruta_mp3
    else:
        on_status(f"⚠️  No se generó MP3 para: {url[:60]}")
        return None


def _yt_subir_a_drive(ruta_mp3, drive_service, folder_id, on_status):
    """
    Sube un archivo MP3 a Google Drive en la carpeta indicada.
    Elimina el archivo local tras la subida exitosa.
    Devuelve True si tuvo éxito, False si falló.
    """
    try:
        from googleapiclient.http import MediaFileUpload
    except ImportError:
        on_status("❌ ERROR: google-api-python-client no está instalado.")
        return False

    nombre = os.path.basename(ruta_mp3)
    on_status(f"☁️  Subiendo a Drive: {nombre[:55]}")

    try:
        file_metadata = {"name": nombre}
        if folder_id:
            file_metadata["parents"] = [folder_id]

        media = MediaFileUpload(ruta_mp3, mimetype="audio/mpeg", resumable=True)

        archivo = drive_service.files().create(
            body=file_metadata,
            media_body=media,
            fields="id, name"
        ).execute()

        on_status(f"✅  Subido a Drive: {archivo.get('name', nombre)[:55]}")

        # Liberar el handle del archivo abierto por MediaFileUpload y forzar recolección de basura
        try:
            del media
        except Exception:
            pass
        import gc
        gc.collect()

        # Eliminar archivo temporal local con reintentos para Windows (WinError 32)
        borrado = False
        for intento in range(5):
            try:
                if os.path.exists(ruta_mp3):
                    os.remove(ruta_mp3)
                borrado = True
                break
            except Exception:
                time.sleep(0.5)

        if borrado:
            on_status(f"🗑️  Archivo local eliminado: {nombre[:55]}")
        else:
            on_status(f"⚠️  No se pudo borrar el temp tras varios intentos: {nombre[:55]}")

        return True

    except Exception as e:
        on_status(f"❌ Error subiendo '{nombre[:40]}' a Drive: {e}")
        return False

def _yt_existe_en_drive(nombre_mp3, drive_service, folder_id):
    """
    Verifica si ya existe un archivo con ese nombre exacto dentro
    de la carpeta de Drive indicada. Devuelve True si existe, False si no.
    """
    try:
        # Escapar comillas simples en el nombre para la query
        nombre_seguro = nombre_mp3.replace("'", "\\'")  
        query = (
            f"name='{nombre_seguro}'"
            f" and '{folder_id}' in parents"
            f" and trashed=false"
        )
        resultado = drive_service.files().list(
            q=query,
            fields="files(id, name)",
            pageSize=1
        ).execute()
        archivos = resultado.get("files", [])
        return len(archivos) > 0
    except Exception as e:
        # Si falla la consulta, asumir que no existe (mejor subir duplicado que perder)
        print(f"[Drive] Error verificando duplicado: {e}")
        return False


def _yt_procesar_batch(urls, on_status, on_done, noplaylist=True):
    """
    Funcion principal del hilo secundario.
    Recibe una lista de URLs, descarga cada una como MP3 y la sube a Drive.
    on_status(msg) -> callback para actualizar la UI (thread-safe via root.after)
    on_done()      -> callback al terminar todo el lote
    noplaylist     -> True = solo el video indicado, False = playlist completa
    """

    if not urls:
        on_status("\u26a0\ufe0f  No se ingresaron URLs para procesar.")
        on_done()
        return

    if not DRIVE_FOLDER_ID or DRIVE_FOLDER_ID == "TU_FOLDER_ID_AQUI":
        on_status(
            "\u274c ERROR: DRIVE_FOLDER_ID no est\u00e1 configurado en el archivo .env\n"
            "   Abre tu carpeta de Drive, copia el ID del final de la URL y\n"
            "   agr\u00e9galo como DRIVE_FOLDER_ID en el archivo .env"
        )
        on_done()
        return

    # Autenticar con Drive (puede abrir navegador la primera vez)
    on_status("\U0001f510 Autenticando con Google Drive...")
    try:
        drive_service = _yt_obtener_drive_service()
    except Exception as e:
        on_status(f"\u274c Error de autenticaci\u00f3n:\n   {e}")
        on_done()
        return

    on_status(f"\u2705 Autenticado. Procesando {len(urls)} URL(s)...\n")

    exitosos = 0
    fallidos  = 0
    titulos_procesados = []

    for i, url in enumerate(urls, 1):
        url = url.strip()
        if not url:
            continue

        on_status(f"\u2500\u2500 [{i}/{len(urls)}] {url[:65]}")

        if noplaylist:
            # \u2500\u2500 Paso 1: Extraer titulo SIN descargar para verificar duplicados \u2500\u2500
            on_status("   Obteniendo titulo del video...")
            titulo_video = None
            try:
                import yt_dlp as _yt_dlp_check
                _opts_info = {
                    "quiet": True, "no_warnings": True,
                    "noplaylist": True,
                    "skip_download": True,
                    "extractor_args": {"youtube": {"player_client": ["android", "web"]}},
                    "socket_timeout": 20,
                }
                if FFMPEG_PATH:
                    _opts_info["ffmpeg_location"] = FFMPEG_PATH
                with _yt_dlp_check.YoutubeDL(_opts_info) as ydl_info:
                    info_prev = ydl_info.extract_info(url, download=False)
                    if info_prev:
                        titulo_video = info_prev.get("title", "").strip()
            except Exception:
                pass

            # \u2500\u2500 Paso 2: Verificar si ya existe en Drive \u2500\u2500
            if titulo_video:
                titulos_procesados.append(titulo_video)
                nombre_esperado = titulo_video + ".mp3"
                on_status(f"   Titulo: {titulo_video[:60]}")
                on_status("   Verificando si ya existe en Drive...")
                if _yt_existe_en_drive(nombre_esperado, drive_service, DRIVE_FOLDER_ID):
                    on_status(f"\u23ed\ufe0f  Ya existe en Drive: '{nombre_esperado[:55]}' \u2014 saltando.")
                    on_status("")
                    exitosos += 1
                    continue
                else:
                    on_status("   No existe. Procediendo con la descarga...")
            else:
                on_status("   (No se pudo obtener titulo previo, descargando de todas formas...)")

            # \u2500\u2500 Paso 3: Descargar y subir \u2500\u2500
            on_status("   [Solo video] Descargando...")
            ruta_mp3 = _yt_descargar_mp3(url, _YT_TEMP_DIR, on_status, noplaylist=True)
            if ruta_mp3:
                subido = _yt_subir_a_drive(ruta_mp3, drive_service, DRIVE_FOLDER_ID, on_status)
                if subido:
                    exitosos += 1
                else:
                    fallidos += 1
            else:
                fallidos += 1

        else:
            # \u2500\u2500 MODO PLAYLIST / MIX \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500
            # Paso 1: extract_flat=True obtiene titulos e IDs de TODOS los videos
            # de la playlist al instante, sin descargar streams ni congelarse.
            on_status("   Obteniendo lista de videos de la playlist...")
            entries = []
            try:
                import yt_dlp as _yt_dlp_flat
                _opts_flat = {
                    "quiet": True, "no_warnings": True,
                    "extract_flat": True,
                    "noplaylist": False,
                    "socket_timeout": 20,
                    "sleep_interval_requests": 2,
                    "sleep_interval_subtitles": 2,
                    "extractor_args": {"youtube": {"player_client": ["android", "web"]}},
                }
                if FFMPEG_PATH:
                    _opts_flat["ffmpeg_location"] = FFMPEG_PATH
                with _yt_dlp_flat.YoutubeDL(_opts_flat) as ydl_flat:
                    info_flat = ydl_flat.extract_info(url, download=False)
                    if info_flat:
                        if "entries" in info_flat:
                            entries = [e for e in info_flat["entries"] if e and e.get("id")]
                        else:
                            # URL directa a un video suelto (no playlist real)
                            entries = [info_flat]
            except Exception as ex:
                on_status(f"\u26a0\ufe0f  No se pudo leer la playlist: {ex}")

            if not entries:
                on_status("\u26a0\ufe0f  No se encontraron videos en la playlist. Saltando.")
                fallidos += 1
                on_status("")
                continue

            on_status(f"   \U0001f4cb {len(entries)} video(s) encontrados en la playlist.")

            # Paso 2 + 3: Por cada video, verificar Drive y descargar solo si falta
            for j, entry in enumerate(entries, 1):
                vid_id     = entry.get("id", "")
                vid_titulo = (entry.get("title") or "").strip()
                vid_url    = f"https://www.youtube.com/watch?v={vid_id}" if vid_id else url

                on_status(f"   \u2500\u2500 [{j}/{len(entries)}] {vid_titulo[:60] or vid_id}")

                if vid_titulo:
                    titulos_procesados.append(vid_titulo)
                    nombre_esperado = vid_titulo + ".mp3"
                    on_status("      Verificando en Drive...")
                    if _yt_existe_en_drive(nombre_esperado, drive_service, DRIVE_FOLDER_ID):
                        on_status("      \u23ed\ufe0f  Ya existe \u2014 saltando.")
                        exitosos += 1
                        continue
                    else:
                        on_status("      No existe. Descargando...")
                else:
                    on_status("      (Sin titulo, descargando de todas formas...)")

                import time
                time.sleep(2)  # Pausa para evitar rate limit (HTTP 429) de YouTube
                ruta_mp3 = _yt_descargar_mp3(vid_url, _YT_TEMP_DIR, on_status, noplaylist=True)
                if ruta_mp3:
                    subido = _yt_subir_a_drive(ruta_mp3, drive_service, DRIVE_FOLDER_ID, on_status)
                    if subido:
                        exitosos += 1
                    else:
                        fallidos += 1
                else:
                    fallidos += 1

        on_status("")  # Linea en blanco entre URLs del lote

    # Limpiar carpeta temporal si quedo vacia
    try:
        if os.path.exists(_YT_TEMP_DIR) and not os.listdir(_YT_TEMP_DIR):
            os.rmdir(_YT_TEMP_DIR)
    except Exception:
        pass

    # Resumen final
    resumen = f"\U0001f3c1 PROCESO COMPLETADO \u2014 {exitosos} exitoso(s), {fallidos} fallido(s)."
    on_status(resumen)
    on_done(titulos_procesados)



def abrir_descargador_youtube():
    """
    Abre la ventana gráfica del módulo YouTube → MP3 → Google Drive.
    Estética HUD sci-fi, idéntica al estilo del visor de Gmail de Jarvis.
    """
    speak_and_wait("Abriendo el descargador de YouTube a Drive, señor.")

    # ── Paleta de colores (consistente con el resto de la GUI) ──
    COLOR_BG       = "#0a0a0a"
    COLOR_CYAN     = "#00e5ff"
    COLOR_AZUL     = "#0055ff"
    COLOR_AZUL_OSC = "#001a3a"
    COLOR_BORDE    = "#003366"
    COLOR_TEXTO    = "#c0e8ff"
    COLOR_BTN      = "#003355"
    COLOR_BTN_HOV  = "#004477"
    COLOR_BTN_GO   = "#004422"
    COLOR_BTN_GO_H = "#006633"
    FUENTE_TITULO  = ("Consolas", 13, "bold")
    FUENTE_LOG     = ("Consolas", 9)
    FUENTE_BTN     = ("Consolas", 9, "bold")

    win = tk.Toplevel()
    win.title("Descargador de musica")
    win.geometry("780x620")
    win.configure(bg=COLOR_BG)
    win.resizable(True, True)

    # Estado interno de la ventana
    _estado = {"procesando": False}

    # ── Título ──────────────────────────────────────────────────
    frame_titulo = tk.Frame(win, bg=COLOR_BG)
    frame_titulo.pack(fill=tk.X, padx=15, pady=(12, 0))

    tk.Label(
        frame_titulo,
        text="▌ JARVIS — DESCARGADOR YOUTUBE → MP3 → GOOGLE DRIVE",
        font=FUENTE_TITULO, bg=COLOR_BG, fg=COLOR_CYAN, anchor="w"
    ).pack(side=tk.LEFT)

    lbl_estado_top = tk.Label(
        frame_titulo, text="● EN ESPERA",
        font=("Consolas", 9), bg=COLOR_BG, fg="#ffaa00"
    )
    lbl_estado_top.pack(side=tk.RIGHT)

    tk.Frame(win, bg=COLOR_AZUL, height=1).pack(fill=tk.X, padx=15, pady=(4, 10))

    # ── Instrucción ─────────────────────────────────────────────
    tk.Label(
        win,
        text="  Pega aquí las URLs de YouTube (una por línea):",
        font=FUENTE_LOG, bg=COLOR_BG, fg=COLOR_TEXTO, anchor="w"
    ).pack(fill=tk.X, padx=15)

    # ── Opciones de descarga ─────────────────────────────────────
    frame_opciones = tk.Frame(win, bg=COLOR_BG)
    frame_opciones.pack(fill=tk.X, padx=15, pady=(0, 4))

    var_noplaylist = tk.BooleanVar(value=True)
    chk_noplaylist = tk.Checkbutton(
        frame_opciones,
        text="Solo el video (ignorar playlist/mix)",
        variable=var_noplaylist,
        bg=COLOR_BG, fg=COLOR_TEXTO,
        selectcolor="#001a3a",
        activebackground=COLOR_BG, activeforeground=COLOR_CYAN,
        font=("Consolas", 9), cursor="hand2"
    )
    chk_noplaylist.pack(side=tk.LEFT)

    tk.Label(
        frame_opciones,
        text="  (desactiva si quieres bajar toda una playlist)",
        font=("Consolas", 8), bg=COLOR_BG, fg="#557799"
    ).pack(side=tk.LEFT)

    # ── Área de texto para URLs ──────────────────────────────────
    frame_urls = tk.Frame(win, bg=COLOR_BORDE, bd=1)
    frame_urls.pack(fill=tk.BOTH, padx=15, pady=(4, 8), ipady=2)

    scroll_urls = tk.Scrollbar(frame_urls, orient=tk.VERTICAL, bg=COLOR_BG, troughcolor=COLOR_AZUL_OSC)
    scroll_urls.pack(side=tk.RIGHT, fill=tk.Y)

    txt_urls = tk.Text(
        frame_urls,
        font=FUENTE_LOG, bg=COLOR_AZUL_OSC, fg=COLOR_TEXTO,
        insertbackground=COLOR_CYAN, selectbackground="#002244",
        selectforeground=COLOR_CYAN, relief=tk.FLAT, bd=0,
        wrap=tk.NONE, height=8, padx=8, pady=6,
        yscrollcommand=scroll_urls.set
    )
    txt_urls.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scroll_urls.config(command=txt_urls.yview)

    # Placeholder visual
    PLACEHOLDER = "https://www.youtube.com/watch?v=...\nhttps://www.youtube.com/watch?v=..."

    def _on_focus_in(e):
        if txt_urls.get("1.0", tk.END).strip() == PLACEHOLDER:
            txt_urls.delete("1.0", tk.END)
            txt_urls.configure(fg=COLOR_TEXTO)

    def _on_focus_out(e):
        if not txt_urls.get("1.0", tk.END).strip():
            txt_urls.insert("1.0", PLACEHOLDER)
            txt_urls.configure(fg="#336688")

    txt_urls.insert("1.0", PLACEHOLDER)
    txt_urls.configure(fg="#336688")
    txt_urls.bind("<FocusIn>", _on_focus_in)
    txt_urls.bind("<FocusOut>", _on_focus_out)

    # ── Botones ──────────────────────────────────────────────────
    frame_botones = tk.Frame(win, bg=COLOR_BG)
    frame_botones.pack(fill=tk.X, padx=15, pady=(0, 8))

    def _estilo_btn(btn, color_base, color_hover):
        btn.configure(
            bg=color_base, fg=COLOR_CYAN, font=FUENTE_BTN,
            relief=tk.FLAT, bd=0, padx=14, pady=6, cursor="hand2"
        )
        btn.bind("<Enter>", lambda e: btn.configure(bg=color_hover))
        btn.bind("<Leave>", lambda e: btn.configure(bg=color_base))

    def _limpiar_todo():
        if _estado["procesando"]:
            return
        txt_urls.delete("1.0", tk.END)
        txt_urls.insert("1.0", PLACEHOLDER)
        txt_urls.configure(fg="#336688")
        txt_log.configure(state=tk.NORMAL)
        txt_log.delete("1.0", tk.END)
        txt_log.configure(state=tk.DISABLED)
        lbl_estado_top.configure(text="● EN ESPERA", fg="#ffaa00")

    def _iniciar_proceso():
        if _estado["procesando"]:
            return

        contenido = txt_urls.get("1.0", tk.END).strip()
        if not contenido or contenido == PLACEHOLDER.strip():
            _agregar_log("⚠️  Por favor ingresa al menos una URL de YouTube.")
            return

        urls = [u.strip() for u in contenido.splitlines() if u.strip()]
        if not urls:
            _agregar_log("⚠️  No se detectaron URLs válidas.")
            return

        # Bloquear UI durante el proceso
        _estado["procesando"] = True
        btn_procesar.configure(state=tk.DISABLED, bg="#002211")
        btn_limpiar.configure(state=tk.DISABLED)
        lbl_estado_top.configure(text="● PROCESANDO...", fg=COLOR_CYAN)

        txt_log.configure(state=tk.NORMAL)
        txt_log.delete("1.0", tk.END)
        txt_log.configure(state=tk.DISABLED)

        _agregar_log(f"🚀 Iniciando proceso para {len(urls)} URL(s)...")
        _agregar_log(f"   Carpeta temp: {_YT_TEMP_DIR}")
        _agregar_log("")

        # ── Callbacks thread-safe usando win.after ──
        def status_callback(msg):
            """Llamado desde el hilo secundario → redirige al hilo principal."""
            win.after(0, lambda m=msg: _agregar_log(m))

        def done_callback(titulos=None):
            """Llamado desde el hilo secundario cuando termina el lote."""
            if titulos is None:
                titulos = []
            def _on_done_ui():
                _estado["procesando"] = False
                btn_procesar.configure(state=tk.NORMAL, bg=COLOR_BTN_GO)
                btn_limpiar.configure(state=tk.NORMAL)
                lbl_estado_top.configure(text="● COMPLETADO", fg="#00ff88")
                
                if len(titulos) == 1:
                    msg = f"Música {titulos[0]}, descargada y subida a drive correctamente."
                elif len(titulos) > 1:
                    msg = f"Música de {len(titulos)} videos, descargada y subida a drive correctamente."
                else:
                    msg = "Música descargada y subida a drive correctamente."
                    
                append_to_chat("JARVIS", msg)
                speak_and_wait(msg)
            win.after(0, _on_done_ui)

        # Lanzar hilo secundario (nunca bloquea la GUI)
        threading.Thread(
            target=_yt_procesar_batch,
            args=(urls, status_callback, done_callback),
            kwargs={"noplaylist": var_noplaylist.get()},
            daemon=True
        ).start()

    btn_procesar = tk.Button(frame_botones, text="▶  PROCESAR URLS", command=_iniciar_proceso)
    _estilo_btn(btn_procesar, COLOR_BTN_GO, COLOR_BTN_GO_H)
    btn_procesar.pack(side=tk.LEFT, padx=(0, 8))

    btn_limpiar = tk.Button(frame_botones, text="🗑  LIMPIAR", command=_limpiar_todo)
    _estilo_btn(btn_limpiar, COLOR_BTN, COLOR_BTN_HOV)
    btn_limpiar.pack(side=tk.LEFT)

    # Leyenda de carpeta Drive configurada
    folder_info = DRIVE_FOLDER_ID if (DRIVE_FOLDER_ID and DRIVE_FOLDER_ID != "TU_FOLDER_ID_AQUI") else "⚠️ NO CONFIGURADA — revisa .env"
    tk.Label(
        frame_botones,
        text=f"Drive Folder ID: {folder_info[:50]}",
        font=("Consolas", 8), bg=COLOR_BG, fg="#557799"
    ).pack(side=tk.RIGHT)

    # ── Separador ────────────────────────────────────────────────
    tk.Frame(win, bg=COLOR_BORDE, height=1).pack(fill=tk.X, padx=15, pady=(0, 6))

    # ── Log de estado ────────────────────────────────────────────
    tk.Label(
        win,
        text="  Log de actividad:",
        font=FUENTE_LOG, bg=COLOR_BG, fg=COLOR_TEXTO, anchor="w"
    ).pack(fill=tk.X, padx=15)

    frame_log = tk.Frame(win, bg=COLOR_BORDE, bd=1)
    frame_log.pack(fill=tk.BOTH, expand=True, padx=15, pady=(4, 12))

    scroll_log = tk.Scrollbar(frame_log, orient=tk.VERTICAL, bg=COLOR_BG, troughcolor=COLOR_AZUL_OSC)
    scroll_log.pack(side=tk.RIGHT, fill=tk.Y)

    txt_log = tk.Text(
        frame_log,
        font=FUENTE_LOG, bg=COLOR_BG, fg=COLOR_TEXTO,
        insertbackground=COLOR_CYAN, selectbackground="#002244",
        relief=tk.FLAT, bd=0, wrap=tk.WORD, padx=10, pady=8,
        state=tk.DISABLED, yscrollcommand=scroll_log.set
    )
    txt_log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scroll_log.config(command=txt_log.yview)

    # Tags de color para distintos tipos de mensaje
    txt_log.tag_configure("ok",    foreground="#00ff88")
    txt_log.tag_configure("error", foreground="#ff4444")
    txt_log.tag_configure("warn",  foreground="#ffaa00")
    txt_log.tag_configure("info",  foreground=COLOR_CYAN)
    txt_log.tag_configure("dim",   foreground="#557799")
    txt_log.tag_configure("normal",foreground=COLOR_TEXTO)

    def _agregar_log(msg):
        """Inserta una línea en el widget de log con color automático según el contenido."""
        if not win.winfo_exists():
            return
        txt_log.configure(state=tk.NORMAL)

        # Determinar tag de color
        m = msg.lower()
        if msg.startswith("✅") or "completado" in m or "exitoso" in m or "subido" in m:
            tag = "ok"
        elif msg.startswith("❌") or "error" in m:
            tag = "error"
        elif msg.startswith("⚠️") or "no se pudo" in m or "fallo" in m:
            tag = "warn"
        elif msg.startswith("🔐") or msg.startswith("☁️") or msg.startswith("⬇️") or msg.startswith("🚀"):
            tag = "info"
        elif msg.startswith("🗑️") or msg.startswith("──") or not msg:
            tag = "dim"
        else:
            tag = "normal"

        txt_log.insert(tk.END, msg + "\n", tag)
        txt_log.see(tk.END)                 # auto-scroll al final
        txt_log.configure(state=tk.DISABLED)

    # Mensaje de bienvenida en el log
    _agregar_log("Sistema listo. Pega las URLs y pulsa ▶ PROCESAR URLS.")
    _agregar_log(f"Temp dir: {_YT_TEMP_DIR}")
    if not DRIVE_FOLDER_ID or DRIVE_FOLDER_ID == "TU_FOLDER_ID_AQUI":
        _agregar_log("⚠️  DRIVE_FOLDER_ID no configurado. Edita el archivo .env antes de procesar.")



# ==========================================
# MÓDULO: MODO SPOTIFY (REPRODUCTOR DESDE GOOGLE DRIVE)
# ==========================================
# Paleta de colores (imagen de referencia):
#   Fondo ventana:   #0d0d0d  Negro casi puro
#   Cards / paneles: #141414  Negro elevado
#   Hover items:     #1e1e1e
#   Item activo:     #1e2828  Tinte teal oscuro
#   Acento cyan:     #00c8c8  "MODO SPOTIFY", barras EQ
#   Teal suave:      #4fc4cf  Artista activo, descripciones
#   Texto primario:  #ffffff
#   Texto secundario:#8a8a8a
#   Botón play:      #ffffff  Círculo blanco sólido
#   Progreso fill:   #ffffff
#   Progreso track:  #3a3a3a
#   Bordes:          #2a2a2a
# ==========================================

# Inicializar mixer de pygame para reproducción de audio no bloqueante
try:
    import pygame
    if not pygame.mixer.get_init():
        pygame.mixer.init()
except Exception as _pyg_e:
    print(f"[Modo Spotify] Aviso Pygame Mixer: {_pyg_e}")


def _spotify_listar_canciones_drive():
    """
    PARTE 1 - BACKEND:
    Conecta con la API de Google Drive y obtiene la lista de archivos MP3
    guardados en la carpeta configurada (DRIVE_FOLDER_ID).
    """
    if not DRIVE_FOLDER_ID or DRIVE_FOLDER_ID == "TU_FOLDER_ID_AQUI":
        return []
    try:
        drive_service = _yt_obtener_drive_service()
        query = f"'{DRIVE_FOLDER_ID}' in parents and name contains '.mp3' and trashed=false"
        todos_los_archivos = []
        page_token = None
        while True:
            resultado = drive_service.files().list(
                q=query,
                fields="nextPageToken, files(id, name)",
                pageSize=1000,
                pageToken=page_token
            ).execute()
            todos_los_archivos.extend(resultado.get("files", []))
            page_token = resultado.get("nextPageToken")
            if not page_token:
                break
        return todos_los_archivos
    except Exception as e:
        print(f"[Spotify Drive] Error al listar archivos: {e}")
        return []


def _spotify_extraer_id3_metadatos(buffer_mp3, nombre_archivo):
    """
    PARTE 1 - BACKEND:
    Extrae el Título, Artista, Álbum, la imagen de Carátula (APIC/PIC) y la
    duración de un MP3 en memoria (BytesIO), sin tocar el disco.
    """
    titulo = artista = album = None
    cover_bytes = None
    duration_s = 0

    try:
        from mutagen.mp3 import MP3
        from mutagen.id3 import ID3

        buffer_mp3.seek(0)
        audio = MP3(buffer_mp3, ID3=ID3)
        duration_s = audio.info.length
        tags = audio.tags
        if tags:
            if "TIT2" in tags and tags["TIT2"].text:
                titulo = str(tags["TIT2"].text[0]).strip()
            if "TPE1" in tags and tags["TPE1"].text:
                artista = str(tags["TPE1"].text[0]).strip()
            if "TALB" in tags and tags["TALB"].text:
                album = str(tags["TALB"].text[0]).strip()
            for key in tags.keys():
                if key.startswith("APIC") or key.startswith("PIC"):
                    cover_bytes = tags[key].data
                    break
    except Exception as e:
        print(f"[Modo Spotify] Aviso al leer etiquetas ID3 con mutagen: {e}")
    finally:
        try:
            buffer_mp3.seek(0)
        except Exception:
            pass

    if not titulo:
        base_name = os.path.splitext(nombre_archivo)[0]
        if " - " in base_name:
            partes = base_name.split(" - ", 1)
            artista = artista or partes[0].strip()
            titulo = partes[1].strip()
        else:
            titulo = base_name

    if not artista:
        artista = "Artista Desconocido"
    if not album:
        album = "Google Drive"

    return {
        "title": titulo,
        "artist": artista,
        "album": album,
        "cover_bytes": cover_bytes,
        "duration_s": duration_s
    }


def _spotify_cargar_y_reproducir(file_id, nombre_archivo, on_status, on_meta, on_done):
    """
    PARTE 1 - BACKEND:
    Descarga el MP3 de Google Drive directo a un buffer en memoria (BytesIO),
    extrae sus etiquetas ID3 y lo reproduce con pygame.mixer en un hilo secundario.
    No escribe ningún archivo a disco en ningún momento.
    """
    def _worker():
        try:
            on_status(f"Descargando: {nombre_archivo[:35]}...")
            drive_service = _yt_obtener_drive_service()
            request = drive_service.files().get_media(fileId=file_id)

            import io
            buffer = io.BytesIO()
            from googleapiclient.http import MediaIoBaseDownload
            downloader = MediaIoBaseDownload(buffer, request)
            done = False
            while not done:
                status, done = downloader.next_chunk()
            buffer.seek(0)

            on_status("Leyendo metadatos...")
            metadata = _spotify_extraer_id3_metadatos(buffer, nombre_archivo)
            on_meta(metadata)

            on_status(f"Reproduciendo: {metadata['title'][:35]}")
            import pygame
            if not pygame.mixer.get_init():
                pygame.mixer.init()
            pygame.mixer.music.stop()
            buffer.seek(0)
            # Mantener el buffer vivo en memoria mientras pygame lo transmite
            # (pygame streamea el audio, no lo carga todo de una vez)
            _spotify_current_buffer["buf"] = buffer
            pygame.mixer.music.load(buffer, "mp3")
            pygame.mixer.music.play()

        except Exception as e:
            on_status(f"Error: {e}")
        finally:
            on_done()

    threading.Thread(target=_worker, daemon=True).start()


_spotify_win = {"ref": None}
_spotify_current_buffer = {"buf": None}  # mantiene vivo el BytesIO mientras pygame reproduce (evita que el GC lo libere)


# ════════════════════════════════════════════════════════════════
# BACKEND DE PLAYLISTS — Drive JSON en carpeta "Jarvis Playlists"
# ════════════════════════════════════════════════════════════════

PLAYLISTS_FOLDER_NAME = "Jarvis Playlists"


def _pl_obtener_folder_id(drive_service):
    """
    Obtiene (o crea) la carpeta 'Jarvis Playlists' en Drive.
    Devuelve el folder_id como string.
    """
    query = (
        f"name='{PLAYLISTS_FOLDER_NAME}' "
        "and mimeType='application/vnd.google-apps.folder' "
        "and trashed=false"
    )
    res = drive_service.files().list(q=query, fields="files(id)").execute()
    files = res.get("files", [])
    if files:
        return files[0]["id"]
    # Crear la carpeta si no existe
    meta = {
        "name": PLAYLISTS_FOLDER_NAME,
        "mimeType": "application/vnd.google-apps.folder"
    }
    folder = drive_service.files().create(body=meta, fields="id").execute()
    return folder["id"]


def _pl_listar(drive_service):
    """
    Lista todas las playlists existentes en 'Jarvis Playlists'.
    Devuelve lista de dicts: [{id, name, songs: [{id, name}, ...]}]
    """
    import json
    folder_id = _pl_obtener_folder_id(drive_service)
    query = (
        f"'{folder_id}' in parents "
        "and mimeType='application/json' "
        "and trashed=false"
    )
    res = drive_service.files().list(
        q=query, fields="files(id,name)"
    ).execute()
    playlists = []
    for f in res.get("files", []):
        try:
            import io
            buf = io.BytesIO()
            from googleapiclient.http import MediaIoBaseDownload
            req = drive_service.files().get_media(fileId=f["id"])
            dl = MediaIoBaseDownload(buf, req)
            done = False
            while not done:
                _, done = dl.next_chunk()
            buf.seek(0)
            data = json.loads(buf.read().decode("utf-8"))
            playlists.append({
                "id":    f["id"],
                "name":  data.get("name", f["name"].replace(".json", "")),
                "songs": data.get("songs", [])
            })
        except Exception as e:
            print(f"[Playlists] Error leyendo {f['name']}: {e}")
    return playlists


def _pl_guardar(drive_service, playlist_id, playlist_name, songs):
    """
    Guarda (crea o actualiza) una playlist en Drive.
    - playlist_id=None  → crea nueva
    - playlist_id=str   → actualiza existente
    Devuelve el file_id del JSON guardado.
    """
    import json, io
    from googleapiclient.http import MediaIoBaseUpload
    data = json.dumps({"name": playlist_name, "songs": songs}, ensure_ascii=False, indent=2)
    media = MediaIoBaseUpload(
        io.BytesIO(data.encode("utf-8")),
        mimetype="application/json",
        resumable=False
    )
    if playlist_id:
        # Actualizar existente
        drive_service.files().update(
            fileId=playlist_id, media_body=media
        ).execute()
        return playlist_id
    else:
        # Crear nuevo
        folder_id = _pl_obtener_folder_id(drive_service)
        meta = {
            "name":    f"{playlist_name}.json",
            "parents": [folder_id]
        }
        f = drive_service.files().create(
            body=meta, media_body=media, fields="id"
        ).execute()
        return f["id"]


def _pl_eliminar(drive_service, playlist_id):
    """Mueve al trash una playlist por su file_id."""
    drive_service.files().update(
        fileId=playlist_id,
        body={"trashed": True}
    ).execute()


def abrir_modo_spotify():
    """
    PARTE 2 - FRONTEND:
    Abre el reproductor 'Modo Spotify' como ventana Toplevel independiente.
    Diseño de 3 columnas fiel a la imagen de referencia:
      - Izquierda: Playlist con canvas personalizado (thumbnail + hover)
      - Centro:    Ecualizador animado, titulo, controles, barra de progreso
      - Derecha:   Portada del album (desde tags ID3) e info del artista
    El HUD principal de Jarvis permanece visible y funcional en paralelo.
    """
    # Si ya esta abierta, traer al frente
    if _spotify_win.get("ref") and _spotify_win["ref"].winfo_exists():
        _spotify_win["ref"].lift()
        _spotify_win["ref"].focus_force()
        return

    speak_and_wait("Activando el reproductor, senyor.")

    # ── PALETA DE COLORES: NEGRO / BORGOÑA / BLANCO ────────────────────
    BG        = "#000000"   # Negro puro — fondo de la ventana
    CARD      = "#0a0005"   # Negro muy oscuro con leve calor — cards/paneles
    HOVER     = "#1a0008"   # Hover items — tinte borgoña muy oscuro
    ACTIVE_BG = "#3d000f"   # Item activo — borgoña oscuro
    ACCENT    = "#6D001A"   # Borgoña puro — acentos principales
    TEAL      = "#8B0021"   # Borgoña claro — artista activo, descripciones
    WHITE     = "#ffffff"   # Blanco puro — texto primario, boton play
    GRAY      = "#aaaaaa"   # Gris — texto secundario
    MUTED     = "#666666"   # Gris muted — labels pequenos, footer
    BORDER    = "#2d0010"   # Borde — borgoña muy oscuro
    PROG_BG   = "#1a0008"   # Track de barras de progreso — oscuro borgoña
    PROG_FG   = "#6D001A"   # Fill de barras — borgoña

    WIN_W, WIN_H = 1100, 620
    LEFT_W   = 290
    RIGHT_W  = 320
    # CENTER_W = WIN_W - LEFT_W - RIGHT_W  # ~490px, expandido por pack

    # ── VENTANA TOPLEVEL ─────────────────────────────────────────────
    win = tk.Toplevel(root)
    win.title("JARVIS REPRODUCTOR")
    win.geometry(f"{WIN_W}x{WIN_H}")
    win.configure(bg=BG)
    win.resizable(False, False)
    win.overrideredirect(True)
    win.wm_attributes("-topmost", True)
    _spotify_win["ref"] = win

    # Arrastre de la ventana
    _drag = {"x": 0, "y": 0}
    def _drag_start(e):
        _drag["x"] = e.x_root
        _drag["y"] = e.y_root
    def _drag_move(e):
        dx = e.x_root - _drag["x"]
        dy = e.y_root - _drag["y"]
        win.geometry(f"+{win.winfo_x() + dx}+{win.winfo_y() + dy}")
        _drag["x"] = e.x_root
        _drag["y"] = e.y_root

    # Estado interno del reproductor
    _state = {
        "canciones":   [],     # Lista completa de archivos Drive
        "filtradas":   [],     # Lista filtrada por busqueda
        "index":       -1,     # Indice de la cancion actual
        "playing":     False,  # Esta reproduciendo?
        "shuffle":     False,  # Modo aleatorio
        "duration_s":  0,      # Duracion en segundos
        "cover_photo": None,   # Referencia PhotoImage (evitar GC)
        "eq_bars":     [],     # IDs de rectangulos del ecualizador
        "eq_active":   False,  # Animar ecualizador al maximo?
        "autoplay_id": None,   # after ID para autoplay
        "prog_id":     None,   # after ID para barra de progreso
        "eq_id":       None,   # after ID para animacion EQ
        "dot_id":      None,   # after ID para parpadeo del punto
        "mini_win":    None,   # Referencia a la ventana mini circulo
        "poll_id":     None,   # after ID para auto-refresh de la playlist
        "last_ids":    set(),  # Set de IDs conocidos (detecta cambios)
        "seek_offset":     0.0,  # Segundos ya reproducidos antes del tramo actual (por seeks/pausas)
        "play_started_at": 0.0,  # time.time() de cuando empezo a sonar el tramo actual
        "gen":             0,    # Contador de generacion: invalida callbacks de cargas obsoletas
        "playlists":       [],   # Lista de playlists cargadas [{id, name, songs}]
        "pl_activa":       None, # Dict de la playlist activa, o None = "Todas las canciones"
        "pl_activa_songs": [],   # Copia local de canciones de la playlist activa (fuente de verdad para reproduccion)
    }

    # ── CIERRE LIMPIO ────────────────────────────────────────────────
    def _cerrar():
        # Destruir mini circulo si existe
        try:
            if _state["mini_win"] and _state["mini_win"].winfo_exists():
                _state["mini_win"].destroy()
                _state["mini_win"] = None
        except Exception:
            pass
        # Restaurar HUD principal de Jarvis si estaba oculto
        try:
            if root.state() == "withdrawn":
                root.deiconify()
        except Exception:
            pass
        # Detener audio y cancelar animaciones
        try:
            import pygame
            if pygame.mixer.get_init():
                pygame.mixer.music.stop()
        except Exception:
            pass
        for key in ["autoplay_id", "prog_id", "eq_id", "dot_id", "poll_id"]:
            try:
                if _state[key]:
                    win.after_cancel(_state[key])
            except Exception:
                pass
        _spotify_win["ref"] = None
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", _cerrar)

    # ── MODO SEGUNDO PLANO — Mini Circulo Flotante ────────────────────
    def _crear_mini_circulo():
        """
        Crea una ventana flotante circular minimalista 100% transparente.
        Solo se ven: borde borgoña, barras EQ, nombre de canción y controles.
        Doble clic -> restaurar reproductor completo.
        """
        MINI_TRANS = "#000001"      # Color clave para transparencia total
        MINI_R     = 55             # Radio del circulo
        MINI_W     = (MINI_R + 6) * 2
        # Altura: círculo + nombre canción + controles + hint
        MINI_H     = MINI_R * 2 + 12 + 18 + 22 + 16

        mw = tk.Toplevel(root)
        mw.overrideredirect(True)
        mw.configure(bg=MINI_TRANS)
        mw.wm_attributes("-transparentcolor", MINI_TRANS)
        mw.wm_attributes("-topmost", True)
        mw.geometry(f"{MINI_W}x{MINI_H}")
        _state["mini_win"] = mw

        # Posicionar en esquina inferior derecha de la pantalla
        sw = mw.winfo_screenwidth()
        sh = mw.winfo_screenheight()
        mw.geometry(f"+{sw - MINI_W - 30}+{sh - MINI_H - 60}")

        cv_m = tk.Canvas(mw, width=MINI_W, height=MINI_H,
                         bg=MINI_TRANS, highlightthickness=0)
        cv_m.pack()

        cx = MINI_W // 2
        cy = MINI_R + 6

        # Solo el borde borgoña — interior TRANSPARENTE (MINI_TRANS, no negro)
        cv_m.create_oval(cx - MINI_R - 4, cy - MINI_R - 4,
                         cx + MINI_R + 4, cy + MINI_R + 4,
                         fill=MINI_TRANS, outline="#6D001A", width=2)
        # Círculo interior — también transparente, solo borde sutil
        cv_m.create_oval(cx - MINI_R, cy - MINI_R,
                         cx + MINI_R, cy + MINI_R,
                         fill=MINI_TRANS, outline="#3d000f", width=1)

        # Barras EQ mini (9 barras centradas)
        MINI_NB = 9
        MINI_BW = 4
        MINI_BG = 3
        total_mb = MINI_NB * (MINI_BW + MINI_BG) - MINI_BG
        mbx0 = cx - total_mb // 2
        mini_bars = []
        for i in range(MINI_NB):
            bx = mbx0 + i * (MINI_BW + MINI_BG)
            bid = cv_m.create_rectangle(bx, cy, bx + MINI_BW, cy + 3,
                                         fill="#6D001A", outline="")
            mini_bars.append(bid)

        # Nombre de la cancion actual (truncado) — sin fondo
        song_short = ""
        if 0 <= _state["index"] < len(_state["filtradas"]):
            nm = _state["filtradas"][_state["index"]].get("name", "").replace(".mp3", "")
            parts = nm.split(" - ", 1)
            song_short = (parts[1] if len(parts) == 2 else parts[0])[:18]

        TEXT_Y    = cy + MINI_R + 14
        CTRL_Y    = TEXT_Y + 18
        HINT_Y    = CTRL_Y + 14

        txt_song = cv_m.create_text(cx, TEXT_Y,
                                     text=song_short,
                                     font=("Consolas", 8), fill="#aaaaaa")
        txt_hint = cv_m.create_text(cx, HINT_Y,
                                     text="doble clic para abrir",
                                     font=("Consolas", 7), fill="#444444")

        # Arrastre del mini circulo
        _drag_m = {"x": 0, "y": 0}
        def _md_start(e): _drag_m["x"] = e.x_root; _drag_m["y"] = e.y_root
        def _md_move(e):
            dx = e.x_root - _drag_m["x"]; dy = e.y_root - _drag_m["y"]
            mw.geometry(f"+{mw.winfo_x() + dx}+{mw.winfo_y() + dy}")
            _drag_m["x"] = e.x_root; _drag_m["y"] = e.y_root
        cv_m.bind("<ButtonPress-1>", _md_start)
        cv_m.bind("<B1-Motion>",    _md_move)

        # Doble clic para restaurar
        cv_m.bind("<Double-Button-1>", lambda e: _restaurar())

        # Actualizar nombre de cancion si cambia
        def _sync_mini_song():
            if not mw.winfo_exists(): return
            if 0 <= _state["index"] < len(_state["filtradas"]):
                nm = _state["filtradas"][_state["index"]].get("name", "").replace(".mp3", "")
                parts = nm.split(" - ", 1)
                s = (parts[1] if len(parts) == 2 else parts[0])[:18]
                cv_m.itemconfig(txt_song, text=s)
            mw.after(2000, _sync_mini_song)
        _sync_mini_song()

        # Animacion EQ del mini circulo
        def _mini_eq():
            if not mw.winfo_exists(): return
            MAX_H = MINI_R - 14
            if _state["eq_active"]:
                for i, bid in enumerate(mini_bars):
                    h = random.randint(4, MAX_H)
                    bx = mbx0 + i * (MINI_BW + MINI_BG)
                    cv_m.coords(bid, bx, cy - h, bx + MINI_BW, cy + 3)
                    t  = h / MAX_H
                    rv = int(61 + t * 48)
                    bv = int(10 + t * 16)
                    cv_m.itemconfig(bid, fill=f"#{rv:02x}00{bv:02x}")
            else:
                for i, bid in enumerate(mini_bars):
                    p = int(2 + 2 * abs(math.sin(time.time() * 1.5 + i * 0.4)))
                    bx = mbx0 + i * (MINI_BW + MINI_BG)
                    cv_m.coords(bid, bx, cy - p, bx + MINI_BW, cy + 3)
                    cv_m.itemconfig(bid, fill="#3d000f")
            mw.after(80, _mini_eq)
        _mini_eq()

        # Controles debajo del círculo — sin fondos, solo símbolos
        CTRL_FG = "#6D001A"
        CTRL_HV = "#cc0033"

        btn_prev_m = cv_m.create_text(
            cx - 22, CTRL_Y, text="|<",
            font=("Consolas", 11, "bold"), fill=CTRL_FG
        )
        btn_play_m = cv_m.create_text(
            cx, CTRL_Y, text="▶" if not _state["playing"] else "⏸",
            font=("Consolas", 13, "bold"), fill=CTRL_FG
        )
        btn_next_m = cv_m.create_text(
            cx + 22, CTRL_Y, text=">|",
            font=("Consolas", 11, "bold"), fill=CTRL_FG
        )

        def _mini_btn(tag_id, action):
            cv_m.tag_bind(tag_id, "<Enter>",
                lambda e: cv_m.itemconfig(tag_id, fill=CTRL_HV))
            cv_m.tag_bind(tag_id, "<Leave>",
                lambda e: cv_m.itemconfig(tag_id, fill=CTRL_FG))
            cv_m.tag_bind(tag_id, "<Button-1>",
                lambda e: action())

        def _mini_toggle():
            """Play/pause desde el mini círculo; actualiza el ícono en tiempo real."""
            _toggle_play()
            if mw.winfo_exists():
                cv_m.itemconfig(btn_play_m,
                    text="▶" if not _state["playing"] else "⏸")

        _mini_btn(btn_prev_m, _anterior)
        _mini_btn(btn_play_m, _mini_toggle)
        _mini_btn(btn_next_m, _siguiente)

    def _minimizar():
        """Oculta el reproductor completo y muestra solo el mini circulo."""
        win.withdraw()         # Ocultar ventana del reproductor
        root.withdraw()        # Ocultar HUD principal de Jarvis
        _crear_mini_circulo()  # Mostrar mini circulo flotante

    def _restaurar():
        """Restaura el reproductor completo desde el mini circulo."""
        # Destruir el mini circulo
        try:
            if _state["mini_win"] and _state["mini_win"].winfo_exists():
                _state["mini_win"].destroy()
                _state["mini_win"] = None
        except Exception:
            pass
        # Restaurar HUD y reproductor
        try:
            root.deiconify()
        except Exception:
            pass
        win.deiconify()
        win.lift()
        win.focus_force()

    # ════════════════════════════════════════════════════════════════
    # BARRA DE TITULO PERSONALIZADA
    # ════════════════════════════════════════════════════════════════
    frame_titlebar = tk.Frame(win, bg=BG, height=56)
    frame_titlebar.pack(fill=tk.X, side=tk.TOP)
    frame_titlebar.pack_propagate(False)
    frame_titlebar.bind("<ButtonPress-1>", _drag_start)
    frame_titlebar.bind("<B1-Motion>", _drag_move)

    tk.Label(frame_titlebar, text="MODO SPOTIFY",
             font=("Consolas", 9), bg=BG, fg=ACCENT).place(x=20, y=8)
    tk.Label(frame_titlebar, text="Jarvis Audio",
             font=("Consolas", 16, "bold"), bg=BG, fg=WHITE).place(x=20, y=24)

    # Badge "Online"
    frame_badge = tk.Frame(frame_titlebar, bg=BORDER, padx=1, pady=1)
    frame_badge.place(relx=1.0, x=-58, y=20, anchor="ne")
    tk.Label(frame_badge, text=" Online ",
             font=("Consolas", 9), bg=BG, fg=GRAY, padx=5, pady=2).pack()

    # Boton cerrar
    btn_cerrar = tk.Label(frame_titlebar, text="x",
                          font=("Consolas", 13), bg=BG, fg=MUTED, cursor="hand2")
    btn_cerrar.place(relx=1.0, x=-18, y=20, anchor="ne")
    btn_cerrar.bind("<Button-1>", lambda e: _cerrar())
    btn_cerrar.bind("<Enter>",    lambda e: btn_cerrar.configure(fg=WHITE))
    btn_cerrar.bind("<Leave>",    lambda e: btn_cerrar.configure(fg=MUTED))

    # Boton minimizar (segundo plano)
    btn_min = tk.Label(frame_titlebar, text="_",
                       font=("Consolas", 13), bg=BG, fg=MUTED, cursor="hand2")
    btn_min.place(relx=1.0, x=-44, y=20, anchor="ne")
    btn_min.bind("<Button-1>", lambda e: _minimizar())
    btn_min.bind("<Enter>",    lambda e: btn_min.configure(fg=ACCENT))
    btn_min.bind("<Leave>",    lambda e: btn_min.configure(fg=MUTED))

    # Separador
    tk.Frame(win, bg=BORDER, height=1).pack(fill=tk.X)

    # ════════════════════════════════════════════════════════════════
    # CONTENEDOR PRINCIPAL — 3 columnas
    # ════════════════════════════════════════════════════════════════
    frame_body = tk.Frame(win, bg=BG)
    frame_body.pack(fill=tk.BOTH, expand=True)

    # ──────────────────────────────────────────────────────────────
    # PANEL IZQUIERDO — Playlist + lista de canciones
    # ──────────────────────────────────────────────────────────────
    frame_left = tk.Frame(frame_body, bg=CARD, width=LEFT_W)
    frame_left.pack(side=tk.LEFT, fill=tk.Y)
    frame_left.pack_propagate(False)

    # Header de playlist — ≡ abre menú de playlists
    frame_pl_hdr = tk.Frame(frame_left, bg=CARD)
    frame_pl_hdr.pack(fill=tk.X, padx=14, pady=(16, 10))

    lbl_pl_icon = tk.Label(frame_pl_hdr, text="≡",
                           font=("Consolas", 16), bg="#0a0005", fg=WHITE,
                           width=2, padx=8, pady=8, cursor="hand2")
    lbl_pl_icon.pack(side=tk.LEFT)
    lbl_pl_icon.bind("<Enter>", lambda e: lbl_pl_icon.configure(fg=ACCENT))
    lbl_pl_icon.bind("<Leave>", lambda e: lbl_pl_icon.configure(fg=WHITE))

    frame_pl_txt = tk.Frame(frame_pl_hdr, bg=CARD)
    frame_pl_txt.pack(side=tk.LEFT, padx=10)
    lbl_pl_nombre = tk.Label(frame_pl_txt, text="Toda la biblioteca",
             font=("Consolas", 10, "bold"), bg=CARD, fg=WHITE)
    lbl_pl_nombre.pack(anchor="w")
    lbl_pl_sub = tk.Label(frame_pl_txt, text="Cargando...",
                          font=("Consolas", 8), bg=CARD, fg=GRAY)
    lbl_pl_sub.pack(anchor="w")

    tk.Frame(frame_left, bg=BORDER, height=1).pack(fill=tk.X, padx=14)

    # Canvas + scrollbar para la lista
    frame_list_wrap = tk.Frame(frame_left, bg=CARD)
    frame_list_wrap.pack(fill=tk.BOTH, expand=True, pady=(6, 0))

    scrollbar_songs = tk.Scrollbar(frame_list_wrap, orient=tk.VERTICAL,
                                   bg=CARD, troughcolor=CARD,
                                   width=5, activebackground=BORDER)
    scrollbar_songs.pack(side=tk.RIGHT, fill=tk.Y)

    ITEM_H = 58

    canvas_songs = tk.Canvas(frame_list_wrap, bg=CARD, highlightthickness=0,
                             yscrollcommand=scrollbar_songs.set, cursor="hand2")
    canvas_songs.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scrollbar_songs.configure(command=canvas_songs.yview)
    canvas_songs.bind(
        "<MouseWheel>",
        lambda e: canvas_songs.yview_scroll(-1 * (e.delta // 120), "units")
    )

    # Campo de busqueda
    frame_search = tk.Frame(frame_left, bg=CARD)
    frame_search.pack(fill=tk.X, padx=14, pady=(4, 12))
    tk.Label(frame_search, text="?", font=("Consolas", 9),
             bg=CARD, fg=GRAY).pack(side=tk.LEFT)
    entry_search = tk.Entry(frame_search, font=("Consolas", 9),
                            bg="#1a1a1a", fg=WHITE,
                            insertbackground=WHITE, relief=tk.FLAT, bd=4)
    entry_search.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))

    # ──────────────────────────────────────────────────────────────
    # PANEL CENTRAL — Ecualizador + titulo + controles
    # ──────────────────────────────────────────────────────────────
    frame_center = tk.Frame(frame_body, bg=BG)
    frame_center.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    # Indicador "* JARVIS"
    frame_ind = tk.Frame(frame_center, bg=BG)
    frame_ind.pack(pady=(16, 0))
    lbl_dot = tk.Label(frame_ind, text="*", font=("Consolas", 8), bg=BG, fg=ACCENT)
    lbl_dot.pack(side=tk.LEFT)
    tk.Label(frame_ind, text=" JARVIS", font=("Consolas", 9),
             bg=BG, fg=GRAY).pack(side=tk.LEFT)

    # Canvas del ecualizador (240x240)
    EQ_SIZE  = 240
    N_BARS   = 20
    BAR_W    = 5
    BAR_GAP  = 3
    total_bw = N_BARS * (BAR_W + BAR_GAP) - BAR_GAP
    bar_x0   = (EQ_SIZE - total_bw) // 2
    center_ey = EQ_SIZE // 2 - 8

    canvas_eq = tk.Canvas(frame_center, width=EQ_SIZE, height=EQ_SIZE,
                          bg=BG, highlightthickness=0)
    canvas_eq.pack(pady=(8, 0))

    # Circulos decorativos (punteados)
    canvas_eq.create_oval(6, 6, EQ_SIZE - 6, EQ_SIZE - 6,
                          outline="#2d0010", width=1, dash=(4, 9))
    canvas_eq.create_oval(20, 20, EQ_SIZE - 20, EQ_SIZE - 20,
                          outline="#1a0008", width=1)

    # Barras del ecualizador (inicialmente planas)
    for _bi in range(N_BARS):
        _bx = bar_x0 + _bi * (BAR_W + BAR_GAP)
        _bid = canvas_eq.create_rectangle(
            _bx, center_ey, _bx + BAR_W, center_ey + 4,
            fill="#1a0008", outline=""
        )
        _state["eq_bars"].append(_bid)

    # Label de estado en el centro del circulo
    lbl_eq_state = tk.Label(canvas_eq, text="EN ESPERA",
                            font=("Consolas", 9), bg=BG, fg=MUTED)
    canvas_eq.create_window(EQ_SIZE // 2, EQ_SIZE - 44, window=lbl_eq_state)

    # Titulo de la cancion activa
    lbl_title_main = tk.Label(frame_center, text="",
                              font=("Consolas", 21, "bold"),
                              bg=BG, fg=WHITE,
                              wraplength=420, justify=tk.CENTER)
    lbl_title_main.pack(pady=(12, 2))

    lbl_artist_main = tk.Label(frame_center, text="",
                               font=("Consolas", 12), bg=BG, fg=GRAY)
    lbl_artist_main.pack()

    # Boton "Hablar con Jarvis" eliminado — se usa la palabra clave de voz

    # Barra de progreso
    PROG_W = 400
    frame_prog = tk.Frame(frame_center, bg=BG)
    frame_prog.pack(pady=(16, 0))

    lbl_cur = tk.Label(frame_prog, text="0:00", font=("Consolas", 8),
                       bg=BG, fg=GRAY, width=4, anchor="e")
    lbl_cur.pack(side=tk.LEFT)

    canvas_pb = tk.Canvas(frame_prog, width=PROG_W, height=16,
                          bg=BG, highlightthickness=0, cursor="hand2")
    canvas_pb.pack(side=tk.LEFT, padx=8)
    canvas_pb.create_rectangle(0, 6, PROG_W, 10, fill=PROG_BG, outline="")
    pb_fill = canvas_pb.create_rectangle(0, 6, 0, 10, fill=PROG_FG, outline="")
    pb_dot  = canvas_pb.create_oval(-6, 4, 6, 12, fill=PROG_FG, outline="")

    lbl_tot = tk.Label(frame_prog, text="0:00", font=("Consolas", 8),
                       bg=BG, fg=GRAY, width=4, anchor="w")
    lbl_tot.pack(side=tk.LEFT)

    # Fila de controles
    frame_ctrl = tk.Frame(frame_center, bg=BG)
    frame_ctrl.pack(pady=(10, 0))

    def _ctrl_lbl(parent, text, size=14):
        """Label-boton de control con efecto hover."""
        lbl = tk.Label(parent, text=text, font=("Consolas", size),
                       bg=BG, fg=GRAY, cursor="hand2")
        lbl.pack(side=tk.LEFT, padx=7)
        lbl.bind("<Enter>", lambda e, w=lbl: w.configure(fg=WHITE))
        lbl.bind("<Leave>", lambda e, w=lbl: w.configure(fg=GRAY))
        return lbl

    btn_like    = _ctrl_lbl(frame_ctrl, "o")       # like
    lbl_shuffle = _ctrl_lbl(frame_ctrl, "~")       # shuffle
    btn_prev_c  = _ctrl_lbl(frame_ctrl, "|<")      # anterior

    # Boton Play / Pause — circulo blanco
    PLAY_R = 22
    frame_play_w = tk.Frame(frame_ctrl, bg=BG)
    frame_play_w.pack(side=tk.LEFT, padx=7)
    cv_play = tk.Canvas(frame_play_w, width=PLAY_R * 2, height=PLAY_R * 2,
                        bg=BG, highlightthickness=0, cursor="hand2")
    cv_play.pack()
    cv_play.create_oval(2, 2, PLAY_R * 2 - 2, PLAY_R * 2 - 2, fill=WHITE, outline="")
    play_icon = cv_play.create_text(PLAY_R, PLAY_R, text=">",
                                    font=("Consolas", 13), fill=BG)

    btn_next_c  = _ctrl_lbl(frame_ctrl, ">|")      # siguiente
    btn_rep_c   = _ctrl_lbl(frame_ctrl, "@")       # repeat

    # Volumen
    tk.Label(frame_ctrl, text="(v)", font=("Consolas", 11),
             bg=BG, fg=GRAY).pack(side=tk.LEFT, padx=(8, 2))

    VOL_W = 68
    cv_vol = tk.Canvas(frame_ctrl, width=VOL_W, height=16,
                       bg=BG, highlightthickness=0, cursor="hand2")
    cv_vol.pack(side=tk.LEFT)
    cv_vol.create_rectangle(0, 6, VOL_W, 10, fill=PROG_BG, outline="")
    _vf0 = int(VOL_W * 0.8)
    cvvol_fill = cv_vol.create_rectangle(0, 6, _vf0, 10, fill=PROG_FG, outline="")
    cvvol_dot  = cv_vol.create_oval(_vf0 - 4, 4, _vf0 + 8, 12, fill=PROG_FG, outline="")
    # Fix 6: sincronizar volumen real con la posicion visual inicial (80%)
    try:
        import pygame as _pg_vol
        if _pg_vol.mixer.get_init():
            _pg_vol.mixer.music.set_volume(0.8)
    except Exception:
        pass

    # Footer
    tk.Label(frame_center, text="  Reproduciendo en Jarvis Speaker",
             font=("Consolas", 8), bg=BG, fg=MUTED).pack(pady=(10, 0))

    # ──────────────────────────────────────────────────────────────
    # PANEL DERECHO — Portada del album + info artista
    # ──────────────────────────────────────────────────────────────
    frame_right = tk.Frame(frame_body, bg=CARD, width=RIGHT_W)
    frame_right.pack(side=tk.LEFT, fill=tk.Y)
    frame_right.pack_propagate(False)

    COVER_S = 220
    canvas_cover = tk.Canvas(frame_right, width=COVER_S, height=COVER_S,
                             bg="#000000", highlightthickness=0)
    canvas_cover.pack(padx=18, pady=(20, 0))

    # Placeholder: gradiente borgoña oscuro (Negro → Borgoña)
    for _ci in range(COVER_S):
        _t = _ci / COVER_S
        _r = int(0  + _t * 109)   # 0 → 109 (R de #6D001A)
        _g = int(0  + _t * 0)     # mantener en 0
        _b = int(0  + _t * 26)    # 0 → 26  (B de #6D001A)
        canvas_cover.create_line(0, _ci, COVER_S, _ci,
                                 fill=f"#{_r:02x}{_g:02x}{_b:02x}")
    canvas_cover.create_text(COVER_S // 2, COVER_S // 2, text="J",
                             font=("Consolas", 52), fill="#3d000f")

    # Info del album
    fr_alb = tk.Frame(frame_right, bg=CARD)
    fr_alb.pack(fill=tk.X, padx=18, pady=(14, 0))
    tk.Label(fr_alb, text="ALBUM", font=("Consolas", 8, "bold"),
             bg=CARD, fg=MUTED).pack(anchor="w")
    lbl_album_name = tk.Label(fr_alb, text="-",
                              font=("Consolas", 13, "bold"), bg=CARD, fg=WHITE)
    lbl_album_name.pack(anchor="w", pady=(2, 0))
    lbl_album_det = tk.Label(fr_alb, text="",
                             font=("Consolas", 9), bg=CARD, fg=GRAY)
    lbl_album_det.pack(anchor="w")

    tk.Frame(frame_right, bg=BORDER, height=1).pack(fill=tk.X, padx=18, pady=12)

    # Info del artista
    fr_art = tk.Frame(frame_right, bg=CARD)
    fr_art.pack(fill=tk.X, padx=18)
    tk.Label(fr_art, text="CANTANTE", font=("Consolas", 8, "bold"),
             bg=CARD, fg=MUTED).pack(anchor="w")

    fr_art_row = tk.Frame(fr_art, bg=CARD)
    fr_art_row.pack(fill=tk.X, pady=(8, 0))

    cv_avatar = tk.Canvas(fr_art_row, width=36, height=36,
                          bg=CARD, highlightthickness=0)
    cv_avatar.pack(side=tk.LEFT)
    cv_avatar.create_oval(1, 1, 35, 35, fill="#3d000f", outline=ACCENT, width=1)
    cv_avatar.create_text(18, 18, text="J", font=("Consolas", 12), fill=ACCENT)

    lbl_artist_right = tk.Label(fr_art_row, text="-",
                                font=("Consolas", 11, "bold"),
                                bg=CARD, fg=WHITE)
    lbl_artist_right.pack(side=tk.LEFT, padx=8)

    lbl_artist_desc = tk.Label(
        frame_right,
        text="Tu biblioteca de musica\nen Google Drive.",
        font=("Consolas", 9), bg=CARD, fg=TEAL,
        wraplength=256, justify=tk.LEFT
    )
    lbl_artist_desc.pack(anchor="w", padx=18, pady=(10, 0))

    # ════════════════════════════════════════════════════════════════
    # ANIMACIONES
    # ════════════════════════════════════════════════════════════════

    # Parpadeo del punto "* JARVIS"
    _blink_on = [True]
    def _blink_dot():
        if not win.winfo_exists(): return
        _blink_on[0] = not _blink_on[0]
        lbl_dot.configure(fg=ACCENT if _blink_on[0] else "#2d000a")
        _state["dot_id"] = win.after(600, _blink_dot)
    _blink_dot()

    # Animacion del ecualizador (80 ms / frame)
    def _animate_eq():
        if not win.winfo_exists(): return
        bars = _state["eq_bars"]
        if _state["eq_active"]:
            for i, bid in enumerate(bars):
                h  = random.randint(10, 78)
                bx = bar_x0 + i * (BAR_W + BAR_GAP)
                canvas_eq.coords(bid, bx, center_ey - h + 4, bx + BAR_W, center_ey + 4)
                # Color: mas alto = mas brillante (interpolacion cyan)
                gv = int(100 + (h / 78.0) * 100)
                bv = int(100 + (h / 78.0) * 100)
                canvas_eq.itemconfig(bid, fill=f"#00{min(gv,255):02x}{min(bv,255):02x}")
        else:
            for i, bid in enumerate(bars):
                pulse = int(3 + 2 * abs(math.sin(time.time() * 1.8 + i * 0.35)))
                bx = bar_x0 + i * (BAR_W + BAR_GAP)
                canvas_eq.coords(bid, bx, center_ey - pulse + 4, bx + BAR_W, center_ey + 4)
                canvas_eq.itemconfig(bid, fill="#1a0008")
        _state["eq_id"] = win.after(80, _animate_eq)
    _animate_eq()

    # ════════════════════════════════════════════════════════════════
    # LOGICA DEL REPRODUCTOR
    # ════════════════════════════════════════════════════════════════

    def _fmt(sec):
        s = max(0, int(sec))
        return f"{s // 60}:{s % 60:02d}"

    def _update_progress():
        if not win.winfo_exists(): return
        try:
            if _state["playing"] and _state["duration_s"] > 0:
                pos = _state["seek_offset"] + (time.time() - _state["play_started_at"])
                pos = max(0.0, min(pos, _state["duration_s"]))
                ratio = pos / _state["duration_s"]
                fw = int(PROG_W * ratio)
                canvas_pb.coords(pb_fill, 0, 6, fw, 10)
                canvas_pb.coords(pb_dot,  fw - 6, 4, fw + 6, 12)
                lbl_cur.configure(text=_fmt(pos))
        except Exception:
            pass
        _state["prog_id"] = win.after(500, _update_progress)
    _update_progress()

    def _monitor_autoplay():
        """Avanza a la siguiente cancion cuando termina la actual.
        Combina dos metodos:
          1) Posicion calculada >= duracion ID3 (detecta fin en el caso normal).
          2) get_busy()==False con playing==True (detecta MP3 VBR cuya duracion
             ID3 es mayor que la real: el audio para antes de que pos alcance
             duration_s).
        """
        if not win.winfo_exists(): return
        try:
            if _state["playing"] and _state["duration_s"] > 0:
                import pygame as _pg_mon
                pos = _state["seek_offset"] + (time.time() - _state["play_started_at"])
                # Metodo 1: posicion supera duracion ID3
                fin_por_pos = pos >= _state["duration_s"]
                # Metodo 2: pygame ya no reproduce pero playing==True
                #   (solo se activa si pos > 2s para no disparar durante carga)
                fin_por_busy = (
                    _pg_mon.mixer.get_init()
                    and not _pg_mon.mixer.music.get_busy()
                    and pos > 2.0
                )
                if fin_por_pos or fin_por_busy:
                    _state["playing"]   = False
                    _state["eq_active"] = False
                    _siguiente()
        except Exception:
            pass
        _state["autoplay_id"] = win.after(1000, _monitor_autoplay)
    _monitor_autoplay()

    def _set_state(is_playing):
        _state["playing"]   = is_playing
        _state["eq_active"] = is_playing
        cv_play.itemconfig(play_icon, text="||" if is_playing else ">")
        lbl_eq_state.configure(
            text="REPRODUCIENDO" if is_playing else "EN ESPERA"
        )

    def _reproducir_index(idx):
        lista = _state["filtradas"]
        if not lista or not (0 <= idx < len(lista)): return
        _state["index"] = idx
        # Incrementar generacion para invalidar _on_done de cualquier carga anterior
        _state["gen"] += 1
        _redibujar_lista()
        item = lista[idx]
        lbl_eq_state.configure(text="Cargando...")
        _set_state(False)

        _my_gen = _state["gen"]

        def _on_st(msg):
            # Fix 5: ignorar mensajes de estado de cargas anteriores
            if _state["gen"] != _my_gen:
                return
            if win.winfo_exists():
                win.after(0, lambda m=msg: lbl_eq_state.configure(text=m[:38]))

        def _on_meta(meta):
            # Fix 5: ignorar metadatos de cargas anteriores
            if _state["gen"] != _my_gen:
                return
            def _ui():
                if not win.winfo_exists(): return
                if _state["gen"] != _my_gen: return  # doble check en hilo UI
                lbl_title_main.configure(text=meta.get("title", "Sin titulo"))
                lbl_artist_main.configure(text=meta.get("artist", "Artista Desconocido"))
                lbl_album_name.configure(text=meta.get("album", "Google Drive"))
                lbl_album_det.configure(text="Google Drive")
                lbl_artist_right.configure(text=meta.get("artist", "-"))
                # Duracion (ya viene calculada en memoria junto con el resto de metadatos ID3)
                _state["duration_s"] = meta.get("duration_s", 0)
                lbl_tot.configure(text=_fmt(_state["duration_s"]))
                # Portada del album desde bytes ID3
                cb = meta.get("cover_bytes")
                if cb:
                    try:
                        from PIL import Image, ImageTk
                        import io as _io
                        img = Image.open(_io.BytesIO(cb)).resize(
                            (COVER_S, COVER_S), Image.LANCZOS
                        )
                        photo = ImageTk.PhotoImage(img)
                        _state["cover_photo"] = photo   # evitar GC
                        canvas_cover.delete("all")
                        canvas_cover.create_image(0, 0, anchor="nw", image=photo)
                    except Exception:
                        pass    # Mantiene el placeholder si PIL falla
            win.after(0, _ui)

        def _on_done():
            # Si la generacion cambio (por un seek o nueva cancion), ignorar este callback
            if _state["gen"] != _my_gen:
                return
            _state["seek_offset"] = 0.0
            _state["play_started_at"] = time.time()
            if win.winfo_exists():
                win.after(0, lambda: _set_state(True))

        _spotify_cargar_y_reproducir(item["id"], item["name"],
                                     _on_st, _on_meta, _on_done)

    def _toggle_play():
        import pygame
        if not pygame.mixer.get_init(): return
        if pygame.mixer.music.get_busy():
            pygame.mixer.music.pause()
            # Congelar el reloj: acumular en seek_offset lo reproducido en este tramo
            _state["seek_offset"] = _state["seek_offset"] + (time.time() - _state["play_started_at"])
            _set_state(False)
        elif _state["index"] >= 0:
            pygame.mixer.music.unpause()
            _state["play_started_at"] = time.time()
            _set_state(True)
        else:
            if _state["filtradas"]:
                _reproducir_index(0)

    def _anterior():
        lista = _state["filtradas"]
        if lista:
            _reproducir_index((_state["index"] - 1) % len(lista))

    def _siguiente():
        lista = _state["filtradas"]
        if lista:
            idx = (
                random.randint(0, len(lista) - 1)
                if _state["shuffle"]
                else (_state["index"] + 1) % len(lista)
            )
            _reproducir_index(idx)

    def _toggle_shuffle():
        _state["shuffle"] = not _state["shuffle"]
        lbl_shuffle.configure(fg=ACCENT if _state["shuffle"] else GRAY)

    # Bindings de controles
    cv_play.bind("<Button-1>", lambda e: _toggle_play())
    cv_play.bind("<Enter>",    lambda e: cv_play.itemconfig(play_icon, fill="#333333"))
    cv_play.bind("<Leave>",    lambda e: cv_play.itemconfig(play_icon, fill=BG))

    btn_prev_c.bind("<Button-1>", lambda e: _anterior())
    btn_next_c.bind("<Button-1>", lambda e: _siguiente())
    lbl_shuffle.bind("<Button-1>", lambda e: _toggle_shuffle())

    # Click en barra de progreso
    def _pb_seek_visual(e):
        # Arrastre visual: solo movemos la barra sin tocar el audio para no saturar Pygame
        if _state["duration_s"] > 0:
            ratio = max(0.0, min(e.x / PROG_W, 1.0))
            pos = ratio * _state["duration_s"]
            fw = int(PROG_W * ratio)
            canvas_pb.coords(pb_fill, 0, 6, fw, 10)
            canvas_pb.coords(pb_dot,  fw - 6, 4, fw + 6, 12)
            lbl_cur.configure(text=_fmt(pos))

    def _pb_seek_audio(e):
        # Soltar el click: aplicamos el salto real en el audio
        if _state["duration_s"] <= 0:
            return
        import io as _io
        import pygame

        ratio    = max(0.0, min(e.x / PROG_W, 1.0))
        target_s = ratio * _state["duration_s"]

        if not pygame.mixer.get_init():
            return
        buf = _spotify_current_buffer.get("buf")
        if not buf:
            return

        _state["gen"] += 1
        actual_offset = target_s   # valor por defecto; se ajusta si falla el seek

        try:
            _state["playing"] = False
            pygame.mixer.music.stop()

            # Crear copia fresca del buffer para evitar problemas de posicion interna
            fresh_buf = _io.BytesIO(buf.getvalue())
            _spotify_current_buffer["buf"] = fresh_buf

            pygame.mixer.music.load(fresh_buf, "mp3")

            # ── Intento 1: play() con parametro start (lo mas directo) ──
            play_ok = False
            try:
                pygame.mixer.music.play(0, float(target_s))
                play_ok = True
            except Exception as ex1:
                print(f"[Seek] play(start) fallo: {ex1}")

            # ── Intento 2: play() + set_pos() ──
            if not play_ok:
                try:
                    pygame.mixer.music.play()
                    pygame.mixer.music.set_pos(float(target_s))
                    play_ok = True
                except Exception as ex2:
                    print(f"[Seek] set_pos fallo: {ex2}")

            # ── Intento 3: play() desde el inicio (al menos suena) ──
            if not play_ok:
                try:
                    pygame.mixer.music.play()
                    actual_offset = 0.0   # sincronizar barra con posicion real
                    play_ok = True
                except Exception as ex3:
                    print(f"[Seek] play() basico fallo: {ex3}")

        except Exception as ex_global:
            print(f"[Seek] Error global: {ex_global}")
        finally:
            # Fix 4: usar _set_state(True) para actualizar icono play/pause y eq_active
            _state["seek_offset"]     = actual_offset
            _state["play_started_at"] = time.time()
            win.after(0, lambda: _set_state(True))

    canvas_pb.bind("<Button-1>",  _pb_seek_visual)
    canvas_pb.bind("<B1-Motion>", _pb_seek_visual)
    canvas_pb.bind("<ButtonRelease-1>", _pb_seek_audio)

    # Click en barra de volumen
    def _vol_seek(e):
        ratio = max(0.0, min(e.x / VOL_W, 1.0))
        fw = int(VOL_W * ratio)
        cv_vol.coords(cvvol_fill, 0, 6, fw, 10)
        cv_vol.coords(cvvol_dot,  fw - 4, 4, fw + 8, 12)
        try:
            import pygame
            if pygame.mixer.get_init():
                pygame.mixer.music.set_volume(ratio)
        except Exception:
            pass
    cv_vol.bind("<Button-1>",  _vol_seek)
    cv_vol.bind("<B1-Motion>", _vol_seek)

    # ════════════════════════════════════════════════════════════════
    # LISTA DE CANCIONES — Canvas personalizado
    # ════════════════════════════════════════════════════════════════
    _THUMB_COLORS = [
        "#3d000f", "#2d000a", "#1a0005", "#500015",
        "#1a0008", "#3d0010", "#2d000f", "#500018"
    ]
    # ────────────────────────────────────────────────────────────
    # LÓGICA DE PLAYLISTS
    # ────────────────────────────────────────────────────────────

    def _actualizar_header_playlist():
        """Actualiza el título y contador del header según la vista activa."""
        if _state["pl_activa"] is None:
            lbl_pl_nombre.configure(text="Toda la biblioteca")
            n = len(_state["canciones"])
        else:
            lbl_pl_nombre.configure(text=_state["pl_activa"]["name"])
            n = len(_state["pl_activa_songs"])
        lbl_pl_sub.configure(text=f"{n} pista{'s' if n != 1 else ''}")

    # ── FIX 1 + 2: funcion central para recalcular filtradas ──────────
    def _recalcular_filtradas(preservar_indice=True):
        """
        Determina la fuente correcta segun la vista activa:
          - pl_activa is None  → biblioteca completa (_state['canciones'])
          - pl_activa is dict  → canciones de esa playlist que siguen en la
                                 biblioteca (_state['pl_activa_songs'])
        Aplica el texto de entry_search sobre esa fuente.
        Si preservar_indice=True, reubica _state['index'] al mismo ID.
        """
        # Guardar ID activo antes de recalcular
        current_id = None
        if preservar_indice and 0 <= _state["index"] < len(_state["filtradas"]):
            current_id = _state["filtradas"][_state["index"]].get("id")

        # Fuente correcta
        if _state["pl_activa"] is None:
            fuente = _state["canciones"]
        else:
            # Filtrar canciones de la playlist que aun existen en la biblioteca
            ids_biblioteca = {c["id"] for c in _state["canciones"]}
            fuente = [s for s in _state["pl_activa_songs"] if s["id"] in ids_biblioteca]

        # Aplicar busqueda
        q = entry_search.get().strip().lower()
        _state["filtradas"] = (
            list(fuente) if not q
            else [c for c in fuente if q in c.get("name", "").lower()]
        )

        # Restaurar indice al mismo ID si todavia existe
        if current_id:
            for i, item in enumerate(_state["filtradas"]):
                if item.get("id") == current_id:
                    _state["index"] = i
                    break
            else:
                # La cancion activa ya no esta en la vista, deseleccionar
                _state["index"] = -1
        # (si no habia current_id, no tocamos el indice)

    def _aplicar_vista_playlist(pl):
        """
        Cambia la vista activa.
        pl=None  → Toda la biblioteca
        pl=dict  → playlist específica
        """
        _state["pl_activa"] = pl
        if pl is None:
            _state["pl_activa_songs"] = []
        else:
            _state["pl_activa_songs"] = list(pl.get("songs", []))
        _state["index"] = -1
        _recalcular_filtradas(preservar_indice=False)
        _actualizar_header_playlist()
        _redibujar_lista()

    def _cargar_playlists_bg():
        """Carga playlists desde Drive en segundo plano y actualiza _state['playlists']."""
        def _worker():
            try:
                svc = _yt_obtener_drive_service()
                pls = _pl_listar(svc)
                _state["playlists"] = pls
            except Exception as e:
                print(f"[Playlists] Error cargando: {e}")
        threading.Thread(target=_worker, daemon=True).start()

    def _abrir_menu_playlists():
        """
        Menú emergente sobre el ≡:
          • Toda la biblioteca
          • [nombre de cada playlist]  (clic → activar)
          • ─────────────────
          • + Nueva playlist
        """
        menu = tk.Toplevel(win)
        menu.overrideredirect(True)
        menu.configure(bg=CARD)
        menu.wm_attributes("-topmost", True)

        # Posicionar debajo del ≡
        lbl_pl_icon.update_idletasks()
        gx = lbl_pl_icon.winfo_rootx()
        gy = lbl_pl_icon.winfo_rooty() + lbl_pl_icon.winfo_height() + 4
        menu.geometry(f"+{gx}+{gy}")

        MITEM_W = 200
        MITEM_H = 32
        PAD_X   = 12

        items = []

        def _add_item(label, fg_color, on_click, bold=False):
            font_w = "bold" if bold else "normal"
            frm = tk.Frame(menu, bg=CARD, width=MITEM_W, height=MITEM_H)
            frm.pack_propagate(False)
            frm.pack(fill=tk.X)
            lbl = tk.Label(frm, text=label, font=("Consolas", 9, font_w),
                           bg=CARD, fg=fg_color, anchor="w", padx=PAD_X)
            lbl.pack(fill=tk.BOTH, expand=True)
            for w in (frm, lbl):
                w.bind("<Enter>", lambda e, f=frm, l=lbl: (
                    f.configure(bg=HOVER), l.configure(bg=HOVER)))
                w.bind("<Leave>", lambda e, f=frm, l=lbl: (
                    f.configure(bg=CARD), l.configure(bg=CARD)))
                w.bind("<Button-1>", lambda e, fn=on_click: (menu.destroy(), fn()))
            items.append((frm, lbl))

        # Toda la biblioteca
        _add_item("Toda la biblioteca", WHITE,
                  lambda: _aplicar_vista_playlist(None), bold=True)

        # Separador si hay playlists
        if _state["playlists"]:
            tk.Frame(menu, bg=BORDER, height=1).pack(fill=tk.X, padx=8, pady=2)

        # Una entrada por playlist
        for pl in _state["playlists"]:
            _pl_ref = dict(pl)  # captura correcta en closure
            _add_item(
                f"♪  {pl['name']}", GRAY,
                lambda p=_pl_ref: _aplicar_vista_playlist(p)
            )

        # Separador y "Nueva playlist"
        tk.Frame(menu, bg=BORDER, height=1).pack(fill=tk.X, padx=8, pady=2)
        _add_item("＋  Nueva playlist", ACCENT, _abrir_dialog_nueva_playlist)

        # Cerrar si se hace clic fuera
        menu.bind("<FocusOut>", lambda e: menu.destroy())
        menu.focus_set()

    def _abrir_dialog_nueva_playlist():
        """
        Diálogo modal minimalista para crear una nueva playlist.
        Solo pide el nombre; la playlist empieza vacía.
        """
        dlg = tk.Toplevel(win)
        dlg.title("")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.wm_attributes("-topmost", True)
        dlg.grab_set()

        W_DLG = 320
        tk.Label(dlg, text="Nueva playlist", font=("Consolas", 11, "bold"),
                 bg=BG, fg=WHITE).pack(padx=24, pady=(20, 6), anchor="w")
        tk.Label(dlg, text="Nombre:", font=("Consolas", 9),
                 bg=BG, fg=GRAY).pack(padx=24, anchor="w")

        entry_nombre = tk.Entry(dlg, font=("Consolas", 10),
                                bg="#1a1a1a", fg=WHITE,
                                insertbackground=WHITE, relief=tk.FLAT, bd=6,
                                width=28)
        entry_nombre.pack(padx=24, pady=(4, 16))
        entry_nombre.focus_set()

        lbl_err = tk.Label(dlg, text="", font=("Consolas", 8),
                           bg=BG, fg=ACCENT)
        lbl_err.pack(padx=24, anchor="w")

        def _confirmar():
            nombre = entry_nombre.get().strip()
            if not nombre:
                lbl_err.configure(text="El nombre no puede estar vacío.")
                return
            # Verificar duplicado
            if any(p["name"].lower() == nombre.lower() for p in _state["playlists"]):
                lbl_err.configure(text="Ya existe una playlist con ese nombre.")
                return
            dlg.destroy()
            # Crear en Drive en background
            def _worker():
                try:
                    svc = _yt_obtener_drive_service()
                    nuevo_id = _pl_guardar(svc, None, nombre, [])
                    nueva = {"id": nuevo_id, "name": nombre, "songs": []}
                    _state["playlists"].append(nueva)
                    # Cambiar automáticamente a la nueva playlist
                    win.after(0, lambda: _aplicar_vista_playlist(nueva))
                except Exception as e:
                    print(f"[Playlists] Error creando: {e}")
            threading.Thread(target=_worker, daemon=True).start()

        frame_btns = tk.Frame(dlg, bg=BG)
        frame_btns.pack(padx=24, pady=(8, 20), anchor="e")
        tk.Button(frame_btns, text="Cancelar", font=("Consolas", 9),
                  bg=CARD, fg=GRAY, relief=tk.FLAT, padx=10,
                  command=dlg.destroy).pack(side=tk.LEFT, padx=(0, 8))
        tk.Button(frame_btns, text="Crear", font=("Consolas", 9, "bold"),
                  bg=ACCENT, fg=WHITE, relief=tk.FLAT, padx=10,
                  command=_confirmar).pack(side=tk.LEFT)
        entry_nombre.bind("<Return>", lambda e: _confirmar())

        # Centrar sobre el reproductor
        dlg.update_idletasks()
        wx = win.winfo_rootx() + (win.winfo_width() - W_DLG) // 2
        wy = win.winfo_rooty() + win.winfo_height() // 3
        dlg.geometry(f"{W_DLG}x220+{wx}+{wy}")

    def _abrir_popup_agregar(item):
        """
        Popup compacto que aparece al pulsar '+' en una canción.
        Lista las playlists existentes para elegir dónde agregar.
        Si no hay playlists, ofrece crear una nueva directamente.
        """
        popup = tk.Toplevel(win)
        popup.overrideredirect(True)
        popup.configure(bg=CARD)
        popup.wm_attributes("-topmost", True)

        # Posicionar centrado en la ventana principal
        POP_W = 220
        popup.update_idletasks()
        px = win.winfo_rootx() + (win.winfo_width() - POP_W) // 2
        py = win.winfo_rooty() + win.winfo_height() // 3
        popup.geometry(f"{POP_W}x28+{px}+{py}")  # se ajusta dinámicamente

        tk.Label(popup, text=f"Agregar a:", font=("Consolas", 8),
                 bg=CARD, fg=GRAY).pack(fill=tk.X, padx=10, pady=(8, 2))
        tk.Frame(popup, bg=BORDER, height=1).pack(fill=tk.X, padx=8)

        def _agregar_a(pl):
            popup.destroy()
            # Verificar si ya está
            if any(s["id"] == item["id"] for s in pl["songs"]):
                return  # Ya existe, no duplicar silenciosamente
            pl["songs"].append({"id": item["id"], "name": item["name"]})
            # Si esta playlist está activa, actualizar pl_activa_songs también
            if (_state["pl_activa"] is not None
                    and _state["pl_activa"]["id"] == pl["id"]):
                _state["pl_activa_songs"] = list(pl["songs"])
                _state["filtradas"] = list(pl["songs"])
                _redibujar_lista()
            # Guardar en Drive en background
            def _worker():
                try:
                    svc = _yt_obtener_drive_service()
                    _pl_guardar(svc, pl["id"], pl["name"], pl["songs"])
                except Exception as e:
                    print(f"[Playlists] Error guardando: {e}")
            threading.Thread(target=_worker, daemon=True).start()

        if not _state["playlists"]:
            tk.Label(popup, text="Sin playlists aún.",
                     font=("Consolas", 8), bg=CARD, fg=GRAY).pack(padx=10, pady=6)
            tk.Button(popup, text="＋ Crear una", font=("Consolas", 8),
                      bg=ACCENT, fg=WHITE, relief=tk.FLAT,
                      command=lambda: (popup.destroy(), _abrir_dialog_nueva_playlist())
                      ).pack(padx=10, pady=(0, 8))
        else:
            for pl in _state["playlists"]:
                _pl_ref = dict(pl)
                frm = tk.Frame(popup, bg=CARD, height=30)
                frm.pack_propagate(False)
                frm.pack(fill=tk.X)
                lbl = tk.Label(frm, text=f"♪  {pl['name']}",
                               font=("Consolas", 9), bg=CARD, fg=WHITE,
                               anchor="w", padx=10)
                lbl.pack(fill=tk.BOTH, expand=True)
                for w in (frm, lbl):
                    w.bind("<Enter>", lambda e, f=frm, l=lbl: (
                        f.configure(bg=HOVER), l.configure(bg=HOVER)))
                    w.bind("<Leave>", lambda e, f=frm, l=lbl: (
                        f.configure(bg=CARD), l.configure(bg=CARD)))
                    w.bind("<Button-1>",
                           lambda e, p=_pl_ref: _agregar_a(p))

        # Recalcular altura real del popup
        popup.update_idletasks()
        real_h = sum(w.winfo_reqheight() for w in popup.winfo_children()) + 16
        popup.geometry(f"{POP_W}x{real_h}+{px}+{py}")

        popup.bind("<FocusOut>", lambda e: popup.destroy())
        popup.focus_set()

    # Conectar ≡ al menú
    lbl_pl_icon.bind("<Button-1>", lambda e: _abrir_menu_playlists())

    def _redibujar_lista():
        if not win.winfo_exists(): return
        canvas_songs.delete("all")
        lista = _state["filtradas"]
        total_h = max(len(lista) * ITEM_H, 1)
        canvas_songs.configure(scrollregion=(0, 0, LEFT_W - 14, total_h))

        for i, item in enumerate(lista):
            y0 = i * ITEM_H
            y1 = y0 + ITEM_H
            is_active = (i == _state["index"])
            tag_plus = f"plus_{i}"

            # Fondo del item
            canvas_songs.create_rectangle(
                0, y0, LEFT_W - 14, y1,
                fill=ACTIVE_BG if is_active else CARD, outline=""
            )
            # Separador sutil
            if i > 0:
                canvas_songs.create_line(10, y0, LEFT_W - 24, y0, fill=BORDER)

            # Thumbnail de color unico por indice
            tc = _THUMB_COLORS[i % len(_THUMB_COLORS)]
            canvas_songs.create_rectangle(10, y0 + 11, 46, y0 + 47,
                                          fill=tc, outline="")
            canvas_songs.create_text(28, y0 + 29, text="J",
                                     font=("Consolas", 9), fill=ACCENT)

            # Nombre y artista
            nombre = item.get("name", "sin_nombre.mp3").replace(".mp3", "")
            partes = nombre.split(" - ", 1)
            if len(partes) == 2:
                art_str = partes[0][:20]
                tit_str = partes[1][:20]
            else:
                tit_str = nombre[:26]
                art_str = ""

            canvas_songs.create_text(
                52, y0 + 17, text=tit_str,
                font=("Consolas", 10, "bold"),
                fill=ACCENT if is_active else WHITE, anchor="w"
            )
            canvas_songs.create_text(
                52, y0 + 33, text=art_str,
                font=("Consolas", 8),
                fill=TEAL if is_active else GRAY, anchor="w"
            )

            # Boton "+" para agregar a playlist (esquina derecha del item)
            _item_ref = dict(item)
            plus_id = canvas_songs.create_text(
                LEFT_W - 20, y0 + 29, text="＋",
                font=("Consolas", 11), fill="#444444",
                tags=(tag_plus,)
            )
            canvas_songs.tag_bind(tag_plus, "<Enter>",
                lambda e, pid=plus_id: canvas_songs.itemconfig(pid, fill=ACCENT))
            canvas_songs.tag_bind(tag_plus, "<Leave>",
                lambda e, pid=plus_id: canvas_songs.itemconfig(pid, fill="#444444"))
            canvas_songs.tag_bind(tag_plus, "<Button-1>",
                lambda e, it=_item_ref: _abrir_popup_agregar(it))

            # Icono de nota si esta activo (desplazado para no solapar con "+")
            if is_active:
                canvas_songs.create_text(
                    LEFT_W - 38, y0 + 29, text="J",
                    font=("Consolas", 11), fill=ACCENT
                )

    def _on_songs_click(e):
        # Ignorar clics en la zona del botón "+" (últimos 36px del ancho)
        if e.x >= LEFT_W - 36:
            return
        y   = canvas_songs.canvasy(e.y)
        idx = int(y // ITEM_H)
        if 0 <= idx < len(_state["filtradas"]):
            _reproducir_index(idx)

    _hover_idx = [-1]

    def _on_songs_hover(e):
        y   = canvas_songs.canvasy(e.y)
        idx = int(y // ITEM_H)
        if idx == _hover_idx[0]: return
        _hover_idx[0] = idx
        if (0 <= idx < len(_state["filtradas"])
                and idx != _state["index"]):
            canvas_songs.delete("hover_ov")
            y0 = idx * ITEM_H
            canvas_songs.create_rectangle(
                0, y0, LEFT_W - 14, y0 + ITEM_H,
                fill=HOVER, outline="", tags="hover_ov"
            )

    def _on_songs_leave(e):
        _hover_idx[0] = -1
        canvas_songs.delete("hover_ov")

    canvas_songs.bind("<Button-1>", _on_songs_click)
    canvas_songs.bind("<Motion>",   _on_songs_hover)
    canvas_songs.bind("<Leave>",    _on_songs_leave)

    def _filtrar_canciones(q=""):
        # Fix 1: usa la fuente correcta (playlist activa o biblioteca)
        _recalcular_filtradas(preservar_indice=True)
        _redibujar_lista()

    entry_search.bind(
        "<KeyRelease>",
        lambda e: _filtrar_canciones(entry_search.get())
    )

    # Cargar canciones desde Drive
    POLL_INTERVAL_MS = 30_000   # Intervalo de polling (30 segundos)

    def _aplicar_nueva_lista(nuevas, mostrar_notif=False, n_nuevas=0):
        """
        Actualiza canciones/filtradas en el hilo de UI.
        Preserva el indice de la cancion que se estaba reproduciendo.
        Fix 2: respeta la vista de playlist activa al reconstruir filtradas.
        """
        if not win.winfo_exists(): return

        _state["canciones"] = nuevas
        _state["last_ids"]  = {f["id"] for f in nuevas}

        # Fix 2: usa _recalcular_filtradas para respetar la vista activa
        _recalcular_filtradas(preservar_indice=True)

        # Actualizar contador en el header
        n = len(_state["canciones"])
        if mostrar_notif and n_nuevas:
            lbl_pl_sub.configure(
                text=f"{n} pistas  (+{n_nuevas} nueva{'s' if n_nuevas != 1 else ''})"
            )
            # Volver al contador normal 4 segundos despues
            win.after(4000, lambda: (
                lbl_pl_sub.configure(text=f"{n} pista{'s' if n != 1 else ''}")
                if win.winfo_exists() else None
            ))
        else:
            lbl_pl_sub.configure(text=f"{n} pista{'s' if n != 1 else ''}")

        _redibujar_lista()

    def _poll_drive():
        """
        Consulta Drive en segundo plano cada POLL_INTERVAL_MS ms.
        Si detecta IDs nuevos o eliminados actualiza la playlist sin
        interrumpir la reproduccion ni perder el indice activo.
        """
        if not win.winfo_exists(): return

        def _worker():
            try:
                nuevas = _spotify_listar_canciones_drive()
                nuevos_ids = {f["id"] for f in nuevas}
                conocidos  = _state["last_ids"]

                if nuevos_ids != conocidos:
                    n_nuevas  = len(nuevos_ids - conocidos)   # agregadas
                    win.after(0, lambda: _aplicar_nueva_lista(
                        nuevas,
                        mostrar_notif=True,
                        n_nuevas=n_nuevas
                    ))
            except Exception as _pe:
                print(f"[Poll Drive] Error: {_pe}")
            finally:
                # Programar la proxima revision
                if win.winfo_exists():
                    _state["poll_id"] = win.after(POLL_INTERVAL_MS, _poll_drive)

        threading.Thread(target=_worker, daemon=True).start()

    def _cargar():
        """Carga inicial de la biblioteca y playlists. Luego activa el polling automatico."""
        lbl_eq_state.configure(text="Cargando biblioteca...")
        def _worker():
            files = _spotify_listar_canciones_drive()
            try:
                svc = _yt_obtener_drive_service()
                pls = _pl_listar(svc)
                _state["playlists"] = pls
            except Exception as e:
                print(f"[Playlists] Error en carga inicial: {e}")
            def _ui():
                if not win.winfo_exists(): return
                _aplicar_nueva_lista(files)
                lbl_eq_state.configure(text="EN ESPERA")
                # Iniciar polling automatico tras la carga inicial
                _state["poll_id"] = win.after(POLL_INTERVAL_MS, _poll_drive)
            win.after(0, _ui)
        threading.Thread(target=_worker, daemon=True).start()

    _cargar()

    # Centrar la ventana en la pantalla
    win.update_idletasks()
    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()
    win.geometry(f"{WIN_W}x{WIN_H}+{(sw - WIN_W) // 2}+{(sh - WIN_H) // 2}")



# ==========================================
def _consola_input_loop():
    """
    Hilo daemon que lee comandos desde la consola (stdin) y los procesa
    igual que si vinieran del microfono. Util cuando no hay microfono disponible.
    """
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print("\n[CONSOLA] Listo. Escribe un mensaje y presiona Enter para hablarle a Jarvis.")
    print("[CONSOLA] (campo vacio + Enter para ignorar)\n")
    while True:
        try:
            texto = input("[TU] > ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not texto:
            continue
        append_to_chat("USUARIO", texto)
        chat_history.append({"role": "user", "content": texto})
        threading.Thread(target=process_command, args=(texto,), daemon=True).start()


if __name__ == "__main__":
    print("================== SISTEMA JARVIS ==================")
    print("- Verifica que tienes creadas tus variables en el .env")
    print("- Haz CLIC IZQUIERDO para MICROFONO, DERECHO para SALIR")
    print("- Puedes escribir en esta consola para hablarle a Jarvis")
    print("====================================================")

    # Arrancar Discord Rich Presence (hilo daemon, falla en silencio si Discord no está abierto)
    if DISCORD_PRESENCE_DISPONIBLE and DISCORD_CLIENT_ID != "TU_CLIENT_ID_AQUI":
        _discord_presence = RichPresenceManager(client_id=DISCORD_CLIENT_ID)
        _discord_presence.iniciar()
    else:
        _discord_presence = None
        if DISCORD_PRESENCE_DISPONIBLE and DISCORD_CLIENT_ID == "TU_CLIENT_ID_AQUI":
            print("[Discord Presence] DISCORD_CLIENT_ID no configurado. Agrega DISCORD_CLIENT_ID=tu_id en el .env")

    threading.Thread(target=listen_loop, daemon=True).start()
    threading.Thread(target=revisar_eventos, daemon=True).start()
    threading.Thread(target=start_telegram_bot, daemon=True).start()
    threading.Thread(target=_consola_input_loop, daemon=True).start()
    root.mainloop()


# =============================================================
# DEPENDENCIAS NUEVAS — Funcionalidades adicionales
# Para MODO AGENTE y MEMORIA DE ERRORES:
#   pip install pyautogui pillow
# pyautogui y pillow ya pueden estar instalados en este entorno.
# Para VOZ (Piper TTS, local y de baja latencia):
#   pip install piper-tts sounddevice
#   python -m piper.download_voices es_AR-daniela-high