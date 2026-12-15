// Marcador del navegador per omplir els articles al sistema de compres de l'ICM (pàgina externa, no és nostra).
// A la nostra web es copien les línies d'una comanda (JSON: r = referència, c = concepte, p = preu unitari sense IVA,
// u = unitats). A la pàgina de l'ICM, el marcador demana d'enganxar-les i, per a cada article, omple la fila
// «Referència / Concepte / Cost per unitat / Unitats» i prem «Afegir article». L'IVA i «INV» es deixen com estan:
// els inventariables s'han de marcar a mà.
function omplirCompres () {
  const text = prompt("Enganxa les línies copiades de la web del SIO (Compres → historial → «Copiar per al sistema de compres»):")
  if (!text) return
  let linies
  try { linies = JSON.parse(text) } catch (e) { alert('Això no són les línies copiades de la web del SIO.'); return }
  if (!Array.isArray(linies) || !linies.length) { alert('No hi ha cap article per afegir.'); return }
  const camp = (inici) => document.querySelector(`input[placeholder^="${inici}"], textarea[placeholder^="${inici}"]`)
  if (!camp('Refer')) { alert("No trobo el formulari d'articles en aquesta pàgina (camp «Referència»)."); return }
  // Posar el valor com si s'escrivís (perquè la pàgina ho detecti, sigui quin sigui el programa que fa servir)
  const posar = (el, valor) => {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, valor)
    el.dispatchEvent(new Event('input', { bubbles: true }))
    el.dispatchEvent(new Event('change', { bubbles: true }))
    el.dispatchEvent(new Event('blur', { bubbles: true }))
  }
  const esperar = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
  ;(async () => {
    let fets = 0
    for (const a of linies) {
      const ref = camp('Refer')
      const concepte = camp('Concep')
      const cost = camp('Cost')
      if (!ref || !concepte || !cost) break
      const fila = ref.closest('tr') || ref.closest('form') || document
      const camps = [...fila.querySelectorAll('input:not([type=checkbox]):not([type=hidden]):not([type=file])')]
      const unitats = camps[camps.indexOf(cost) + 1]
      posar(ref, String(a.r || ''))
      posar(concepte, String(a.c || '').slice(0, 250))
      posar(cost, cost.type === 'number' ? String(a.p) : String(a.p).replace('.', ','))
      if (unitats) posar(unitats, String(a.u || 1))
      const boto = [...fila.querySelectorAll('button, input[type=submit], a')].find((x) => /afegir\s*article/i.test(x.innerText || x.textContent || x.value || ''))
      if (!boto) { alert('No trobo el botó «Afegir article».'); break }
      await esperar(150)
      boto.click()
      fets++
      // Esperar que la pàgina desi l'article (el camp de referència torna a quedar buit)
      for (let i = 0; i < 60 && camp('Refer') && camp('Refer').value; i++) await esperar(100)
      await esperar(500)
    }
    alert(`${fets} de ${linies.length} articles afegits.\n\nRevisa que els preus coincideixin amb l'oferta, l'IVA, i marca a mà els inventariables (INV).`)
  })()
}

export const MARCADOR_COMPRES = 'javascript:(' + omplirCompres.toString() + ')()'
