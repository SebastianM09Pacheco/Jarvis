/**
 * gamehub/frontend/static/js/main.js
 * ==================================
 * Punto de entrada. Inicialización, routing y utilidades globales.
 */

// Utilidades UI globales
const UI = {
    mostrarError: (mensaje) => {
        const banner = document.getElementById('banner-error');
        document.getElementById('banner-error-texto').textContent = mensaje;
        banner.classList.add('visible');
        setTimeout(() => banner.classList.remove('visible'), 5000);
    },
    
    mostrarModal: (titulo, htmlCuerpo) => {
        const modal = document.getElementById('modal-base');
        document.getElementById('modal-titulo').textContent = titulo;
        document.getElementById('modal-cuerpo').innerHTML = htmlCuerpo;
        
        const acc = document.getElementById('modal-acciones');
        acc.innerHTML = `<button class="btn btn--primario" onclick="document.getElementById('modal-base').classList.remove('visible')">Aceptar</button>`;
        
        modal.classList.add('visible');
    }
};

// Router super simple
const Router = (() => {
    let historial = [];
    let actual = '';

    function limpiarBGs() {
        document.getElementById('bg-dinamico').innerHTML = '';
    }

    const navOpts = document.querySelectorAll('.navbar__btn');

    return {
        get pantallaActual() { return actual; },
        
        mostrarPantalla: (id) => {
            historial.push(actual);
            actual = id;
            
            document.querySelectorAll('.pantalla').forEach(p => p.classList.remove('visible'));
            document.getElementById(`pantalla-${id}`).classList.add('visible');
            
            navOpts.forEach(b => b.classList.toggle('activo', b.dataset.nav === id));
            
            if (id === 'biblioteca') {
                limpiarBGs();
                Library.cargarGrid();
            } else if (id === 'inicio') {
                // El carousel se encarga de su BG
            } else if (id === 'bienvenida') {
                limpiarBGs();
            }
        },
        
        mostrarJuego: (id) => {
            Router.mostrarPantalla('juego');
            GamePage.cargar(id);
        },
        
        volver: () => {
            const prev = historial.pop() || 'inicio';
            // Si prev es vacio (primer load directo a un juego), forzar inicio
            Router.mostrarPantalla(prev === '' ? 'inicio' : prev);
            // No pusheamos al historial porque estamos retrocediendo
            historial.pop(); 
        }
    };
})();

// Inicialización
document.addEventListener('DOMContentLoaded', async () => {
    // 1. Conectar WS
    ghWS.connect();

    // 2. Setup Nav
    document.querySelectorAll('.navbar__btn').forEach(btn => {
        btn.addEventListener('click', () => {
            Router.mostrarPantalla(btn.dataset.nav);
        });
    });

    // 3. Init módulos
    Library.init();

    // 4. Cargar datos de home
    try {
        // Verificar estado de la librería
        const res = await GHApi.obtenerJuegos({ limit: 1 });
        if (res.total === 0) {
            Router.mostrarPantalla('bienvenida');
            return;
        }

        // Cargar recientes (hero)
        // Pedimos los ultimos jugados. Si no hay jugados, trae ordenados por id/nombre
        const recientes = await GHApi.obtenerJuegos({ limit: 10 });
        Carousel.renderHero(recientes.juegos);

        const favs = await GHApi.obtenerJuegos({ favorito: true, limit: 15 });
        const filasContainer = document.getElementById('inicio-filas');
        filasContainer.innerHTML = '';
        
        if (favs.juegos.length > 0) {
            filasContainer.insertAdjacentHTML('beforeend', Carousel.renderFila('Tus favoritos', favs.juegos));
        }

        Router.mostrarPantalla('inicio');
        
        // Consultar estado de playback inicial
        const playback = await GHApi.estadoPlayback();
        if (playback.corriendo) {
            window.ghEstadoJuego.corriendo = true;
            window.ghEstadoJuego.juego_id = playback.juego_id;
            // Forzar re-render de las filas para q se ponga el badge
            Library.cargarGrid();
        }

    } catch (e) {
        UI.mostrarError('Error de conexión con GameHub Core.');
    }
});
