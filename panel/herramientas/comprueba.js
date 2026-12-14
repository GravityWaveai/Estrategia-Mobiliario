// Abre el panel en un navegador sin cabeza y comprueba cada pestaña en portátil y en móvil.
//
//   node comprueba.js <carpeta con index.html y fonts/> <carpeta de capturas> [prefijo]
//
// Por cada vista dice si algo se sale por la derecha y si hay errores de consola; al final
// imprime el resumen que calcula el propio panel (cifras de cabecera, embudo, envíos…).
const { chromium } = require('playwright');
const path = require('path');
const fs = require('fs');

const [dir, out, pref = 'act'] = process.argv.slice(2);
const TABS = ['resumen', 'hoy', 'seguimiento', 'mensajes', 'ayuntamientos', 'sistema'];
const ANCHOS = { pc: { width: 1280, height: 900 }, movil: { width: 390, height: 844 } };

(async () => {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch();
  let resumen = null;
  for (const [nombre, viewport] of Object.entries(ANCHOS)) {
    const page = await browser.newPage({ viewport, deviceScaleFactor: 1 });
    const errores = [];
    page.on('pageerror', e => errores.push(String(e)));
    page.on('console', m => { if (m.type() === 'error') errores.push(m.text()); });
    await page.goto('file://' + path.resolve(dir, 'index.html'));
    await page.waitForTimeout(600);
    for (const t of TABS) {
      await page.click('#b-' + t);
      await page.waitForTimeout(350);
      // Se sale lo que pasa del ancho de la ventana sin estar dentro de una caja con desplazamiento propio
      // (las tablas anchas y la barra de pestañas se desplazan dentro de la suya; el cuerpo recorta lo demás).
      const desborda = await page.evaluate(() => {
        const ancho = document.documentElement.clientWidth, fuera = [];
        for (const el of document.querySelectorAll('body *')) {
          if (el.closest('[hidden]')) continue;
          const r = el.getBoundingClientRect();
          if (!r.width || r.right <= ancho + 1) continue;
          let c = el.parentElement, caja = false;
          while (c && c !== document.body) { if (getComputedStyle(c).overflowX !== 'visible') { caja = true; break; } c = c.parentElement; }
          if (!caja) fuera.push((el.id ? '#' + el.id : el.tagName.toLowerCase() + '.' + el.className) + ' ' + Math.round(r.right));
        }
        return fuera.slice(0, 6);
      });
      const vacios = await page.evaluate(id => [...document.querySelectorAll('#t-' + id + ' .sk')].filter(e => e.textContent.trim() === '…').length, t);
      console.log(JSON.stringify({ vista: nombre + '-' + t, desborda, sin_pintar: vacios }));
      await page.screenshot({ path: path.join(out, `${pref}-${nombre}-${t}.png`), fullPage: true });
    }
    console.log(errores.length ? nombre + ' CON ERRORES: ' + JSON.stringify(errores.slice(0, 5)) : nombre + ' sin errores');
    if (nombre === 'pc') {
      resumen = await page.evaluate(() => {
        const tx = s => [...document.querySelectorAll(s)].map(e => e.textContent.replace(/\s+/g, ' ').trim());
        const uno = s => (document.querySelector(s) || { textContent: '' }).textContent.replace(/\s+/g, ' ').trim();
        return { subtit: uno('#subtit'), estado: tx('#estado > div'), kpis: tx('#kpis .kpi'), puntos: tx('#puntos .punto'),
          nhoy: uno('#n-hoy'), acciones: tx('#acciones .acc'), sub: uno('#env-sub'), tiles: tx('#tiles-seg .tile'),
          embudo: tx('#embudo .bar'), embnota: uno('#emb-nota'), llamar: tx('#llamar > *'), prox: tx('#proximos > *'),
          envios: tx('#envios tbody tr').slice(0, 30), respuestas: tx('#respuestas > *'), salud: tx('#salud .fila'), web: tx('#tiles-web .tile') };
      });
    }
    await page.close();
  }
  await browser.close();
  console.log('RESUMEN ' + JSON.stringify(resumen));
})().catch(e => { console.error('FALLO ' + e); process.exit(1); });
