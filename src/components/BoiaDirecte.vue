<script setup>
// Boia del Somorrostro en directe (el tauler 3D de l'ICM, dins de la nostra web).
// modo «finestra»: finestra flotant a la cantonada; es pot tancar i només és a la portada.
// modo «franja»: franja de punta a punta sota el carrusel, amb la boia al centre.
// En tots dos casos, en clicar-hi, s'obre en gran (i s'hi pot moure la vista) sense sortir de la web.
import { ref, watch, onBeforeUnmount } from 'vue'

const props = defineProps({ modo: { type: String, default: 'finestra' } })

const BASE = 'https://iot.icm.csic.es/boiasomorrostro/'
const URL_VISTA = BASE + '#PANEL=hidden'                                      // només la boia (vista 3D)
const URL_COMPLETA = BASE + '#SECTION=observations&TIMESCALE=1h&PANEL=compact' // amb les dades

const CLAU = 'sio_boia_tancada'
let tancadaAbans = false
try { tancadaAbans = sessionStorage.getItem(CLAU) === '1' } catch { /* sense memòria: es mostra */ }
const visible = ref(props.modo !== 'finestra' || !tancadaAbans)
const gran = ref(false)

const tancar = () => {
  visible.value = false
  try { sessionStorage.setItem(CLAU, '1') } catch { /* res */ }
}
const alPulsarTecla = (e) => { if (e.key === 'Escape') gran.value = false }
watch(gran, (g) => {
  document.body.style.overflow = g ? 'hidden' : ''
  if (g) window.addEventListener('keydown', alPulsarTecla)
  else window.removeEventListener('keydown', alPulsarTecla)
})
onBeforeUnmount(() => { document.body.style.overflow = ''; window.removeEventListener('keydown', alPulsarTecla) })
</script>

<template>
  <!-- FRANJA de punta a punta -->
  <section v-if="modo === 'franja'" id="boia" class="franja-boia">
    <button type="button" class="vista" :aria-label="$t('inicio.boia.veureGran')" @click="gran = true">
      <iframe :src="URL_VISTA" :title="$t('inicio.boia.titulo')" loading="lazy" tabindex="-1" aria-hidden="true"></iframe>
      <span class="etiqueta">
        <span class="directe"><span class="punt" aria-hidden="true"></span>{{ $t('inicio.boia.directe') }}</span>
        <span class="nom">{{ $t('inicio.boia.titulo') }}</span>
      </span>
      <span class="pista">⤢ {{ $t('inicio.boia.veureGran') }}</span>
    </button>
  </section>

  <!-- FINESTRA FLOTANT -->
  <aside v-else-if="visible && !gran" class="finestra-boia" :aria-label="$t('inicio.boia.titulo')">
    <div class="barra">
      <span class="directe"><span class="punt" aria-hidden="true"></span>{{ $t('inicio.boia.directe') }}</span>
      <span class="nom">{{ $t('inicio.boia.titulo') }}</span>
      <button type="button" class="tancar" :aria-label="$t('inicio.boia.tancar')" :title="$t('inicio.boia.tancar')" @click="tancar">✕</button>
    </div>
    <button type="button" class="vista" :aria-label="$t('inicio.boia.veureGran')" @click="gran = true">
      <iframe :src="URL_VISTA" :title="$t('inicio.boia.titulo')" tabindex="-1" aria-hidden="true"></iframe>
      <span class="pista">⤢ {{ $t('inicio.boia.veureGran') }}</span>
    </button>
  </aside>

  <!-- EN GRAN: el tauler sencer, i s'hi pot moure sense sortir de la web -->
  <Teleport to="body">
    <div v-if="gran" class="boia-gran" role="dialog" aria-modal="true" :aria-label="$t('inicio.boia.titulo')" @click.self="gran = false">
      <div class="marc">
        <div class="barra">
          <span class="directe"><span class="punt" aria-hidden="true"></span>{{ $t('inicio.boia.directe') }}</span>
          <span class="nom">{{ $t('inicio.boia.titulo') }}</span>
          <a :href="URL_COMPLETA" target="_blank" rel="noopener" class="pestanya">{{ $t('inicio.boia.pestanya') }} ↗</a>
          <button type="button" class="tancar" :aria-label="$t('inicio.boia.tancar')" :title="$t('inicio.boia.tancar')" @click="gran = false">✕</button>
        </div>
        <iframe :src="URL_COMPLETA" :title="$t('inicio.boia.titulo')" allow="fullscreen"></iframe>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.directe { display: inline-flex; align-items: center; gap: 7px; font-size: 0.72rem; font-weight: bold; letter-spacing: 1.4px; text-transform: uppercase; color: #8fe3b0; white-space: nowrap; }
.punt { width: 8px; height: 8px; border-radius: 50%; background: #3ddc84; animation: batec 1.8s infinite; }
@keyframes batec { 0% { box-shadow: 0 0 0 0 rgba(61, 220, 132, 0.7); } 70% { box-shadow: 0 0 0 8px rgba(61, 220, 132, 0); } 100% { box-shadow: 0 0 0 0 rgba(61, 220, 132, 0); } }
@media (prefers-reduced-motion: reduce) { .punt { animation: none; } }
.nom { font-family: 'Figtree', 'Helvetica Neue', Arial, sans-serif; font-weight: 600; color: #fff; }

/* La vista: el tauler és més gran que el forat i en veiem només el centre (la boia),
   sense els botons ni les barres de les vores. No s'hi pot interactuar: un clic l'obre en gran. */
.vista { position: relative; display: block; width: 100%; padding: 0; border: none; overflow: hidden; cursor: zoom-in; background: #0b2a66; }
.vista iframe { position: absolute; left: 50%; top: 50%; border: 0; pointer-events: none; transform-origin: center; }
.pista { position: absolute; right: 12px; bottom: 10px; background: rgba(1, 33, 105, 0.78); color: #fff; font-size: 0.78rem; font-weight: bold; padding: 5px 10px; border-radius: 14px; opacity: 0.85; transition: opacity 0.2s; }
.vista:hover .pista { opacity: 1; background: #0086c0; }

/* FRANJA */
.franja-boia { border-top: 1px solid rgba(160, 196, 236, 0.6); border-bottom: 1px solid rgba(160, 196, 236, 0.6); }
.franja-boia .vista { height: 300px; }
.franja-boia .vista iframe { width: 100%; height: 760px; transform: translate(-50%, -50%); }
.franja-boia .etiqueta { position: absolute; left: 0; right: 0; top: 0; display: flex; align-items: center; gap: 14px; padding: 12px max(16px, calc((100% - 1170px) / 2)); background: linear-gradient(180deg, rgba(1, 33, 105, 0.85), rgba(1, 33, 105, 0)); pointer-events: none; }
.franja-boia .nom { font-size: 1.15rem; text-shadow: 0 1px 3px rgba(0, 0, 0, 0.5); }

/* FINESTRA FLOTANT */
.finestra-boia { position: fixed; right: 20px; bottom: 20px; z-index: 950; width: 360px; border-radius: 10px; overflow: hidden; background: #012169; box-shadow: 0 12px 34px rgba(0, 0, 0, 0.4); border: 1px solid rgba(160, 196, 236, 0.5); animation: entra 0.5s ease 0.6s both; }
@keyframes entra { from { opacity: 0; transform: translateY(20px); } to { opacity: 1; transform: none; } }
.barra { display: flex; align-items: center; gap: 10px; padding: 7px 8px 7px 12px; background: #012169; }
.barra .nom { font-size: 0.92rem; flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tancar { flex: none; width: 26px; height: 26px; border-radius: 50%; border: none; background: rgba(255, 255, 255, 0.15); color: #fff; cursor: pointer; font-size: 0.85rem; }
.tancar:hover { background: rgba(255, 255, 255, 0.3); }
.finestra-boia .vista { height: 210px; }
/* El tauler a mida d'escriptori, reduït a la meitat i retallat pel centre */
.finestra-boia .vista iframe { width: 1100px; height: 700px; transform: translate(-50%, -50%) scale(0.6); }

/* EN GRAN */
.boia-gran { position: fixed; inset: 0; z-index: 10000; background: rgba(1, 20, 60, 0.75); display: flex; align-items: center; justify-content: center; padding: 24px; }
.boia-gran .marc { width: min(1300px, 100%); height: min(860px, 100%); display: flex; flex-direction: column; border-radius: 10px; overflow: hidden; background: #012169; box-shadow: 0 20px 50px rgba(0, 0, 0, 0.45); }
.boia-gran .barra .nom { font-size: 1rem; }
.pestanya { color: #cfe0f3; font-size: 0.82rem; font-weight: bold; text-decoration: none; white-space: nowrap; }
.pestanya:hover { color: #fff; text-decoration: underline; }
.boia-gran iframe { flex: 1; width: 100%; border: 0; background: #fff; }

@media (max-width: 768px) {
  .franja-boia .vista { height: 220px; }
  .franja-boia .vista iframe { height: 640px; }
  .franja-boia .nom { font-size: 1rem; }
  .finestra-boia { right: 10px; bottom: 10px; width: min(250px, 66vw); }
  .finestra-boia .vista { height: 140px; }
  .finestra-boia .vista iframe { transform: translate(-50%, -50%) scale(0.42); }
  .boia-gran { padding: 0; }
  .boia-gran .marc { width: 100%; height: 100%; border-radius: 0; }
  .pestanya { display: none; }
}
</style>
