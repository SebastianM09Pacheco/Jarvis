/**
 * gamehub/frontend/static/js/carousel.js
 * ======================================
 * Renderiza el carrusel hero principal y las filas horizontales.
 */

const Carousel = (() => {

    function renderCardJuego(juego) {
        const estadoCorriendo = window.ghEstadoJuego?.corriendo && window.ghEstadoJuego?.juego_id === juego.id;
        const fallback = `
            <div class="portada-placeholder">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <rect x="2" y="2" width="20" height="20" rx="2" ry="2"></rect>
                    <line x1="8" y1="2" x2="8" y2="22"></line>
                </svg>
                <span>${juego.nombre}</span>
            </div>
        `;
        const portada = juego.portada_url ? `<img src="${juego.portada_url}" class="card-juego__portada" alt="${juego.nombre}" loading="lazy" onerror="this.outerHTML='${fallback.replace(/\n/g, '')}'">` : fallback;
        
        return `
            <div class="card-juego" data-id="${juego.id}" onclick="Router.mostrarJuego(${juego.id})">
                ${portada}
                ${estadoCorriendo ? `<div class="card-juego__badge badge-jugando">Jugando</div>` : ''}
                <div class="card-juego__nombre">${juego.nombre}</div>
            </div>
        `;
    }

    function renderHeroItem(juego, idx) {
        return `
            <div class="hero-carousel__item" data-index="${idx}" data-bg="${juego.portada_url || ''}">
                <img src="${juego.portada_url || ''}" class="hero-carousel__portada" alt="Portada" style="${!juego.portada_url ? 'opacity:0' : ''}">
                <div class="hero-carousel__info">
                    <div class="hero-carousel__consola">${juego.consola || 'Desconocida'}</div>
                    <div class="hero-carousel__nombre truncar-2">${juego.nombre}</div>
                    <div class="hero-carousel__meta">
                        <span>Jugado: ${juego.tiempo_jugado_segundos > 0 ? Math.round(juego.tiempo_jugado_segundos / 60) + ' min' : 'Nunca'}</span>
                    </div>
                    <div class="hero-carousel__acciones">
                        <button class="btn btn--primario" onclick="GamePage.iniciarJuegoHandler(${juego.id})">
                            <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><polygon points="5 3 19 12 5 21 5 3"></polygon></svg>
                            Jugar
                        </button>
                        <button class="btn btn--secundario" onclick="Router.mostrarJuego(${juego.id})">
                            Detalles
                        </button>
                    </div>
                </div>
            </div>
        `;
    }

    return {
        renderHero: (juegos) => {
            const track = document.createElement('div');
            track.className = 'hero-carousel__track';
            
            const dotsContainer = document.createElement('div');
            dotsContainer.className = 'hero-carousel__dots';

            let bgs = '';

            juegos.forEach((j, i) => {
                track.insertAdjacentHTML('beforeend', renderHeroItem(j, i));
                
                const dot = document.createElement('div');
                dot.className = `hero-carousel__dot ${i === 0 ? 'activo' : ''}`;
                dot.onclick = () => {
                    track.style.transform = `translateX(-${i * 100}%)`;
                    dotsContainer.querySelectorAll('.hero-carousel__dot').forEach(d => d.classList.remove('activo'));
                    dot.classList.add('activo');
                    
                    // Activar el BG
                    document.querySelectorAll('.bg-dinamico__capa').forEach(capa => capa.classList.replace('activo', 'inactivo'));
                    const capa = document.getElementById(`bg-capa-${i}`);
                    if (capa) {
                        capa.classList.replace('inactivo', 'activo');
                    }
                };
                dotsContainer.appendChild(dot);

                bgs += `<div id="bg-capa-${i}" class="bg-dinamico__capa ${i === 0 ? 'activo' : 'inactivo'}" style="background-image: url('${j.portada_url}')"></div>`;
            });

            document.getElementById('bg-dinamico').innerHTML = bgs;
            
            const container = document.getElementById('inicio-hero');
            container.innerHTML = '';
            container.appendChild(track);
            container.appendChild(dotsContainer);

            // Setup observer for snap scrolling if we add drag in the future
        },

        renderFila: (titulo, juegos) => {
            if (!juegos || juegos.length === 0) return '';
            
            const cards = juegos.map(j => renderCardJuego(j)).join('');
            
            return `
                <section class="seccion">
                    <div class="seccion__header">
                        <h2 class="seccion__titulo">${titulo}</h2>
                    </div>
                    <div class="fila-juegos">
                        ${cards}
                    </div>
                </section>
            `;
        }
    };
})();
