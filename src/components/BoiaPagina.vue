<script setup>
// sio.icm.csic.es/boiasomorrostro: el tauler de la boia dins de la nostra web, a tota la pantalla
// (adreça curta per compartir). Es veu la boia amb la targeta d'ara; el panell de dades s'obre des del mateix tauler.
import { URL_BOIA_VISTA, URL_BOIA_COMPLETA } from '../utils/boia'
</script>

<template>
  <div class="pagina-boia">
    <h1 class="solo-lectores">{{ $t('inicio.boia.titulo') }}</h1>
    <iframe :src="URL_BOIA_VISTA" :title="$t('inicio.boia.titulo')" allow="fullscreen"></iframe>
    <a :href="URL_BOIA_COMPLETA" target="_blank" rel="noopener" class="pestanya">{{ $t('inicio.boia.pestanya') }} ↗</a>
  </div>
</template>

<style scoped>
.pagina-boia { position: relative; height: calc(100vh - 145px); height: calc(100svh - 145px); min-height: 420px; background: #0b2a66; }
.pagina-boia iframe { display: block; width: 100%; height: 100%; border: 0; }
.pestanya { position: absolute; right: 12px; bottom: 64px; background: rgba(207, 227, 246, 0.92); color: #012169; font-size: 0.8rem; font-weight: bold; text-decoration: none; padding: 6px 12px; border-radius: 14px; }
.pestanya:hover { background: #fff; }
@media (max-width: 768px) {
  .pagina-boia { height: calc(100vh - 150px); height: calc(100svh - 150px); }
  .pestanya { display: none; }
}
</style>
