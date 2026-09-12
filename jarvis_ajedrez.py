import tkinter as tk
import chess
from stockfish import Stockfish
import threading
import time
import random
import os

# Referencia a la función speak_and_wait de jarvis.py
speak_callback = None

def speak(text):
    if speak_callback:
        speak_callback(text)
    else:
        print(f"[Jarvis Ajedrez]: {text}")

STOCKFISH_PATH = "stockfish.exe"

class JarvisChess:
    def __init__(self, parent_root):
        self.disponible = False  # se pone True solo al final del __init__ exitoso
        if not os.path.exists(STOCKFISH_PATH):
            speak("No encuentro el motor de ajedrez señor, por favor instale Stockfish en la misma carpeta.")
            return

        self.top = tk.Toplevel(parent_root)
        self.top.title("JARVIS CHESS")
        self.top.geometry("600x680")
        self.top.configure(bg="#050a10")
        self.top.resizable(False, False)
        
        self.top.protocol("WM_DELETE_WINDOW", self.on_close)
        
        self.board = chess.Board()
        try:
            self.stockfish = Stockfish(STOCKFISH_PATH)
        except Exception as e:
            speak("Hubo un error al iniciar Stockfish. Asegúrese de que el ejecutable sea válido para su sistema operativo.")
            self.top.destroy()
            return
            
        self.dificultad = "medio"
        self.aplicar_dificultad()
        
        self.casilla_seleccionada = None
        self.movimientos_legales_actuales = []
        self.ultimo_movimiento_jarvis = None
        self.turno_usuario = True # Blancas
        
        self.piezas_capturadas_blancas = []
        self.piezas_capturadas_negras = []
        
        self.crear_ui()
        self.actualizar_tablero()
        try:
            import jarvis_identidad
            _trato_ajedrez = jarvis_identidad.obtener_trato_hablado()
        except Exception:
            _trato_ajedrez = "señor"
        speak(f"Abriendo el tablero, {_trato_ajedrez}. Que gane el mejor.")
        self.disponible = True  # init completado exitosamente

    def aplicar_dificultad(self):
        try:
            if self.dificultad == "facil":
                self.stockfish.set_skill_level(3)
                self.tiempo_pensar = 0.5
            elif self.dificultad == "dificil":
                self.stockfish.set_skill_level(20)
                self.tiempo_pensar = 2.0
            else: # medio
                self.stockfish.set_skill_level(10)
                self.tiempo_pensar = 1.0
        except:
            pass

    def crear_ui(self):
        # Frame superior para info
        info_frame = tk.Frame(self.top, bg="#050a10", height=40)
        info_frame.pack(fill=tk.X, padx=10, pady=5)
        
        self.lbl_estado = tk.Label(info_frame, text="SU TURNO, SEÑOR", font=("Consolas", 14, "bold"), bg="#050a10", fg="#00ff88")
        self.lbl_estado.pack(side=tk.LEFT)
        
        self.lbl_dif = tk.Label(info_frame, text=f"DIFICULTAD: {self.dificultad.upper()}", font=("Consolas", 10), bg="#050a10", fg="#00e5ff")
        self.lbl_dif.pack(side=tk.RIGHT)
        
        # Contenedor principal
        main_frame = tk.Frame(self.top, bg="#050a10")
        main_frame.pack(fill=tk.BOTH, expand=True, padx=10)
        
        # Canvas del tablero
        self.canvas_size = 400
        self.sq_size = self.canvas_size // 8
        self.canvas = tk.Canvas(main_frame, width=self.canvas_size, height=self.canvas_size, bg="#050a10", highlightthickness=0)
        self.canvas.pack(side=tk.LEFT, pady=10)
        self.canvas.bind("<Button-1>", self.on_click)
        
        # Panel lateral
        panel_lat = tk.Frame(main_frame, bg="#050a10", width=160)
        panel_lat.pack(side=tk.RIGHT, fill=tk.Y, padx=10, pady=10)
        
        tk.Label(panel_lat, text="HISTORIAL", font=("Consolas", 10, "bold"), bg="#050a10", fg="#aaeeff").pack()
        self.historial_list = tk.Listbox(panel_lat, bg="#0a1a2c", fg="#00e5ff", font=("Consolas", 9), height=15, highlightthickness=0, selectbackground="#1a3a5c")
        self.historial_list.pack(fill=tk.BOTH, expand=True, pady=5)
        
        tk.Button(panel_lat, text="NUEVA PARTIDA", bg="#1a3a5c", fg="#00e5ff", font=("Consolas", 9), relief=tk.FLAT, command=self.nueva_partida).pack(fill=tk.X, pady=2)
        tk.Button(panel_lat, text="RENDIRSE", bg="#4a1a1a", fg="#ff4444", font=("Consolas", 9), relief=tk.FLAT, command=self.rendirse).pack(fill=tk.X, pady=2)
        
        # Frame inferior para capturas
        cap_frame = tk.Frame(self.top, bg="#050a10", height=60)
        cap_frame.pack(fill=tk.X, padx=10, pady=5)
        
        self.lbl_cap_blancas = tk.Label(cap_frame, text="", font=("Consolas", 16), bg="#050a10", fg="#00e5ff")
        self.lbl_cap_blancas.pack(side=tk.LEFT)
        self.lbl_cap_negras = tk.Label(cap_frame, text="", font=("Consolas", 16), bg="#050a10", fg="#ff4444")
        self.lbl_cap_negras.pack(side=tk.RIGHT)

    def actualizar_tablero(self, flash_rojo=None):
        try:
            self.canvas.delete("all")
            
            colores = ["#1a3a5c", "#0a1a2c"]
            for fila in range(8):
                for col in range(8):
                    x1 = col * self.sq_size
                    y1 = fila * self.sq_size
                    x2 = x1 + self.sq_size
                    y2 = y1 + self.sq_size
                    
                    es_clara = (fila + col) % 2 == 0
                    color_casilla = colores[0] if es_clara else colores[1]
                    
                    sq_idx = chess.square(col, 7 - fila)
                    
                    if flash_rojo == sq_idx:
                        color_casilla = "#ff0000"
                    elif self.casilla_seleccionada == sq_idx:
                        color_casilla = "#00ff88"
                    elif self.ultimo_movimiento_jarvis and sq_idx in [self.ultimo_movimiento_jarvis.from_square, self.ultimo_movimiento_jarvis.to_square]:
                        color_casilla = "#ff9900"
                        
                    self.canvas.create_rectangle(x1, y1, x2, y2, fill=color_casilla, outline="")
                    
                    if col == 0:
                        self.canvas.create_text(x1+5, y1+5, text=str(8-fila), fill="#aaeeff", font=("Consolas", 8), anchor="nw")
                    if fila == 7:
                        self.canvas.create_text(x2-5, y2-5, text=chr(97+col), fill="#aaeeff", font=("Consolas", 8), anchor="se")
                    
                    pieza = self.board.piece_at(sq_idx)
                    if pieza:
                        uni = self.obtener_unicode(pieza)
                        color_pieza = "#00e5ff" if pieza.color == chess.WHITE else "#ff4444"
                        self.canvas.create_text(x1 + self.sq_size//2, y1 + self.sq_size//2, text=uni, font=("Consolas", 32), fill=color_pieza)
                        
                    if self.casilla_seleccionada is not None and sq_idx in self.movimientos_legales_actuales:
                        r = 4
                        self.canvas.create_oval(x1+self.sq_size//2-r, y1+self.sq_size//2-r, x1+self.sq_size//2+r, y1+self.sq_size//2+r, fill="#00ffcc", outline="")
        except Exception as e:
            print(f"[Ajedrez UI Error]: {e}")

    def obtener_unicode(self, pieza):
        mapa = {
            chess.WHITE: {chess.KING: "♔", chess.QUEEN: "♕", chess.ROOK: "♖", chess.BISHOP: "♗", chess.KNIGHT: "♘", chess.PAWN: "♙"},
            chess.BLACK: {chess.KING: "♚", chess.QUEEN: "♛", chess.ROOK: "♜", chess.BISHOP: "♝", chess.KNIGHT: "♞", chess.PAWN: "♟"}
        }
        return mapa[pieza.color][pieza.piece_type]

    def on_click(self, event):
        try:
            if not self.turno_usuario or self.board.is_game_over():
                return
                
            col = event.x // self.sq_size
            fila = event.y // self.sq_size
            
            if col > 7 or fila > 7: return
            
            sq_idx = chess.square(col, 7 - fila)
            pieza = self.board.piece_at(sq_idx)
            
            if pieza and pieza.color == chess.WHITE:
                self.casilla_seleccionada = sq_idx
                self.movimientos_legales_actuales = [m.to_square for m in self.board.legal_moves if m.from_square == sq_idx]
                self.actualizar_tablero()
            elif self.casilla_seleccionada is not None:
                move = chess.Move(self.casilla_seleccionada, sq_idx)
                
                # Promoción de peón
                pieza_origen = self.board.piece_at(self.casilla_seleccionada)
                if pieza_origen and pieza_origen.piece_type == chess.PAWN and chess.square_rank(sq_idx) == 7:
                    if chess.Move(self.casilla_seleccionada, sq_idx, promotion=chess.QUEEN) in self.board.legal_moves:
                        self.preguntar_promocion(self.casilla_seleccionada, sq_idx)
                        return
                    
                if move in self.board.legal_moves:
                    self.ejecutar_movimiento(move)
                else:
                    self.casilla_seleccionada = None
                    self.movimientos_legales_actuales = []
                    self.actualizar_tablero(flash_rojo=sq_idx)
                    self.top.after(300, self.actualizar_tablero)
        except Exception as e:
            print(f"[Ajedrez Click Error]: {e}")

    def preguntar_promocion(self, from_sq, to_sq):
        try:
            pop = tk.Toplevel(self.top)
            pop.title("Promoción")
            pop.geometry("200x50")
            pop.configure(bg="#050a10")
            pop.overrideredirect(True)
            
            x = self.top.winfo_x() + 200
            y = self.top.winfo_y() + 200
            pop.geometry(f"+{x}+{y}")
            
            def elegir(pieza_promo):
                pop.destroy()
                move = chess.Move(from_sq, to_sq, promotion=pieza_promo)
                if move in self.board.legal_moves:
                    self.ejecutar_movimiento(move)
                    
            tk.Button(pop, text="♕", font=("Consolas", 20), bg="#0a1a2c", fg="#00e5ff", command=lambda: elegir(chess.QUEEN)).pack(side=tk.LEFT, expand=True, fill=tk.BOTH)
            tk.Button(pop, text="♖", font=("Consolas", 20), bg="#0a1a2c", fg="#00e5ff", command=lambda: elegir(chess.ROOK)).pack(side=tk.LEFT, expand=True, fill=tk.BOTH)
            tk.Button(pop, text="♗", font=("Consolas", 20), bg="#0a1a2c", fg="#00e5ff", command=lambda: elegir(chess.BISHOP)).pack(side=tk.LEFT, expand=True, fill=tk.BOTH)
            tk.Button(pop, text="♘", font=("Consolas", 20), bg="#0a1a2c", fg="#00e5ff", command=lambda: elegir(chess.KNIGHT)).pack(side=tk.LEFT, expand=True, fill=tk.BOTH)
        except:
            pass

    def ejecutar_movimiento(self, move):
        try:
            pieza_capturada = self.board.piece_at(move.to_square)
            # En passant capture check
            if not pieza_capturada and self.board.is_en_passant(move):
                if self.board.turn == chess.WHITE:
                    pieza_capturada = chess.Piece(chess.PAWN, chess.BLACK)
                else:
                    pieza_capturada = chess.Piece(chess.PAWN, chess.WHITE)
                    
            if pieza_capturada:
                if pieza_capturada.color == chess.BLACK:
                    self.piezas_capturadas_blancas.append(self.obtener_unicode(pieza_capturada))
                else:
                    self.piezas_capturadas_negras.append(self.obtener_unicode(pieza_capturada))
                self.lbl_cap_blancas.configure(text="".join(self.piezas_capturadas_blancas))
                self.lbl_cap_negras.configure(text="".join(self.piezas_capturadas_negras))
                
            self.board.push(move)
            self.historial_list.insert(tk.END, move.uci())
            self.historial_list.see(tk.END)
            
            self.casilla_seleccionada = None
            self.movimientos_legales_actuales = []
            self.actualizar_tablero()

            # FIX3: anuncio de jaque en el hilo principal, después del push de Jarvis.
            # Si board.turn == WHITE tras el push, Jarvis (BLACK) acaba de mover.
            if self.board.turn == chess.WHITE and self.board.is_check() and not self.board.is_game_over():
                frases_jaque = ["Jaque, señor. Su rey está en peligro.", "Jaque. Evalúe su posición."]
                speak(random.choice(frases_jaque))

            if self.verificar_estado_juego():
                return
                
            if self.board.turn == chess.BLACK:
                self.turno_usuario = False
                self.lbl_estado.configure(text="JARVIS CALCULANDO...", fg="#ff9900")
                threading.Thread(target=self.turno_jarvis, daemon=True).start()
            else:
                self.turno_usuario = True
                self.lbl_estado.configure(text="SU TURNO, SEÑOR", fg="#00ff88")
        except Exception as e:
            print(f"[Ajedrez Movimiento Error]: {e}")

    def turno_jarvis(self):
        try:
            self.stockfish.set_fen_position(self.board.fen())
            best_move_str = self.stockfish.get_best_move_time(int(self.tiempo_pensar * 1000))
            if best_move_str:
                move = chess.Move.from_uci(best_move_str)
                
                pieza_movida = self.board.piece_at(move.from_square)
                nombre_pieza = self.nombre_pieza_esp(pieza_movida.piece_type)
                casilla_dest = chess.square_name(move.to_square)
                
                self.ultimo_movimiento_jarvis = move
                self.top.after(0, lambda: self.ejecutar_movimiento(move))
                
                frases = [
                    f"Respondo con {nombre_pieza} a {casilla_dest}, señor.",
                    f"Calculado. {nombre_pieza} a {casilla_dest}.",
                    f"Mi movimiento: {nombre_pieza} a {casilla_dest}. Considérelo bien."
                ]
                speak(random.choice(frases))
                # FIX3: sleep y chequeo de jaque eliminados — movidos a ejecutar_movimiento()
                    
        except Exception as e:
            print(f"[Error Stockfish]: {e}")
            self.top.after(0, lambda: self.lbl_estado.configure(text="SU TURNO, SEÑOR", fg="#00ff88"))
            self.turno_usuario = True

    def nombre_pieza_esp(self, tipo):
        mapa = {chess.PAWN: "peón", chess.KNIGHT: "caballo", chess.BISHOP: "alfil", chess.ROOK: "torre", chess.QUEEN: "reina", chess.KING: "rey"}
        return mapa.get(tipo, "pieza")

    def verificar_estado_juego(self):
        if self.board.is_game_over():
            if self.board.is_checkmate():
                if self.board.turn == chess.WHITE:
                    speak(random.choice(["Jaque mate. Fue un honor, señor.", "Victoria. Aunque debo admitir que me hizo trabajar."]))
                else:
                    speak(random.choice(["Increíble, señor. Me ha derrotado. Mis respetos.", "Ha ganado. Debo recalibrar mis algoritmos."]))
            else:
                speak("Partida en tablas, señor. Un resultado justo.")
            self.lbl_estado.configure(text="PARTIDA FINALIZADA", fg="#aaeeff")
            return True
        return False

    def rendirse(self):
        try:
            if not self.board.is_game_over():
                speak("Acepto su rendición, señor. Otra vez será.")
                self.lbl_estado.configure(text="USTED SE RINDIÓ", fg="#ff4444")
                self.turno_usuario = False
        except:
            pass

    def nueva_partida(self):
        try:
            self.board.reset()
            self.ultimo_movimiento_jarvis = None
            self.historial_list.delete(0, tk.END)
            self.piezas_capturadas_blancas = []
            self.piezas_capturadas_negras = []
            self.lbl_cap_blancas.configure(text="")
            self.lbl_cap_negras.configure(text="")
            self.turno_usuario = True
            self.lbl_estado.configure(text="SU TURNO, SEÑOR", fg="#00ff88")
            self.actualizar_tablero()
            speak("Tablero reiniciado. Usted juega con blancas, señor.")
        except Exception as e:
            print(f"[Error Ajedrez Restart]: {e}")

    def cerrar_motor(self):
        """Termina el proceso de Stockfish limpiamente. Llamar antes de destroy()."""
        if not hasattr(self, "stockfish"):
            return
        try:
            self.stockfish.send_quit_command()
        except Exception as e:
            print(f"[Ajedrez] No se pudo cerrar Stockfish limpiamente: {e}")

    def on_close(self):
        self.cerrar_motor()
        speak("Partida cerrada, señor.")
        self.top.destroy()
        global instancia_ajedrez
        instancia_ajedrez = None

instancia_ajedrez = None

def iniciar_ajedrez(root, callback_speak):
    global speak_callback, instancia_ajedrez
    speak_callback = callback_speak

    # FIX1: si la instancia existe pero falló el init (disponible=False), resetear
    if instancia_ajedrez is not None and not getattr(instancia_ajedrez, "disponible", False):
        instancia_ajedrez = None

    if instancia_ajedrez is None or not instancia_ajedrez.top.winfo_exists():
        instancia_ajedrez = JarvisChess(root)
    else:
        instancia_ajedrez.top.lift()

def cerrar_ajedrez():
    global instancia_ajedrez
    if instancia_ajedrez and instancia_ajedrez.top.winfo_exists():
        instancia_ajedrez.cerrar_motor()
        instancia_ajedrez.top.destroy()
        instancia_ajedrez = None
        speak("Partida cerrada, señor.")
        
def cambiar_dificultad(dif):
    global instancia_ajedrez
    if instancia_ajedrez and instancia_ajedrez.top.winfo_exists():
        instancia_ajedrez.dificultad = dif
        instancia_ajedrez.aplicar_dificultad()
        instancia_ajedrez.lbl_dif.configure(text=f"DIFICULTAD: {dif.upper()}")
        speak(f"Dificultad ajustada a nivel {dif}.")
        
def rendirse_ajedrez():
    global instancia_ajedrez
    if instancia_ajedrez and instancia_ajedrez.top.winfo_exists():
        instancia_ajedrez.rendirse()
        
def nueva_partida_ajedrez():
    global instancia_ajedrez
    if instancia_ajedrez and instancia_ajedrez.top.winfo_exists():
        instancia_ajedrez.nueva_partida()

import re as _re
import jarvis_commands as _jarvis_commands

def _intentar_ajedrez(texto, texto_lower, contexto):
    root = contexto["root"]

    if "ajedrez" in texto_lower and any(
        w in texto_lower for w in ["juga", "jugu", "abre", "quier", "inicia", "pon"]
    ):
        iniciar_ajedrez(root, contexto["speak_and_wait"])
        return True

    if instancia_ajedrez is None:
        return False  # nada más aplica si no hay partida abierta

    if texto_lower in ["me rindo", "me doy por vencido"]:
        rendirse_ajedrez()
        return True

    if texto_lower in ["nueva partida", "reinicia el ajedrez"]:
        nueva_partida_ajedrez()
        return True

    if texto_lower in ["cierra el ajedrez", "cerrar el ajedrez", "cierra ajedrez"]:
        cerrar_ajedrez()
        return True

    match_dif = _re.search(
        r'dificultad\s+(fácil|facil|media|medio|difícil|dificil)', texto_lower
    )
    if match_dif:
        dif = match_dif.group(1).lower()
        if dif in ["fácil", "facil"]:
            cambiar_dificultad("facil")
        elif dif in ["media", "medio"]:
            cambiar_dificultad("medio")
        elif dif in ["difícil", "dificil"]:
            cambiar_dificultad("dificil")
        return True

    return False

_jarvis_commands.registrar_comando("ajedrez", _intentar_ajedrez, prioridad=20)
