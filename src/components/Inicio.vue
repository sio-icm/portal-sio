<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import BoiaDirecte from './BoiaDirecte.vue'
// Com es mostra la boia: «finestra» (flotant) o «franja» (sota el carrusel). Per provar: /?boia=franja
const MODO_BOIA = 'finestra'
const route = useRoute()
const modoBoia = computed(() => ['finestra', 'franja'].includes(route.query.boia) ? route.query.boia : MODO_BOIA)
import CarruselComponente from './CarruselComponente.vue'
import NoticiasSio from './NoticiasSio.vue'
import MemoriaAnual from './MemoriaAnual.vue'
import EquipoSio from './EquipoSio.vue'
</script>

<template>
  <div class="inicio-container">
    <h1 class="solo-lectores">{{ $t('inicio.titulo') }}</h1>
    <CarruselComponente />
    <!-- Boia del Somorrostro en directe: ?boia=franja o ?boia=finestra per provar-les -->
    <BoiaDirecte :modo="modoBoia" />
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
/* Fons blaus, que continuen el blau del carrusel; cada part d'un to diferent */
/* Línia molt fina entre el carrusel i el que hi ha a sota */
.seccion-portada.fosca { border-top: 1px solid rgba(160, 196, 236, 0.6); }
.franja-boia + .seccion-portada.fosca { border-top: none; }
.seccion-portada.fosca { background: linear-gradient(180deg, #2c4884 0%, #0d2b6b 55%, #012169 100%); --portada-titulo: #fff; --portada-subtitulo: #c9d6ea; }
.seccion-portada.clara { background: linear-gradient(180deg, #dbe8f5 0%, #eef4fa 100%); --portada-titulo: #012169; --portada-subtitulo: #3d5274; }
.seccion-portada.mitjana { background: linear-gradient(180deg, #0a5a96 0%, #0b3f7c 100%); --portada-titulo: #fff; --portada-subtitulo: #d3e3f3; }
</style>
