<script setup>
// Boia del Somorrostro en directe: finestra flotant a la portada amb el tauler 3D de l'ICM.
// - Surt a baix a la dreta; es pot arrossegar per la barra de dalt i tancar amb la ✕.
// - Dins de la finestra es pot girar i interactuar amb la boia.
// - El botó ⤢ l'obre en gran (amb les dades), sense sortir de la web.
// - Només és a la portada: si es canvia de pàgina, desapareix.
import { ref, watch, onBeforeUnmount } from 'vue'

const BASE = 'https://iot.icm.csic.es/boiasomorrostro/'
const URL_VISTA = BASE + '#PANEL=hidden'                                      // només la boia (vista 3D)
const URL_COMPLETA = BASE + '#SECTION=observations&TIMESCALE=1h&PANEL=compact' // amb les dades

const CLAU = 'sio_boia_tancada'
let tancadaAbans = false
try { tancadaAbans = sessionStorage.getItem(CLAU) === '1' } catch { /* sense memòria: es mostra */ }
const visible = ref(!tancadaAbans)
const gran = ref(false)

const tancar = () => {
  visible.value = false
  try { sessionStorage.setItem(CLAU, '1') } catch { /* res */ }
}

// Arrossegar la finestra per la barra (ratolí i dit)
const finestra = ref(null)
const pos = ref(null)          // null = a la cantonada de baix a la dreta
const arrossegant = ref(false)
let inici = null
const comencar = (e) => {
  if (e.button !== undefined && e.button !== 0) return
  if (e.target.closest('button')) return
  const r = finestra.value.getBoundingClientRect()
  inici = { x: e.clientX, y: e.clientY, left: r.left, top: r.top, w: r.width, h: r.height }
  arrossegant.value = true
  e.currentTarget.setPointerCapture?.(e.pointerId)
  e.preventDefault()
}
const moure = (e) => {
  if (!arrossegant.value || !inici) return
  const maxX = window.innerWidth - inici.w, maxY = window.innerHeight - inici.h
  pos.value = {
    left: Math.min(Math.max(0, inici.left + e.clientX - inici.x), Math.max(0, maxX)),
    top: Math.min(Math.max(0, inici.top + e.clientY - inici.y), Math.max(0, maxY))
  }
}
const acabar = () => { arrossegant.value = false; inici = null }
// Si la finestra del navegador es fa petita, que no quedi fora de la pantalla
const alRedimensionar = () => {
  if (!pos.value || !finestra.value) return
  const r = finestra.value.getBoundingClientRect()
  pos.value = { left: Math.min(pos.value.left, Math.max(0, window.innerWidth - r.width)), top: Math.min(pos.value.top, Math.max(0, window.innerHeight - r.height)) }
}
window.addEventListener('resize', alRedimensionar)

const alPulsarTecla = (e) => { if (e.key === 'Escape') gran.value = false }
watch(gran, (g) => {
  document.body.style.overflow = g ? 'hidden' : ''
  if (g) window.addEventListener('keydown', alPulsarTecla)
  else window.removeEventListener('keydown', alPulsarTecla)
})
onBeforeUnmount(() => {
  document.body.style.overflow = ''
  window.removeEventListener('keydown', alPulsarTecla)
  window.removeEventListener('resize', alRedimensionar)
})
</script>

<template>
  <aside v-if="visible && !gran" ref="finestra" class="finestra-boia" :class="{ arrossegant }" :aria-label="$t('inicio.boia.titulo')"
    :style="pos ? { left: pos.left + 'px', top: pos.top + 'px', right: 'auto', bottom: 'auto' } : null">
    <div class="barra mou" :title="$t('inicio.boia.moure')" @pointerdown="comencar" @pointermove="moure" @pointerup="acabar" @pointercancel="acabar">
      <span class="punt" aria-hidden="true"></span>
      <span class="nom">{{ $t('inicio.boia.titulo') }}</span>
      <button type="button" class="boto" :aria-label="$t('inicio.boia.veureGran')" :title="$t('inicio.boia.veureGran')" @click="gran = true">
        <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7" /></svg>
      </button>
      <button type="button" class="boto" :aria-label="$t('inicio.boia.tancar')" :title="$t('inicio.boia.tancar')" @click="tancar">
        <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18" /></svg>
      </button>
    </div>
    <!-- El tauler és més gran que el forat: en veiem el centre (la boia i Barcelona), sense els botons de les vores -->
    <div class="vista">
      <iframe :src="URL_VISTA" :title="$t('inicio.boia.titulo')"></iframe>
    </div>
    <span class="directe"><span class="punt petit" aria-hidden="true"></span>{{ $t('inicio.boia.directe') }}</span>
  </aside>

  <!-- EN GRAN: el tauler sencer, amb les dades, sense sortir de la web -->
  <Teleport to="body">
    <div v-if="gran" class="boia-gran" role="dialog" aria-modal="true" :aria-label="$t('inicio.boia.titulo')" @click.self="gran = false">
      <div class="marc">
        <div class="barra">
          <span class="punt" aria-hidden="true"></span>
          <span class="nom">{{ $t('inicio.boia.titulo') }}</span>
          <a :href="URL_COMPLETA" target="_blank" rel="noopener" class="pestanya">{{ $t('inicio.boia.pestanya') }} ↗</a>
          <button type="button" class="boto" :aria-label="$t('inicio.boia.tancar')" :title="$t('inicio.boia.tancar')" @click="gran = false">
            <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18" /></svg>
          </button>
        </div>
        <iframe :src="URL_COMPLETA" :title="$t('inicio.boia.titulo')" allow="fullscreen"></iframe>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.punt { flex: none; width: 8px; height: 8px; border-radius: 50%; background: #3ddc84; animation: batec 1.8s infinite; }
.punt.petit { width: 6px; height: 6px; }
@keyframes batec { 0% { box-shadow: 0 0 0 0 rgba(61, 220, 132, 0.7); } 70% { box-shadow: 0 0 0 7px rgba(61, 220, 132, 0); } 100% { box-shadow: 0 0 0 0 rgba(61, 220, 132, 0); } }
@media (prefers-reduced-motion: reduce) { .punt { animation: none; } }
.nom { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: 'Figtree', 'Helvetica Neue', Arial, sans-serif; font-weight: 600; color: #fff; font-size: 0.88rem; }
.barra { display: flex; align-items: center; gap: 8px; padding: 6px 6px 6px 10px; background: #012169; }
.barra.mou { cursor: grab; touch-action: none; user-select: none; }
.arrossegant .barra.mou { cursor: grabbing; }
.boto { flex: none; display: grid; place-items: center; width: 26px; height: 26px; border-radius: 50%; border: none; background: rgba(255, 255, 255, 0.15); color: #fff; cursor: pointer; padding: 0; }
.boto:hover { background: rgba(255, 255, 255, 0.32); }

/* FINESTRA FLOTANT: més estreta i alta, perquè es vegi Barcelona darrere la boia */
.finestra-boia { position: fixed; right: 20px; bottom: 20px; z-index: 10001; width: 290px; border-radius: 10px; overflow: hidden; background: #012169; box-shadow: 0 12px 34px rgba(0, 0, 0, 0.4); border: 1px solid rgba(160, 196, 236, 0.5); animation: entra 0.5s ease 0.6s both; }
@keyframes entra { from { opacity: 0; transform: translateY(20px); } to { opacity: 1; transform: none; } }
.arrossegant { box-shadow: 0 18px 44px rgba(0, 0, 0, 0.5); }
.vista { position: relative; height: 300px; overflow: hidden; background: #0b2a66; }
/* El tauler a mida d'escriptori, reduït a la meitat i retallat pel centre. S'hi pot girar la boia. */
.vista iframe { position: absolute; left: 50%; top: 50%; width: 1100px; height: 880px; border: 0; transform: translate(-50%, -50%) scale(0.5); transform-origin: center; }
/* Mentre s'arrossega, el tauler no es queda el ratolí */
.arrossegant .vista iframe { pointer-events: none; }
.directe { position: absolute; left: 8px; bottom: 8px; display: inline-flex; align-items: center; gap: 6px; padding: 3px 8px; border-radius: 10px; background: rgba(1, 33, 105, 0.75); color: #8fe3b0; font-size: 0.66rem; font-weight: bold; letter-spacing: 1.2px; text-transform: uppercase; pointer-events: none; }

/* EN GRAN */
.boia-gran { position: fixed; inset: 0; z-index: 10000; background: rgba(1, 20, 60, 0.75); display: flex; align-items: center; justify-content: center; padding: 24px; }
.boia-gran .marc { width: min(1300px, 100%); height: min(860px, 100%); display: flex; flex-direction: column; border-radius: 10px; overflow: hidden; background: #012169; box-shadow: 0 20px 50px rgba(0, 0, 0, 0.45); }
.boia-gran .nom { font-size: 1rem; }
.pestanya { color: #cfe0f3; font-size: 0.82rem; font-weight: bold; text-decoration: none; white-space: nowrap; }
.pestanya:hover { color: #fff; text-decoration: underline; }
.boia-gran iframe { flex: 1; width: 100%; border: 0; background: #fff; }

@media (max-width: 768px) {
  .finestra-boia { right: 10px; bottom: 10px; width: min(210px, 56vw); }
  .vista { height: 220px; }
  .vista iframe { transform: translate(-50%, -50%) scale(0.36); }
  .boia-gran { padding: 0; }
  .boia-gran .marc { width: 100%; height: 100%; border-radius: 0; }
  .pestanya { display: none; }
}
</style>
