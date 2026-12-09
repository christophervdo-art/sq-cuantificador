// Prueba manual de navegador (Playwright): con el servidor abierto y la obra "Barrio Santa Lucia" cargada con el medido (p1) y el original (p2).
// node pruebas/navegador-relleno.js BSL-022  → selecciona el área, apaga el medido y usa «Clic en el cuarto» en su centro.
// Escribe capturas en /tmp/ui/ (crear la carpeta antes).
const { chromium } = require('playwright');
const ID = process.argv[2] || 'BSL-024';
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1500, height: 900 } });
  const errs = []; p.on('pageerror', (e) => errs.push(e.message)); p.on('console', (m) => m.type() === 'error' && errs.push(m.text()));
  await p.goto('http://127.0.0.1:8765/'); await p.waitForTimeout(500);
  await p.selectOption('#obraSel', { label: 'Barrio Santa Lucia' }).catch(()=>{});
  await p.waitForTimeout(7000);
  await p.screenshot({ path: '/tmp/ui/2-todo.png' });
  await p.click(`.it[data-id="${ID}"]`); await p.waitForTimeout(800);
  await p.screenshot({ path: '/tmp/ui/3-sel.png' });
  // centroid of the selected area in screen coords
  const c = await p.evaluate((id) => { const a = __sq.obra.areas.find((x) => x.id === id); const cx = a.pts.reduce((s, q) => s + q[0], 0) / a.pts.length, cy = a.pts.reduce((s, q) => s + q[1], 0) / a.pts.length; const r = document.getElementById('cv').getBoundingClientRect(); return [r.left + __sq.view.ox + __sq.view.k * cx, r.top + __sq.view.oy - __sq.view.k * cy, a.area, __sq.view.k]; }, ID);
  console.log('centro', c);
  // hide measured plan, so only the client's original remains
  await p.uncheck('input[data-p="p1"]'); await p.waitForTimeout(600);
  await p.keyboard.press('Escape');
  await p.click('#btnRellenar'); await p.mouse.click(c[0], c[1]); await p.waitForTimeout(1500);
  const nueva = await p.evaluate(() => { const a = __sq.obra.areas[__sq.obra.areas.length - 1]; return { id: a.id, area: a.area, per: a.perimetro, n: a.pts.length, pts: a.pts, manual: a.manual }; });
  console.log(JSON.stringify(nueva));
  const msg = await p.evaluate(() => document.getElementById('msg')?.textContent);
  console.log('aviso:', msg);
  await p.screenshot({ path: '/tmp/ui/4-relleno.png' });
  console.log(JSON.stringify(errs));
  await b.close();
})();
