# config_wizard.py — Asistente de Configuración de API Keys para Jarvis
# ============================================================
# Auditoría realizada sobre todos los .py del proyecto.
# Este módulo es el ÚNICO punto de lectura/escritura del .env.
# NUNCA loggea valores reales de keys en consola ni archivos.
# ============================================================

import os
import shutil
import webbrowser
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

# ── Ruta base del proyecto (donde vive jarvis.py y .env) ──────────────────────
_BASE_DIR = Path(__file__).parent.resolve()
_ENV_PATH = _BASE_DIR / ".env"


# ══════════════════════════════════════════════════════════════════════════════
# REGISTRO DE CREDENCIALES
# Resultado de la auditoría completa de os.getenv() en todos los .py.
# ══════════════════════════════════════════════════════════════════════════════

KEYS_REGISTRY: list[dict] = [
    # ── LLM Backends ─────────────────────────────────────────────────────────
    {
        "env_var": "GROQ_API_KEY",
        "etiqueta": "Groq API Key",
        "descripcion": (
            "Motor principal del LLM (backend por defecto). "
            "También actúa como fallback para OpenRouter si no se configura OPENROUTER_API_KEY."
        ),
        "tipo": "texto",
        "url_ayuda": "https://console.groq.com/keys",
        "obligatoria": False,   # Obligatoriedad dinámica — ver key_llm_obligatoria()
    },
    {
        "env_var": "GEMINI_API_KEY",
        "etiqueta": "Google Gemini API Key",
        "descripcion": "Usada cuando MODELO_IA empieza por 'gemini-' (backend Google Gemini).",
        "tipo": "texto",
        "url_ayuda": "https://aistudio.google.com/app/apikey",
        "obligatoria": False,
    },
    {
        "env_var": "OPENROUTER_API_KEY",
        "etiqueta": "OpenRouter API Key",
        "descripcion": (
            "Usada cuando MODELO_IA tiene formato 'proveedor/modelo' "
            "(ej. 'groq/compound-mini', 'openai/gpt-4o'). "
            "Si no está, se usa GROQ_API_KEY como fallback."
        ),
        "tipo": "texto",
        "url_ayuda": "https://openrouter.ai/keys",
        "obligatoria": False,
    },
    # ── Servicios externos ────────────────────────────────────────────────────
    {
        "env_var": "NEWS_API_KEY",
        "etiqueta": "NewsAPI Key",
        "descripcion": "Para el comando de noticias ('últimas noticias', 'qué pasó hoy', etc.).",
        "tipo": "texto",
        "url_ayuda": "https://newsapi.org/register",
        "obligatoria": False,
    },
    {
        "env_var": "YOUTUBE_API_KEY",
        "etiqueta": "YouTube Data API v3 Key",
        "descripcion": "Para buscar videos, playlists y reproducir YouTube desde Jarvis.",
        "tipo": "texto",
        "url_ayuda": "https://console.cloud.google.com/apis/credentials",
        "obligatoria": False,
    },
    {
        "env_var": "THEGAMESDB_API_KEY",
        "etiqueta": "TheGamesDB API Key",
        "descripcion": "Para el módulo GameHub: obtener carátulas, metadata y ratings de juegos.",
        "tipo": "texto",
        "url_ayuda": "https://forums.thegamesdb.net/viewforum.php?f=10",
        "obligatoria": False,
    },
    # ── Telegram ─────────────────────────────────────────────────────────────
    {
        "env_var": "TELEGRAM_TOKEN",
        "etiqueta": "Telegram Bot Token",
        "descripcion": "Token del bot de Telegram para recibir comandos y mensajes remotamente.",
        "tipo": "texto",
        "url_ayuda": "https://t.me/BotFather",
        "obligatoria": False,
    },
    {
        "env_var": "TELEGRAM_ALLOWED_ID",
        "etiqueta": "Telegram User ID (autorizado)",
        "descripcion": (
            "Tu ID numérico de usuario de Telegram. "
            "Solo este ID podrá enviar comandos al bot. "
            "Obtenerlo hablando con @userinfobot en Telegram."
        ),
        "tipo": "texto",
        "url_ayuda": "https://t.me/userinfobot",
        "obligatoria": False,
    },
    # ── Discord ───────────────────────────────────────────────────────────────
    {
        "env_var": "DISCORD_CLIENT_ID",
        "etiqueta": "Discord Client ID (Rich Presence)",
        "descripcion": "Client ID de tu aplicación en Discord Developer Portal para mostrar actividad en Discord.",
        "tipo": "texto",
        "url_ayuda": "https://discord.com/developers/applications",
        "obligatoria": False,
    },
    # ── GitHub ────────────────────────────────────────────────────────────────
    {
        "env_var": "GITHUB_TOKEN",
        "etiqueta": "GitHub Personal Access Token",
        "descripcion": "Para el comando 'sube el código a GitHub' — hace push automático al repositorio.",
        "tipo": "texto",
        "url_ayuda": "https://github.com/settings/tokens",
        "obligatoria": False,
    },
    {
        "env_var": "GITHUB_REPO",
        "etiqueta": "GitHub Repo (usuario/repositorio)",
        "descripcion": "Repositorio de destino para el push automático. Formato: usuario/nombre-repo",
        "tipo": "texto",
        "url_ayuda": "https://github.com/",
        "obligatoria": False,
    },
    # ── Google Drive / YouTube→MP3 ────────────────────────────────────────────
    {
        "env_var": "DRIVE_FOLDER_ID",
        "etiqueta": "Google Drive Folder ID",
        "descripcion": "ID de la carpeta de destino en Google Drive para guardar MP3 descargados de YouTube.",
        "tipo": "texto",
        "url_ayuda": "https://drive.google.com/",
        "obligatoria": False,
    },
    # ── Google OAuth2 credentials (tipo archivo) ──────────────────────────────
    {
        "env_var": "__CREDENTIALS_JSON__",   # No es una var de entorno real, es un archivo
        "etiqueta": "Google OAuth2 credentials.json",
        "descripcion": (
            "Archivo de credenciales OAuth2 de Google Cloud Console. "
            "Requerido para Gmail y Google Drive. "
            "Descargarlo desde: APIs & Services → Credentials → 'Download JSON'."
        ),
        "tipo": "archivo",
        "ruta_destino": str(_BASE_DIR / "credentials.json"),
        "url_ayuda": "https://console.cloud.google.com/apis/credentials",
        "obligatoria": False,
    },
    # ── Rutas locales de configuración ────────────────────────────────────────
    {
        "env_var": "FFMPEG_PATH",
        "etiqueta": "Ruta a ffmpeg.exe",
        "descripcion": (
            "Ruta completa a ffmpeg.exe para la conversión YouTube→MP3. "
            "Dejar vacío si ffmpeg ya está en el PATH del sistema."
        ),
        "tipo": "ruta",
        "url_ayuda": "https://ffmpeg.org/download.html",
        "obligatoria": False,
    },
    {
        "env_var": "BRAVE_EXE",
        "etiqueta": "Ruta a Brave Browser",
        "descripcion": "Ruta al ejecutable de Brave Browser. Tiene un valor por defecto estándar.",
        "tipo": "ruta",
        "url_ayuda": "https://brave.com/download/",
        "obligatoria": False,
    },
    {
        "env_var": "WALLPAPER_ENGINE_EXE",
        "etiqueta": "Ruta a Wallpaper Engine (wallpaper32.exe)",
        "descripcion": "Ruta al ejecutable de Wallpaper Engine para cambiar fondos con comandos de voz.",
        "tipo": "ruta",
        "url_ayuda": "https://store.steampowered.com/app/431960/Wallpaper_Engine/",
        "obligatoria": False,
    },
    {
        "env_var": "NTFY_TOPIC",
        "etiqueta": "ntfy.sh Topic (notificaciones)",
        "descripcion": "Nombre del topic de ntfy.sh para recibir notificaciones en el móvil. Tiene valor por defecto.",
        "tipo": "texto",
        "url_ayuda": "https://ntfy.sh/",
        "obligatoria": False,
    },
    {
        "env_var": "PIPER_VOICE_MODEL",
        "etiqueta": "Modelo de voz Piper (TTS local)",
        "descripcion": "Nombre del archivo .onnx del modelo de voz Piper. Por defecto: es_AR-daniela-high.onnx",
        "tipo": "ruta",
        "url_ayuda": "https://github.com/rhasspy/piper",
        "obligatoria": False,
    },
]


# ══════════════════════════════════════════════════════════════════════════════
# LECTURA / ESCRITURA DEL .env
# ══════════════════════════════════════════════════════════════════════════════

def leer_env_existente() -> dict:
    """
    Parsea el archivo .env de la raiz del proyecto y devuelve un diccionario
    {VARIABLE: valor}. Ignora comentarios (#) y lineas vacias.
    Si el archivo no existe, devuelve un diccionario vacio.
    NUNCA loggea los valores leidos.
    """
    resultado = {}
    if not _ENV_PATH.exists():
        return resultado
    with open(_ENV_PATH, "r", encoding="utf-8") as f:
        for linea in f:
            linea = linea.rstrip("\n")
            if not linea or linea.startswith("#"):
                continue
            if "=" in linea:
                clave, _, valor = linea.partition("=")
                resultado[clave.strip()] = valor.strip()
    return resultado


def guardar_env(valores: dict) -> None:
    """
    Escribe/actualiza el archivo .env combinando los valores existentes con los
    nuevos proporcionados. Nunca elimina variables que ya existan en el archivo
    aunque no esten en KEYS_REGISTRY (preserva configuracion manual extra).
    Recarga las variables en el proceso actual tras guardar.
    NUNCA loggea valores de keys.

    Args:
        valores: dict {VARIABLE: nuevo_valor} con las keys a actualizar/agregar.
    """
    existentes = leer_env_existente()
    existentes.update(valores)

    vars_registry = [
        k["env_var"] for k in KEYS_REGISTRY
        if k["tipo"] != "archivo"
    ]

    lineas = ["# Generado por el Asistente de Configuracion de Jarvis\n"]
    escritas: set = set()

    for var in vars_registry:
        if var in existentes:
            lineas.append(f"{var}={existentes[var]}\n")
            escritas.add(var)

    extras = {k: v for k, v in existentes.items() if k not in escritas}
    if extras:
        lineas.append("\n# Variables adicionales (no gestionadas por el wizard)\n")
        for var, val in extras.items():
            lineas.append(f"{var}={val}\n")

    with open(_ENV_PATH, "w", encoding="utf-8") as f:
        f.writelines(lineas)

    try:
        from dotenv import load_dotenv as _load
        _load(dotenv_path=str(_ENV_PATH), override=True)
    except ImportError:
        for k, v in existentes.items():
            os.environ[k] = v


def _credentials_json_existe() -> bool:
    """Comprueba si credentials.json (o su variante con doble extension) existe en la raiz."""
    return (
        (_BASE_DIR / "credentials.json").exists()
        or (_BASE_DIR / "credentials.json.json").exists()
    )


# ══════════════════════════════════════════════════════════════════════════════
# DETECCION DE KEYS FALTANTES
# ══════════════════════════════════════════════════════════════════════════════

def key_llm_obligatoria():
    """
    Determina cual API key del LLM es obligatoria en funcion de MODELO_IA.

    Logica:
      - 'gemini-*'          -> GEMINI_API_KEY
      - cualquier 'x/y' (formato OpenRouter):
            -> OPENROUTER_API_KEY, SALVO que GROQ_API_KEY ya exista como fallback
      - cualquier otra cosa -> GROQ_API_KEY (Groq directo)

    Devuelve el nombre de la variable obligatoria (str), o None si hay fallback disponible.
    """
    modelo = os.environ.get("MODELO_IA", "")
    if not modelo:
        try:
            import importlib
            j = importlib.import_module("jarvis")
            modelo = getattr(j, "MODELO_IA", "")
        except Exception:
            modelo = ""

    if not modelo:
        return "GROQ_API_KEY"

    if modelo.startswith("gemini-"):
        return "GEMINI_API_KEY"

    if "/" in modelo:
        env = leer_env_existente()
        groq_disponible = bool(env.get("GROQ_API_KEY", "").strip())
        if groq_disponible:
            return None
        return "OPENROUTER_API_KEY"

    return "GROQ_API_KEY"


def faltan_keys_obligatorias() -> list:
    """
    Compara las keys obligatorias (estaticas + LLM dinamica) contra el .env actual.
    Devuelve la lista de entradas de KEYS_REGISTRY que faltan o estan vacias.
    """
    env = leer_env_existente()
    faltantes = []

    for entrada in KEYS_REGISTRY:
        if not entrada.get("obligatoria", False):
            continue
        if entrada["tipo"] == "archivo":
            continue
        var = entrada["env_var"]
        if not env.get(var, "").strip():
            faltantes.append(entrada)

    var_llm = key_llm_obligatoria()
    if var_llm:
        if not env.get(var_llm, "").strip():
            if not any(e["env_var"] == var_llm for e in faltantes):
                entrada_llm = next(
                    (e for e in KEYS_REGISTRY if e["env_var"] == var_llm), None
                )
                if entrada_llm:
                    faltantes.append(entrada_llm)

    return faltantes


# ══════════════════════════════════════════════════════════════════════════════
# VENTANA DE CONFIGURACION (HUD JARVIS)
# ══════════════════════════════════════════════════════════════════════════════

_C = {
    "bg":          "#070714",
    "bg_frame":    "#0d0d2b",
    "bg_entry":    "#0a0a20",
    "fg":          "#c8d8ff",
    "fg_dim":      "#5a6a99",
    "accent":      "#00e5ff",
    "accent2":     "#7b61ff",
    "warn":        "#ff4757",
    "ok":          "#2ed573",
    "border":      "#1a1a4a",
    "btn_bg":      "#141438",
    "btn_hover":   "#1e1e55",
    "btn_save":    "#003d52",
    "btn_save_h":  "#005f7f",
    "link":        "#00b4d8",
}
_FONT_TITLE  = ("Consolas", 15, "bold")
_FONT_HEADER = ("Consolas", 10, "bold")
_FONT_BODY   = ("Consolas",  9)
_FONT_SMALL  = ("Consolas",  8)
_FONT_BTN    = ("Consolas",  9, "bold")


def abrir_wizard(modo: str = "editar", parent=None) -> None:
    """
    Abre la ventana de configuracion de API Keys de Jarvis (bloqueante).

    Args:
        modo:   'inicial' -- solo muestra las keys que faltan, con mensaje de bienvenida.
                'editar'  -- muestra todas las keys, precargadas (enmascaradas).
        parent: Ventana tkinter padre. Si es None, se intenta obtener 'root' del
                modulo jarvis o se crea una Tk temporal.
    """
    _own_root = False
    if parent is None:
        try:
            import importlib
            j = importlib.import_module("jarvis")
            parent = getattr(j, "root", None)
        except Exception:
            parent = None

    if parent is None:
        parent = tk.Tk()
        parent.withdraw()
        _own_root = True

    env_actual = leer_env_existente()
    var_llm_obligatoria = key_llm_obligatoria()

    if modo == "inicial":
        faltantes_vars = {e["env_var"] for e in faltan_keys_obligatorias()}
        entradas_mostrar = [
            e for e in KEYS_REGISTRY
            if e["env_var"] in faltantes_vars
            or e["env_var"] == var_llm_obligatoria
        ]
        if not entradas_mostrar:
            if _own_root:
                parent.destroy()
            return
    else:
        entradas_mostrar = KEYS_REGISTRY

    # ── Crear Toplevel ─────────────────────────────────────────────────────
    top = tk.Toplevel(parent)
    top.title("  Configuracion de Jarvis - API Keys")
    top.configure(bg=_C["bg"])
    top.resizable(False, False)
    top.grab_set()

    W, H = 800, 640
    sw = top.winfo_screenwidth()
    sh = top.winfo_screenheight()
    top.geometry(f"{W}x{H}+{(sw - W) // 2}+{(sh - H) // 2}")

    _vars: dict = {}
    _errores: dict = {}
    _archivos: dict = {}
    _visible: dict = {}
    _entries: dict = {}

    # ── Encabezado ─────────────────────────────────────────────────────────
    hdr = tk.Frame(top, bg=_C["bg"], pady=14)
    hdr.pack(fill="x", padx=22)

    tk.Label(
        hdr, text="SISTEMA JARVIS  |  CONFIGURACION DE CREDENCIALES",
        font=_FONT_TITLE, fg=_C["accent"], bg=_C["bg"]
    ).pack(anchor="w")

    tk.Frame(top, bg=_C["accent"], height=1).pack(fill="x", padx=22, pady=(0, 8))

    if modo == "inicial":
        msg_frame = tk.Frame(top, bg=_C["bg_frame"], padx=14, pady=10)
        msg_frame.pack(fill="x", padx=22, pady=(0, 10))
        msg_txt = (
            "Antes de empezar, Jarvis necesita algunas credenciales para funcionar.\n"
            "Completa los campos marcados con (!) obligatorios para continuar.\n"
            "El resto es opcional — puedes configurarlos luego con: 'configura tus apis'."
        )
        tk.Label(
            msg_frame, text=msg_txt, font=_FONT_BODY,
            fg=_C["fg"], bg=_C["bg_frame"], justify="left", wraplength=740
        ).pack(anchor="w")
    else:
        msg_frame = tk.Frame(top, bg=_C["bg_frame"], padx=14, pady=8)
        msg_frame.pack(fill="x", padx=22, pady=(0, 10))
        tk.Label(
            msg_frame,
            text="Revisa o actualiza tus credenciales. Los campos estan enmascarados — usa el boton ojo para ver.",
            font=_FONT_BODY, fg=_C["fg_dim"], bg=_C["bg_frame"], wraplength=740, justify="left"
        ).pack(anchor="w")

    # ── Area scrollable ────────────────────────────────────────────────────
    scroll_outer = tk.Frame(top, bg=_C["bg"])
    scroll_outer.pack(fill="both", expand=True, padx=22, pady=(0, 6))

    canvas = tk.Canvas(scroll_outer, bg=_C["bg"], highlightthickness=0)
    scrollbar = ttk.Scrollbar(scroll_outer, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)

    inner = tk.Frame(canvas, bg=_C["bg"])
    inner_id = canvas.create_window((0, 0), window=inner, anchor="nw")

    def _on_frame_configure(event):
        canvas.configure(scrollregion=canvas.bbox("all"))

    def _on_canvas_configure(event):
        canvas.itemconfig(inner_id, width=event.width)

    inner.bind("<Configure>", _on_frame_configure)
    canvas.bind("<Configure>", _on_canvas_configure)

    def _on_mousewheel(event):
        canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    top.bind("<MouseWheel>", _on_mousewheel)

    # ── Helper: hover ─────────────────────────────────────────────────────
    def _hover(w, cn, ch):
        w.bind("<Enter>", lambda e: w.configure(bg=ch))
        w.bind("<Leave>", lambda e: w.configure(bg=cn))

    # ── Renderizar cada entrada ────────────────────────────────────────────
    for entrada in entradas_mostrar:
        var_name = entrada["env_var"]
        tipo     = entrada["tipo"]
        es_oblig = (
            entrada.get("obligatoria", False)
            or var_name == var_llm_obligatoria
        )

        card = tk.Frame(
            inner, bg=_C["bg_frame"],
            highlightbackground=_C["border"], highlightthickness=1,
            padx=12, pady=10
        )
        card.pack(fill="x", padx=4, pady=4)

        # Fila encabezado de la tarjeta
        row1 = tk.Frame(card, bg=_C["bg_frame"])
        row1.pack(fill="x")

        badge = "(!) " if es_oblig else ""
        color_lbl = _C["warn"] if es_oblig else _C["accent"]
        tk.Label(
            row1, text=badge + entrada["etiqueta"],
            font=_FONT_HEADER, fg=color_lbl, bg=_C["bg_frame"]
        ).pack(side="left")

        url = entrada.get("url_ayuda", "")
        if url:
            link = tk.Label(
                row1, text="-> Donde obtenerla?", font=_FONT_SMALL,
                fg=_C["link"], bg=_C["bg_frame"], cursor="hand2"
            )
            link.pack(side="right")
            link.bind("<Button-1>", lambda e, u=url: webbrowser.open(u))

        # Descripcion
        tk.Label(
            card, text=entrada["descripcion"], font=_FONT_SMALL,
            fg=_C["fg_dim"], bg=_C["bg_frame"], justify="left", wraplength=700
        ).pack(anchor="w", pady=(2, 6))

        # Campo de entrada
        row3 = tk.Frame(card, bg=_C["bg_frame"])
        row3.pack(fill="x")

        if tipo == "archivo":
            ruta_actual = ""
            destino_esperado = entrada.get("ruta_destino", "")
            if destino_esperado and Path(destino_esperado).exists():
                ruta_actual = destino_esperado
            elif (_BASE_DIR / "credentials.json.json").exists():
                ruta_actual = str(_BASE_DIR / "credentials.json.json")
            _archivos[var_name] = ruta_actual

            lbl_ruta = tk.Label(
                row3,
                text=ruta_actual if ruta_actual else "(ningun archivo seleccionado)",
                font=_FONT_SMALL,
                fg=_C["ok"] if ruta_actual else _C["fg_dim"],
                bg=_C["bg_frame"], anchor="w", wraplength=600,
            )
            lbl_ruta.pack(side="left", fill="x", expand=True)

            def _examinar(v=var_name, lbl=lbl_ruta):
                archivo = filedialog.askopenfilename(
                    parent=top,
                    title="Seleccionar credentials.json",
                    filetypes=[("JSON files", "*.json"), ("Todos", "*.*")],
                )
                if archivo:
                    _archivos[v] = archivo
                    lbl.configure(text=archivo, fg=_C["ok"])

            btn_ex = tk.Button(
                row3, text="Examinar...", font=_FONT_BTN,
                fg=_C["fg"], bg=_C["btn_bg"],
                activebackground=_C["btn_hover"], activeforeground=_C["accent"],
                relief="flat", bd=0, padx=10, pady=4, cursor="hand2",
                command=_examinar
            )
            btn_ex.pack(side="right", padx=(8, 0))
            _hover(btn_ex, _C["btn_bg"], _C["btn_hover"])

        elif tipo in ("texto", "ruta"):
            es_secreto = (tipo == "texto")
            _visible[var_name] = not es_secreto
            valor_actual = env_actual.get(var_name, "")

            sv = tk.StringVar(value=valor_actual)
            _vars[var_name] = sv

            entry_frame = tk.Frame(
                row3, bg=_C["bg_entry"],
                highlightbackground=_C["border"], highlightthickness=1
            )
            entry_frame.pack(side="left", fill="x", expand=True)

            show_char = "*" if (es_secreto and not _visible[var_name]) else ""
            entry = tk.Entry(
                entry_frame, textvariable=sv, show=show_char,
                font=_FONT_BODY, fg=_C["fg"], bg=_C["bg_entry"],
                insertbackground=_C["accent"],
                relief="flat", bd=6,
            )
            entry.pack(fill="x", expand=True)
            _entries[var_name] = entry

            if es_secreto:
                # Closure correcto con variables por defecto
                def _make_toggle(v, e):
                    def _toggle():
                        _visible[v] = not _visible[v]
                        e.configure(show="" if _visible[v] else "*")
                        btn_ojo_ref.configure(text="[ocultar]" if _visible[v] else "[ver]")
                    return _toggle

                btn_ojo_ref = tk.Button(
                    row3, text="[ver]", font=_FONT_BTN,
                    fg=_C["fg_dim"], bg=_C["btn_bg"],
                    activebackground=_C["btn_hover"], activeforeground=_C["accent"],
                    relief="flat", bd=0, padx=8, pady=2, cursor="hand2",
                )
                btn_ojo_ref.configure(command=_make_toggle(var_name, entry))
                btn_ojo_ref.pack(side="right", padx=(6, 0))
                _hover(btn_ojo_ref, _C["btn_bg"], _C["btn_hover"])

        # Label de error inline
        lbl_err = tk.Label(
            card, text="", font=_FONT_SMALL,
            fg=_C["warn"], bg=_C["bg_frame"], anchor="w"
        )
        lbl_err.pack(anchor="w")
        _errores[var_name] = lbl_err

    # ── Barra inferior ─────────────────────────────────────────────────────
    tk.Frame(top, bg=_C["border"], height=1).pack(fill="x", padx=22, pady=(4, 0))

    footer = tk.Frame(top, bg=_C["bg"], pady=12)
    footer.pack(fill="x", padx=22)

    lbl_estado = tk.Label(footer, text="", font=_FONT_SMALL, fg=_C["fg_dim"], bg=_C["bg"])
    lbl_estado.pack(side="left")

    def _limpiar_errores():
        for lbl in _errores.values():
            lbl.configure(text="")

    def _guardar():
        """Valida todos los campos, copia archivos si aplica, y escribe el .env."""
        _limpiar_errores()
        hay_errores = False
        nuevos_valores: dict = {}

        for entrada in entradas_mostrar:
            v    = entrada["env_var"]
            tipo = entrada["tipo"]
            es_oblig = (
                entrada.get("obligatoria", False)
                or v == var_llm_obligatoria
            )

            if tipo in ("texto", "ruta"):
                valor = _vars.get(v, tk.StringVar()).get().strip()
                if es_oblig and not valor:
                    _errores[v].configure(
                        text=f"  REQUERIDO: {entrada['etiqueta']} no puede estar vacio."
                    )
                    hay_errores = True
                    continue
                if valor:
                    nuevos_valores[v] = valor

            elif tipo == "archivo":
                ruta_sel = _archivos.get(v, "")
                destino  = entrada.get("ruta_destino", "")
                if ruta_sel and destino and ruta_sel != destino:
                    try:
                        shutil.copy2(ruta_sel, destino)
                    except Exception as ex:
                        _errores[v].configure(
                            text=f"  Error al copiar archivo: {ex}"
                        )
                        hay_errores = True

        if hay_errores:
            lbl_estado.configure(
                text="Corrige los campos marcados antes de continuar.",
                fg=_C["warn"]
            )
            return

        guardar_env(nuevos_valores)
        lbl_estado.configure(text="Guardado correctamente.", fg=_C["ok"])
        top.update_idletasks()
        top.after(700, top.destroy)

    btn_guardar = tk.Button(
        footer, text="Guardar y continuar",
        font=_FONT_BTN, fg=_C["accent"], bg=_C["btn_save"],
        activebackground=_C["btn_save_h"], activeforeground=_C["accent"],
        relief="flat", bd=0, padx=18, pady=7, cursor="hand2",
        command=_guardar
    )
    btn_guardar.pack(side="right", padx=(8, 0))
    _hover(btn_guardar, _C["btn_save"], _C["btn_save_h"])

    btn_cancelar = tk.Button(
        footer, text="Cancelar",
        font=_FONT_BTN, fg=_C["fg_dim"], bg=_C["btn_bg"],
        activebackground=_C["btn_hover"], activeforeground=_C["fg"],
        relief="flat", bd=0, padx=12, pady=7, cursor="hand2",
        command=top.destroy
    )
    btn_cancelar.pack(side="right")
    _hover(btn_cancelar, _C["btn_bg"], _C["btn_hover"])

    # Bloquear hasta que se cierre
    parent.wait_window(top)

    try:
        top.unbind("<MouseWheel>")
    except Exception:
        pass

    if _own_root:
        try:
            parent.destroy()
        except Exception:
            pass
