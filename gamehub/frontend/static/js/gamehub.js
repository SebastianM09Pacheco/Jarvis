/**
 * gamehub/frontend/static/js/gamehub.js
 * =======================================
 * Responsabilidad única:
 *   Lógica de interacción de la UI de GameHub: navegación del carrusel,
 *   conexión WebSocket para actualizaciones en tiempo real, llamadas a la API
 *   FastAPI local, y gestión de estados de la UI (cargando, error, en juego).
 *
 * Módulos planificados:
 *   - CarouselController  — Navegación entre juegos (teclado, gamepad, clic)
 *   - ApiClient           — Wrapper fetch para endpoints de FastAPI
 *   - WebSocketClient     — Conexión y manejo de eventos de /ws/estado
 *   - UIStateManager      — Máquina de estados de la UI (idle, loading, playing, error)
 *   - DownloadOverlay     — Renderiza el progreso de descarga en tiempo real
 *
 * TODO: implementar en fase siguiente.
 */
