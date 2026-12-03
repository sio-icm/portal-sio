<script setup>
// Boia del Somorrostro en directe: franja integrada sota el carrusel, amb el tauler 3D de l'ICM.
// - La boia retallada pel centre (sense els botons ni la targeta del tauler) i, a sobre, el nostre
//   cartell amb les dades d'ara (vent, aigua, aire): centrat a l'ordinador i petit al mòbil.
// - Per no atrapar el desplaçament de la pàgina, la boia es pot girar després de clicar-la/tocar-la;
//   es torna a bloquejar amb el botó del cadenat, en sortir-ne el ratolí o en desplaçar la pàgina.
// - El botó ⤢ l'obre en gran (amb les dades), sense sortir de la web.
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { URL_BOIA_VISTA, URL_BOIA_COMPLETA } from '../utils/boia'
const { t, locale } = useI18n()

const consulta = window.matchMedia('(max-width: 768px)')
const esMobil = ref(consulta.matches)
const canviMida = (e) => { esMobil.value = e.matches }
consulta.addEventListener?.('change', canviMida)

const gran = ref(false)

// Girar la boia: activar i tornar a bloquejar
const activa = ref(false)

// Si aquest navegador no arriba al servidor del tauler (xarxa, tallafoc, extensions...), en lloc del
// requadre trencat es veu la foto de la boia amb el cartell de dades
const accessible = ref(true)
const VIDEO_BOIA = '/fotos/boia-3d.mp4'   // vídeo curt de la boia en 3D (gravat de la pantalla)
const FOTO_BOIA = '/fotos/noticias/somorrostro-boia.webp'
const comprovarTauler = async () => {
  const ctrl = new AbortController()
  const temps = setTimeout(() => ctrl.abort(), 10000)
  try { await fetch(URL_BOIA_VISTA.split('#')[0], { mode: 'no-cors', cache: 'no-store', signal: ctrl.signal }) }
  catch { accessible.value = false }
  finally { clearTimeout(temps) }
}
comprovarTauler()
let activadaA = 0
const activar = () => { activa.value = true; activadaA = Date.now() }
const bloquejar = () => { activa.value = false }
// En desplaçar la pàgina (amb el dit fora de la boia), es torna a bloquejar
const alDesplacar = () => { if (activa.value && Date.now() - activadaA > 600) bloquejar() }
window.addEventListener('scroll', alDesplacar, { passive: true })

// Les dades d'ara (vent, aigua, aire); s'actualitzen cada 10 minuts
const dades = ref(null)
const carregarDades = async () => {
  try {
    const r = await fetch('/api/boia/ara')
    if (r.ok) { const d = await r.json(); dades.value = d && (d.vent != null || d.aigua != null || d.aire != null) ? d : null }
  } catch { /* sense dades: no es mostren */ }
}
carregarDades()
const ara = ref(Date.now())
const intervalDades = setInterval(() => { carregarDades(); ara.value = Date.now() }, 5 * 60 * 1000)
const fmt = (v, u) => v == null ? '—' : `${String(v.toFixed(1)).replace('.', locale.value === 'en' ? '.' : ',')} ${u}`
// Quant fa de la lectura: «ara mateix», «fa 20 min», «fa 2 h»
const fa = computed(() => {
  if (!dades.value?.hora) return ''
  const min = Math.max(0, Math.round((ara.value - Date.parse(dades.value.hora)) / 60000))
  if (min < 5) return t('inicio.boia.araMateix')
  return min < 60 ? t('inicio.boia.faMin', { n: min }) : t('inicio.boia.faHores', { n: Math.round(min / 60) })
})

const alPulsarTecla = (e) => { if (e.key === 'Escape') gran.value = false }
watch(gran, (g) => {
  document.body.style.overflow = g ? 'hidden' : ''
  if (g) window.addEventListener('keydown', alPulsarTecla)
  else window.removeEventListener('keydown', alPulsarTecla)
})
onBeforeUnmount(() => {
  document.body.style.overflow = ''
  window.removeEventListener('keydown', alPulsarTecla)
  window.removeEventListener('scroll', alDesplacar)
  clearInterval(intervalDades)
  consulta.removeEventListener?.('change', canviMida)
})
</script>

<template>
  <section class="franja-boia" :class="{ activa, mobil: esMobil }" :aria-label="$t('inicio.boia.titulo')">
    <!-- Barra fina: «● EN DIRECTE · Boia del Somorrostro» -->
    <div class="barra">
      <span class="punt" aria-hidden="true"></span>
      <span class="directe">{{ $t('inicio.boia.directe') }}</span>
      <span class="nom">{{ $t('inicio.boia.titulo') }}</span>
      <RouterLink :to="{ name: 'boia' }" class="enllac-curt">sio.icm.csic.es/boiasomorrostro</RouterLink>
      <button type="button" class="boto" :aria-label="$t('inicio.boia.veureGran')" :title="$t('inicio.boia.veureGran')" @click="gran = true">
        <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7" /></svg>
      </button>
    </div>
    <div class="vista" @mouseleave="!esMobil && bloquejar()">
      <iframe v-if="accessible" :src="URL_BOIA_VISTA" :title="$t('inicio.boia.titulo')"></iframe>
      <!-- Sense accés al tauler: un vídeo curt de la boia en 3D (si encara no hi és, la foto) -->
      <a v-else :href="URL_BOIA_COMPLETA" target="_blank" rel="noopener" class="foto-boia" :aria-label="$t('inicio.boia.pestanya')">
        <video :src="VIDEO_BOIA" :poster="FOTO_BOIA" autoplay muted loop playsinline aria-hidden="true"></video>
      </a>

      <!-- Bloquejada: una capa transparent deixa desplaçar la pàgina; en clicar-la, la boia es pot girar -->
      <button v-if="accessible && !activa" type="button" class="activar" :aria-label="$t('inicio.boia.girar')" :title="$t('inicio.boia.girar')" @click="activar"></button>
      <span v-if="accessible && !activa" class="pista-girar" aria-hidden="true">
        <svg viewBox="0 0 64 64" width="50" height="50" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 22a24 11 0 0 1 40 0" stroke-width="3" /><path d="M47 14l5 8-9 2" stroke-width="3" />
          <path d="M52 42a24 11 0 0 1-40 0" stroke-width="3" /><path d="M17 50l-5-8 9-2" stroke-width="3" />
          <path d="M29 47V30a3 3 0 0 1 6 0v9l7 1.5a3 3 0 0 1 2.3 3.4L43 52H31l-6-6.5a2.6 2.6 0 0 1 3.7-3.6z" fill="#fff" stroke="#012169" stroke-width="2.2" />
        </svg>
      </span>
      <!-- Activa: el cadenat la torna a bloquejar -->
      <button v-else-if="accessible" type="button" class="bloquejar" :aria-label="$t('inicio.boia.bloquejar')" :title="$t('inicio.boia.bloquejar')" @click="bloquejar">
        <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></svg>
      </button>

      <!-- El nostre cartell amb les dades d'ara -->
      <div v-if="dades" class="cartell">
        <div class="cartell-cap"><strong>{{ $t('inicio.boia.ara') }}</strong><span>{{ $t('inicio.boia.boia') }}<template v-if="fa"> · {{ fa }}</template></span></div>
        <div class="fila"><span>{{ $t('inicio.boia.vent') }}</span>
          <b><svg v-if="dades.direccio != null" class="fletxa" viewBox="0 0 24 24" width="11" height="11" aria-hidden="true" :style="{ transform: `rotate(${dades.direccio + 180}deg)` }"><path d="M12 3l6 9h-4v9h-4v-9H6z" fill="currentColor" /></svg>{{ fmt(dades.vent, 'm/s') }}</b></div>
        <div class="fila"><span>{{ $t('inicio.boia.aiguaCurt') }}</span><b>{{ fmt(dades.aigua, 'ºC') }}</b></div>
        <div class="fila"><span>{{ $t('inicio.boia.aireCurt') }}</span><b>{{ fmt(dades.aire, 'ºC') }}</b></div>
      </div>
    </div>
  </section>

  <!-- EN GRAN: el tauler sencer, amb les dades, sense sortir de la web -->
  <Teleport to="body">
    <div v-if="gran" class="boia-gran" role="dialog" aria-modal="true" :aria-label="$t('inicio.boia.titulo')" @click.self="gran = false">
      <div class="marc">
        <div class="barra">
          <span class="punt" aria-hidden="true"></span>
          <span class="directe">{{ $t('inicio.boia.directe') }}</span>
          <span class="nom">{{ $t('inicio.boia.titulo') }}</span>
          <a :href="URL_BOIA_COMPLETA" target="_blank" rel="noopener" class="pestanya">{{ $t('inicio.boia.pestanya') }} ↗</a>
          <button type="button" class="boto" :aria-label="$t('inicio.boia.tancar')" :title="$t('inicio.boia.tancar')" @click="gran = false">
            <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18" /></svg>
          </button>
        </div>
        <iframe :src="URL_BOIA_COMPLETA" :title="$t('inicio.boia.titulo')" allow="fullscreen"></iframe>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.punt { flex: none; width: 8px; height: 8px; border-radius: 50%; background: #3ddc84; animation: batec 1.8s infinite; }
@keyframes batec { 0% { box-shadow: 0 0 0 0 rgba(61, 220, 132, 0.7); } 70% { box-shadow: 0 0 0 7px rgba(61, 220, 132, 0); } 100% { box-shadow: 0 0 0 0 rgba(61, 220, 132, 0); } }
@media (prefers-reduced-motion: reduce) { .punt, .pista-girar { animation: none; } }

/* Barra fina en blau cel, com el fons de Notícies */
.barra { display: flex; align-items: center; gap: 8px; padding: 3px max(10px, calc((100% - 1170px) / 2)); background: #cfe3f6; color: #012169; min-height: 26px; }
.directe { font-size: 0.66rem; font-weight: bold; letter-spacing: 1.2px; text-transform: uppercase; color: #1e6b34; white-space: nowrap; }
.nom { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: 'Figtree', 'Helvetica Neue', Arial, sans-serif; font-weight: 600; color: #012169; font-size: 0.85rem; }
.enllac-curt { color: #3d6a9e; font-size: 0.75rem; text-decoration: none; white-space: nowrap; }
.enllac-curt:hover { color: #012169; text-decoration: underline; }
.boto { flex: none; display: grid; place-items: center; width: 24px; height: 24px; border-radius: 50%; border: none; background: rgba(1, 33, 105, 0.1); color: #012169; cursor: pointer; padding: 0; }
.boto:hover { background: rgba(1, 33, 105, 0.22); }

/* FRANJA de punta a punta */
.franja-boia { border-top: 1px solid rgba(160, 196, 236, 0.6); border-bottom: 1px solid rgba(1, 33, 105, 0.18); background: #cfe3f6; }
.vista { position: relative; height: 400px; overflow: hidden; background: #0b2a66; }
.foto-boia { position: absolute; inset: 0; background: #0b2a66; }
.foto-boia video { display: block; width: 100%; height: 100%; object-fit: cover; object-position: 50% 55%; }
/* El tauler, retallat pels costats i per dalt i baix (sense botons, targeta ni barres) i amb la boia al centre */
.vista iframe { position: absolute; left: 50%; top: 50%; width: calc(100% + 520px); height: 760px; border: 0; transform-origin: center; transform: translate(-50%, -50%); }
.mobil .vista { height: 270px; }
.mobil .vista iframe { width: calc(200% + 540px); height: 1160px; transform: translate(-50%, -50%) scale(0.5); }
.franja-boia:not(.activa) .vista iframe { pointer-events: none; }
.activar { position: absolute; inset: 0; z-index: 1; width: 100%; height: 100%; border: none; padding: 0; background: transparent; cursor: pointer; }
.pista-girar { position: absolute; left: 50%; bottom: 22px; transform: translateX(-50%); display: grid; place-items: center; width: 64px; height: 64px; border-radius: 50%; background: rgba(1, 33, 105, 0.45); color: #fff; pointer-events: none; animation: gira 2.6s ease-in-out infinite; }
@keyframes gira { 0%, 100% { transform: translateX(-50%) rotate(-10deg); } 50% { transform: translateX(-50%) rotate(10deg); } }
.bloquejar { position: absolute; z-index: 2; right: max(12px, calc((100% - 1170px) / 2)); bottom: 12px; display: grid; place-items: center; width: 40px; height: 40px; border-radius: 50%; border: none; background: #cfe3f6; color: #012169; cursor: pointer; box-shadow: 0 3px 10px rgba(0, 0, 0, 0.3); }
.bloquejar:hover { background: #fff; }

/* El cartell (com el del tauler): a l'esquerra, centrat en vertical */
.cartell { position: absolute; z-index: 2; left: max(14px, calc((100% - 1170px) / 2)); top: 50%; transform: translateY(-50%); width: 215px; padding: 12px 14px; border-radius: 8px; background: rgba(64, 92, 145, 0.92); color: #fff; box-shadow: 0 6px 18px rgba(0, 0, 0, 0.3); pointer-events: none; font-family: 'Figtree', 'Helvetica Neue', Arial, sans-serif; }
.cartell-cap { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; margin-bottom: 8px; }
.cartell-cap strong { font-size: 0.95rem; }
.cartell-cap span { font-size: 0.72rem; color: #d6e2f3; white-space: nowrap; }
.fila { display: flex; justify-content: space-between; align-items: center; gap: 10px; font-size: 0.85rem; padding: 3px 0; }
.fila b { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.fletxa { color: #fff; }
/* Mòbil: el mateix cartell, petit, a dalt a l'esquerra */
.mobil .cartell { top: 8px; left: 8px; transform: none; width: 150px; padding: 7px 9px; border-radius: 6px; }
.mobil .cartell-cap { margin-bottom: 4px; }
.mobil .cartell-cap strong { font-size: 0.78rem; }
.mobil .cartell-cap span { font-size: 0.6rem; }
.mobil .fila { font-size: 0.68rem; padding: 1px 0; gap: 6px; }
.mobil .bloquejar { width: 36px; height: 36px; right: 8px; bottom: 8px; }

/* EN GRAN */
.boia-gran { position: fixed; inset: 0; z-index: 10000; background: rgba(1, 20, 60, 0.75); display: flex; align-items: center; justify-content: center; padding: 24px; }
.boia-gran .marc { width: min(1300px, 100%); height: min(860px, 100%); display: flex; flex-direction: column; border-radius: 10px; overflow: hidden; background: #012169; box-shadow: 0 20px 50px rgba(0, 0, 0, 0.45); }
.boia-gran .barra { padding: 5px 6px 5px 12px; }
.pestanya { color: #012169; font-size: 0.8rem; font-weight: bold; text-decoration: none; white-space: nowrap; }
.pestanya:hover { text-decoration: underline; }
.boia-gran iframe { flex: 1; width: 100%; border: 0; background: #fff; }

@media (max-width: 768px) {
  .enllac-curt { display: none; }
  .boia-gran { padding: 0; }
  .boia-gran .marc { width: 100%; height: 100%; border-radius: 0; }
  .pestanya { display: none; }
}
</style>
