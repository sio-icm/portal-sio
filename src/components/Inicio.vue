<script setup>
import BoiaDirecte from './BoiaDirecte.vue'
import CarruselComponente from './CarruselComponente.vue'
import NoticiasSio from './NoticiasSio.vue'
import MemoriaAnual from './MemoriaAnual.vue'
import EquipoSio from './EquipoSio.vue'
</script>

<template>
  <div class="inicio-container">
    <h1 class="solo-lectores">{{ $t('inicio.titulo') }}</h1>
    <CarruselComponente />
    <!-- Boia del Somorrostro en directe: finestra flotant -->
    <BoiaDirecte />
    <!-- Sota el carrusel, desplaçant-se cap avall: les mateixes pàgines de Notícies, Memòria i Equip -->
    <section id="noticias" class="seccion-portada cel"><NoticiasSio en-portada /></section>
    <section id="equipo" class="seccion-portada mitjana"><EquipoSio en-portada /></section>
    <section id="memoria" class="seccion-portada clara"><MemoriaAnual en-portada /></section>
  </div>
</template>

<style scoped>
/* Ocupa l'espai que queda fins al peu (vegeu .main-inicio a App.vue) */
.inicio-container { flex: 1 0 auto; display: flex; flex-direction: column; }
.seccion-portada { scroll-margin-top: 20px; }
/* Fons blaus, que continuen el blau del carrusel; cada part d'un to diferent */
/* Línia molt fina entre el carrusel i el que hi ha a sota */
/* Notícies en blau cel: contrasta amb el carrusel i convida a baixar */
.seccion-portada.cel { border-top: 1px solid rgba(160, 196, 236, 0.6); background: linear-gradient(180deg, #cfe3f6 0%, #e6f0fa 100%); --portada-titulo: #012169; --portada-subtitulo: #3d5274; }
.seccion-portada.clara { background: linear-gradient(180deg, #dbe8f5 0%, #eef4fa 100%); --portada-titulo: #012169; --portada-subtitulo: #3d5274; }
.seccion-portada.mitjana { background: linear-gradient(180deg, #0a5a96 0%, #0b3f7c 100%); --portada-titulo: #fff; --portada-subtitulo: #d3e3f3; }
</style>
