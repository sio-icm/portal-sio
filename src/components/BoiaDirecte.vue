<script setup>
// Boia del Somorrostro en directe: finestra flotant a la portada amb el tauler 3D de l'ICM.
// - Surt a baix a la dreta; es pot arrossegar per la barra de dalt i tancar amb la ✕.
// - Dins de la finestra es pot girar i interactuar amb la boia.
// - El botó ⤢ l'obre en gran (amb les dades), sense sortir de la web.
// - Només és a la portada: si es canvia de pàgina, desapareix.
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
const { locale } = useI18n()

const BASE = 'https://iot.icm.csic.es/boiasomorrostro/'
const URL_VISTA = BASE + '#PANEL=hidden'                                      // només la boia (vista 3D)
const URL_COMPLETA = BASE + '#SECTION=observations&TIMESCALE=1h&PANEL=compact' // amb les dades

// Surt sempre en obrir o refrescar la portada; la ✕ la tanca fins que es torna a carregar
const visible = ref(true)
// Al mòbil no és una finestra flotant (taparia massa): és una franja integrada sota el carrusel, amb el mateix
// contingut. Per no atrapar el desplaçament de la pàgina, la boia es pot girar després de tocar-la un cop.
const consulta = window.matchMedia('(max-width: 768px)')
const esMobil = ref(consulta.matches)
const canviMida = (e) => { esMobil.value = e.matches }
consulta.addEventListener?.('change', canviMida)
const activa = ref(false)
const gran = ref(false)
const tancar = () => { visible.value = false }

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

// Dibuix que indica que la boia es pot girar: desapareix quan algú hi interactua
// (en clicar dins del tauler, la pàgina perd el focus i el passa a l'iframe)
const marcoVista = ref(null)
const pista = ref(true)
const alPerdreFocus = () => {
  setTimeout(() => { if (document.activeElement && document.activeElement === marcoVista.value) pista.value = false }, 0)
}
onMounted(() => window.addEventListener('blur', alPerdreFocus))

// Les dades d'ara (vent, aigua, aire), com la targeta del tauler; s'actualitzen cada 10 minuts
const dades = ref(null)
const carregarDades = async () => {
  try {
    const r = await fetch('/api/boia/ara')
    if (r.ok) { const d = await r.json(); dades.value = d && (d.vent != null || d.aigua != null || d.aire != null) ? d : null }
  } catch { /* sense dades: no es mostren */ }
}
carregarDades()
const intervalDades = setInterval(carregarDades, 10 * 60 * 1000)
const fmt = (v, u) => v == null ? '—' : `${String(v.toFixed(1)).replace('.', locale.value === 'en' ? '.' : ',')} ${u}`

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
  window.removeEventListener('blur', alPerdreFocus)
  clearInterval(intervalDades)
  consulta.removeEventListener?.('change', canviMida)
})
</script>

<template>
  <component :is="esMobil ? 'section' : 'aside'" v-if="esMobil || (visible && !gran)" ref="finestra" :class="[esMobil ? 'franja-boia' : 'finestra-boia', { arrossegant, activa }]"
    :aria-label="$t('inicio.boia.titulo')" :style="!esMobil && pos ? { left: pos.left + 'px', top: pos.top + 'px', right: 'auto', bottom: 'auto' } : null">
    <div v-if="esMobil" class="barra">
      <span class="punt" aria-hidden="true"></span>
      <span class="nom">{{ $t('inicio.boia.titulo') }}</span>
      <button type="button" class="boto" :aria-label="$t('inicio.boia.veureGran')" :title="$t('inicio.boia.veureGran')" @click="gran = true">
        <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7" /></svg>
      </button>
    </div>
    <div v-else class="barra mou" :title="$t('inicio.boia.moure')" @pointerdown="comencar" @pointermove="moure" @pointerup="acabar" @pointercancel="acabar">
      <!-- Agafador: es pot arrossegar -->
      <svg class="agafador" viewBox="0 0 10 16" width="9" height="14" aria-hidden="true" fill="currentColor"><circle cx="2" cy="2" r="1.6" /><circle cx="8" cy="2" r="1.6" /><circle cx="2" cy="8" r="1.6" /><circle cx="8" cy="8" r="1.6" /><circle cx="2" cy="14" r="1.6" /><circle cx="8" cy="14" r="1.6" /></svg>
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
      <iframe ref="marcoVista" :src="URL_VISTA" :title="$t('inicio.boia.titulo')"></iframe>
      <!-- Al mòbil, una capa transparent deixa desplaçar la pàgina; en tocar-la, la boia ja es pot girar -->
      <button v-if="esMobil && !activa" type="button" class="activar" :aria-label="$t('inicio.boia.girar')" @click="activa = true; pista = false"></button>
      <!-- Dibuix: mà amb una fletxa que gira = la boia es pot girar -->
      <span v-if="pista" class="pista-girar" aria-hidden="true">
        <svg viewBox="0 0 64 64" width="54" height="54" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 22a24 11 0 0 1 40 0" stroke-width="3" /><path d="M47 14l5 8-9 2" stroke-width="3" />
          <path d="M52 42a24 11 0 0 1-40 0" stroke-width="3" /><path d="M17 50l-5-8 9-2" stroke-width="3" />
          <path d="M29 47V30a3 3 0 0 1 6 0v9l7 1.5a3 3 0 0 1 2.3 3.4L43 52H31l-6-6.5a2.6 2.6 0 0 1 3.7-3.6z" fill="#fff" stroke="#012169" stroke-width="2.2" />
        </svg>
      </span>
      <span class="directe"><span class="punt petit" aria-hidden="true"></span>{{ $t('inicio.boia.directe') }}</span>
    </div>
    <!-- Les dades d'ara -->
    <dl v-if="dades" class="dades">
      <div :title="$t('inicio.boia.vent')">
        <dt><svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M3 8h11a3 3 0 1 0-3-3M3 12h15a3 3 0 1 1-3 3M3 16h8" /></svg><span class="solo-lectores">{{ $t('inicio.boia.vent') }}</span></dt>
        <dd><svg v-if="dades.direccio != null" class="fletxa" viewBox="0 0 24 24" width="12" height="12" aria-hidden="true" :style="{ transform: `rotate(${dades.direccio + 180}deg)` }"><path d="M12 3l6 9h-4v9h-4v-9H6z" fill="currentColor" /></svg>{{ fmt(dades.vent, 'm/s') }}</dd>
      </div>
      <div :title="$t('inicio.boia.aigua')">
        <dt><svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M2 15c2 0 2-1.5 4-1.5S8 15 10 15s2-1.5 4-1.5 2 1.5 4 1.5 2-1.5 4-1.5M2 20c2 0 2-1.5 4-1.5S8 20 10 20s2-1.5 4-1.5 2 1.5 4 1.5 2-1.5 4-1.5M12 3v7M9.5 7.5 12 10l2.5-2.5" /></svg><span class="solo-lectores">{{ $t('inicio.boia.aigua') }}</span></dt>
        <dd>{{ fmt(dades.aigua, 'ºC') }}</dd>
      </div>
      <div :title="$t('inicio.boia.aire')">
        <dt><svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M10 14.5V5a2 2 0 1 1 4 0v9.5a4 4 0 1 1-4 0zM12 11v6" /></svg><span class="solo-lectores">{{ $t('inicio.boia.aire') }}</span></dt>
        <dd>{{ fmt(dades.aire, 'ºC') }}</dd>
      </div>
    </dl>
  </component>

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
/* Barra en blau cel, com el fons de Notícies */
.nom { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: 'Figtree', 'Helvetica Neue', Arial, sans-serif; font-weight: 600; color: #012169; font-size: 0.88rem; }
.barra { display: flex; align-items: center; gap: 8px; padding: 6px 6px 6px 10px; background: #cfe3f6; color: #012169; }
.agafador { flex: none; color: #5d7ba3; }
.barra.mou { cursor: grab; touch-action: none; user-select: none; }
.arrossegant .barra.mou { cursor: grabbing; }
.boto { flex: none; display: grid; place-items: center; width: 26px; height: 26px; border-radius: 50%; border: none; background: rgba(1, 33, 105, 0.1); color: #012169; cursor: pointer; padding: 0; }
.boto:hover { background: rgba(1, 33, 105, 0.22); }

/* FINESTRA FLOTANT: més estreta i alta, perquè es vegi Barcelona darrere la boia */
.finestra-boia { position: fixed; right: 20px; bottom: 20px; z-index: 10001; width: 330px; border-radius: 10px; overflow: hidden; background: #012169; box-shadow: 0 12px 34px rgba(0, 0, 0, 0.4); border: 1px solid rgba(160, 196, 236, 0.5); animation: entra 0.5s ease 0.6s both; }
@keyframes entra { from { opacity: 0; transform: translateY(20px); } to { opacity: 1; transform: none; } }
.arrossegant { box-shadow: 0 18px 44px rgba(0, 0, 0, 0.5); }
.vista { position: relative; height: min(440px, calc(100vh - 140px)); height: min(440px, calc(100svh - 140px)); overflow: hidden; background: #0b2a66; }
/* El tauler a mida d'escriptori, reduït a la meitat i retallat pel centre. S'hi pot girar la boia. */
.vista iframe { position: absolute; left: 50%; top: 50%; width: 1240px; height: 1160px; border: 0; transform: translate(-50%, -50%) scale(0.5); transform-origin: center; }
/* Mentre s'arrossega, el tauler no es queda el ratolí */
.arrossegant .vista iframe { pointer-events: none; }
.pista-girar { position: absolute; left: 50%; bottom: 30px; transform: translateX(-50%); display: grid; place-items: center; width: 70px; height: 70px; border-radius: 50%; background: rgba(1, 33, 105, 0.45); color: #fff; pointer-events: none; animation: gira 2.6s ease-in-out infinite; }
@keyframes gira { 0%, 100% { transform: translateX(-50%) rotate(-10deg); } 50% { transform: translateX(-50%) rotate(10deg); } }
@media (prefers-reduced-motion: reduce) { .pista-girar { animation: none; } }
/* Les tres dades, en una franja a baix */
.dades { display: flex; justify-content: space-around; margin: 0; padding: 7px 6px; background: #cfe3f6; color: #012169; }
.dades div { display: flex; align-items: center; gap: 5px; }
.dades dt { display: flex; color: #3d6a9e; }
.dades dd { margin: 0; display: flex; align-items: center; gap: 3px; font-weight: bold; font-size: 0.86rem; white-space: nowrap; }
.fletxa { color: #0086c0; }
.directe { position: absolute; left: 8px; bottom: 8px; display: inline-flex; align-items: center; gap: 6px; padding: 3px 8px; border-radius: 10px; background: #cfe3f6; color: #012169; font-size: 0.66rem; font-weight: bold; letter-spacing: 1.2px; text-transform: uppercase; pointer-events: none; }

/* MÒBIL: franja integrada sota el carrusel, de punta a punta */
.franja-boia { border-top: 1px solid rgba(160, 196, 236, 0.6); border-bottom: 1px solid rgba(1, 33, 105, 0.18); background: #cfe3f6; }
.franja-boia .vista { height: 270px; }
/* El tauler, retallat pels costats (sense la targeta ni els botons) i amb la boia al centre */
.franja-boia .vista iframe { width: calc(200% + 540px); height: 1160px; transform: translate(-50%, -50%) scale(0.5); }
.franja-boia:not(.activa) .vista iframe { pointer-events: none; }
.activar { position: absolute; inset: 0; z-index: 1; width: 100%; height: 100%; border: none; padding: 0; background: transparent; cursor: pointer; }
.franja-boia .dades { padding: 8px 6px; }
.franja-boia .dades dd { font-size: 0.86rem; }

/* EN GRAN */
.boia-gran { position: fixed; inset: 0; z-index: 10000; background: rgba(1, 20, 60, 0.75); display: flex; align-items: center; justify-content: center; padding: 24px; }
.boia-gran .marc { width: min(1300px, 100%); height: min(860px, 100%); display: flex; flex-direction: column; border-radius: 10px; overflow: hidden; background: #012169; box-shadow: 0 20px 50px rgba(0, 0, 0, 0.45); }
.boia-gran .nom { font-size: 1rem; }
.pestanya { color: #012169; font-size: 0.82rem; font-weight: bold; text-decoration: none; white-space: nowrap; }
.pestanya:hover { text-decoration: underline; }
.boia-gran iframe { flex: 1; width: 100%; border: 0; background: #fff; }

@media (max-width: 768px) {
  .finestra-boia { right: 10px; bottom: 10px; width: min(230px, 60vw); }
  .finestra-boia .vista { height: min(300px, 45vh); height: min(300px, 45svh); }
  .finestra-boia .vista iframe { transform: translate(-50%, -50%) scale(0.36); }
  .finestra-boia .dades { padding: 6px 2px; }
  .finestra-boia .dades div { gap: 2px; }
  .finestra-boia .dades dt svg { width: 12px; height: 12px; }
  .finestra-boia .dades dd { font-size: 0.7rem; gap: 1px; }
  .boia-gran { padding: 0; }
  .boia-gran .marc { width: 100%; height: 100%; border-radius: 0; }
  .pestanya { display: none; }
}
</style>
