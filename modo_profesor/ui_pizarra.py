"""
ui_pizarra.py — Ventana tkinter "Pizarra del Profesor" del Modo Profesor de Jarvis.

Estética HUD sci-fi consistente con el resto de la UI de Jarvis.
Toda actualización de widgets desde hilos secundarios pasa por .after(0, ...).
"""
import re
import threading
import tkinter as tk
from tkinter import scrolledtext

from .sesion import ProfesorSesion, nueva_sesion, agregar_mensaje, cargar_ultima_sesion
from .llm_profesor import pedir_explicacion

# ─── TTS bridge (inyección de dependencias desde jarvis.py) ──────────────────
# jarvis.py llama a configurar_tts() una sola vez al arrancar.
_speak_queue = None


def configurar_tts(speak_queue) -> None:
    """Almacena la referencia a speak_queue de jarvis para usarla en _tts_profesor."""
    global _speak_queue
    _speak_queue = speak_queue

# ─── Paleta de colores (consistente con Jarvis HUD) ──────────────────────────
_C = {
    "bg":        "#0a0a0a",
    "panel":     "#0d1520",
    "cyan":      "#00e5ff",
    "azul":      "#0055ff",
    "azul_osc":  "#001a3a",
    "borde":     "#003366",
    "texto":     "#c0e8ff",
    "texto_dim": "#5a8aaa",
    "btn":       "#003355",
    "btn_hov":   "#004477",
    "btn_act":   "#005588",
    "verde":     "#00ff99",
    "naranja":   "#ffaa00",
    "rojo":      "#ff4444",
    "gris":      "#1a2a3a",
}
_FUENTE_TITULO  = ("Consolas", 13, "bold")
_FUENTE_SUB     = ("Consolas", 10, "bold")
_FUENTE_NORMAL  = ("Consolas", 10)
_FUENTE_BTN     = ("Consolas", 9, "bold")
_FUENTE_SMALL   = ("Consolas", 8)
_FUENTE_PIZARRA = ("Consolas", 10)

# ─── Referencia global para prevenir ventanas duplicadas ─────────────────────
_ventana_activa: dict = {"ref": None}


# ─── Renderizado de markdown básico en Text widget ───────────────────────────

def _configurar_tags_texto(widget: tk.Text) -> None:
    """Define los tags de formato del widget Text de la pizarra."""
    widget.tag_configure("h1",    foreground=_C["cyan"],  font=("Consolas", 13, "bold"))
    widget.tag_configure("h2",    foreground=_C["cyan"],  font=("Consolas", 11, "bold"))
    widget.tag_configure("h3",    foreground=_C["texto"], font=("Consolas", 10, "bold"))
    widget.tag_configure("bold",  font=("Consolas", 10, "bold"))
    widget.tag_configure("italic",font=("Consolas", 10, "italic"))
    widget.tag_configure("code",  foreground=_C["verde"], font=("Courier New", 9), background="#0a1a0a")
    widget.tag_configure("bullet",foreground=_C["naranja"], lmargin1=20, lmargin2=30)
    widget.tag_configure("def",   foreground="#ffffff",   font=("Consolas", 10, "bold"))
    widget.tag_configure("normal",foreground=_C["texto"])
    widget.tag_configure("sep",   foreground=_C["borde"])
    widget.tag_configure("meta",  foreground=_C["texto_dim"], font=("Consolas", 8))
    widget.tag_configure("error", foreground=_C["rojo"])


def _insertar_markdown(widget: tk.Text, texto: str, estado_original: str = "disabled") -> None:
    """Renderiza markdown básico en el widget Text usando tags.
    Soporta: #/##/### encabezados, **negrita**, *italic*, `code`, - listas.
    """
    widget.configure(state="normal")

    lineas = texto.split("\n")
    for linea in lineas:
        # Encabezados
        if linea.startswith("### "):
            widget.insert("end", linea[4:] + "\n", "h3")
            continue
        if linea.startswith("## "):
            widget.insert("end", linea[3:] + "\n", "h2")
            continue
        if linea.startswith("# "):
            widget.insert("end", linea[2:] + "\n", "h1")
            continue

        # Bullet points
        if re.match(r"^[\-\*]\s+", linea):
            widget.insert("end", "  • " + linea[2:].strip() + "\n", "bullet")
            continue

        # Línea normal: parsear inline formatting
        _insertar_linea_inline(widget, linea + "\n")

    widget.configure(state=estado_original)


def _insertar_linea_inline(widget: tk.Text, linea: str) -> None:
    """Parsea una línea con **bold**, *italic* y `code` y la inserta con tags."""
    # Patron: `code` → **bold** → *italic* → resto normal
    patron = re.compile(r"(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)")
    partes = patron.split(linea)

    for parte in partes:
        if parte.startswith("`") and parte.endswith("`"):
            widget.insert("end", parte[1:-1], "code")
        elif parte.startswith("**") and parte.endswith("**"):
            widget.insert("end", parte[2:-2], "bold")
        elif parte.startswith("*") and parte.endswith("*"):
            widget.insert("end", parte[1:-1], "italic")
        else:
            widget.insert("end", parte, "normal")


# ─── Función pública principal ────────────────────────────────────────────────

def abrir_modo_profesor(tema: str, nivel: str) -> None:
    """Abre la ventana Pizarra del Profesor.

    Si ya hay una ventana abierta, la trae al frente.
    Detecta si el usuario quiere continuar la última sesión o empezar una nueva.

    Args:
        tema: Tema a explicar (extraído del comando de voz).
        nivel: Nivel de explicación deseado (texto libre).
    """
    # Si ya está abierta, traer al frente
    if _ventana_activa["ref"] and _ventana_activa["ref"].winfo_exists():
        _ventana_activa["ref"].lift()
        _ventana_activa["ref"].focus_force()
        return

    # Detectar si el usuario quiere continuar la sesión anterior
    frases_continuar = [
        "continúa", "continua", "sigue", "lo de ayer", "lo que estábamos",
        "lo que estabamos", "donde quedamos", "seguimos"
    ]
    es_continuacion = any(f in tema.lower() for f in frases_continuar)

    if es_continuacion:
        sesion = cargar_ultima_sesion()
        if sesion:
            _crear_ventana(sesion, es_nueva=False)
            return
        # No hay sesión anterior, crear nueva igualmente
        tema = tema  # usar el texto completo como tema

    sesion = nueva_sesion(tema, nivel)
    _crear_ventana(sesion, es_nueva=True, pregunta_inicial=tema)


# ─── Creación de la ventana ───────────────────────────────────────────────────

def _crear_ventana(sesion: ProfesorSesion, es_nueva: bool, pregunta_inicial: str = "") -> None:
    """Construye y muestra la ventana tkinter del Modo Profesor."""
    win = tk.Toplevel()
    win.title("JARVIS — MODO PROFESOR")
    win.geometry("980x680")
    win.configure(bg=_C["bg"])
    win.resizable(True, True)
    win.minsize(780, 520)
    _ventana_activa["ref"] = win

    # ── Estado interno de la ventana ─────────────────────────────────────────
    estado = {
        "sesion": sesion,
        "procesando": False,
        "subtemas_actuales": [],   # lista de dicts {id, titulo, resumen}
        "pendiente": None,         # resultado LLM pendiente de procesar en el hilo principal
    }

    # ── Header ───────────────────────────────────────────────────────────────
    frame_header = tk.Frame(win, bg=_C["bg"])
    frame_header.pack(fill=tk.X, padx=15, pady=(12, 0))

    tk.Label(
        frame_header,
        text="▌ JARVIS — MODO PROFESOR",
        font=_FUENTE_TITULO,
        bg=_C["bg"],
        fg=_C["cyan"],
        anchor="w",
    ).pack(side=tk.LEFT)

    lbl_estado = tk.Label(
        frame_header,
        text="● LISTO",
        font=_FUENTE_SMALL,
        bg=_C["bg"],
        fg=_C["verde"],
    )
    lbl_estado.pack(side=tk.RIGHT)

    btn_cerrar = tk.Button(
        frame_header,
        text="  ✕  ",
        font=_FUENTE_BTN,
        bg=_C["rojo"],
        fg="#ffffff",
        relief="flat",
        cursor="hand2",
        command=win.destroy,
    )
    btn_cerrar.pack(side=tk.RIGHT, padx=(0, 8))

    # Sub-header: tema y nivel
    frame_meta = tk.Frame(win, bg=_C["bg"])
    frame_meta.pack(fill=tk.X, padx=15, pady=(2, 0))

    lbl_tema = tk.Label(
        frame_meta,
        text=f"Tema: {sesion.tema_principal[:60]}{'…' if len(sesion.tema_principal) > 60 else ''}",
        font=_FUENTE_SMALL,
        bg=_C["bg"],
        fg=_C["texto_dim"],
        anchor="w",
    )
    lbl_tema.pack(side=tk.LEFT)

    lbl_nivel = tk.Label(
        frame_meta,
        text=f"Nivel: {sesion.nivel}",
        font=_FUENTE_SMALL,
        bg=_C["bg"],
        fg=_C["naranja"],
        anchor="e",
    )
    lbl_nivel.pack(side=tk.RIGHT)

    # Línea separadora
    tk.Frame(win, bg=_C["borde"], height=1).pack(fill=tk.X, padx=15, pady=(6, 0))

    # ── Pizarra (área scrollable) ─────────────────────────────────────────────
    frame_pizarra_outer = tk.Frame(win, bg=_C["bg"])
    frame_pizarra_outer.pack(fill=tk.BOTH, expand=True, padx=15, pady=(8, 0))

    tk.Label(
        frame_pizarra_outer,
        text="PIZARRA",
        font=_FUENTE_SMALL,
        bg=_C["bg"],
        fg=_C["texto_dim"],
        anchor="w",
    ).pack(anchor="w")

    txt_pizarra = tk.Text(
        frame_pizarra_outer,
        bg=_C["panel"],
        fg=_C["texto"],
        font=_FUENTE_PIZARRA,
        relief="flat",
        bd=0,
        wrap=tk.WORD,
        cursor="arrow",
        state="disabled",
        selectbackground=_C["azul_osc"],
        padx=12,
        pady=8,
    )
    txt_pizarra.pack(fill=tk.BOTH, expand=True)
    _configurar_tags_texto(txt_pizarra)

    # Scrollbar para la pizarra
    scroll_pizarra = tk.Scrollbar(frame_pizarra_outer, command=txt_pizarra.yview, bg=_C["gris"])
    txt_pizarra.configure(yscrollcommand=scroll_pizarra.set)
    # Reempaquetar con scrollbar (el Text ya se empaquetó sin expand en lateral)
    txt_pizarra.pack_forget()
    scroll_pizarra.pack(side=tk.RIGHT, fill=tk.Y)
    txt_pizarra.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    # ── Separador ────────────────────────────────────────────────────────────
    tk.Frame(win, bg=_C["borde"], height=1).pack(fill=tk.X, padx=15, pady=(6, 0))

    # ── Zona de subtemas (tarjetas) ───────────────────────────────────────────
    frame_subtemas_outer = tk.Frame(win, bg=_C["bg"])
    frame_subtemas_outer.pack(fill=tk.X, padx=15, pady=(4, 0))

    tk.Label(
        frame_subtemas_outer,
        text="SUBTEMAS",
        font=_FUENTE_SMALL,
        bg=_C["bg"],
        fg=_C["texto_dim"],
        anchor="w",
    ).pack(anchor="w")

    # Canvas + scrollbar horizontal para las tarjetas
    canvas_subtemas = tk.Canvas(
        frame_subtemas_outer,
        bg=_C["bg"],
        height=72,
        highlightthickness=0,
    )
    canvas_subtemas.pack(fill=tk.X)

    frame_tarjetas = tk.Frame(canvas_subtemas, bg=_C["bg"])
    canvas_subtemas.create_window((0, 0), window=frame_tarjetas, anchor="nw")

    # ── Separador ────────────────────────────────────────────────────────────
    tk.Frame(win, bg=_C["borde"], height=1).pack(fill=tk.X, padx=15, pady=(4, 0))

    # ── Input de texto ────────────────────────────────────────────────────────
    frame_input = tk.Frame(win, bg=_C["bg"])
    frame_input.pack(fill=tk.X, padx=15, pady=(6, 10))

    entry_input = tk.Entry(
        frame_input,
        bg=_C["azul_osc"],
        fg=_C["texto"],
        insertbackground=_C["cyan"],
        font=_FUENTE_NORMAL,
        relief="flat",
        bd=0,
    )
    entry_input.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6, padx=(0, 8))

    btn_enviar = tk.Button(
        frame_input,
        text="ENVIAR",
        font=_FUENTE_BTN,
        bg=_C["btn"],
        fg=_C["cyan"],
        relief="flat",
        cursor="hand2",
        padx=12,
    )
    btn_enviar.pack(side=tk.RIGHT)

    # ─── Funciones internas ───────────────────────────────────────────────────

    def _set_procesando(valor: bool) -> None:
        """Actualiza el indicador de estado y bloquea/desbloquea el input."""
        estado["procesando"] = valor
        if valor:
            lbl_estado.configure(text="● PENSANDO…", fg=_C["naranja"])
            btn_enviar.configure(state="disabled")
        else:
            lbl_estado.configure(text="● LISTO", fg=_C["verde"])
            btn_enviar.configure(state="normal")

    def _agregar_bloque_pizarra(resultado: dict, encabezado: str) -> None:
        """Agrega un nuevo bloque de contenido a la pizarra (sin borrar el anterior).
        SIEMPRE se llama desde el hilo principal vía .after(0, ...).
        """
        txt_pizarra.configure(state="normal")

        # Separador entre bloques
        if txt_pizarra.get("1.0", "end").strip():
            txt_pizarra.insert("end", "\n" + "─" * 60 + "\n", "sep")

        # Encabezado del bloque
        txt_pizarra.insert("end", f"▌ {encabezado.upper()}\n", "h2")

        # Definición (en negrita como resumen)
        definicion = resultado.get("definicion", "")
        if definicion:
            txt_pizarra.insert("end", "\n")
            txt_pizarra.insert("end", definicion + "\n", "def")
            txt_pizarra.insert("end", "\n")

        # Contenido extendido en markdown
        contenido = resultado.get("contenido_pizarra", "")
        if contenido:
            _insertar_markdown(txt_pizarra, contenido, estado_original="normal")

        txt_pizarra.insert("end", "\n")
        txt_pizarra.configure(state="disabled")
        txt_pizarra.see("end")  # scroll al final

    def _renderizar_tarjetas(subtemas: list) -> None:
        """Re-renderiza las tarjetas de subtemas.
        SIEMPRE se llama desde el hilo principal vía .after(0, ...).
        """
        estado["subtemas_actuales"] = subtemas

        # Limpiar tarjetas anteriores
        for widget in frame_tarjetas.winfo_children():
            widget.destroy()

        for sub in subtemas:
            _crear_tarjeta(sub)

        # Actualizar el canvas para el scroll
        frame_tarjetas.update_idletasks()
        canvas_subtemas.configure(scrollregion=canvas_subtemas.bbox("all"))

    def _crear_tarjeta(sub: dict) -> None:
        """Crea una tarjeta de subtema clickeable."""
        frame_card = tk.Frame(
            frame_tarjetas,
            bg=_C["azul_osc"],
            relief="flat",
            padx=8,
            pady=4,
            cursor="hand2",
        )
        frame_card.pack(side=tk.LEFT, padx=(0, 6), pady=2)

        tk.Label(
            frame_card,
            text=sub.get("titulo", ""),
            font=_FUENTE_BTN,
            bg=_C["azul_osc"],
            fg=_C["cyan"],
            wraplength=160,
            justify="left",
        ).pack(anchor="w")

        resumen = sub.get("resumen", "")
        if resumen:
            tk.Label(
                frame_card,
                text=resumen[:80] + ("…" if len(resumen) > 80 else ""),
                font=_FUENTE_SMALL,
                bg=_C["azul_osc"],
                fg=_C["texto_dim"],
                wraplength=160,
                justify="left",
            ).pack(anchor="w")

        # Hover effect
        def _on_enter(e, f=frame_card):
            f.configure(bg=_C["btn_hov"])
            for w in f.winfo_children():
                try:
                    # pyrefly: ignore [unexpected-keyword]
                    w.configure(bg=_C["btn_hov"])
                except tk.TclError:
                    pass

        def _on_leave(e, f=frame_card):
            f.configure(bg=_C["azul_osc"])
            for w in f.winfo_children():
                try:
                    # pyrefly: ignore [unexpected-keyword]
                    w.configure(bg=_C["azul_osc"])
                except tk.TclError:
                    pass

        def _on_click(e, s=sub):
            _enviar_pregunta(s.get("titulo", ""), subtema_id=s.get("id"))

        frame_card.bind("<Enter>", _on_enter)
        frame_card.bind("<Leave>", _on_leave)
        frame_card.bind("<Button-1>", _on_click)
        for child in frame_card.winfo_children():
            child.bind("<Enter>", _on_enter)
            child.bind("<Leave>", _on_leave)
            child.bind("<Button-1>", _on_click)

    def _actualizar_ui_con_respuesta(resultado: dict, encabezado: str) -> None:
        """Actualiza todos los widgets de la UI con la respuesta del LLM.
        SIEMPRE se llama desde el hilo principal vía .after(0, ...).
        """
        _set_procesando(False)

        if resultado.get("error"):
            # Mostrar error en la pizarra
            txt_pizarra.configure(state="normal")
            txt_pizarra.insert("end", f"\n⚠ {resultado['definicion']}\n", "error")
            txt_pizarra.configure(state="disabled")
            txt_pizarra.see("end")
            return

        _agregar_bloque_pizarra(resultado, encabezado)
        subtemas = resultado.get("subtemas", [])
        if subtemas:
            _renderizar_tarjetas(subtemas)

    def _tts_profesor(texto: str) -> None:
        """Encola texto en el motor TTS de Jarvis desde el hilo PRINCIPAL.
        No toca chat_history global. Siempre llamar desde el main thread.
        """
        try:
            if _speak_queue is None:
                print("[Profesor TTS] speak_queue no configurada (llamar configurar_tts()).")
                return
            clean = re.sub(r"[*#_`~\[\]]", "", texto).strip()
            if clean:
                _speak_queue.put(clean)
        except Exception as e:
            print(f"[Profesor TTS] Error al encolar voz: {e}")

    def _on_profesor_respuesta(event=None) -> None:
        """Manejador del evento <<ProfesorRespuesta>> — siempre corre en el hilo principal.
        Lee el resultado pendiente, actualiza la UI y dispara el TTS diferido.
        """
        pendiente = estado.get("pendiente")
        if pendiente is None:
            return
        estado["pendiente"] = None

        resultado, encabezado, texto_tts = pendiente
        _actualizar_ui_con_respuesta(resultado, encabezado)

        # Diferir el TTS 50ms para que este handler termine de ejecutarse
        # antes de que speaker_thread llame root.after() desde su hilo.
        # Si se llama directamente, root.after() falla porque el main thread
        # aún está adentro de este event handler (no en el mainloop idle).
        if texto_tts:
            win.after(50, lambda t=texto_tts: _tts_profesor(t))

    # Vincular el evento thread-safe al widget de la ventana
    win.bind("<<ProfesorRespuesta>>", _on_profesor_respuesta)

    def _hilo_pedir_explicacion(pregunta: str, subtema_id: str | None, encabezado: str) -> None:
        """Hilo secundario: llama al LLM y guarda en historial.
        Usa event_generate (thread-safe) para devolver control al hilo principal,
        que se encarga de la UI y el TTS — evita race condition con Tcl.
        """
        sesion_actual = estado["sesion"]

        resultado = pedir_explicacion(sesion_actual, pregunta, subtema_id)

        # Persistir en historial de la sesión (NO en chat_history de Jarvis)
        agregar_mensaje(sesion_actual, "usuario", pregunta, subtema_id)
        agregar_mensaje(sesion_actual, "jarvis", resultado)

        # Preparar texto TTS (solo la definición)
        definicion = resultado.get("definicion", "")
        texto_tts = ""
        if definicion:
            texto_tts = definicion
            if resultado.get("hay_contenido_adicional"):
                texto_tts += " Lo demás te lo dejé en la pizarra."

        # Pasar datos al hilo principal via dict compartido + event_generate (thread-safe)
        estado["pendiente"] = (resultado, encabezado, texto_tts)
        try:
            win.event_generate("<<ProfesorRespuesta>>", when="tail")
        except tk.TclError:
            pass  # La ventana fue cerrada antes de que llegara la respuesta

    def _enviar_pregunta(pregunta: str, subtema_id: str | None = None) -> None:
        """Valida el input, actualiza estado y lanza el hilo del LLM."""
        if not pregunta.strip() or estado["procesando"]:
            return

        _set_procesando(True)

        encabezado = pregunta[:50] + ("…" if len(pregunta) > 50 else "")
        if subtema_id:
            encabezado = f"Subtema: {encabezado}"

        threading.Thread(
            target=_hilo_pedir_explicacion,
            args=(pregunta.strip(), subtema_id, encabezado),
            daemon=True,
        ).start()

    def _on_enviar_input() -> None:
        """Callback del botón Enviar / tecla Enter en el input."""
        texto = entry_input.get().strip()
        if not texto:
            return
        entry_input.delete(0, tk.END)
        _enviar_pregunta(texto)

    btn_enviar.configure(command=_on_enviar_input)
    entry_input.bind("<Return>", lambda e: _on_enviar_input())

    def _on_cerrar() -> None:
        """Limpieza al cerrar la ventana."""
        _ventana_activa["ref"] = None
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", _on_cerrar)
    btn_cerrar.configure(command=_on_cerrar)


    # ── Mensajes de bienvenida / recarga ─────────────────────────────────────

    if not es_nueva and sesion.historial:
        # Recargar historial de sesión anterior en la pizarra
        txt_pizarra.configure(state="normal")
        txt_pizarra.insert(
            "end",
            f"▌ Continuando sesión anterior: {sesion.tema_principal}\n\n",
            "meta",
        )
        for entrada in sesion.historial:
            if entrada.get("rol") == "jarvis":
                contenido = entrada.get("contenido", {})
                if isinstance(contenido, dict) and "definicion" in contenido:
                    encabezado_rec = entrada.get("subtema_id") or sesion.tema_principal
                    _agregar_bloque_pizarra(contenido, encabezado_rec)
        txt_pizarra.configure(state="disabled")
        txt_pizarra.see("end")
        # Restaurar tarjetas del último bloque
        ultimas_jarvis = [e for e in reversed(sesion.historial) if e.get("rol") == "jarvis"]
        if ultimas_jarvis:
            ultimo = ultimas_jarvis[0].get("contenido", {})
            if isinstance(ultimo, dict) and ultimo.get("subtemas"):
                _renderizar_tarjetas(ultimo["subtemas"])
        lbl_estado.configure(text="● LISTO", fg=_C["verde"])
    else:
        # Sesión nueva: arrancar con la primera explicación
        lbl_tema.configure(text=f"Tema: {sesion.tema_principal[:60]}")
        _set_procesando(True)
        threading.Thread(
            target=_hilo_pedir_explicacion,
            args=(sesion.tema_principal, None, sesion.tema_principal),
            daemon=True,
        ).start()
