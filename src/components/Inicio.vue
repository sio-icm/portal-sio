<script setup>
// Tauler de la boia del Somorrostro (dades en directe)
const URL_BOIA = 'https://iot.icm.csic.es/boiasomorrostro/#SECTION=observations&TIMESCALE=1h&PANEL=compact'
import CarruselComponente from './CarruselComponente.vue'
import NoticiasSio from './NoticiasSio.vue'
import MemoriaAnual from './MemoriaAnual.vue'
import EquipoSio from './EquipoSio.vue'
</script>

<template>
  <div class="inicio-container">
    <h1 class="solo-lectores">{{ $t('inicio.titulo') }}</h1>
    <CarruselComponente />
    <!-- Boia del Somorrostro: dades en directe -->
    <section id="boia" class="franja-boia">
      <div class="contenedor-ancho boia-inner">
        <a :href="URL_BOIA" target="_blank" rel="noopener" class="boia-foto">
          <img src="/fotos/noticias/somorrostro-boia.webp" :alt="$t('inicio.boia.alt')" loading="lazy">
        </a>
        <div class="boia-text">
          <span class="boia-directe"><span class="punt" aria-hidden="true"></span>{{ $t('inicio.boia.directe') }}</span>
          <h2>{{ $t('inicio.boia.titulo') }}</h2>
          <p>{{ $t('inicio.boia.texto') }}</p>
          <a :href="URL_BOIA" target="_blank" rel="noopener" class="boia-boto">{{ $t('inicio.boia.boton') }} ↗</a>
        </div>
      </div>
    </section>
    <!-- Sota el carrusel, desplaçant-se cap avall: les mateixes pàgines de Notícies, Memòria i Equip -->
    <section id="noticias" class="seccion-portada fosca"><NoticiasSio en-portada /></section>
    <section id="equipo" class="seccion-portada clara"><EquipoSio en-portada /></section>
    <section id="memoria" class="seccion-portada mitjana"><MemoriaAnual en-portada /></section>
  </div>
</template>

<style scoped>
/* Ocupa l'espai que queda fins al peu (vegeu .main-inicio a App.vue) */
.inicio-container { flex: 1 0 auto; display: flex; flex-direction: column; }
.seccion-portada { scroll-margin-top: 20px; }
/* Boia: franja blau marí, separada del carrusel per una línia molt fina */
.franja-boia { background: linear-gradient(180deg, #0b2a66 0%, #183c7c 100%); border-top: 1px solid rgba(160, 196, 236, 0.55); padding: 40px 0; color: #fff; }
.boia-inner { display: flex; align-items: center; gap: 40px; }
.boia-foto { flex: 0 0 340px; display: block; border-radius: 10px; overflow: hidden; box-shadow: 0 10px 30px rgba(0, 0, 0, 0.35); }
.boia-foto img { display: block; width: 100%; height: 220px; object-fit: cover; transition: transform 0.5s ease; }
.boia-foto:hover img { transform: scale(1.05); }
.boia-text h2 { font-family: 'Figtree', 'Helvetica Neue', Arial, sans-serif; font-weight: 600; font-size: 2.1rem; margin: 8px 0 12px; color: #fff; }
.boia-text p { color: #d3e0f1; font-size: 1.02rem; line-height: 1.6; margin: 0 0 20px; max-width: 680px; }
.boia-directe { display: inline-flex; align-items: center; gap: 8px; font-size: 0.78rem; font-weight: bold; letter-spacing: 1.5px; text-transform: uppercase; color: #8fe3b0; }
.punt { width: 9px; height: 9px; border-radius: 50%; background: #3ddc84; box-shadow: 0 0 0 0 rgba(61, 220, 132, 0.7); animation: batec 1.8s infinite; }
@keyframes batec { 0% { box-shadow: 0 0 0 0 rgba(61, 220, 132, 0.7); } 70% { box-shadow: 0 0 0 9px rgba(61, 220, 132, 0); } 100% { box-shadow: 0 0 0 0 rgba(61, 220, 132, 0); } }
@media (prefers-reduced-motion: reduce) { .punt { animation: none; } }
.boia-boto { display: inline-block; background: #fff; color: #012169; font-weight: bold; text-decoration: none; padding: 11px 20px; border-radius: 6px; transition: background 0.2s, color 0.2s; }
.boia-boto:hover { background: #0086c0; color: #fff; }
@media (max-width: 768px) {
  .franja-boia { padding: 26px 0 30px; }
  .boia-inner { flex-direction: column; align-items: stretch; gap: 20px; }
  .boia-foto { flex: none; }
  .boia-foto img { height: 180px; }
  .boia-text h2 { font-size: 1.6rem; }
}

/* Fons blaus, que continuen el blau del carrusel; cada part d'un to diferent */
.seccion-portada.fosca { background: linear-gradient(180deg, #183c7c 0%, #0d2b6b 55%, #012169 100%); --portada-titulo: #fff; --portada-subtitulo: #c9d6ea; }
.seccion-portada.clara { background: linear-gradient(180deg, #dbe8f5 0%, #eef4fa 100%); --portada-titulo: #012169; --portada-subtitulo: #3d5274; }
.seccion-portada.mitjana { background: linear-gradient(180deg, #0a5a96 0%, #0b3f7c 100%); --portada-titulo: #fff; --portada-subtitulo: #d3e3f3; }
</style>
