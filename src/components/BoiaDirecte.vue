<script setup>
// Boia del Somorrostro en directe: franja integrada sota el carrusel, amb el tauler 3D de l'ICM.
// - A l'ordinador es veu la boia amb la targeta del tauler (vent, temperatures...).
// - Al mòbil, la boia retallada pel centre i, a sota, les tres dades d'ara.
// - Per no atrapar el desplaçament de la pàgina, la boia es pot girar després de clicar-la/tocar-la un cop.
// - El botó ⤢ l'obre en gran (amb les dades), sense sortir de la web.
import { ref, watch, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { URL_BOIA_VISTA, URL_BOIA_COMPLETA } from '../utils/boia'
const { locale } = useI18n()

const consulta = window.matchMedia('(max-width: 768px)')
const esMobil = ref(consulta.matches)
const canviMida = (e) => { esMobil.value = e.matches }
consulta.addEventListener?.('change', canviMida)

const activa = ref(false)      // ja es pot girar la boia
const gran = ref(false)

// Les dades d'ara (vent, aigua, aire) per al mòbil; s'actualitzen cada 10 minuts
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
  clearInterval(intervalDades)
  consulta.removeEventListener?.('change', canviMida)
})
</script>

<template>
  <section class="franja-boia" :class="{ activa, mobil: esMobil }" :aria-label="$t('inicio.boia.titulo')">
    <div class="barra">
      <span class="punt" aria-hidden="true"></span>
      <span class="nom">{{ $t('inicio.boia.titulo') }}</span>
      <RouterLink :to="{ name: 'boia' }" class="enllac-curt">sio.icm.csic.es/boiasomorrostro</RouterLink>
      <button type="button" class="boto" :aria-label="$t('inicio.boia.veureGran')" :title="$t('inicio.boia.veureGran')" @click="gran = true">
        <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7" /></svg>
      </button>
    </div>
    <div class="vista">
      <iframe :src="URL_BOIA_VISTA" :title="$t('inicio.boia.titulo')" loading="lazy"></iframe>
      <!-- Capa transparent: deixa desplaçar la pàgina; en clicar-la, la boia ja es pot girar -->
      <button v-if="!activa" type="button" class="activar" :aria-label="$t('inicio.boia.girar')" :title="$t('inicio.boia.girar')" @click="activa = true"></button>
      <!-- Dibuix: mà amb fletxes que giren = la boia es pot girar -->
      <span v-if="!activa" class="pista-girar" aria-hidden="true">
        <svg viewBox="0 0 64 64" width="54" height="54" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 22a24 11 0 0 1 40 0" stroke-width="3" /><path d="M47 14l5 8-9 2" stroke-width="3" />
          <path d="M52 42a24 11 0 0 1-40 0" stroke-width="3" /><path d="M17 50l-5-8 9-2" stroke-width="3" />
          <path d="M29 47V30a3 3 0 0 1 6 0v9l7 1.5a3 3 0 0 1 2.3 3.4L43 52H31l-6-6.5a2.6 2.6 0 0 1 3.7-3.6z" fill="#fff" stroke="#012169" stroke-width="2.2" />
        </svg>
      </span>
      <span class="directe"><span class="punt petit" aria-hidden="true"></span>{{ $t('inicio.boia.directe') }}</span>
    </div>
    <!-- Al mòbil, les dades d'ara (a l'ordinador ja surten a la targeta del tauler) -->
    <dl v-if="esMobil && dades" class="dades">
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
  </section>

  <!-- EN GRAN: el tauler sencer, amb les dades, sense sortir de la web -->
  <Teleport to="body">
    <div v-if="gran" class="boia-gran" role="dialog" aria-modal="true" :aria-label="$t('inicio.boia.titulo')" @click.self="gran = false">
      <div class="marc">
        <div class="barra">
          <span class="punt" aria-hidden="true"></span>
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
.punt.petit { width: 6px; height: 6px; }
@keyframes batec { 0% { box-shadow: 0 0 0 0 rgba(61, 220, 132, 0.7); } 70% { box-shadow: 0 0 0 7px rgba(61, 220, 132, 0); } 100% { box-shadow: 0 0 0 0 rgba(61, 220, 132, 0); } }
@media (prefers-reduced-motion: reduce) { .punt, .pista-girar { animation: none; } }

/* Barra en blau cel, com el fons de Notícies */
.barra { display: flex; align-items: center; gap: 8px; padding: 7px max(10px, calc((100% - 1170px) / 2)); background: #cfe3f6; color: #012169; }
.nom { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: 'Figtree', 'Helvetica Neue', Arial, sans-serif; font-weight: 600; color: #012169; font-size: 0.95rem; }
.enllac-curt { color: #3d6a9e; font-size: 0.8rem; text-decoration: none; white-space: nowrap; }
.enllac-curt:hover { color: #012169; text-decoration: underline; }
.boto { flex: none; display: grid; place-items: center; width: 28px; height: 28px; border-radius: 50%; border: none; background: rgba(1, 33, 105, 0.1); color: #012169; cursor: pointer; padding: 0; }
.boto:hover { background: rgba(1, 33, 105, 0.22); }

/* FRANJA de punta a punta */
.franja-boia { border-top: 1px solid rgba(160, 196, 236, 0.6); border-bottom: 1px solid rgba(1, 33, 105, 0.18); background: #cfe3f6; }
.vista { position: relative; height: 400px; overflow: hidden; background: #0b2a66; }
/* Ordinador: el tauler a tota l'amplada (al 80 %), començant just sota els botons de dalt,
   de manera que es veu la targeta amb el vent i les temperatures i la boia al mig */
.vista iframe { position: absolute; left: 50%; top: 0; width: 125%; height: 720px; border: 0; transform-origin: top center; transform: translate(-50%, -73px) scale(0.8); }
/* Mòbil: retallat pels costats (sense la targeta ni els botons) i amb la boia al centre */
.mobil .vista { height: 270px; }
.mobil .vista iframe { top: 50%; width: calc(200% + 540px); height: 1160px; transform-origin: center; transform: translate(-50%, -50%) scale(0.5); }
.franja-boia:not(.activa) .vista iframe { pointer-events: none; }
.activar { position: absolute; inset: 0; z-index: 1; width: 100%; height: 100%; border: none; padding: 0; background: transparent; cursor: pointer; }
.pista-girar { position: absolute; left: 50%; bottom: 30px; transform: translateX(-50%); display: grid; place-items: center; width: 70px; height: 70px; border-radius: 50%; background: rgba(1, 33, 105, 0.45); color: #fff; pointer-events: none; animation: gira 2.6s ease-in-out infinite; }
@keyframes gira { 0%, 100% { transform: translateX(-50%) rotate(-10deg); } 50% { transform: translateX(-50%) rotate(10deg); } }
.directe { position: absolute; right: max(10px, calc((100% - 1170px) / 2)); bottom: 10px; display: inline-flex; align-items: center; gap: 6px; padding: 3px 8px; border-radius: 10px; background: #cfe3f6; color: #012169; font-size: 0.66rem; font-weight: bold; letter-spacing: 1.2px; text-transform: uppercase; pointer-events: none; }
.mobil .directe { right: auto; left: 8px; bottom: 8px; }

/* Les tres dades (mòbil) */
.dades { display: flex; justify-content: space-around; margin: 0; padding: 8px 6px; background: #cfe3f6; color: #012169; }
.dades div { display: flex; align-items: center; gap: 5px; }
.dades dt { display: flex; color: #3d6a9e; }
.dades dd { margin: 0; display: flex; align-items: center; gap: 3px; font-weight: bold; font-size: 0.86rem; white-space: nowrap; }
.fletxa { color: #0086c0; }

/* EN GRAN */
.boia-gran { position: fixed; inset: 0; z-index: 10000; background: rgba(1, 20, 60, 0.75); display: flex; align-items: center; justify-content: center; padding: 24px; }
.boia-gran .marc { width: min(1300px, 100%); height: min(860px, 100%); display: flex; flex-direction: column; border-radius: 10px; overflow: hidden; background: #012169; box-shadow: 0 20px 50px rgba(0, 0, 0, 0.45); }
.boia-gran .barra { padding: 6px 6px 6px 12px; }
.pestanya { color: #012169; font-size: 0.82rem; font-weight: bold; text-decoration: none; white-space: nowrap; }
.pestanya:hover { text-decoration: underline; }
.boia-gran iframe { flex: 1; width: 100%; border: 0; background: #fff; }

@media (max-width: 768px) {
  .enllac-curt { display: none; }
  .boia-gran { padding: 0; }
  .boia-gran .marc { width: 100%; height: 100%; border-radius: 0; }
  .pestanya { display: none; }
}
</style>
