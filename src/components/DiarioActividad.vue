<script setup>
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { traducirError } from '../i18n'
import { QuillEditor } from '@vueup/vue-quill'
import 'quill/dist/quill.snow.css' // estils de Quill 2 (els de vue-quill són de Quill 1 i no pinten bé llistes ni codi)
import { TIPOS_NOTA, tipoNota, fechaCorta, hoyIso, peticionIntranet, INTERVALOS_HORAS, intervaloHoras } from '../utils/diario'
import { limpiarHtml } from '../utils/limpiarHtml'

// Diario de actividad del equipo: cada nota es algo que se ha hecho (fecha,
// proyecto opcional, tipo y texto). Sirve para la memoria semestral y, las
// marcadas como públicas, más adelante para el diario de campaña de la web.
const props = defineProps({ sesion: { type: Object, required: true } })
const { t, locale } = useI18n()
const emit = defineEmits(['sesion-caducada'])
const api = (url, opciones) => peticionIntranet(url, opciones, () => emit('sesion-caducada'))

const notas = ref([])
const proyectos = ref([])
const cargando = ref(true)
const error = ref('')

const filtros = ref({ desde: '', hasta: '', proyecto: '', tipo: '', autor: '' })
const notaVacia = () => ({ id: null, fecha: hoyIso(), titulo: '', tipo: 'altres', proyecto_id: '', visibilidad: 'interna', texto: '', horas: '', para: '', participantes: [] })

// Participants: altres persones que hi han treballat, o tot l'equip («*»)
const persones = ref([])
const carregarPersones = async () => {
  try { const r = await fetch('/api/notas/personas'); if (r.ok) persones.value = await r.json() } catch { /* sense llista */ }
}
const totEquip = computed(() => formulario.value?.participantes.includes('*'))
const personesPerAfegir = computed(() => {
  const f = formulario.value
  if (!f || totEquip.value) return []
  return persones.value.filter(p => p.nombre !== props.sesion.nombre && !f.participantes.includes(p.nombre))
})
const afegirParticipant = (e) => {
  const nom = e.target.value
  if (nom && !formulario.value.participantes.includes(nom)) formulario.value.participantes.push(nom)
  e.target.value = ''
}
const treureParticipant = (nom) => { formulario.value.participantes = formulario.value.participantes.filter(x => x !== nom) }
const posarTotEquip = () => { formulario.value.participantes = ['*'] }
// Text dels participants d'una nota: «amb Nina, Brian» o «tot l'equip»
const textParticipants = (nota) => {
  const p = nota.participantes || []
  if (!p.length) return ''
  return p.includes('*') ? t('intranet.diario.totEquip') : t('intranet.diario.amb', { noms: p.join(', ') })
}
const hiParticipa = (nota, nom) => nota.autor === nom || (nota.participantes || []).includes(nom) || (nota.participantes || []).includes('*')
const formulario = ref(null) // null = cerrado; si no, la nota que se está escribiendo
const guardando = ref(false)
const errorFormulario = ref('')

const opcionsEditor = [
  [{ header: [3, false] }],
  ['bold', 'italic', 'underline'],
  [{ list: 'ordered' }, { list: 'bullet' }],
  ['link'],
  ['clean']
]

// «Per a»: els que ja s'han fet servir, per no haver-los d'escriure cada vegada
const destinatarios = computed(() => [...new Set(notas.value.map(n => n.para).filter(Boolean))].sort((a, b) => a.localeCompare(b)))

const autores = computed(() => [...new Set(notas.value.flatMap(n => [n.autor, ...(n.participantes || []).filter(p => p !== '*')]))].sort())

// Filtros de proyecto, tipo y autor (sirven para las dos vistas)
const cumpleFiltros = (n) => {
  const f = filtros.value
  if (f.proyecto === 'ninguno' && n.proyecto_id !== null) return false
  if (f.proyecto && f.proyecto !== 'ninguno' && String(n.proyecto_id) !== f.proyecto) return false
  if (f.tipo && n.tipo !== f.tipo) return false
  if (f.autor && !hiParticipa(n, f.autor)) return false
  return true
}

// Vista de lista: además, filtro por fechas
const notasFiltradas = computed(() => notas.value.filter(n => {
  const f = filtros.value
  if (f.desde && n.fecha < f.desde) return false
  if (f.hasta && n.fecha > f.hasta) return false
  return cumpleFiltros(n)
}))

// ---------- VISTA DE CALENDARIO ----------
const CLAVE_VISTA = 'sio_diario_vista'
const leerVista = () => { try { return localStorage.getItem(CLAVE_VISTA) || 'calendario' } catch { return 'calendario' } }
const vista = ref(leerVista()) // 'calendario' o 'lista'
const cambiarVista = (v) => { vista.value = v; try { localStorage.setItem(CLAVE_VISTA, v) } catch { /* sin almacenamiento */ } }

const hoy = hoyIso()
const aIso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const primerDiaMes = (iso) => { const [a, m] = iso.split('-').map(Number); return new Date(a, m - 1, 1) }
const mesVisible = ref(primerDiaMes(hoy))
const diaSeleccionado = ref(hoy)

const nombreMes = computed(() => {
  const texto = new Intl.DateTimeFormat(locale.value, { month: 'long', year: 'numeric' }).format(mesVisible.value)
  return texto.charAt(0).toUpperCase() + texto.slice(1)
})
const fechaLarga = (iso) => {
  const [a, m, d] = iso.split('-').map(Number)
  return new Intl.DateTimeFormat(locale.value, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }).format(new Date(a, m - 1, d))
}
const DIAS_SEMANA = computed(() => t('intranet.comun.diasSemana').split(','))

const moverMes = (salto) => {
  const d = mesVisible.value
  mesVisible.value = new Date(d.getFullYear(), d.getMonth() + salto, 1)
}
const irAHoy = () => { mesVisible.value = primerDiaMes(hoy); diaSeleccionado.value = hoy }

const notasPorDia = computed(() => {
  const mapa = {}
  for (const n of notas.value) if (cumpleFiltros(n)) (mapa[n.fecha] ||= []).push(n)
  return mapa
})

// Celdas del mes, empezando en lunes (con los días del mes anterior/siguiente para completar semanas)
const celdas = computed(() => {
  const primero = mesVisible.value
  const desfase = (primero.getDay() + 6) % 7
  const diasMes = new Date(primero.getFullYear(), primero.getMonth() + 1, 0).getDate()
  const total = Math.ceil((desfase + diasMes) / 7) * 7
  return Array.from({ length: total }, (_, i) => {
    const d = new Date(primero.getFullYear(), primero.getMonth(), 1 - desfase + i)
    const iso = aIso(d)
    return { iso, dia: d.getDate(), delMes: d.getMonth() === primero.getMonth(), notas: notasPorDia.value[iso] || [] }
  })
})

// En clicar un dia s'obre una finestra amb les seves notes (també surten a sota)
const ventanaDia = ref(false)
const seleccionarDia = (celda) => {
  diaSeleccionado.value = celda.iso
  if (!celda.delMes) mesVisible.value = primerDiaMes(celda.iso)
  ventanaDia.value = true
}
const notasVentana = computed(() => notasPorDia.value[diaSeleccionado.value] || [])
const teclaVentana = (ev) => { if (ev.key === 'Escape') ventanaDia.value = false }
watch(ventanaDia, (abierta) => {
  if (abierta) window.addEventListener('keydown', teclaVentana)
  else window.removeEventListener('keydown', teclaVentana)
})
onBeforeUnmount(() => window.removeEventListener('keydown', teclaVentana))
const desdeVentana = (accion, ...args) => {
  ventanaDia.value = false
  accion(...args)
}

// Notas que se muestran debajo: en lista, las filtradas; en calendario, las del día elegido
const notasMostradas = computed(() => vista.value === 'lista'
  ? notasFiltradas.value
  : (notasPorDia.value[diaSeleccionado.value] || []))

const puedeEditar = (nota) => props.sesion.es_admin || (nota.usuario_id !== null && nota.usuario_id === props.sesion.usuario_id)

const cargar = async () => {
  cargando.value = true
  error.value = ''
  try {
    const [rn, rp] = await Promise.all([api('/api/notas'), api('/api/proyectos')])
    if (!rn.ok || !rp.ok) throw new Error()
    notas.value = await rn.json()
    proyectos.value = (await rp.json()).sort((a, b) => a.titulo.localeCompare(b.titulo))
  } catch {
    error.value = t('intranet.diario.errorCarga')
  } finally {
    cargando.value = false
  }
}

onMounted(() => { cargar(); carregarPersones() })

const nuevaNota = (fecha) => {
  errorFormulario.value = ''
  formulario.value = notaVacia()
  if (typeof fecha === 'string') formulario.value.fecha = fecha
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

const editarNota = (nota) => {
  errorFormulario.value = ''
  formulario.value = {
    id: nota.id, fecha: nota.fecha, titulo: nota.titulo, tipo: nota.tipo,
    proyecto_id: nota.proyecto_id === null ? '' : String(nota.proyecto_id),
    visibilidad: nota.visibilidad, texto: nota.texto, horas: nota.horas || '', para: nota.para || '',
    participantes: [...(nota.participantes || [])]
  }
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

const guardar = async () => {
  errorFormulario.value = ''
  if (!formulario.value.titulo.trim()) {
    errorFormulario.value = t('intranet.diario.faltaTitulo')
    return
  }
  guardando.value = true
  try {
    const { id, ...datos } = formulario.value
    const respuesta = await api(id ? `/api/notas/${id}` : '/api/notas', {
      method: id ? 'PUT' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(datos)
    })
    if (!respuesta.ok) {
      const d = await respuesta.json().catch(() => ({}))
      errorFormulario.value = traducirError(d.error) || t('intranet.diario.noGuardada')
      return
    }
    // En el calendario, se va al día de la nota guardada
    diaSeleccionado.value = datos.fecha
    mesVisible.value = primerDiaMes(datos.fecha)
    formulario.value = null
    await cargar()
  } catch {
    errorFormulario.value = t('intranet.panel.sinConexion')
  } finally {
    guardando.value = false
  }
}

const borrar = async (nota) => {
  if (!confirm(t('intranet.diario.confirmarBorrar', { titulo: nota.titulo }))) return
  const respuesta = await api(`/api/notas/${nota.id}`, { method: 'DELETE' })
  if (respuesta.ok) await cargar()
  else alert(t('intranet.diario.noBorrada'))
}

// Aprobar o retirar de la web (solo administradores)
const cambiarPublicacion = async (nota, publicada) => {
  const respuesta = await api(`/api/notas/${nota.id}/publicacion`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ publicada })
  })
  if (respuesta.ok) await cargar()
  else alert(t('intranet.diario.noPublicacion'))
}

// Fotos: se añaden a una nota ya guardada
const subiendoFotos = ref(null) // id de la nota a la que se están subiendo
const subirFotos = async (nota, evento) => {
  const ficheros = [...evento.target.files]
  evento.target.value = ''
  if (!ficheros.length) return
  const datos = new FormData()
  ficheros.forEach(f => datos.append('fotos', f))
  subiendoFotos.value = nota.id
  try {
    const respuesta = await api(`/api/notas/${nota.id}/fotos`, { method: 'POST', body: datos })
    const d = await respuesta.json().catch(() => ({}))
    if (!respuesta.ok) alert(traducirError(d.error) || (respuesta.status === 413 ? t('intranet.diario.fotosPesadas') : t('intranet.diario.fotosNoSubidas')))
    else if (d.rechazadas?.length) alert(t('intranet.diario.fotosRechazadas', { lista: d.rechazadas.join(', ') }))
    await cargar()
  } finally {
    subiendoFotos.value = null
  }
}

const borrarFoto = async (fotoId) => {
  if (!confirm(t('intranet.diario.confirmarBorrarFoto'))) return
  const respuesta = await api(`/api/fotos/${fotoId}`, { method: 'DELETE' })
  if (respuesta.ok) await cargar()
  else alert(t('intranet.diario.fotoNoBorrada'))
}

const limpiarFiltros = () => { filtros.value = { desde: '', hasta: '', proyecto: '', tipo: '', autor: '' } }
</script>

<template>
  <div class="diario">
    <div class="cabecera">
      <h2>{{ $t('intranet.diario.titulo') }}</h2>
      <div class="cabecera-botones">
        <div class="selector-vista" role="group" :aria-label="$t('intranet.diario.vista')">
          <button type="button" :class="{ activo: vista === 'calendario' }" :aria-pressed="vista === 'calendario'" @click="cambiarVista('calendario')">{{ $t('intranet.diario.calendario') }}</button>
          <button type="button" :class="{ activo: vista === 'lista' }" :aria-pressed="vista === 'lista'" @click="cambiarVista('lista')">{{ $t('intranet.diario.lista') }}</button>
        </div>
        <button v-if="!formulario" class="btn-principal" @click="nuevaNota(vista === 'calendario' ? diaSeleccionado : undefined)">{{ $t('intranet.diario.nueva') }}</button>
      </div>
    </div>
    <p class="ayuda">{{ $t('intranet.diario.ayuda') }}</p>

    <!-- FORMULARIO -->
    <form v-if="formulario" class="formulario" @submit.prevent="guardar">
      <h3>{{ $t(formulario.id ? 'intranet.diario.editar' : 'intranet.diario.nuevaTitulo') }}</h3>
      <div class="fila">
        <label>{{ $t('intranet.diario.fecha') }}
          <input type="date" v-model="formulario.fecha" required>
        </label>
        <label class="ancho">{{ $t('intranet.diario.tituloCampo') }}
          <input type="text" v-model="formulario.titulo" maxlength="200" :placeholder="$t('intranet.diario.tituloPh')" required>
        </label>
      </div>
      <div class="fila">
        <label>{{ $t('intranet.diario.tipo') }}
          <select v-model="formulario.tipo">
            <option v-for="t in TIPOS_NOTA" :key="t.valor" :value="t.valor">{{ t.etiqueta }}</option>
          </select>
        </label>
        <label class="ancho">{{ $t('intranet.diario.proyecto') }}
          <select v-model="formulario.proyecto_id">
            <option value="">{{ $t('intranet.diario.sinProyectoGeneral') }}</option>
            <option v-for="p in proyectos" :key="p.id" :value="String(p.id)">{{ p.titulo }}</option>
          </select>
        </label>
        <label>{{ $t('intranet.diario.tiempo') }}
          <select v-model="formulario.horas">
            <option value="">{{ $t('intranet.diario.noIndico') }}</option>
            <option v-for="i in INTERVALOS_HORAS" :key="i.valor" :value="i.valor">{{ i.etiqueta }}</option>
          </select>
        </label>
        <label class="ancho">{{ $t('intranet.diario.para') }}
          <input type="text" v-model="formulario.para" maxlength="100" list="diari-destinataris" :placeholder="$t('intranet.diario.paraPh')">
          <datalist id="diari-destinataris"><option v-for="d in destinatarios" :key="d" :value="d"></option></datalist>
        </label>
      </div>
      <!-- Qui hi ha participat (a més de qui escriu la nota) -->
      <div class="participants">
        <span class="titol-participants">{{ $t('intranet.diario.participants') }}</span>
        <span v-if="totEquip" class="chip-persona equip">👥 {{ $t('intranet.diario.totEquipNom') }}
          <button type="button" :aria-label="$t('intranet.diario.treure', { nom: $t('intranet.diario.totEquipNom') })" @click="formulario.participantes = []">✕</button>
        </span>
        <span v-for="nom in formulario.participantes.filter(x => x !== '*')" :key="nom" class="chip-persona">{{ nom }}
          <button type="button" :aria-label="$t('intranet.diario.treure', { nom })" @click="treureParticipant(nom)">✕</button>
        </span>
        <template v-if="!totEquip">
          <select v-if="personesPerAfegir.length" class="afegir-persona" @change="afegirParticipant">
            <option value="">＋ {{ $t('intranet.diario.afegirPersona') }}</option>
            <option v-for="p in personesPerAfegir" :key="p.id" :value="p.nombre">{{ p.nombre }}</option>
          </select>
          <button type="button" class="boto-equip" @click="posarTotEquip">👥 {{ $t('intranet.diario.totEquipNom') }}</button>
        </template>
      </div>
      <p v-if="!formulario.proyecto_id && !formulario.horas" class="nota-ayuda">{{ $t('intranet.diario.consejoHoras') }}</p>
      <div class="fila">
        <label>{{ $t('intranet.diario.visibilidad') }}
          <select v-model="formulario.visibilidad">
            <option value="interna">{{ $t('intranet.diario.interna') }}</option>
            <option value="publica">{{ $t('intranet.diario.publica') }}</option>
          </select>
        </label>
      </div>
      <label>{{ $t('intranet.diario.texto') }}</label>
      <QuillEditor theme="snow" v-model:content="formulario.texto" contentType="html" :toolbar="opcionsEditor" class="editor" />
      <p class="nota-ayuda">{{ $t('intranet.diario.fotosDespues') }}
        <span v-if="formulario.visibilidad === 'publica'"> {{ $t('intranet.diario.publicasAprobacion') }}</span></p>
      <p v-if="errorFormulario" class="error">{{ errorFormulario }}</p>
      <div class="botones">
        <button type="submit" class="btn-principal" :disabled="guardando">{{ $t(guardando ? 'intranet.diario.guardando' : 'intranet.diario.guardar') }}</button>
        <button type="button" class="btn-secundario" @click="formulario = null">{{ $t('intranet.comun.cancelar') }}</button>
      </div>
    </form>

    <!-- FILTROS -->
    <div class="filtros">
      <template v-if="vista === 'lista'">
        <label>{{ $t('intranet.diario.desde') }} <input type="date" v-model="filtros.desde"></label>
        <label>{{ $t('intranet.diario.hasta') }} <input type="date" v-model="filtros.hasta"></label>
      </template>
      <label>{{ $t('intranet.diario.proyecto') }}
        <select v-model="filtros.proyecto">
          <option value="">{{ $t('intranet.diario.todos') }}</option>
          <option value="ninguno">{{ $t('intranet.diario.sinProyecto') }}</option>
          <option v-for="p in proyectos" :key="p.id" :value="String(p.id)">{{ p.titulo }}</option>
        </select>
      </label>
      <label>{{ $t('intranet.diario.tipo') }}
        <select v-model="filtros.tipo">
          <option value="">{{ $t('intranet.diario.todos') }}</option>
          <option v-for="t in TIPOS_NOTA" :key="t.valor" :value="t.valor">{{ t.etiqueta }}</option>
        </select>
      </label>
      <label>{{ $t('intranet.diario.autor') }}
        <select v-model="filtros.autor">
          <option value="">{{ $t('intranet.diario.todoElMundo') }}</option>
          <option v-for="a in autores" :key="a" :value="a">{{ a }}</option>
        </select>
      </label>
      <button type="button" class="btn-secundario" @click="limpiarFiltros">{{ $t('intranet.diario.limpiar') }}</button>
    </div>

    <p v-if="cargando" class="aviso">{{ $t('intranet.diario.cargando') }}</p>
    <p v-else-if="error" class="error">{{ error }}</p>

    <!-- CALENDARIO -->
    <template v-else-if="vista === 'calendario'">
      <div class="calendario">
        <div class="cal-cabecera">
          <button type="button" class="btn-mes" :aria-label="$t('intranet.comun.mesAnterior')" @click="moverMes(-1)">‹</button>
          <span class="cal-mes">{{ nombreMes }}</span>
          <button type="button" class="btn-mes" :aria-label="$t('intranet.comun.mesSiguiente')" @click="moverMes(1)">›</button>
          <button type="button" class="btn-secundario btn-hoy" @click="irAHoy">{{ $t('intranet.comun.hoy') }}</button>
        </div>
        <div class="cal-grid">
          <div v-for="d in DIAS_SEMANA" :key="d" class="cal-dia-semana">{{ d }}</div>
          <button v-for="c in celdas" :key="c.iso" type="button" class="cal-celda"
                  :class="{ fuera: !c.delMes, hoy: c.iso === hoy, elegido: c.iso === diaSeleccionado }"
                  :aria-label="$t('intranet.diario.notasDia', { fecha: fechaLarga(c.iso), n: c.notas.length })" @click="seleccionarDia(c)">
            <span class="cal-numero">{{ c.dia }}</span>
            <span v-for="n in c.notas.slice(0, 3)" :key="n.id" class="cal-chip" :style="{ background: tipoNota(n.tipo).color }" :title="n.titulo">{{ n.titulo }}</span>
            <span v-if="c.notas.length > 3" class="cal-mas">+{{ c.notas.length - 3 }}</span>
          </button>
        </div>
      </div>
      <div class="dia-cabecera">
        <h3>{{ fechaLarga(diaSeleccionado) }}</h3>
        <button v-if="!formulario" class="btn-secundario" @click="nuevaNota(diaSeleccionado)">{{ $t('intranet.diario.nuevaDia') }}</button>
      </div>
      <p v-if="notasMostradas.length === 0" class="aviso">{{ $t('intranet.diario.ningunaDia') }}</p>
    </template>

    <!-- LISTA -->
    <template v-else>
      <p v-if="notasFiltradas.length === 0" class="aviso">
        {{ $t(notas.length === 0 ? 'intranet.diario.ningunaAun' : 'intranet.diario.ningunaFiltro') }}
      </p>
      <p v-else class="contador">{{ $t('intranet.diario.contador', { n: notasFiltradas.length }, notasFiltradas.length) }}</p>
    </template>

    <!-- Finestra amb les notes del dia clicat -->
    <div v-if="ventanaDia && vista === 'calendario'" class="velo" @click.self="ventanaDia = false">
      <div class="ventana" role="dialog" aria-modal="true" :aria-label="fechaLarga(diaSeleccionado)">
        <header>
          <h3>{{ fechaLarga(diaSeleccionado) }}</h3>
          <button type="button" class="cerrar" :aria-label="$t('intranet.comun.cerrar')" @click="ventanaDia = false">✕</button>
        </header>
        <p v-if="!notasVentana.length" class="aviso">{{ $t('intranet.diario.ningunaDia') }}</p>
        <div v-for="nota in notasVentana" :key="nota.id" class="nota-ventana" :style="{ borderLeftColor: tipoNota(nota.tipo).color }">
          <div class="nota-cabecera">
            <span class="etiqueta" :style="{ background: tipoNota(nota.tipo).color }">{{ tipoNota(nota.tipo).etiqueta }}</span>
            <span class="autor">{{ nota.autor }}<template v-if="textParticipants(nota)"> · {{ textParticipants(nota) }}</template></span>
          </div>
          <h4>{{ nota.titulo }}</h4>
          <p class="proyecto">{{ nota.proyecto_titulo || $t('intranet.diario.sinProyecto') }}
            <span v-if="nota.horas" class="horas"> · ⏱ {{ intervaloHoras(nota.horas)?.etiqueta }}</span>
            <span v-if="nota.para" class="horas"> · {{ $t('intranet.diario.paraQuien', { para: nota.para }) }}</span></p>
          <div v-if="nota.texto" class="texto" v-html="limpiarHtml(nota.texto)"></div>
          <div v-if="nota.fotos.length" class="fotos">
            <a v-for="f in nota.fotos" :key="f" class="foto" :href="`/api/fotos/${f}`" target="_blank" rel="noopener"><img :src="`/api/fotos/${f}?mini=1`" alt="" loading="lazy"></a>
          </div>
          <div v-if="puedeEditar(nota)" class="acciones">
            <button class="btn-mini" @click="desdeVentana(editarNota, nota)">{{ $t('intranet.comun.editar') }}</button>
            <button class="btn-mini peligro" @click="desdeVentana(borrar, nota)">{{ $t('intranet.comun.borrar') }}</button>
          </div>
        </div>
        <footer>
          <button class="btn-principal" @click="desdeVentana(nuevaNota, diaSeleccionado)">{{ $t('intranet.diario.nuevaDia') }}</button>
        </footer>
      </div>
    </div>

    <article v-for="nota in (cargando || error ? [] : notasMostradas)" :key="nota.id" class="nota">
      <div class="nota-cabecera">
        <span class="fecha">{{ fechaCorta(nota.fecha) }}</span>
        <span class="etiqueta" :style="{ background: tipoNota(nota.tipo).color }">{{ tipoNota(nota.tipo).etiqueta }}</span>
        <span v-if="nota.visibilidad === 'publica' && nota.publicada" class="etiqueta publica">{{ $t('intranet.diario.publicada') }}</span>
        <span v-else-if="nota.visibilidad === 'publica'" class="etiqueta pendiente">{{ $t('intranet.diario.pendiente') }}</span>
        <span class="autor">{{ nota.autor }}<template v-if="textParticipants(nota)"> · {{ textParticipants(nota) }}</template></span>
      </div>
      <h4>{{ nota.titulo }}</h4>
      <p class="proyecto">{{ nota.proyecto_titulo || $t('intranet.diario.sinProyecto') }}
        <span v-if="nota.horas" class="horas"> · ⏱ {{ intervaloHoras(nota.horas)?.etiqueta }}</span>
        <span v-if="nota.para" class="horas"> · {{ $t('intranet.diario.paraQuien', { para: nota.para }) }}</span></p>
      <div v-if="nota.texto" class="texto" v-html="limpiarHtml(nota.texto)"></div>
      <div v-if="nota.fotos.length" class="fotos">
        <div v-for="f in nota.fotos" :key="f" class="foto">
          <a :href="`/api/fotos/${f}`" target="_blank" rel="noopener"><img :src="`/api/fotos/${f}?mini=1`" alt="" loading="lazy"></a>
          <button v-if="puedeEditar(nota)" class="foto-borrar" :title="$t('intranet.diario.borrarFoto')" @click="borrarFoto(f)">✕</button>
        </div>
      </div>
      <div class="acciones">
        <template v-if="puedeEditar(nota)">
          <button class="btn-mini" @click="editarNota(nota)">{{ $t('intranet.comun.editar') }}</button>
          <label class="btn-mini" :class="{ ocupado: subiendoFotos === nota.id }">
            {{ $t(subiendoFotos === nota.id ? 'intranet.diario.subiendo' : 'intranet.diario.anadirFotos') }}
            <input type="file" accept="image/*" multiple hidden :disabled="subiendoFotos !== null" @change="subirFotos(nota, $event)">
          </label>
          <button class="btn-mini peligro" @click="borrar(nota)">{{ $t('intranet.comun.borrar') }}</button>
        </template>
        <template v-if="sesion.es_admin && nota.visibilidad === 'publica'">
          <button v-if="!nota.publicada" class="btn-mini aprobar" @click="cambiarPublicacion(nota, true)">{{ $t('intranet.diario.publicar') }}</button>
          <button v-else class="btn-mini" @click="cambiarPublicacion(nota, false)">{{ $t('intranet.diario.retirar') }}</button>
        </template>
      </div>
    </article>
  </div>
</template>

<style scoped>
.diario { background: white; border-radius: 10px; padding: 25px; box-shadow: 0 4px 15px rgba(0,0,0,0.05); border-top: 4px solid #0086c0; }
.cabecera { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.cabecera h2 { margin: 0; color: #012169; }
.cabecera-botones { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.selector-vista { display: flex; border: 1px solid #012169; border-radius: 4px; overflow: hidden; }
.selector-vista button { background: white; color: #012169; border: none; padding: 8px 12px; cursor: pointer; font: inherit; font-size: 0.85rem; }
.selector-vista button.activo { background: #012169; color: white; }
.calendario { border: 1px solid #e3e8ee; border-radius: 8px; padding: 12px; margin-bottom: 18px; }
.cal-cabecera { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.cal-mes { font-weight: bold; color: #012169; font-size: 1.1rem; min-width: 170px; text-align: center; }
.btn-mes { background: #f4f7f9; border: 1px solid #d0d7de; border-radius: 4px; width: 32px; height: 32px; cursor: pointer; font-size: 1.1rem; }
.btn-hoy { margin-left: auto; padding: 5px 12px; }
.cal-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; }
.cal-dia-semana { text-align: center; font-size: 0.75rem; font-weight: bold; color: #666; padding: 4px 0; }
.cal-celda { min-height: 86px; border: 1px solid #e3e8ee; border-radius: 6px; background: white; padding: 4px; display: flex; flex-direction: column; gap: 2px; align-items: stretch; text-align: left; cursor: pointer; font: inherit; overflow: hidden; }
.cal-celda:hover { border-color: #0086c0; }
.cal-celda.fuera { background: #fafbfc; color: #aaa; }
.cal-celda.hoy .cal-numero { background: #0086c0; color: white; border-radius: 10px; padding: 0 6px; }
.cal-celda.elegido { border: 2px solid #012169; box-shadow: 0 0 0 2px rgba(1,33,105,0.12); }
.cal-numero { font-size: 0.8rem; font-weight: bold; align-self: flex-start; }
.cal-chip { color: white; font-size: 0.7rem; border-radius: 3px; padding: 1px 5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cal-mas { font-size: 0.7rem; color: #666; }
.dia-cabecera { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
.dia-cabecera h3 { margin: 0; color: #012169; font-size: 1.05rem; }
.dia-cabecera h3::first-letter { text-transform: uppercase; }
@media (max-width: 700px) {
  .diario { padding: 14px; }
  .calendario { padding: 6px; }
  .cal-grid { gap: 2px; }
  .cal-mes { min-width: 0; font-size: 1rem; }
  .cal-celda { min-height: 48px; padding: 3px; }
  .cal-chip { font-size: 0; height: 6px; padding: 0; }
}
.ayuda { color: #666; font-size: 0.9rem; margin: 8px 0 20px; }
.formulario { background: #f4f7f9; border-radius: 8px; padding: 20px; margin-bottom: 25px; display: flex; flex-direction: column; gap: 12px; }
.formulario h3 { margin: 0; color: #012169; }
.fila { display: flex; gap: 12px; flex-wrap: wrap; }
label { display: flex; flex-direction: column; gap: 4px; font-size: 0.85rem; font-weight: bold; color: #444; }
.ancho { flex: 1; min-width: 220px; }
input, select { padding: 8px; border: 1px solid #ccc; border-radius: 4px; font: inherit; font-weight: normal; }
.editor { background: white; min-height: 140px; }
.botones { display: flex; gap: 10px; }
.btn-principal { background: #012169; color: white; border: none; padding: 10px 18px; border-radius: 4px; font-weight: bold; cursor: pointer; }
.btn-principal:disabled { opacity: 0.6; cursor: wait; }
.btn-secundario { background: white; color: #012169; border: 1px solid #012169; padding: 8px 14px; border-radius: 4px; cursor: pointer; }
.filtros { display: flex; gap: 10px; flex-wrap: wrap; align-items: flex-end; padding: 15px 0; border-top: 1px solid #eee; border-bottom: 1px solid #eee; margin-bottom: 15px; }
.aviso { color: #666; font-style: italic; }
.error { color: #b02a37; font-weight: bold; }
.contador { color: #666; font-size: 0.85rem; }
.nota { border: 1px solid #e3e8ee; border-left: 4px solid #0086c0; border-radius: 6px; padding: 15px 18px; margin-bottom: 12px; }
.nota-cabecera { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: 0.8rem; }
.fecha { font-weight: bold; color: #012169; }
.etiqueta { color: white; padding: 2px 8px; border-radius: 10px; font-size: 0.75rem; }
.etiqueta.publica { background: #198754; }
.etiqueta.pendiente { background: #fd7e14; }
.nota-ayuda { margin: 0; font-size: 0.8rem; color: #666; }
.fotos { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.foto { position: relative; }
.foto img { width: 120px; height: 90px; object-fit: cover; border-radius: 4px; display: block; }
.foto-borrar { position: absolute; top: 3px; right: 3px; background: rgba(0,0,0,0.6); color: white; border: none; border-radius: 50%; width: 22px; height: 22px; cursor: pointer; font-size: 0.75rem; }
.btn-mini.aprobar { background: #e6f4ea; color: #1e6b34; border-color: #a8d5b5; }
label.btn-mini { display: inline-block; font-weight: normal; color: inherit; }
label.btn-mini.ocupado { opacity: 0.6; cursor: wait; }
.autor { margin-left: auto; color: #666; }
.participants { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin: 0 0 12px; }
.titol-participants { font-size: 0.85rem; font-weight: bold; color: #333; margin-right: 4px; }
.chip-persona { display: inline-flex; align-items: center; gap: 4px; background: #e8f1fb; color: #012169; border-radius: 12px; padding: 2px 4px 2px 10px; font-size: 0.82rem; font-weight: bold; }
.chip-persona.equip { background: #dff3e6; color: #1e6b34; }
.chip-persona button { border: none; background: none; color: #5d6b82; cursor: pointer; font-size: 0.75rem; padding: 2px 5px; border-radius: 50%; }
.chip-persona button:hover { background: #cfe0f3; color: #012169; }
.afegir-persona { font-size: 0.82rem; padding: 3px 6px; color: #0086c0; border: 1px dashed #9fc3e3; background: #f7fbff; border-radius: 4px; }
.boto-equip { font-size: 0.82rem; padding: 3px 10px; border: 1px dashed #8ccaa0; background: #f4fbf6; color: #1e6b34; border-radius: 12px; cursor: pointer; }
.boto-equip:hover { background: #dff3e6; }
.horas { color: #555; font-weight: normal; }
.nota h4 { margin: 8px 0 2px; color: #222; }
.proyecto { margin: 0 0 8px; font-size: 0.85rem; color: #0086c0; }
.texto { font-size: 0.92rem; color: #333; line-height: 1.5; }
.acciones { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.btn-mini { background: #f4f7f9; border: 1px solid #d0d7de; border-radius: 4px; padding: 4px 10px; cursor: pointer; font-size: 0.8rem; }
.btn-mini.peligro { color: #b02a37; }

/* Finestra del dia */
.velo { position: fixed; inset: 0; background: rgba(1, 20, 60, 0.45); display: flex; align-items: center; justify-content: center; padding: 16px; z-index: 10000; }
.ventana { background: white; border-radius: 10px; box-shadow: 0 10px 40px rgba(0,0,0,0.25); width: min(680px, 100%); max-height: 85vh; overflow-y: auto; padding: 18px 20px; border-top: 4px solid #0086c0; }
.ventana header { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 8px; }
.ventana header h3 { margin: 0; color: #012169; }
.ventana header h3::first-letter { text-transform: uppercase; }
.ventana .cerrar { background: none; border: none; font-size: 1.2rem; cursor: pointer; color: #555; padding: 0 4px; line-height: 1; }
.ventana footer { margin-top: 14px; padding-top: 12px; border-top: 1px solid #e3e8ee; }
.nota-ventana { border: 1px solid #e3e8ee; border-left: 4px solid #0086c0; border-radius: 6px; padding: 10px 14px; margin-bottom: 10px; }
.nota-ventana h4 { margin: 6px 0 2px; color: #222; }
.nota-ventana .foto img { width: 90px; height: 68px; }
</style>
