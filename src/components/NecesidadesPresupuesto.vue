<script setup>
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { traducirError } from '../i18n'
import { peticionIntranet } from '../utils/diario'

// Petició de pressupost anual: durant l'any cadascú hi apunta el que caldrà comprar (instruments,
// informàtica, maquinària, fungible...) amb el preu aproximat i per què. Quan toca demanar el
// pressupost, està tot recollit per any, categoria i prioritat, i es pot descarregar o imprimir.
const props = defineProps({ sesion: { type: Object, required: true } })
const emit = defineEmits(['sesion-caducada'])
const { t, locale } = useI18n()
const api = (url, opciones) => peticionIntranet(url, opciones, () => emit('sesion-caducada'))
const json = (metodo, cuerpo) => ({ method: metodo, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) })

// Només material inventariable (instruments, informàtica, màquines...)
const CATEGORIAS = ['instrumentacio', 'informatica', 'maquinaria', 'vehicles', 'altres']
const ICONOS = { instrumentacio: '🔧', informatica: '💻', maquinaria: '🛠️', vehicles: '🚤', altres: '📌' }
const PRIORIDADES = ['alta', 'mitjana', 'baixa']
const ESTADOS = ['proposta', 'inclosa', 'aprovada', 'denegada', 'comprada']

const lista = ref([])
const usuarios = ref([])
const error = ref('')
const mensaje = ref('')
// Petició oberta (la decideix el servidor segons la data de tancament) i data de tancament
const anyoAbierto = ref(null)
const cierre = ref('')
const anyo = ref(null)          // l'any que es mira (els altres, només per consultar l'històric)
const cerrado = computed(() => anyoAbierto.value !== null && anyo.value !== anyoAbierto.value)
const fechaLarga = (iso) => iso ? new Intl.DateTimeFormat(locale.value, { day: 'numeric', month: 'long', year: 'numeric' }).format(new Date(iso + 'T12:00:00')) : ''
const vacio = () => ({ id: null, anyo: anyoAbierto.value, concepto: '', categoria: 'instrumentacio', tipo: 'inventariable', cantidad: 1, precio: '',
  prioridad: 'mitjana', justificacion: '', enlace: '', solicitante_id: props.sesion.usuario_id || '', estado: 'proposta', importe_aprobado: '' })
const form = ref(null)

const euros = (n) => new Intl.NumberFormat(locale.value, { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 }).format(n || 0)
const cargar = async () => {
  const r = await api('/api/necesidades')
  if (!r.ok) { error.value = t('intranet.comun.errorDesconocido'); return }
  const d = await r.json(); lista.value = d.necesidades; usuarios.value = d.usuarios
  anyoAbierto.value = d.anyo_abierto; cierre.value = d.cierre
  if (anyo.value === null) anyo.value = d.anyo_abierto
}
onMounted(cargar)

const anyos = computed(() => [...new Set([anyoAbierto.value, ...lista.value.map(n => n.anyo)].filter(Boolean))].sort((a, b) => b - a))
const delAnyo = computed(() => lista.value.filter(n => n.anyo === anyo.value))
const vigentes = computed(() => delAnyo.value.filter(n => n.estado !== 'denegada'))
const grupos = computed(() => CATEGORIAS.map(c => {
  const items = delAnyo.value.filter(n => n.categoria === c)
  return { categoria: c, items, total: items.filter(n => n.estado !== 'denegada').reduce((s, n) => s + n.importe, 0) }
}).filter(g => g.items.length))
const total = computed(() => vigentes.value.reduce((s, n) => s + n.importe, 0))
const porPrioridad = computed(() => Object.fromEntries(PRIORIDADES.map(p => [p, vigentes.value.filter(n => n.prioridad === p).reduce((s, n) => s + n.importe, 0)])))
const aprobado = computed(() => delAnyo.value.filter(n => ['aprovada', 'comprada'].includes(n.estado)).reduce((s, n) => s + (n.importe_aprobado ?? n.importe), 0))

const nueva = () => { error.value = ''; mensaje.value = ''; form.value = vacio() }
const editar = (n) => { error.value = ''; mensaje.value = ''; form.value = { ...n, importe_aprobado: n.importe_aprobado ?? '' } }
const guardar = async () => {
  const f = form.value
  const r = await api(f.id ? `/api/necesidades/${f.id}` : '/api/necesidades', json(f.id ? 'PUT' : 'POST', f))
  const d = await r.json().catch(() => ({}))
  if (!r.ok) { error.value = traducirError(d.error) || t('intranet.comun.noGuardado'); return }
  lista.value = d.necesidades; usuarios.value = d.usuarios
  anyo.value = anyoAbierto.value; form.value = null
  mensaje.value = t('intranet.necesidades.guardada')
}
const cambiarEstado = async (n, estado) => {
  const r = await api(`/api/necesidades/${n.id}`, json('PUT', { estado }))
  if (r.ok) { const d = await r.json(); lista.value = d.necesidades }
}
const borrar = async (n) => {
  if (!confirm(t('intranet.necesidades.confirmarBorrar', { concepto: n.concepto }))) return
  const r = await api(`/api/necesidades/${n.id}`, { method: 'DELETE' })
  if (r.ok) { lista.value = (await r.json()).necesidades } else error.value = t('intranet.comun.noBorrado')
}

// ---------- Exportar per presentar la petició ----------
const filasExport = () => delAnyo.value.filter(n => n.estado !== 'denegada')
const csv = () => {
  const cab = ['categoria', 'concepto', 'cantidad', 'precio', 'importe', 'prioridad', 'estado', 'solicitante', 'justificacion', 'enlace'].map(k => t('intranet.necesidades.col.' + k))
  const esc = (v) => `"${String(v ?? '').replace(/"/g, '""').replace(/\r?\n/g, ' ')}"`
  const num = (v) => String(v ?? '').replace('.', ',')
  const filas = filasExport().map(n => [t('intranet.necesidades.cat.' + n.categoria), n.concepto, n.cantidad,
    num(n.precio), num(n.importe), t('intranet.necesidades.prio.' + n.prioridad), t('intranet.necesidades.estado.' + n.estado), n.solicitante || '', n.justificacion, n.enlace])
  const texto = '﻿' + [cab, ...filas].map(f => f.map((v, i) => [2, 3, 4].includes(i) ? v : esc(v)).join(';')).join('\r\n')
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([texto], { type: 'text/csv;charset=utf-8' }))
  a.download = `peticio_pressupost_SIO_${anyo.value}.csv`
  a.click()
}
const escH = (s) => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]))
const imprimir = () => {
  const w = window.open('', '_blank')
  if (!w) return
  const bloques = grupos.value.map(g => {
    const items = g.items.filter(n => n.estado !== 'denegada')
    if (!items.length) return ''
    return `<h2>${escH(t('intranet.necesidades.cat.' + g.categoria))} <small>${escH(euros(g.total))}</small></h2><table><tr><th>${escH(t('intranet.necesidades.col.concepto'))}</th><th>${escH(t('intranet.necesidades.col.cantidad'))}</th><th>${escH(t('intranet.necesidades.col.importe'))}</th><th>${escH(t('intranet.necesidades.col.prioridad'))}</th><th>${escH(t('intranet.necesidades.col.justificacion'))}</th></tr>`
      + items.map(n => `<tr><td><b>${escH(n.concepto)}</b></td><td>${n.cantidad} × ${escH(euros(n.precio))}</td><td><b>${escH(euros(n.importe))}</b></td><td>${escH(t('intranet.necesidades.prio.' + n.prioridad))}</td><td>${escH(n.justificacion)}</td></tr>`).join('') + '</table>'
  }).join('')
  w.document.write(`<!doctype html><html lang="${locale.value}"><head><meta charset="utf-8"><title>${escH(t('intranet.necesidades.tituloImpr', { anyo: anyo.value }))}</title><style>
    body{font-family:Arial,sans-serif;color:#222;max-width:900px;margin:30px auto;padding:0 20px} h1{color:#012169;font-size:1.4rem} h2{color:#012169;font-size:1.05rem;margin-top:22px;border-bottom:2px solid #012169}
    h2 small{float:right;color:#333} table{border-collapse:collapse;width:100%;font-size:.85rem} td,th{border:1px solid #ccc;padding:5px 7px;text-align:left;vertical-align:top} .total{font-size:1.1rem;margin-top:20px}</style></head><body>
    <h1>${escH(t('intranet.necesidades.tituloImpr', { anyo: anyo.value }))}</h1><p>${escH(t('intranet.necesidades.servicio'))}</p>
    ${bloques}<p class="total"><b>${escH(t('intranet.necesidades.total'))}: ${escH(euros(total.value))}</b> · ${PRIORIDADES.map(p => escH(t('intranet.necesidades.prio.' + p)) + ': ' + escH(euros(porPrioridad.value[p]))).join(' · ')}</p>
    <script>setTimeout(function(){print()},300)<\/script></body></html>`)
  w.document.close()
}
</script>

<template>
  <div class="panel-nec">
    <div class="cabecera">
      <div>
        <h2>📋 {{ $t('intranet.necesidades.titulo') }}</h2>
        <p class="ayuda">{{ $t('intranet.necesidades.ayuda') }}</p>
      </div>
      <button v-if="!form && !cerrado" type="button" class="btn-principal" @click="nueva">＋ {{ $t('intranet.necesidades.nueva') }}</button>
    </div>
    <p v-if="mensaje" class="ok" role="status">{{ mensaje }}</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <!-- Formulari -->
    <form v-if="form" class="form-nec" @submit.prevent="guardar">
      <p class="nota-anyo">{{ $t('intranet.necesidades.vaA', { anyo: anyoAbierto, fecha: fechaLarga(cierre) }) }}</p>
      <div class="fila">
        <label class="ancho">{{ $t('intranet.necesidades.col.concepto') }}
          <input v-model="form.concepto" maxlength="200" required :placeholder="$t('intranet.necesidades.conceptoPh')"></label>
      </div>
      <div class="fila">
        <label>{{ $t('intranet.necesidades.col.categoria') }}
          <select v-model="form.categoria"><option v-for="c in CATEGORIAS" :key="c" :value="c">{{ ICONOS[c] }} {{ $t('intranet.necesidades.cat.' + c) }}</option></select></label>
        <label class="corto">{{ $t('intranet.necesidades.col.cantidad') }}<input v-model.number="form.cantidad" type="number" min="1" max="9999" required></label>
        <label class="corto">{{ $t('intranet.necesidades.col.precio') }}<input v-model="form.precio" type="number" min="0" step="0.01" inputmode="decimal" placeholder="0"></label>
        <label>{{ $t('intranet.necesidades.col.prioridad') }}
          <select v-model="form.prioridad"><option v-for="p in PRIORIDADES" :key="p" :value="p">{{ $t('intranet.necesidades.prio.' + p) }}</option></select></label>
        <label>{{ $t('intranet.necesidades.col.solicitante') }}
          <select v-model="form.solicitante_id"><option v-for="u in usuarios" :key="u.id" :value="u.id">{{ u.nombre }}</option></select></label>
      </div>
      <label class="bloque">{{ $t('intranet.necesidades.col.justificacion') }}
        <textarea v-model="form.justificacion" rows="3" maxlength="3000" :placeholder="$t('intranet.necesidades.justificacionPh')"></textarea></label>
      <div class="fila">
        <label class="ancho">{{ $t('intranet.necesidades.col.enlace') }}<input v-model="form.enlace" maxlength="500" :placeholder="$t('intranet.necesidades.enlacePh')"></label>
        <template v-if="form.id">
          <label>{{ $t('intranet.necesidades.col.estado') }}
            <select v-model="form.estado"><option v-for="e in ESTADOS" :key="e" :value="e">{{ $t('intranet.necesidades.estado.' + e) }}</option></select></label>
          <label class="corto">{{ $t('intranet.necesidades.importeAprobado') }}<input v-model="form.importe_aprobado" type="number" min="0" step="0.01" placeholder="—"></label>
        </template>
      </div>
      <p class="nota">{{ $t('intranet.necesidades.importeCalc', { importe: euros((Number(form.cantidad) || 0) * (Number(form.precio) || 0)) }) }}</p>
      <div class="botones">
        <button type="submit" class="btn-principal">{{ $t('intranet.comun.guardar') }}</button>
        <button type="button" class="btn-mini" @click="form = null">{{ $t('intranet.comun.cancelar') }}</button>
      </div>
    </form>

    <!-- Any i resum -->
    <div class="barra">
      <label class="selector-anyo">{{ $t('intranet.necesidades.peticionDe') }}
        <select v-model.number="anyo" @change="form = null"><option v-for="a in anyos" :key="a" :value="a">{{ a }}{{ a === anyoAbierto ? ' · ' + $t('intranet.necesidades.oberta') : ' · ' + $t('intranet.necesidades.historic') }}</option></select></label>
      <button type="button" class="btn-mini" :disabled="!delAnyo.length" @click="csv">⬇️ Excel (CSV)</button>
      <button type="button" class="btn-mini" :disabled="!delAnyo.length" @click="imprimir">🖨️ {{ $t('intranet.necesidades.imprimir') }}</button>
    </div>
    <p v-if="anyoAbierto && !cerrado" class="avis obert">🟢 {{ $t('intranet.necesidades.obertaFins', { anyo: anyoAbierto, fecha: fechaLarga(cierre) }) }}</p>
    <p v-else-if="cerrado" class="avis tancat">🔒 {{ $t('intranet.necesidades.tancada', { anyo }) }}</p>
    <div v-if="delAnyo.length" class="resumen">
      <div><span>{{ $t('intranet.necesidades.total') }}</span><strong>{{ euros(total) }}</strong></div>
      <div v-for="p in PRIORIDADES" :key="p" :class="'p-' + p"><span>{{ $t('intranet.necesidades.prio.' + p) }}</span><strong>{{ euros(porPrioridad[p]) }}</strong></div>
      <div class="aprob"><span>{{ $t('intranet.necesidades.aprobado') }}</span><strong>{{ euros(aprobado) }}</strong></div>
    </div>
    <p v-else class="vacio">{{ $t('intranet.necesidades.ninguna', { anyo }) }}</p>

    <!-- Per categories -->
    <section v-for="g in grupos" :key="g.categoria" class="grupo">
      <h3>{{ ICONOS[g.categoria] }} {{ $t('intranet.necesidades.cat.' + g.categoria) }} <small>{{ euros(g.total) }}</small></h3>
      <div v-for="n in g.items" :key="n.id" class="item" :class="['p-' + n.prioridad, { denegada: n.estado === 'denegada' }]">
        <div class="principal">
          <strong>{{ n.concepto }}</strong>
          <small>{{ n.cantidad }} × {{ euros(n.precio) }}<template v-if="n.solicitante"> · {{ n.solicitante }}</template>
            <template v-if="n.enlace"> · <a v-if="/^https?:\/\//.test(n.enlace)" :href="n.enlace" target="_blank" rel="noopener">🔗</a><template v-else>{{ n.enlace }}</template></template></small>
          <p v-if="n.justificacion" class="just">{{ n.justificacion }}</p>
        </div>
        <span class="prio" :class="n.prioridad">{{ $t('intranet.necesidades.prio.' + n.prioridad) }}</span>
        <strong class="importe">{{ euros(n.importe) }}</strong>
        <select class="estado" :class="n.estado" :value="n.estado" :aria-label="$t('intranet.necesidades.col.estado')" @change="cambiarEstado(n, $event.target.value)">
          <option v-for="e in ESTADOS" :key="e" :value="e">{{ $t('intranet.necesidades.estado.' + e) }}</option>
        </select>
        <span class="acc">
          <button v-if="!cerrado" type="button" class="btn-mini" :aria-label="$t('intranet.comun.editar')" @click="editar(n)">✏️</button>
          <button v-if="n.puede_borrar && !cerrado" type="button" class="btn-mini peligro" :aria-label="$t('intranet.comun.borrar')" @click="borrar(n)">🗑️</button>
        </span>
      </div>
    </section>
  </div>
</template>

<style scoped>
.panel-nec { background: white; border-radius: 10px; padding: 25px; box-shadow: 0 4px 15px rgba(0,0,0,0.05); border-top: 4px solid #012169; }
.cabecera { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; flex-wrap: wrap; }
h2 { margin: 0 0 4px; color: #012169; }
.ayuda { color: #555; font-size: 0.9rem; margin: 0 0 12px; max-width: 760px; }
.ok { color: #198754; font-weight: bold; }
.error { color: #b02a37; font-weight: bold; }
.vacio { color: #666; font-style: italic; }
.nota { color: #666; font-size: 0.85rem; margin: 4px 0 8px; }
.form-nec { background: #f4f7f9; border: 1px solid #dde3ea; border-radius: 8px; padding: 14px 16px; margin-bottom: 16px; }
.fila { display: flex; gap: 12px; flex-wrap: wrap; align-items: flex-end; margin-bottom: 10px; }
.fila label, .bloque { display: flex; flex-direction: column; gap: 4px; font-size: 0.85rem; color: #333; }
.bloque { margin-bottom: 10px; }
.ancho { flex: 1; min-width: 240px; }
.corto { width: 110px; }
input, select, textarea { font: inherit; padding: 7px 8px; border: 1px solid #ccd5df; border-radius: 4px; background: white; }
textarea { width: 100%; box-sizing: border-box; }
.botones, .barra { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.barra { margin: 6px 0 12px; }
.avis { margin: 0 0 14px; padding: 9px 12px; border-radius: 6px; font-size: 0.9rem; }
.avis.obert { background: #e6f4ea; color: #1e6b34; }
.avis.tancat { background: #eef1f4; color: #3d4a5c; }
.nota-anyo { margin: 0 0 10px; font-weight: bold; color: #012169; font-size: 0.9rem; }
.selector-anyo { display: flex; gap: 8px; align-items: center; font-weight: bold; color: #012169; }
.selector-anyo select { font-weight: bold; color: #012169; border: 2px solid #012169; }
.resumen { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 16px; }
.resumen div { background: #f4f7f9; border-radius: 8px; padding: 8px 14px; display: flex; flex-direction: column; min-width: 120px; border-top: 3px solid #012169; }
.resumen span { font-size: 0.78rem; color: #555; }
.resumen strong { font-size: 1.25rem; color: #012169; }
.resumen .p-alta { border-top-color: #c62828; } .resumen .p-mitjana { border-top-color: #f0a640; } .resumen .p-baixa { border-top-color: #9aa5b4; }
.resumen .aprob { border-top-color: #198754; }
.grupo h3 { color: #012169; font-size: 1.05rem; margin: 16px 0 8px; display: flex; justify-content: space-between; border-bottom: 2px solid #e3e8ee; padding-bottom: 4px; }
.grupo h3 small { color: #333; }
.item { display: grid; grid-template-columns: 1fr auto 100px 130px auto; gap: 10px; align-items: center; padding: 8px 10px; border-left: 4px solid #9aa5b4; background: #fafbfc; border-radius: 6px; margin-bottom: 6px; }
.item.p-alta { border-left-color: #c62828; } .item.p-mitjana { border-left-color: #f0a640; }
.item.denegada { opacity: 0.55; }
.item.denegada .principal strong { text-decoration: line-through; }
.principal { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.principal strong { color: #012169; }
.principal small { color: #666; }
.just { margin: 2px 0 0; font-size: 0.85rem; color: #444; }
.prio { font-size: 0.75rem; font-weight: bold; border-radius: 10px; padding: 2px 8px; background: #eef1f4; }
.prio.alta { background: #fde8ea; color: #b02a37; } .prio.mitjana { background: #fff4e5; color: #7a4300; }
.importe { text-align: right; color: #012169; }
.estado { font-size: 0.82rem; padding: 4px 6px; }
.estado.aprovada, .estado.comprada { background: #e6f4ea; } .estado.denegada { background: #fde8ea; } .estado.inclosa { background: #eef4fb; }
.acc { display: flex; gap: 4px; }
.btn-principal { background: #012169; color: white; border: none; padding: 9px 16px; border-radius: 4px; font-weight: bold; cursor: pointer; }
.btn-mini { background: #f4f7f9; border: 1px solid #d0d7de; border-radius: 4px; padding: 5px 10px; cursor: pointer; font-size: 0.85rem; }
.btn-mini:disabled { opacity: 0.5; cursor: default; }
.btn-mini.peligro { color: #b02a37; }
@media (max-width: 760px) {
  .panel-nec { padding: 16px; }
  .item { grid-template-columns: 1fr auto; }
  .item .estado { grid-column: 1; }
}
</style>
