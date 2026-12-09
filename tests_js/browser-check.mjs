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
const registryPolyfillPath = require.resolve('@webcomponents/scoped-custom-element-registry');

const fixtureScript = function () {
  const devices = [
    { id: 'sensor.cooling_energy', name: 'Groupe froid', parent_id: null },
    { id: 'sensor.fermenter_energy', name: 'Fermenteur 1', parent_id: null },
    { id: 'sensor.brewing_energy', name: 'Brassage', parent_id: null },
    { id: 'sensor.light_energy', name: 'Éclairage', parent_id: null },
    { id: 'sensor.pump_energy', name: 'Pompe glycol', parent_id: 'sensor.cooling_energy' },
  ];
  const localISO = (utc) => new Date(utc + 3600000).toISOString().slice(0, 19) + '+01:00';
  const observedAt = '2026-12-08T07:00:00Z';
  const boundary = (day) => {
    const offset = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Europe/Paris', timeZoneName: 'longOffset',
    }).formatToParts(new Date(day + 'T00:06:00Z'))
      .find((part) => part.type === 'timeZoneName').value.replace('GMT', '');
    return day + 'T00:06:00' + offset;
  };
  const withSubscription = (record, changes = {}) => {
    const expected = record.coverage.completed_hours * 3600;
    const future = record.status === 'future';
    const fixed = {
      subscription_cost: expected > 0 && !future ? expected / 3600 * 0.05 : null,
      subscription_status: future ? 'future' : expected > 0 ? 'ok' : 'partial',
      subscription_coverage: {
        expected_seconds: expected, known_seconds: future ? 0 : expected,
        missing_seconds: 0, not_tracked_seconds: 0,
      },
      ...changes,
    };
    const known = [record.total_cost, fixed.subscription_cost].filter((value) => typeof value === 'number');
    return {
      ...record, ...fixed,
      bill_cost: known.length ? known.reduce((sum, value) => sum + value, 0) : null,
      bill_status: future ? 'future' : record.status === 'ok' && fixed.subscription_status === 'ok'
        ? 'ok' : known.length ? 'partial'
          : fixed.subscription_status === 'not_tracked' ? 'not_tracked' : 'missing_data',
    };
  };
  const summarize = (buckets) => {
    const valid = buckets.filter((bucket) => ['ok', 'partial'].includes(bucket.status));
    const sum = (key) => valid.reduce((total, bucket) => total + (Number(bucket[key]) || 0), 0);
    const coverage = {};
    for (const key of ['expected_hours', 'completed_hours', 'counted_hours', 'missing_hours', 'pending_hours']) {
      coverage[key] = buckets.reduce((total, bucket) => total + (bucket.coverage ? bucket.coverage[key] : 0), 0);
    }
    const subscriptionCoverage = {};
    for (const key of ['expected_seconds', 'known_seconds', 'missing_seconds', 'not_tracked_seconds']) {
      subscriptionCoverage[key] = buckets.reduce((total, bucket) => total + (bucket.subscription_coverage?.[key] || 0), 0);
    }
    const fixed = buckets.map((bucket) => bucket.subscription_cost).filter((value) => typeof value === 'number');
    const subscriptionCost = fixed.length ? fixed.reduce((total, value) => total + value, 0) : null;
    const summary = {
      status: valid.length ? coverage.missing_hours || coverage.pending_hours ? 'partial' : 'ok' : 'missing_data',
      total_cost: valid.length ? sum('total_cost') : null,
      total_energy_kwh: valid.length ? sum('total_energy_kwh') : null,
      unallocated_cost: valid.length ? sum('unallocated_cost') : null,
      unallocated_energy_kwh: valid.length ? sum('unallocated_energy_kwh') : null,
      breakdown_status: valid.some((bucket) => bucket.breakdown_status === 'inconsistent') ? 'inconsistent' : 'ok',
      coverage, in_progress: buckets.some((bucket) => bucket.in_progress),
      devices: devices.map((device) => {
        const rows = valid.flatMap((bucket) => bucket.devices.filter((row) => row.id === device.id));
        return {
          ...device, status: coverage.missing_hours ? 'partial' : 'ok', coverage,
          cost: rows.length ? rows.reduce((total, row) => total + row.cost, 0) : null,
          energy_kwh: rows.length ? rows.reduce((total, row) => total + row.energy_kwh, 0) : null,
        };
      }),
    };
    return withSubscription(summary, {
      subscription_cost: subscriptionCost,
      subscription_status: subscriptionCost === null ? 'missing_data'
        : subscriptionCoverage.missing_seconds || subscriptionCoverage.not_tracked_seconds ? 'partial' : 'ok',
      subscription_coverage: subscriptionCoverage,
    });
  };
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
        hour.unallocated_cost = null;
        hour.unallocated_energy_kwh = null;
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
      hour.coverage = {
        expected_hours: 1, completed_hours: 1, counted_hours: hour.status === 'ok' ? 1 : 0,
        missing_hours: hour.status === 'ok' ? 0 : 1, pending_hours: 0,
      };
      const fixed = index === 0 ? { subscription_cost: 0 }
        : index === 1 ? {
          subscription_cost: 0.025, subscription_status: 'partial',
          subscription_coverage: { expected_seconds: 3600, known_seconds: 1800, missing_seconds: 1800, not_tracked_seconds: 0 },
        } : index === 3 || index === 4 ? {
          subscription_cost: null, subscription_status: index === 3 ? 'missing_data' : 'not_tracked',
          subscription_coverage: {
            expected_seconds: 3600, known_seconds: 0,
            missing_seconds: index === 3 ? 3600 : 0, not_tracked_seconds: index === 4 ? 3600 : 0,
          },
        } : {};
      hours.push(withSubscription(hour, fixed));
    }
    const closedHours = hours.filter((hour) => Date.parse(hour.end) <= Date.parse(observedAt));
    return {
      schema_version: 1, entry_id: 'demo', title: 'Local de démonstration',
      date: day, time_zone: 'Europe/Paris', offset_minutes: 6,
      allocation_method: 'dominant_overlap', tariff_source: 'configured_calendar',
      generated_at: observedAt, tracking_status: { ready: true, period: 'HPH' },
      aggregation: 'hour', devices, buckets: closedHours, summary: summarize(closedHours), warnings: [],
      subscription: { method: 'calendar_month_seconds', basis: 'completed_hours', history_complete: false },
    };
  };
  const makeGrouped = (day, aggregation) => {
    const year = Number(day.slice(0, 4));
    const month = Number(day.slice(5, 7));
    const count = aggregation === 'month' ? 12 : new Date(Date.UTC(year, month, 0)).getUTCDate();
    const buckets = [];
    for (let index = 0; index < count; index += 1) {
      const startDate = new Date(Date.UTC(year, aggregation === 'month' ? index : month - 1,
        aggregation === 'month' ? 1 : index + 1, 12));
      const endDate = new Date(startDate);
      if (aggregation === 'month') endDate.setUTCMonth(endDate.getUTCMonth() + 1);
      else endDate.setUTCDate(endDate.getUTCDate() + 1);
      const start = boundary(startDate.toISOString().slice(0, 10));
      const end = boundary(endDate.toISOString().slice(0, 10));
      const expected = (Date.parse(end) - Date.parse(start)) / 3600000;
      const completed = Math.min(expected, Math.max(0, Math.floor(
        (Date.parse(observedAt) - Date.parse(start)) / 3600000,
      )));
      const future = Date.parse(start) > Date.parse(observedAt);
      const inProgress = !future && completed < expected;
      const missing = !future && index === 2;
      const status = future ? 'future' : missing ? 'missing_data' : inProgress ? 'partial' : 'ok';
      const counted = missing ? 0 : Math.max(0, completed - (inProgress ? 1 : 0));
      const coverage = {
        expected_hours: expected, completed_hours: completed, counted_hours: counted,
        missing_hours: completed - counted, pending_hours: expected - completed,
      };
      const cost = ['ok', 'partial'].includes(status) ? (aggregation === 'month' ? 24 : 2.4) * (index + 1) : null;
      const energy = cost === null ? null : cost * 4;
      const shares = [0.25, 0.14, 0.35, 0.06, 0.05];
      buckets.push(withSubscription({
        start, end, status, in_progress: inProgress, coverage, period: null, unit_price: null,
        total_cost: cost, total_energy_kwh: energy,
        devices: devices.map((device, deviceIndex) => ({
          ...device, status: cost === null ? 'missing_data' : inProgress ? 'partial' : 'ok', coverage,
          cost: cost === null ? null : cost * shares[deviceIndex],
          energy_kwh: energy === null ? null : energy * shares[deviceIndex],
        })),
        unallocated_cost: cost === null ? null : cost * 0.15,
        unallocated_energy_kwh: energy === null ? null : energy * 0.15,
        breakdown_status: 'ok', issues: [],
        tariff_totals: cost === null ? {} : {
          HCH: { cost: cost * 0.3, energy_kwh: energy * 0.3, counted_hours: counted / 3 },
          HPH: { cost: cost * 0.7, energy_kwh: energy * 0.7, counted_hours: counted * 2 / 3 },
        },
      }));
    }
    return {
      schema_version: 1, entry_id: 'demo', title: 'Local de démonstration',
      date: day, time_zone: 'Europe/Paris', offset_minutes: 6, aggregation,
      allocation_method: 'dominant_overlap', tariff_source: 'configured_calendar',
      generated_at: observedAt, tracking_status: { ready: true, period: 'HPH' },
      devices, buckets, summary: summarize(buckets), warnings: [],
      archive: { backfill_pending: aggregation === 'day', pending_days: 2 },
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
      if (command.type !== 'bsc_teleinfo_cost/periods') throw new Error('Unexpected WebSocket command');
      const result = command.aggregation === 'hour'
        ? makeDay(command.date) : makeGrouped(command.date, command.aggregation);
      if (window.fixtureMode === 'empty') {
        result.buckets = [];
        result.summary = summarize([]);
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

// A focused loader fixture, not a full Home Assistant frontend reproduction.
// Use the actual upstream polyfill to replace the native registry and base class.
const registrationHtml = '<!doctype html><html lang="fr"><head><meta charset="utf-8">'
  + '<title>BSC registration regression</title></head><body><home-assistant></home-assistant>'
  + '<main></main></body></html>';

await fs.mkdir(output, { recursive: true });
await fs.writeFile(path.join(output, 'fixture.html'), html);
const source = await fs.readFile(cardPath);
const registryPolyfill = await fs.readFile(registryPolyfillPath);
const server = http.createServer((request, response) => {
  const requestPath = new URL(request.url, 'http://localhost').pathname;
  if (requestPath === '/card.js') {
    response.writeHead(200, { 'content-type': 'text/javascript' }); response.end(source);
  } else if (requestPath === '/scoped-registry.js') {
    response.writeHead(200, { 'content-type': 'text/javascript' }); response.end(registryPolyfill);
  } else if (requestPath === '/registration-fixture') {
    response.writeHead(200, { 'content-type': 'text/html' }); response.end(registrationHtml);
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
const registrationChecks = [];
try {
  for (const mode of ['early-home-assistant', 'early-ready-flag', 'deferred-ready-flag']) {
    const page = await browser.newPage();
    page.on('pageerror', (error) => failures.push(mode + ': ' + error.message));
    await page.goto(url + '/registration-fixture');
    const legacyInitiallyPresent = await page.evaluate(() => {
      window.nativeRegistry = customElements;
      window.nativeHTMLElement = HTMLElement;
      // Negative control: the unguarded registration used by the earlier card.
      customElements.define('bsc-early-registration-probe', class extends HTMLElement {});
      return Boolean(customElements.get('bsc-early-registration-probe'));
    });
    assert.equal(legacyInitiallyPresent, true);
    if (mode.startsWith('early-')) {
      await page.evaluate(async () => {
        const first = await import('/card.js?v=early-extra-module');
        const cached = await import('/card.js?v=early-extra-module');
        window.identicalModuleReused = first === cached;
        await import('/card.js?v=early-second-url');
      });
      assert.equal(await page.evaluate(() => Boolean(customElements.get('bsc-electricity-hourly-card'))), false,
        'early modules must not define the card in the native registry');
    }
    await page.addScriptTag({ url: url + '/scoped-registry.js' });
    const replacement = await page.evaluate(() => ({
      registryReplaced: customElements !== window.nativeRegistry,
      baseClassReplaced: HTMLElement !== window.nativeHTMLElement,
      legacyRegistrationLost: !customElements.get('bsc-early-registration-probe'),
      nativeRegistryRetainsLegacy: Boolean(window.nativeRegistry.get('bsc-early-registration-probe')),
    }));
    assert.deepEqual(replacement, {
      registryReplaced: true, baseClassReplaced: true,
      legacyRegistrationLost: true, nativeRegistryRetainsLegacy: true,
    });
    await page.evaluate((signal) => {
      window.legacyPromiseResolved = false;
      customElements.whenDefined('bsc-early-registration-probe').then(() => {
        window.legacyPromiseResolved = true;
      });
      if (signal === 'early-home-assistant') {
        customElements.define('home-assistant', class extends HTMLElement {});
      } else {
        // Current HA publishes this flag before its async home-assistant import.
        window.__haScopedRegistryReady = true;
      }
    }, mode);
    if (mode === 'deferred-ready-flag') {
      await page.evaluate(async () => {
        const first = await import('/card.js?v=lovelace-resource');
        const cached = await import('/card.js?v=lovelace-resource');
        window.identicalModuleReused = first === cached;
      });
    }
    await page.waitForFunction(() => Boolean(customElements.get('bsc-electricity-hourly-card')));
    const ready = await page.evaluate(async () => {
      const Card = customElements.get('bsc-electricity-hourly-card');
      const card = new Card();
      card.setConfig({ type: 'custom:bsc-electricity-hourly-card' });
      document.querySelector('main').appendChild(card);
      await import('/card.js?v=late-duplicate-resource');
      return {
        registered: Boolean(Card),
        classUsesCurrentHTMLElement: Object.getPrototypeOf(Card) === HTMLElement,
        renders: card.shadowRoot.querySelector('h2').textContent === 'Coût par heure',
        duplicateKeepsClass: customElements.get('bsc-electricity-hourly-card') === Card,
        identicalModuleReused: window.identicalModuleReused,
        metadataCount: window.customCards.filter((entry) => entry.type === 'bsc-electricity-hourly-card').length,
        legacyPromiseResolved: window.legacyPromiseResolved,
      };
    });
    assert.deepEqual(ready, {
      registered: true, classUsesCurrentHTMLElement: true, renders: true,
      duplicateKeepsClass: true, identicalModuleReused: true,
      metadataCount: 1, legacyPromiseResolved: false,
    });
    registrationChecks.push({ mode, legacyInitiallyPresent, ...replacement, ...ready });
    await page.close();
  }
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
    const card = page.locator('bsc-electricity-hourly-card');
    const checkBillSummary = async (includeSubscription = true) => {
      const expected = await page.evaluate((include) => new Intl.NumberFormat('fr-FR', {
        style: 'currency', currency: 'EUR', minimumFractionDigits: 2, maximumFractionDigits: 2,
      }).format(window.fixtureCard._data.summary[include ? 'bill_cost' : 'total_cost']), includeSubscription);
      assert.equal(await card.locator('.amount').textContent(), expected);
      assert.match(await card.locator('.summary-label').textContent(), includeSubscription
        ? /Consommation \+ abonnement TTC/ : /hors abonnement/);
      if (includeSubscription) {
        assert.match(await card.locator('.device-legend').textContent(), /Abonnement/);
        assert.equal(await card.locator('.detail .subscription-row td').nth(1).textContent(), '—');
      }
    };
    await checkBillSummary();
    assert.match(await card.locator('.subscription-summary').textContent(), /Abonnement partiel/);
    assert.equal(await card.locator('[data-hour="11"] [data-series="__subscription"]').count(), 1);
    await card.locator('[data-view="day"]').click();
    await page.waitForFunction(() => window.fixtureCard._data.aggregation === 'day' && !window.fixtureCard._loading);
    assert.equal(await card.locator('[data-action="date"]').getAttribute('type'), 'month');
    assert.equal(await card.locator('[data-bucket]').count(), 31);
    assert.equal(await card.locator('.tariff-band').count(), 0);
    assert.equal(await card.locator('.hc-swatch,.hp-swatch,.tariff-chip').count(), 0);
    assert.ok(await card.locator('.partial-outline').count() > 0);
    assert.ok(await card.locator('.future-mark').count() > 0);
    await card.locator('[data-bucket="7"]').click();
    await checkBillSummary();
    assert.match(await card.locator('.detail').textContent(), /En cours.*Total partiel/s);
    assert.match(await card.locator('.archive-status').textContent(), /Préparation de l’historique/);
    await card.locator('.range-equipment>summary').click();
    assert.match(await card.locator('.range-equipment table').textContent(), /Groupe froid/);
    const expectedDayDevice = await page.evaluate(() => window.fixtureCard._data.summary.devices[0].cost);
    const expectedDayText = new Intl.NumberFormat('fr-FR', {
      style: 'currency', currency: 'EUR', minimumFractionDigits: 2, maximumFractionDigits: 4,
    }).format(expectedDayDevice);
    assert.ok((await card.locator('.range-equipment table').textContent()).includes(expectedDayText));
    await card.locator('.range-equipment>summary').click();
    await page.screenshot({ path: path.join(output, name + '-daily.png'), fullPage: true });
    await card.locator('[data-bucket="8"]').click();
    assert.match(await card.locator('.detail').textContent(), /À venir.*Aucun montant/s);
    await card.locator('[data-bucket="2"]').click();
    assert.match(await card.locator('.detail').textContent(), /Consommation indisponible.*Seul l’abonnement connu/s);
    assert.equal(await card.locator('[data-bucket="2"] [data-series]').count(), 1);
    await card.locator('[data-action="previous"]').click();
    await page.waitForFunction(() => window.fixtureCard._data.date.startsWith('2026-11')
      && window.fixtureCard._data.aggregation === 'day' && !window.fixtureCard._loading);
    await card.locator('[data-action="next"]').click();
    await page.waitForFunction(() => window.fixtureCard._data.date.startsWith('2026-12')
      && window.fixtureCard._data.aggregation === 'day' && !window.fixtureCard._loading);
    await card.locator('[data-view="month"]').click();
    await page.waitForFunction(() => window.fixtureCard._data.aggregation === 'month' && !window.fixtureCard._loading);
    assert.equal(await card.locator('[data-action="date"]').getAttribute('type'), 'number');
    assert.equal(await card.locator('[data-bucket]').count(), 12);
    assert.equal(await card.locator('.tariff-band').count(), 0);
    assert.equal(await card.locator('.hc-swatch,.hp-swatch,.tariff-chip').count(), 0);
    await card.locator('[data-bucket="11"]').click();
    await checkBillSummary();
    assert.match(await card.locator('.detail').textContent(), /décembre 2026.*En cours.*Total partiel/s);
    assert.equal(await card.locator('.tariff-breakdown').count(), 1);
    await card.locator('.range-equipment>summary').click();
    assert.match(await card.locator('.range-equipment table').textContent(), /Total connu/);
    await card.locator('.range-equipment>summary').click();
    await page.screenshot({ path: path.join(output, name + '-monthly.png'), fullPage: true });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    const viewRequests = await page.evaluate(() => window.fixtureCalls.map(
      (call) => [call.type, call.aggregation, call.date],
    ));
    assert.ok(viewRequests.some(([type, aggregation]) => type === 'bsc_teleinfo_cost/periods' && aggregation === 'day'));
    assert.ok(viewRequests.some(([type, aggregation]) => type === 'bsc_teleinfo_cost/periods' && aggregation === 'month'));
    await card.locator('[data-action="previous"]').click();
    await page.waitForFunction(() => window.fixtureCard._data.date.startsWith('2025')
      && window.fixtureCard._data.aggregation === 'month' && !window.fixtureCard._loading);
    await card.locator('[data-action="next"]').click();
    await page.waitForFunction(() => window.fixtureCard._data.date.startsWith('2026')
      && window.fixtureCard._data.aggregation === 'month' && !window.fixtureCard._loading);
    await card.locator('[data-view="hour"]').click();
    await page.waitForFunction(() => window.fixtureCard._data.aggregation === 'hour' && !window.fixtureCard._loading);
    if (name === 'mobile-light') {
      await card.locator('[data-hour="1"]').focus();
      await page.keyboard.press('ArrowRight');
      assert.match(await card.locator('.detail').textContent(), /Consommation indisponible.*Seul l’abonnement connu/s);
      assert.equal(await card.locator('[data-hour="2"] [data-series]').count(), 1);
      assert.equal(await card.locator('.detail .subscription-row td').nth(2).textContent(), '0,05 €');
      await page.screenshot({ path: path.join(output, 'mobile-subscription-only.png'), fullPage: true });
      await card.locator('[data-hour="3"]').click();
      assert.match(await card.locator('.subscription-gap').textContent(), /Historique d’abonnement indisponible/);
      assert.equal(await card.locator('.detail .subscription-row td').nth(2).textContent(), '—');
      await card.locator('[data-hour="4"]').click();
      assert.match(await card.locator('.subscription-gap').textContent(), /Avant le début du suivi/);
      await card.locator('[data-hour="0"]').click();
      assert.equal(await card.locator('.detail .subscription-row td').nth(2).textContent(), '0,00 €');
      await card.locator('[data-hour="18"]').click();
      assert.match(await card.locator('.detail').textContent(), /ne concordent pas/);
      assert.match(await card.locator('.detail table').textContent(), /-/);
      await page.screenshot({ path: path.join(output, 'mobile-inconsistent.png'), fullPage: true });
      await page.evaluate(() => window.fixtureCard.setConfig({
        type: 'custom:bsc-electricity-hourly-card', include_subscription: false,
      }));
      await page.waitForFunction(() => !window.fixtureCard._loading);
      await checkBillSummary(false);
      assert.equal(await card.locator('[data-series="__subscription"],.subscription-row').count(), 0);
      assert.doesNotMatch(await card.locator('.device-legend').textContent(), /Abonnement/);
      assert.equal(await page.evaluate(() => window.fixtureCalls.some((command) => 'include_subscription' in command)), false);
      await page.evaluate(() => window.fixtureCard.setConfig({ type: 'custom:bsc-electricity-hourly-card' }));
      await page.waitForFunction(() => !window.fixtureCard._loading);
      await page.evaluate(() => { window.fixtureCard._date = '2026-12-08'; window.fixtureCard._invalidate(); });
      await page.waitForFunction(() => window.fixtureCard._data.date === '2026-12-08' && !window.fixtureCard._loading);
      assert.equal(await card.locator('[data-hour]').count(), 7, 'current incomplete hour stays absent');
      await checkBillSummary();
      assert.equal(await page.evaluate(() => window.fixtureCard._data.summary.subscription_coverage.expected_seconds), 7 * 3600);
      await page.evaluate(() => { window.fixtureCard._date = '2026-12-07'; window.fixtureCard._invalidate(); });
      await page.waitForFunction(() => window.fixtureCard._data.date === '2026-12-07' && !window.fixtureCard._loading);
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
  await fs.writeFile(path.join(output, 'report.json'), JSON.stringify({
    status: 'passed', registrationChecks, report, failures,
  }, null, 2));
  console.log(JSON.stringify({
    status: 'passed',
    screenshots: report.flatMap((item) => ['', '-daily', '-monthly'].map((suffix) => item.name + suffix + '.png')),
    registrationChecks, checks: report, failures,
  }));
} finally {
  await browser.close();
  await new Promise((resolve) => server.close(resolve));
}
