/**
 * gamehub/frontend/static/js/game_page.js
 * =======================================
 * Lógica para la pantalla de detalle de un juego y el proceso de lanzamiento.
 */

const GamePage = (() => {
    let juegoActualId = null;

    function renderPage(juego) {
        const container = document.getElementById('juego-contenedor');
        const estadoCorriendo = window.ghEstadoJuego?.corriendo && window.ghEstadoJuego?.juego_id === juego.id;
        
        const btnJugarText = estadoCorriendo ? 'Corriendo...' : 'Jugar';
        
        container.innerHTML = `
            <div class="juego-detalle">
                <div class="juego-detalle__back" onclick="Router.volver()">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 12H5M12 19l-7-7 7-7"/></svg>
                    Volver
                </div>
                
                <div class="juego-detalle__layout">
                    <img src="${juego.portada_url || ''}" class="juego-detalle__portada" alt="Portada" style="${!juego.portada_url ? 'opacity:0' : ''}">
                    
                    <div class="juego-detalle__info">
                        <div class="juego-detalle__consola">${juego.consola || 'Desconocida'}</div>
                        <h1 class="juego-detalle__nombre">${juego.nombre}</h1>
                        
                        <div class="juego-detalle__tags">
                            ${juego.desarrollador ? `<div class="tag">${juego.desarrollador}</div>` : ''}
                            ${juego.anio_lanzamiento ? `<div class="tag">${juego.anio_lanzamiento}</div>` : ''}
                            ${juego.genero ? `<div class="tag">${juego.genero}</div>` : ''}
                        </div>
                        
                        <div class="juego-detalle__descripcion ${juego.descripcion ? '' : 'oculto'}">
                            ${juego.descripcion || ''}
                        </div>
                        
                        <div class="juego-detalle__stats">
                            <div class="stat">
                                <span class="stat__valor">${Math.round(juego.tiempo_jugado_segundos / 60)}m</span>
                                <span class="stat__label">Jugado</span>
                            </div>
                            <div class="stat">
                                <span class="stat__valor">${juego.ultima_vez_abierto ? new Date(juego.ultima_vez_abierto).toLocaleDateString() : 'Nunca'}</span>
                                <span class="stat__label">Última vez</span>
                            </div>
                        </div>
                        
                        <div class="juego-detalle__acciones">
                            <button class="btn btn--primario btn--grande" onclick="GamePage.iniciarJuegoHandler(${juego.id})" ${estadoCorriendo ? 'disabled' : ''}>
                                <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor"><polygon points="5 3 19 12 5 21 5 3"></polygon></svg>
                                ${btnJugarText}
                            </button>
                            <button id="btn-favorito-${juego.id}" class="btn btn--icono ${juego.favorito ? 'activo' : ''}" onclick="GamePage.toggleFavoritoHandler(${juego.id})">
                                <svg width="20" height="20" viewBox="0 0 24 24" fill="${juego.favorito ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"></path></svg>
                            </button>
                            <button class="btn btn--icono" onclick="GamePage.actualizarMetadataHandler(${juego.id})">
                                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"></polyline><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path></svg>
                            </button>
                        </div>
                    </div>
                </div>
            </div>
        `;
        
        // Poner el BG dinámico
        const bgContainer = document.getElementById('bg-dinamico');
        if (juego.portada_url) {
            bgContainer.innerHTML = `<div class="bg-dinamico__capa activo" style="background-image: url('${juego.portada_url}')"></div>`;
        } else {
            bgContainer.innerHTML = '';
        }
    }

    // Handlers
    async function iniciarJuegoHandler(id) {
        const overlay = document.getElementById('overlay-accion');
        const tit = document.getElementById('overlay-accion-titulo');
        const sub = document.getElementById('overlay-accion-sub');
        const prog = document.getElementById('overlay-accion-progreso');
        
        tit.textContent = 'Iniciando juego...';
        sub.textContent = 'Preparando entorno';
        prog.classList.add('oculto');
        overlay.classList.add('visible');

        try {
            const res = await GHApi.iniciarJuego(id);
            if (res.estado === 'descargando') {
                tit.textContent = 'Descargando ROM...';
                sub.textContent = 'Obteniendo desde Google Drive';
                prog.classList.remove('oculto');
            } else if (res.estado === 'corriendo') {
                setTimeout(() => overlay.classList.remove('visible'), 1000);
            }
        } catch (e) {
            overlay.classList.remove('visible');
            UI.mostrarError(e.message);
        }
    }

    // Escuchar WS para barra de progreso
    document.addEventListener('gh:ws:descargando', (e) => {
        const data = e.detail;
        const prog = document.getElementById('overlay-accion-progreso');
        if (!prog.classList.contains('oculto')) {
            document.getElementById('overlay-accion-barra').style.width = `${data.progreso_pct}%`;
            document.getElementById('overlay-accion-mb').textContent = `${data.mb_descargados} MB / ${data.mb_total || '?'} MB`;
            document.getElementById('overlay-accion-pct').textContent = `${data.progreso_pct}%`;
        }
    });

    document.addEventListener('gh:ws:corriendo', () => {
        document.getElementById('overlay-accion-titulo').textContent = '¡Listo!';
        document.getElementById('overlay-accion-sub').textContent = 'Juego en ejecución';
        setTimeout(() => document.getElementById('overlay-accion').classList.remove('visible'), 1000);
        
        // Re-render si estamos en la pag
        if (juegoActualId) Router.mostrarJuego(juegoActualId);
    });
    
    document.addEventListener('gh:ws:error', (e) => {
        document.getElementById('overlay-accion').classList.remove('visible');
        UI.mostrarError('Error: ' + e.detail.mensaje);
    });

    return {
        cargar: async (id) => {
            juegoActualId = id;
            document.getElementById('juego-contenedor').innerHTML = '<div style="padding:48px;text-align:center;">Cargando...</div>';
            try {
                const juego = await GHApi.obtenerJuego(id);
                renderPage(juego);
            } catch (e) {
                UI.mostrarError("Error cargando juego: " + e.message);
            }
        },
        
        iniciarJuegoHandler,
        
        toggleFavoritoHandler: async (id) => {
            const btn = document.getElementById(`btn-favorito-${id}`);
            const svg = btn.querySelector('svg');
            const esFav = btn.classList.contains('activo');
            
            // Optimista
            btn.classList.toggle('activo');
            svg.setAttribute('fill', !esFav ? 'currentColor' : 'none');
            
            try {
                await GHApi.toggleFavorito(id);
            } catch (e) {
                // Revert
                btn.classList.toggle('activo');
                svg.setAttribute('fill', esFav ? 'currentColor' : 'none');
                UI.mostrarError("No se pudo actualizar el favorito.");
            }
        },
        
        actualizarMetadataHandler: async (id) => {
            try {
                await GHApi.actualizarMetadata(id);
                Router.mostrarJuego(id); // Reload
            } catch(e) {
                UI.mostrarError("Error actualizando metadatos.");
            }
        }
    };
})();
