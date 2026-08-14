/**
 * gamehub/frontend/static/js/api_client.js
 * ========================================
 * Cliente unificado para interactuar con la API REST de GameHub.
 */

const GHApi = (() => {
    // Usamos rutas relativas; al correr pywebview, origin es http://127.0.0.1:8765
    const BASE_URL = '';

    async function fetchApi(path, options = {}) {
        const url = `${BASE_URL}${path}`;
        const defaultOptions = {
            headers: { 'Content-Type': 'application/json' }
        };
        const fetchOptions = { ...defaultOptions, ...options };
        
        try {
            const response = await fetch(url, fetchOptions);
            const contentType = response.headers.get('content-type');
            
            let data = null;
            if (contentType && contentType.includes('application/json')) {
                data = await response.json();
            }

            if (!response.ok) {
                const errorMsg = data?.detail || `Error HTTP ${response.status}`;
                throw new Error(errorMsg);
            }
            return data;
        } catch (error) {
            console.error(`[GHApi] Error en ${path}:`, error);
            // Propagar para que el UI muestre el banner
            throw error;
        }
    }

    return {
        // Biblioteca
        obtenerJuegos: async (params = {}) => {
            const query = new URLSearchParams(params).toString();
            return fetchApi(`/biblioteca/juegos${query ? '?' + query : ''}`);
        },
        obtenerConsolas: async () => fetchApi('/biblioteca/consolas'),
        escanearBiblioteca: async () => fetchApi('/biblioteca/escanear', { method: 'POST' }),
        estadoEscaneo: async () => fetchApi('/biblioteca/escanear/estado'),

        // Juego
        obtenerJuego: async (id) => fetchApi(`/juego/${id}`),
        toggleFavorito: async (id) => fetchApi(`/juego/${id}/favorito`, { method: 'POST' }),
        actualizarMetadata: async (id) => fetchApi(`/juego/${id}/metadata/actualizar`, { method: 'POST' }),

        // Playback
        iniciarJuego: async (id) => fetchApi(`/playback/iniciar/${id}`, { method: 'POST' }),
        detenerJuego: async () => fetchApi('/playback/detener', { method: 'POST' }),
        estadoPlayback: async () => fetchApi('/playback/estado')
    };
})();
