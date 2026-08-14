/**
 * gamehub/frontend/static/js/library.js
 * =====================================
 * Lógica de la pantalla de Biblioteca (grid) y el escaneo.
 */

const Library = (() => {
    let debounceTimer;

    async function cargarFiltros() {
        try {
            const consolas = await GHApi.obtenerConsolas();
            const select = document.getElementById('filtro-consola');
            select.innerHTML = '<option value="">Todas las consolas</option>';
            consolas.forEach(c => {
                if (c.total_juegos > 0) {
                    select.insertAdjacentHTML('beforeend', `<option value="${c.id}">${c.nombre} (${c.total_juegos})</option>`);
                }
            });
        } catch (e) {
            console.error(e);
        }
    }

    async function cargarGrid() {
        const grid = document.getElementById('biblioteca-grid');
        grid.innerHTML = Array(12).fill(`
            <div class="skeleton">
                <div class="skeleton-card"></div>
                <div class="skeleton-texto"></div>
            </div>
        `).join('');

        const params = { limit: 100 };
        
        const cid = document.getElementById('filtro-consola').value;
        if (cid) params.consola_id = cid;
        
        const fav = document.getElementById('filtro-favorito').classList.contains('activo');
        if (fav) params.favorito = true;
        
        const busq = document.getElementById('input-busqueda').value.trim();
        if (busq) params.buscar = busq;

        try {
            const res = await GHApi.obtenerJuegos(params);
            
            if (res.juegos.length === 0) {
                grid.innerHTML = '<div style="grid-column: 1/-1; text-align:center; padding: 40px; color: var(--texto-muted)">No se encontraron juegos con estos filtros.</div>';
                return;
            }

            grid.innerHTML = res.juegos.map(j => {
                const estadoCorriendo = window.ghEstadoJuego?.corriendo && window.ghEstadoJuego?.juego_id === j.id;
                const fallback = `<div class="portada-placeholder"><span>${j.nombre}</span></div>`;
                const portada = j.portada_url ? `<img src="${j.portada_url}" class="card-juego__portada" alt="${j.nombre}" loading="lazy" onerror="this.outerHTML='${fallback.replace(/\n/g, '')}'">` : fallback;
                
                return `
                    <div class="card-juego" onclick="Router.mostrarJuego(${j.id})">
                        ${portada}
                        ${estadoCorriendo ? `<div class="card-juego__badge badge-jugando">Jugando</div>` : ''}
                        <div class="card-juego__nombre">${j.nombre}</div>
                    </div>
                `;
            }).join('');
            
        } catch (e) {
            grid.innerHTML = `<div style="grid-column: 1/-1; color: #ef4444;">Error cargando biblioteca: ${e.message}</div>`;
        }
    }

    // Polling de Escaneo
    let pollingInterval = null;
    async function checkEscaneo() {
        try {
            const estado = await GHApi.estadoEscaneo();
            const badgeNav = document.getElementById('nav-escaneo-estado');
            const btnBib = document.getElementById('btn-bib-escanear');
            
            if (estado.en_progreso) {
                badgeNav.classList.remove('oculto');
                if (btnBib) {
                    btnBib.disabled = true;
                    btnBib.textContent = 'Escaneando...';
                }
                if (!pollingInterval) {
                    pollingInterval = setInterval(checkEscaneo, 2000);
                }
            } else {
                badgeNav.classList.add('oculto');
                if (btnBib) {
                    btnBib.disabled = false;
                    btnBib.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.5 2v6h-6M2.13 15.57a9 9 0 1 0 3.1-10.2L2 8M2.5 22v-6h6M21.87 8.43a9 9 0 1 0-3.1 10.2L22 16"/></svg> Escanear';
                }
                if (pollingInterval) {
                    clearInterval(pollingInterval);
                    pollingInterval = null;
                    
                    // Mostrar resumen si recién termina
                    if (estado.ultimo_resultado) {
                        const r = estado.ultimo_resultado;
                        UI.mostrarModal('Escaneo completado', `
                            Nuevos: ${r.nuevos_agregados}<br>
                            Actualizados: ${r.actualizados}<br>
                            Metadatos obtenidos: ${r.metadata_obtenida}
                        `);
                        cargarGrid(); // Refrescar
                        cargarFiltros();
                    }
                }
            }
        } catch (e) {
            console.error('Error polling escaneo', e);
        }
    }

    function init() {
        // Filtros listeners
        document.getElementById('filtro-consola').addEventListener('change', cargarGrid);
        
        const btnFav = document.getElementById('filtro-favorito');
        btnFav.addEventListener('click', () => {
            btnFav.classList.toggle('activo');
            cargarGrid();
        });

        // Search debounce
        document.getElementById('input-busqueda').addEventListener('input', () => {
            clearTimeout(debounceTimer);
            debounceTimer = setTimeout(() => {
                // Si está buscando, mejor mandarlo a la vista de biblioteca
                if (Router.pantallaActual !== 'biblioteca') {
                    Router.mostrarPantalla('biblioteca');
                }
                cargarGrid();
            }, 350);
        });

        // Escanear
        document.getElementById('btn-bib-escanear').addEventListener('click', async () => {
            try {
                await GHApi.escanearBiblioteca();
                checkEscaneo();
            } catch (e) {
                UI.mostrarError('Error al iniciar escaneo: ' + e.message);
            }
        });
        
        document.getElementById('btn-bienvenida-escanear').addEventListener('click', async () => {
            try {
                await GHApi.escanearBiblioteca();
                checkEscaneo();
            } catch (e) {
                UI.mostrarError('Error al iniciar escaneo: ' + e.message);
            }
        });

        cargarFiltros();
        checkEscaneo(); // Revisar si quedó uno colgado al abrir
    }

    return { init, cargarGrid, checkEscaneo };
})();
