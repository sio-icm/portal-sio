// Marcador del navegador per omplir els articles al sistema de compres de l'ICM (pàgina externa, no és nostra).
// A la nostra web es copien les línies d'una comanda (JSON: r = referència, c = concepte, p = preu unitari sense IVA,
// u = unitats). A la pàgina de l'ICM, el marcador demana d'enganxar-les i, per a cada article, omple la fila
// «Referència / Concepte / Cost per unitat / Unitats» i prem «Afegir article». L'IVA i «INV» es deixen com estan.
// - Els articles que falten es guarden a la pestanya (sessionStorage): si la pàgina es recarrega en afegir-ne un,
//   es torna a clicar el marcador i continua sense haver d'enganxar res.
// - El preu es prova amb punt (12.30) i, si la pàgina no l'accepta, amb coma (12,30); se'n recorda per als següents.
// - Si no aconsegueix afegir un article, diu per què i copia un diagnòstic (la fila del formulari) per enviar-lo al SIO.
function omplirCompres () {
  const CLAU = 'sio_omplir_compres'
  const CLAU_COMA = 'sio_omplir_compres_coma'
  const esperar = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
  const visible = (el) => !!el && el.offsetParent !== null
  const camp = (inici) => [...document.querySelectorAll(`input[placeholder^="${inici}"], textarea[placeholder^="${inici}"]`)].find(visible)
  const errors = () => [...document.querySelectorAll('.invalid-feedback, .text-danger, .alert-danger, .alert-warning, .error, .is-invalid ~ *, [role=alert]')]
    .filter(visible).map((e) => (e.innerText || '').trim()).filter(Boolean).join(' | ').slice(0, 300)
  const files = () => document.querySelectorAll('tr').length
  // Quantes cel·les de la taula d'articles (no els camps del formulari) tenen exactament aquesta referència
  const aLaTaula = (r) => [...document.querySelectorAll('td, [role=cell]')].filter((td) => !td.querySelector('input, textarea, select') && (td.innerText || '').trim() === String(r).trim()).length
  const posar = (el, valor) => {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
    el.focus()
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, valor)
    el.dispatchEvent(new Event('input', { bubbles: true }))
    el.dispatchEvent(new Event('change', { bubbles: true }))
    el.dispatchEvent(new Event('blur', { bubbles: true }))
  }
  const diagnostic = (motiu) => {
    const ref = camp('Refer')
    const fila = ref ? (ref.closest('tr') || ref.parentElement?.parentElement) : null
    const boto = fila ? [...fila.querySelectorAll('button, input[type=submit], a')].map((b) => b.outerHTML.slice(0, 400)) : []
    const info = { motiu, url: location.pathname, errors: errors(), fila: fila ? fila.outerHTML.replace(/\s+/g, ' ').slice(0, 4000) : null, botons: boto }
    // Es mostra en una finestra amb el text seleccionat: Ctrl+C i enganxar-lo al xat amb el SIO
    prompt('Diagnòstic per al SIO: prem Ctrl+C (ja està seleccionat) i enganxa-ho al xat:', 'DIAGNOSTIC-MARCADOR ' + JSON.stringify(info))
  }

  let linies = null
  try { linies = JSON.parse(sessionStorage.getItem(CLAU) || 'null') } catch (e) { linies = null }
  // La pàgina s'ha recarregat després de l'últim article: ja estan tots
  if (Array.isArray(linies) && !linies.length) {
    sessionStorage.removeItem(CLAU)
    alert("Ja s'han afegit tots els articles.\n\nRevisa que els preus coincideixin amb l'oferta, l'IVA, i marca a mà els inventariables (INV). Després, «Guardar».")
    return
  }
  if (linies && linies.length && !confirm(`Queden ${linies.length} articles per afegir d'abans. Vols continuar?\n\n(Cancel·la per enganxar una llista nova.)`)) linies = null
  if (!linies || !linies.length) {
    sessionStorage.removeItem(CLAU)
    const text = prompt("Enganxa les línies copiades de la web del SIO (Compres → historial → «Copiar per al sistema de compres»):")
    if (!text) return
    try { linies = JSON.parse(text) } catch (e) { alert("Això no són les línies copiades de la web del SIO.\n\nTorna a prémer «Copiar per al sistema de compres» a la web del SIO i enganxa-ho aquí amb Ctrl+V."); return }
  }
  if (!Array.isArray(linies) || !linies.length) { alert('No hi ha cap article per afegir.'); return }
  if (!camp('Refer')) { alert("No trobo el formulari d'articles en aquesta pàgina (el camp «Referència»).\n\nAra et mostraré un diagnòstic per enviar al SIO."); diagnostic('sense camp Referència'); return }

  ;(async () => {
    let fets = 0
    const total = linies.length
    const totes = linies.slice()
    while (linies.length) {
      const a = linies[0]
      let afegit = false
      // Primer amb el format que va funcionar l'última vegada (punt per defecte); si no l'accepta, amb l'altre
      const formats = sessionStorage.getItem(CLAU_COMA) === '1' ? [true, false] : [false, true]
      for (const coma of formats) {
        const ref = camp('Refer'); const concepte = camp('Concep'); const cost = camp('Cost')
        if (!ref || !concepte || !cost) break
        const fila = ref.closest('tr') || ref.closest('form') || document
        const camps = [...fila.querySelectorAll('input:not([type=checkbox]):not([type=hidden]):not([type=file])')].filter(visible)
        const unitats = camps[camps.indexOf(cost) + 1]
        const boto = [...fila.querySelectorAll('button, input[type=submit], a')].find((x) => /afegir\s*article/i.test(x.innerText || x.textContent || x.value || ''))
        if (!boto) { alert("No trobo el botó «Afegir article».\n\nAra et mostraré un diagnòstic per enviar al SIO."); diagnostic('sense botó Afegir article'); return }
        posar(ref, String(a.r || ''))
        posar(concepte, String(a.c || '').slice(0, 250))
        const preu = String(Math.round(Number(a.p) * 10000) / 10000)
        posar(cost, coma && cost.type !== 'number' ? preu.replace('.', ',') : preu)
        if (unitats) posar(unitats, String(a.u || 1))
        // Abans de prémer: es guarda el que queda (si la pàgina es recarrega, es continua amb el següent)
        sessionStorage.setItem(CLAU, JSON.stringify(linies.slice(1)))
        const filesAbans = files()
        const jaHiEra = aLaTaula(a.r)
        await esperar(300)
        boto.click()
        // Només es dona per afegit quan la referència surt a la taula (o hi ha una fila més):
        // que el formulari es buidi no vol dir que la pàgina l'hagi desat
        for (let i = 0; i < 100; i++) {
          await esperar(100)
          if (aLaTaula(a.r) > jaHiEra || files() > filesAbans) { afegit = true; break }
          if (i >= 8 && errors()) break // la pàgina ja diu que no ho accepta
        }
        if (afegit) { sessionStorage.setItem(CLAU_COMA, coma ? '1' : '0'); break }
        if (cost.type === 'number') break // amb un camp numèric no cal provar la coma
      }
      if (!afegit) {
        sessionStorage.setItem(CLAU, JSON.stringify(linies)) // l'article que ha fallat i els següents
        const e = errors()
        alert(`${fets} de ${total} articles afegits. No he pogut afegir «${a.c}» (${a.r}).` +
          (e ? `\n\nLa pàgina diu: ${e}` : '') +
          "\n\nAra et mostraré un diagnòstic per enviar al SIO. Si tornes a clicar el marcador, continuarà des d'aquest article.")
        diagnostic(`no s'ha afegit: ${a.r}`)
        return
      }
      linies = linies.slice(1)
      fets++
      await esperar(700)
    }
    // Comprovació final: cada referència ha de sortir a la taula
    await esperar(1000)
    const falten = totes.filter((a) => a.r && !aLaTaula(a.r))
    if (falten.length) {
      sessionStorage.setItem(CLAU, JSON.stringify(falten))
      alert(`Atenció: a la taula no hi surten ${falten.length} dels ${total} articles:\n\n` +
        falten.map((a) => `• ${a.r}  ${String(a.c || '').slice(0, 50)}`).join('\n') +
        "\n\nTorna a clicar el marcador (sense recarregar) per afegir només aquests.")
      return
    }
    sessionStorage.removeItem(CLAU)
    alert(`${fets} de ${total} articles afegits.\n\nRevisa que els preus coincideixin amb l'oferta, l'IVA, i marca a mà els inventariables (INV). Després, «Guardar».`)
  })()
}

export const MARCADOR_COMPRES = 'javascript:(' + omplirCompres.toString() + ')()'
