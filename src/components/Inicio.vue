<script setup>
import CarruselComponente from './CarruselComponente.vue'
import NoticiasSio from './NoticiasSio.vue'
import MemoriaAnual from './MemoriaAnual.vue'
import EquipoSio from './EquipoSio.vue'
</script>

<template>
  <div class="inicio-container">
    <h1 class="solo-lectores">{{ $t('inicio.titulo') }}</h1>
    <CarruselComponente />
    <!-- Sota el carrusel, desplaçant-se cap avall: les mateixes pàgines de Notícies, Memòria i Equip -->
    <section id="noticias" class="seccion-portada"><NoticiasSio en-portada /></section>
    <section id="memoria" class="seccion-portada alterna"><MemoriaAnual en-portada /></section>
    <section id="equipo" class="seccion-portada"><EquipoSio en-portada /></section>
  </div>
</template>

<style scoped>
/* Ocupa l'espai que queda fins al peu (vegeu .main-inicio a App.vue) */
.inicio-container { flex: 1 0 auto; display: flex; flex-direction: column; }
.seccion-portada { scroll-margin-top: 20px; }
/* Fons alternats perquè es vegi on comença cada part */
.seccion-portada.alterna :deep(.en-portada) { background-color: #fff; }
</style>
