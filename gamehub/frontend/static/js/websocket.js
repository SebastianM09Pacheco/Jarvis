/**
 * gamehub/frontend/static/js/websocket.js
 * =======================================
 * Gestiona la conexión WebSocket para recibir estados de descarga y emulación.
 * Emite custom events en el document.
 */

class GHWebSocket {
    constructor() {
        this.ws = null;
        this.reconnectTimeout = 1000;
        this.maxReconnectTimeout = 30000;
        this.isConnected = false;
        
        // Estado global para la UI
        window.ghEstadoJuego = { corriendo: false, sesion_id: null, juego_id: null };
    }

    connect() {
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        // En pywebview será algo como ws://127.0.0.1:8765/playback/ws/estado
        const url = `${protocol}//${window.location.host}/playback/ws/estado`;

        this.ws = new WebSocket(url);

        this.ws.onopen = () => {
            console.log('[GHWebSocket] Conectado');
            this.isConnected = true;
            this.reconnectTimeout = 1000; // reset
        };

        this.ws.onmessage = (event) => {
            try {
                const data = JSON.parse(event.data);
                this.handleEvent(data);
            } catch (e) {
                console.error('[GHWebSocket] Error parseando mensaje', e);
            }
        };

        this.ws.onclose = () => {
            this.isConnected = false;
            console.log(`[GHWebSocket] Desconectado. Reconectando en ${this.reconnectTimeout}ms...`);
            setTimeout(() => this.connect(), this.reconnectTimeout);
            this.reconnectTimeout = Math.min(this.reconnectTimeout * 2, this.maxReconnectTimeout);
        };

        this.ws.onerror = (err) => {
            console.error('[GHWebSocket] Error', err);
            this.ws.close();
        };
    }

    handleEvent(data) {
        // data.estado: 'descargando', 'corriendo', 'detenido', 'error'
        
        // Actualizar estado global
        if (data.estado === 'corriendo') {
            window.ghEstadoJuego.corriendo = true;
            window.ghEstadoJuego.juego_id = data.juego_id;
        } else if (data.estado === 'detenido' || data.estado === 'error') {
            window.ghEstadoJuego.corriendo = false;
            window.ghEstadoJuego.juego_id = null;
        }

        // Emitir evento al DOM para que los componentes reaccionen
        const eventName = `gh:ws:${data.estado}`;
        const customEvent = new CustomEvent(eventName, { detail: data });
        document.dispatchEvent(customEvent);
    }
}

const ghWS = new GHWebSocket();
// La conexión se inicia en main.js
