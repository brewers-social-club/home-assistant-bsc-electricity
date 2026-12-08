/* Synthetic local browser fixture. Never connects to a user Home Assistant instance. */
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.CODEX_PRIMARY_RUNTIME_NODE_MODULES
  ? path.join(process.env.CODEX_PRIMARY_RUNTIME_NODE_MODULES, 'playwright') : 'playwright');
const output = path.resolve(process.env.BSC_PREVIEW_OUTPUT || 'browser-artifacts');
const projectRoot = process.env.BSC_PROJECT_ROOT || path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const cardPath = path.join(projectRoot, 'custom_components/bsc_teleinfo_cost/www/bsc-electricity-hourly-card.js');

const fixtureScript = function () {
  const devices = [
    { id: 'sensor.cooling_energy', name: 'Groupe froid', parent_id: null },
    { id: 'sensor.fermenter_energy', name: 'Fermenteur 1', parent_id: null },
    { id: 'sensor.brewing_energy', name: 'Brassage', parent_id: null },
    { id: 'sensor.light_energy', name: 'Éclairage', parent_id: null },
    { id: 'sensor.pump_energy', name: 'Pompe glycol', parent_id: 'sensor.cooling_energy' },
  ];
  const localISO = (utc) => new Date(utc + 3600000).toISOString().slice(0, 19) + '+01:00';
  const makeDay = (day) => {
    const midnight = Date.parse(day + 'T00:06:00+01:00');
    const hours = [];
    for (let index = 0; index < 24; index += 1) {
      const period = index < 6 || (index >= 14 && index < 16) ? 'HCH' : 'HPH';
      const price = period === 'HCH' ? 0.22914 : 0.27270;
      const energy = index >= 10 && index <= 13 ? [4.1, 7.3, 5.2, 2.8][index - 10]
        : index >= 18 && index < 21 ? 1.1 + (index - 18) * 0.3 : 0.22 + ((index * 7) % 9) * 0.04;
      const cost = energy * price;
      const shares = [0.25, 0.14, 0.35, 0.06, 0.05];
      const rows = devices.map((device, offset) => ({
        ...device, status: 'ok', energy_kwh: energy * shares[offset],
        cost: cost * shares[offset], quality: { max_interval_seconds: 90 },
      }));
      const hour = {
        start: localISO(midnight + index * 3600000),
        end: localISO(midnight + (index + 1) * 3600000),
        period, unit_price: price, status: 'ok', total_energy_kwh: energy, total_cost: cost,
        devices: rows, unallocated_energy_kwh: energy * 0.15, unallocated_cost: cost * 0.15,
        breakdown_status: 'ok',
        quality: { approximate_time_allocation: true, max_interval_seconds: 90 }, issues: [],
      };
      if (index === 2 || index === 12) {
        hour.status = index === 2 ? 'missing_data' : 'mixed_tariff';
        hour.total_cost = null;
        hour.total_energy_kwh = null;
        hour.devices = [];
      }
      if (index === 18) {
        hour.breakdown_status = 'inconsistent';
        hour.devices[0].cost = -cost * 0.1;
        hour.devices[0].energy_kwh = -energy * 0.1;
        hour.devices[0].status = 'inconsistent';
        hour.unallocated_cost = -cost * 0.15;
        hour.unallocated_energy_kwh = -energy * 0.15;
        hour.issues.push('Les équipements dépassent le total général ; l’écart de mesure est conservé.');
      }
      hours.push(hour);
    }
    return {
      schema_version: 1, entry_id: 'demo', title: 'Local de démonstration',
      date: day, time_zone: 'Europe/Paris', offset_minutes: 6,
      allocation_method: 'dominant_overlap', tariff_source: 'configured_calendar',
      generated_at: '2026-12-10T00:00:00Z', tracking_status: { ready: true, period: 'HPH' },
      devices, hours, summary: {}, warnings: [],
    };
  };
  window.fixtureMode = 'normal';
  window.fixtureCalls = [];
  window.fixtureDelay = false;
  const hass = {
    callWS: async (command) => {
      window.fixtureCalls.push(JSON.parse(JSON.stringify(command)));
      if (window.fixtureCalls.length === 1) {
        await new Promise((resolve) => { window.fixtureReleaseLoading = resolve; });
      }
      const delay = window.fixtureDelay && command.date === '2026-12-06' ? 160 : 15;
      await new Promise((resolve) => setTimeout(resolve, delay));
      if (window.fixtureMode === 'error') throw { code: 'recorder_unavailable', message: 'L’historique est momentanément indisponible.' };
      if (window.fixtureMode === 'selection' && !command.entry_id) {
        return { schema_version: 1, selection_required: true,
          entries: [{ entry_id: 'local-1', name: 'Premier local' }, { entry_id: 'local-2', name: 'Deuxième local' }] };
      }
      const result = makeDay(command.date);
      if (window.fixtureMode === 'empty') {
        result.hours = [];
        result.devices = [];
      }
      if (command.entry_id === 'local-2') result.title = 'Deuxième local';
      return result;
    },
  };
  const card = document.createElement('bsc-electricity-hourly-card');
  card.setConfig({ type: 'custom:bsc-electricity-hourly-card', devices: 'energy' });
  card._date = '2026-12-07';
  card._invalidate();
  document.querySelector('main').appendChild(card);
  window.fixtureCard = card;
  card.hass = hass;
};

const html = [
  '<!doctype html><html lang="fr"><head><meta charset="utf-8">',
  '<meta name="viewport" content="width=device-width,initial-scale=1">',
  '<style>:root{--primary-text-color:#1d2630;--secondary-text-color:#66717d;',
  '--card-background-color:#fff;--secondary-background-color:#f1f4f7;',
  '--divider-color:#dfe4ea;--primary-color:#148fc4;--ha-card-border-radius:18px}',
  ':root[data-theme=dark]{--primary-text-color:#e4e6eb;--secondary-text-color:#a1a8b2;',
  '--card-background-color:#22252a;--secondary-background-color:#2b3038;',
  '--divider-color:#3a4049;--primary-color:#4bc3e3}',
  '*{box-sizing:border-box}body{margin:0;background:#edf1f6;font-family:Arial,sans-serif}',
  ':root[data-theme=dark] body{background:#121519}main{max-width:920px;margin:24px auto;padding:0 12px}',
  '@media(max-width:500px){main{margin:12px auto;padding:0 8px}}</style>',
  '</head><body><main></main><script type="module">',
  'import "/card.js?v=fixture"; await customElements.whenDefined("bsc-electricity-hourly-card");',
  '(' + fixtureScript.toString() + ')();',
  '</script></body></html>',
].join('');

await fs.mkdir(output, { recursive: true });
await fs.writeFile(path.join(output, 'fixture.html'), html);
const source = await fs.readFile(cardPath);
const server = http.createServer((request, response) => {
  const requestPath = new URL(request.url, 'http://localhost').pathname;
  if (requestPath === '/card.js') {
    response.writeHead(200, { 'content-type': 'text/javascript' }); response.end(source);
  } else if (requestPath === '/favicon.ico') {
    response.writeHead(204); response.end();
  } else {
    response.writeHead(200, { 'content-type': 'text/html' }); response.end(html);
  }
});
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const url = 'http://127.0.0.1:' + server.address().port;
const browser = await chromium.launch({
  headless: true,
  ...(process.env.BSC_BROWSER_PATH ? { executablePath: process.env.BSC_BROWSER_PATH } : {}),
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
});
const failures = [];
const report = [];
try {
  for (const [name, viewport, theme] of [
    ['desktop-light', { width: 1000, height: 1100 }, 'light'],
    ['mobile-light', { width: 390, height: 844 }, 'light'],
    ['mobile-dark', { width: 390, height: 844 }, 'dark'],
    ['desktop-dark', { width: 1000, height: 1100 }, 'dark'],
  ]) {
    const mobile = viewport.width === 390;
    const page = await browser.newPage({
      viewport, colorScheme: theme, hasTouch: mobile, isMobile: mobile,
    });
    page.on('pageerror', (error) => failures.push(name + ': ' + error.message));
    await page.goto(url);
    await page.evaluate((value) => { document.documentElement.dataset.theme = value; }, theme);
    await page.locator('bsc-electricity-hourly-card').locator('.loading-line').waitFor();
    await page.evaluate(() => window.fixtureReleaseLoading());
    await page.waitForFunction(() => window.fixtureCard && window.fixtureCard._data && !window.fixtureCard._loading);
    const metrics = await page.evaluate(() => ({
      documentWidth: document.documentElement.scrollWidth,
      windowWidth: window.innerWidth,
      cardDefined: Boolean(customElements.get('bsc-electricity-hourly-card')),
      cardMetadata: window.customCards.filter((entry) => entry.type === 'bsc-electricity-hourly-card').length,
      bars: window.fixtureCard.shadowRoot.querySelectorAll('[data-hour]').length,
      chartWidth: window.fixtureCard.shadowRoot.querySelector('.chart-scroll').scrollWidth,
      chartViewport: window.fixtureCard.shadowRoot.querySelector('.chart-scroll').clientWidth,
    }));
    assert.ok(metrics.documentWidth <= viewport.width, name + ' page overflow');
    assert.equal(metrics.cardDefined, true);
    assert.equal(metrics.cardMetadata, 1);
    assert.equal(metrics.bars, 24);
    if (viewport.width === 390) assert.ok(metrics.chartWidth > metrics.chartViewport);
    const hour11 = page.locator('bsc-electricity-hourly-card').locator('[data-hour="11"]');
    if (mobile) await hour11.tap();
    else await hour11.click();
    const detailsHeading = page.locator('bsc-electricity-hourly-card').locator('.detail h3');
    assert.match(await detailsHeading.textContent(), /11:06.*12:06/);
    if (!mobile) {
      await page.locator('bsc-electricity-hourly-card').locator('[data-hour="10"]').hover();
      assert.match(await detailsHeading.textContent(), /10:06.*11:06/);
      await page.locator('bsc-electricity-hourly-card').locator('.head h2').hover();
      assert.match(await detailsHeading.textContent(), /11:06.*12:06/);
    }
    await page.evaluate(async () => { await import('/card.js?v=second-load'); });
    assert.equal(await page.evaluate(() => window.customCards.filter(
      (entry) => entry.type === 'bsc-electricity-hourly-card',
    ).length), 1);
    await page.screenshot({ path: path.join(output, name + '.png'), fullPage: true });
    report.push({ name, metrics });
    if (name === 'mobile-light') {
      const card = page.locator('bsc-electricity-hourly-card');
      await card.locator('[data-hour="1"]').focus();
      await page.keyboard.press('ArrowRight');
      assert.match(await card.locator('.detail').textContent(), /Relevés manquants/);
      await card.locator('[data-hour="18"]').click();
      assert.match(await card.locator('.detail').textContent(), /ne concordent pas/);
      assert.match(await card.locator('.detail table').textContent(), /-/);
      await page.screenshot({ path: path.join(output, 'mobile-inconsistent.png'), fullPage: true });
      await page.evaluate(() => { window.fixtureDelay = true; });
      await card.locator('[data-action="previous"]').click();
      await card.locator('[data-action="previous"]').click();
      await page.waitForFunction(() => window.fixtureCard._data.date === '2026-12-05' && !window.fixtureCard._loading);
      const requestedDates = await page.evaluate(() => window.fixtureCalls.map((call) => call.date));
      assert.ok(requestedDates.includes('2026-12-06') && requestedDates.includes('2026-12-05'));
      await page.evaluate(async () => { window.fixtureMode = 'empty'; await window.fixtureCard._load(true); });
      assert.equal(await card.locator('svg.chart').count(), 0);
      assert.match(await card.locator('.message').textContent(), /Aucune heure terminée/);
      await page.screenshot({ path: path.join(output, 'mobile-empty.png'), fullPage: true });
      await page.evaluate(async () => { window.fixtureMode = 'error'; await window.fixtureCard._load(true); });
      assert.match(await card.locator('[role="alert"]').textContent(), /historique.*indisponible/);
      await page.screenshot({ path: path.join(output, 'mobile-error.png'), fullPage: true });
      await page.evaluate(async () => {
        window.fixtureMode = 'selection';
        window.fixtureCard._entryId = null;
        await window.fixtureCard._load(true);
      });
      await card.locator('[data-action="entry"]').selectOption('local-2');
      await page.waitForFunction(() => window.fixtureCard._data.title === 'Deuxième local' && !window.fixtureCard._loading);
      assert.equal(await card.locator('.local').textContent(), 'Deuxième local');
    }
    await page.close();
  }
  assert.deepEqual(failures, []);
  await fs.writeFile(path.join(output, 'report.json'), JSON.stringify({ status: 'passed', report, failures }, null, 2));
  console.log(JSON.stringify({ status: 'passed', screenshots: report.map((item) => item.name + '.png'), checks: report, failures }));
} finally {
  await browser.close();
  await new Promise((resolve) => server.close(resolve));
}
