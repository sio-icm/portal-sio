// Pestanyes obertes des d'abans d'una actualització de la web: com que la web canvia
// de pàgina sense recarregar-se, seguirien amb el programa vell fins a fer Ctrl+R.
// Es comprova (com a molt cada minut, i en tornar a la pestanya) si index.html apunta
// a un altre programa; si és així, el següent canvi de pàgina es fa amb una càrrega
// completa. Mai es recarrega a mig formulari: només en canviar de pàgina.

const PATRON = /\/assets\/index-[\w-]+\.js/
const actual = document.querySelector('script[type="module"][src*="/assets/index-"]')?.getAttribute('src')?.match(PATRON)?.[0]
let hayNueva = false
let ultima = 0

async function comprobar () {
  if (!actual || hayNueva || Date.now() - ultima < 60000) return
  ultima = Date.now()
  try {
    const r = await fetch('/', { cache: 'no-store' })
    const nueva = (await r.text()).match(PATRON)?.[0]
    if (nueva && nueva !== actual) hayNueva = true
  } catch { /* sense connexió: ja es mirarà després */ }
}

export function vigilarVersion (router) {
  router.beforeEach((to, from) => {
    if (hayNueva && from.matched.length) {
      window.location.assign(to.fullPath)
      return false
    }
  })
  router.afterEach(() => { comprobar() })
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') comprobar() })
  // Si una part del programa vell ja no hi és al servidor (s'ha actualitzat), es recarrega
  window.addEventListener('vite:preloadError', (e) => {
    e.preventDefault()
    window.location.reload()
  })
}
