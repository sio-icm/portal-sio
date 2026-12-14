import i18n from '../i18n'
const t = (...a) => i18n.global.t(...a)
// Idioma actual de la web, per a les dates
const idioma = () => i18n.global.locale.value

// Calendari d'equip. Els valors són els mateixos que accepta el backend
// (TIPOS_CALENDARIO, FUERA_DEL_CENTRO i RECURSOS a backend/app.py): si se
// n'afegeix un, cal fer-ho als dos llocs.
export const TIPOS_CALENDARIO = [
  { valor: 'teletreball', get etiqueta() { return t('intranet.tipos.calendario.teletreball') }, icono: '🏠', color: '#6f42c1', fuera: true },
  { valor: 'campanya', get etiqueta() { return t('intranet.tipos.calendario.campanya') }, icono: '🚢', color: '#0086c0', fuera: true },
  { valor: 'servei', get etiqueta() { return t('intranet.tipos.calendario.servei') }, icono: '🧰', color: '#8a5a00', fuera: true },
  { valor: 'vacances', get etiqueta() { return t('intranet.tipos.calendario.vacances') }, icono: '🌴', color: '#20a39e', fuera: true },
  { valor: 'baixa', get etiqueta() { return t('intranet.tipos.calendario.baixa') }, icono: '🩺', color: '#b02a37', fuera: true },
  { valor: 'absencia', get etiqueta() { return t('intranet.tipos.calendario.absencia') }, icono: '⏳', color: '#c2255c', fuera: true },
  { valor: 'formacio', get etiqueta() { return t('intranet.tipos.calendario.formacio') }, icono: '🎓', color: '#198754', fuera: true },
  { valor: 'reunio', get etiqueta() { return t('intranet.tipos.calendario.reunio') }, icono: '💬', color: '#fd7e14', fuera: false },
  { valor: 'altres', get etiqueta() { return t('intranet.tipos.calendario.altres') }, icono: '📌', color: '#495057', fuera: false },
  // Dates d'un projecte (quan et necessiten, possibles vacances...): normalment privada («Només jo»)
  { valor: 'disponibilitat', get etiqueta() { return t('intranet.tipos.calendario.disponibilitat') }, icono: '🗓️', color: '#2a7f62', fuera: false }
]
export const tipoCalendario = (valor) => TIPOS_CALENDARIO.find(t => t.valor === valor) || TIPOS_CALENDARIO[TIPOS_CALENDARIO.length - 1]

export const RECURSOS = [
  { valor: 'pelagia', get etiqueta() { return t('intranet.tipos.recurso.pelagia') }, icono: '⛵' },
  { valor: 'tanc', get etiqueta() { return t('intranet.tipos.recurso.tanc') }, icono: '💧' },
  { valor: 'instrument', get etiqueta() { return t('intranet.tipos.recurso.instrument') }, icono: '🔧' }
]
export const recurso = (valor) => RECURSOS.find(r => r.valor === valor) || RECURSOS[2]
export const nombreReserva = (r) => r.recurso === 'instrument' ? (r.instrumento || t('intranet.tipos.recurso.instrumentCorto')) : recurso(r.recurso).etiqueta

export const ICONOS_AVISO = { personal: '👥', conflicte: '⚠️', patro: '⛵', persona: '🔀', responsable: '🔑', estat: '🔧' }

// Dates en format AAAA-MM-DD, sempre en hora local
export const aIso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
export const deIso = (iso) => { const [a, m, d] = iso.split('-').map(Number); return new Date(a, m - 1, d) }
export const sumarDias = (iso, n) => { const d = deIso(iso); d.setDate(d.getDate() + n); return aIso(d) }
export const lunesDe = (iso) => { const d = deIso(iso); return sumarDias(iso, -((d.getDay() + 6) % 7)) }
export const esFinDeSemana = (iso) => [0, 6].includes(deIso(iso).getDay())

export const fechaLarga = (iso, conAnio = true) => new Intl.DateTimeFormat(idioma(), {
  weekday: 'long', day: 'numeric', month: 'long', ...(conAnio ? { year: 'numeric' } : {})
}).format(deIso(iso))
export const fechaBreve = (iso) => new Intl.DateTimeFormat(idioma(), { weekday: 'short', day: 'numeric', month: 'short' }).format(deIso(iso))
export const rangoTexto = (inicio, fin) => inicio === fin ? fechaBreve(inicio) : `${fechaBreve(inicio)} – ${fechaBreve(fin)}`

// Hora d'una entrada: «9:00–14:00», «9:00» o '' (tot el dia)
const horaCorta = (h) => (h || '').replace(/^0(\d)/, '$1')
export const horario = (e) => e.hora_inicio
  ? (e.hora_fin ? `${horaCorta(e.hora_inicio)}–${horaCorta(e.hora_fin)}` : horaCorta(e.hora_inicio))
  : ''

const cubre = (x, dia) => x.inicio <= dia && dia <= x.fin

// Com es presenta un dia a partir de la resposta de /api/calendario
export const resumenDia = (datos, dia) => {
  const festiu = datos.festius.find(f => f.fecha === dia)
  const entradas = datos.entradas.filter(e => cubre(e, dia))
  const reservas = datos.reservas.filter(r => cubre(r, dia))
  const plantilla = datos.equipo.filter(u => u.plantilla)
  const fuera = new Set(entradas.filter(e => e.usuario_id !== null && tipoCalendario(e.tipo).fuera && !e.privada).map(e => e.usuario_id))
  const presentes = plantilla.filter(u => !fuera.has(u.id))
  return {
    dia,
    festiu: festiu ? festiu.nombre : null,
    laborable: !festiu && !esFinDeSemana(dia),
    entradas,
    reservas,
    presentes,
    plantilla,
    avisos: datos.avisos.filter(a => a.fecha <= dia && dia <= (a.fin || a.fecha))
  }
}

// Entrades iguals de diverses persones (mateix tipus, dies, hores, nota i projecte), p. ex. una campanya
// de tot l'equip, es mostren juntes: [{ ...primera entrada, personas: [...] }]
export const agruparEntradas = (entradas) => {
  const grupos = new Map()
  const solas = []
  for (const e of entradas) {
    if (e.usuario_id === null || e.usuario_id === undefined) { solas.push({ ...e, personas: [] }); continue }
    if (e.privada) { solas.push({ ...e, personas: [{ id: e.usuario_id, nombre: e.persona, entrada: e }] }); continue } // les privades, sempre soles
    const k = [e.tipo, e.inicio, e.fin, e.hora_inicio || '', e.hora_fin || '', e.nota || '', e.proyecto_id ?? ''].join('|')
    if (!grupos.has(k)) grupos.set(k, { ...e, personas: [] })
    const g = grupos.get(k)
    if (!g.personas.some(p => p.id === e.usuario_id)) g.personas.push({ id: e.usuario_id, nombre: e.persona, entrada: e })
  }
  return [...solas, ...grupos.values()]
}

// Nom curt per a les cel·les: el primer nom, i la inicial del cognom si dues
// persones de l'equip es diuen igual («Raül B.», «Raül F.»)
export const nombreCorto = (nombre, equipo) => {
  if (!nombre) return ''
  const [primero, segundo] = nombre.split(' ')
  const repetido = equipo.filter(u => u.nombre.split(' ')[0] === primero).length > 1
  return repetido && segundo ? `${primero} ${segundo[0]}.` : primero
}

// Texto de un aviso en el idioma de la web (el servidor manda el tipo y los datos)
export const textoAviso = (a) => {
  const d = a.datos || {}
  const que = (e) => [t(`intranet.tipos.calendario.${e.tipo}`).toLowerCase(), e.nota && `(${e.nota})`, e.proyecto && `(${e.proyecto})`].filter(Boolean).join(' ')
  const nombreRecurso = (r) => r.recurso === 'instrument' ? (r.instrumento || t('intranet.tipos.recurso.instrumentCorto')) : t(`intranet.tipos.recurso.${r.recurso}`)
  switch (a.tipo) {
    case 'personal': return t('intranet.avisos.personal', d)
    case 'conflicte': return t('intranet.avisos.conflicte', { recurso: nombreRecurso(d) })
    case 'patro': return d.persona ? t('intranet.avisos.patro', d) : t('intranet.avisos.patroNinguno')
    case 'persona': return t('intranet.avisos.persona', { persona: d.persona, a: que(d.a), b: que(d.b) })
    case 'responsable': return t('intranet.avisos.responsable', { recurso: nombreRecurso(d), persona: d.persona })
    case 'estat': return t('intranet.avisos.estat', { recurso: d.instrumento, estado: d.estado })
    default: return a.texto
  }
}
