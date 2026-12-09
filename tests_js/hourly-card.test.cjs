/* Focused data-safety and request-lifecycle checks; real rendering is checked separately. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(
  __dirname, '..', 'custom_components', 'bsc_teleinfo_cost', 'www',
  'bsc-electricity-hourly-card.js',
), 'utf8');

function environment(options = {}) {
  class Element {
    constructor() { this.isConnected = true; }
    attachShadow() {
      this.shadowRoot = {
        innerHTML: '', addEventListener() {}, querySelector() { return null; },
        querySelectorAll() { return []; },
      };
      return this.shadowRoot;
    }
    getBoundingClientRect() { return { width: 620 }; }
  }
  const registry = new Map();
  const context = vm.createContext({
    HTMLElement: Element, Intl, Date, console,
    customElements: {
      get: (name) => registry.get(name),
      define: (name, value) => registry.set(name, value),
    },
    window: { setTimeout, clearTimeout, setInterval, clearInterval, customCards: [], ...options.window },
    ...(options.document ? { document: options.document } : {}),
  });
  vm.runInContext(source, context);
  return {
    context,
    registry,
    Card: registry.get('bsc-electricity-hourly-card'),
    evaluate(expression, input) {
      context.input = input;
      return JSON.parse(vm.runInContext('JSON.stringify(' + expression + ')', context));
    },
  };
}

test('standalone registration is immediate and schedules no HA readiness polling', () => {
  const timers = [];
  const env = environment({
    document: { readyState: 'complete', querySelector: () => null },
    window: { setTimeout: (callback) => timers.push(callback) },
  });
  assert.equal(typeof env.Card, 'function');
  assert.equal(timers.length, 0);
  assert.equal(env.context.window.customCards.length, 1);
});

test('early duplicate imports follow the replaced registry and HTMLElement only once', () => {
  const timers = [];
  const env = environment({
    document: { readyState: 'complete', querySelector: () => ({}) },
    window: { setTimeout: (callback) => timers.push(callback) },
  });
  assert.equal(env.Card, undefined);
  assert.equal(env.registry.size, 0);
  assert.equal(env.context.window.customCards.length, 0);
  assert.equal(timers.length, 1);
  vm.runInContext('(() => {\n' + source + '\n})();', env.context);
  assert.equal(timers.length, 2);

  // Like the scoped-registry polyfill, replace both globals after module import.
  const replacement = new Map([['home-assistant', class HomeAssistant {}]]);
  const FinalHTMLElement = class extends env.context.HTMLElement {};
  env.context.HTMLElement = FinalHTMLElement;
  env.context.customElements = {
    get: (name) => replacement.get(name),
    define: (name, value) => replacement.set(name, value),
  };
  while (timers.length) timers.shift()();
  const Card = replacement.get('bsc-electricity-hourly-card');
  assert.equal(typeof Card, 'function');
  assert.equal(Object.getPrototypeOf(Card.prototype), FinalHTMLElement.prototype);
  assert.equal(env.registry.size, 0, 'nothing was registered into the old registry');
  assert.equal(timers.length, 0, 'polling stops once HA is ready');
  assert.equal(env.context.window.customCards.length, 1);
});

test('official scoped-registry readiness registers promptly and duplicate loads are harmless', () => {
  const timers = [];
  const env = environment({
    document: { readyState: 'complete', querySelector: () => ({}) },
    window: { __haScopedRegistryReady: true, setTimeout: (callback) => timers.push(callback) },
  });
  const original = env.Card;
  assert.equal(typeof original, 'function');
  vm.runInContext('(() => {\n' + source + '\n})();', env.context);
  assert.equal(env.registry.get('bsc-electricity-hourly-card'), original);
  assert.equal(env.context.window.customCards.length, 1);
  assert.equal(timers.length, 0);
});

test('a module loaded before body parsing waits once and standalone previews still register', () => {
  const listeners = [];
  const document = {
    readyState: 'loading', querySelector: () => null,
    addEventListener: (name, callback, options) => listeners.push({ name, callback, options }),
  };
  const env = environment({ document });
  assert.equal(env.Card, undefined);
  assert.equal(listeners.length, 1);
  assert.equal(listeners[0].name, 'DOMContentLoaded');
  assert.equal(listeners[0].options.once, true);
  document.readyState = 'interactive';
  listeners[0].callback();
  assert.equal(typeof env.registry.get('bsc-electricity-hourly-card'), 'function');
});

function hour(overrides = {}) {
  return {
    start: '2026-12-07T00:06:00+01:00',
    end: '2026-12-07T01:06:00+01:00',
    period: 'HCH', status: 'ok', total_cost: 0.3,
    devices: [{ id: 'sensor.fridge', name: 'Fridge', status: 'ok', cost: 0.1 }],
    unallocated_cost: 0.2, breakdown_status: 'ok',
    ...overrides,
  };
}

test('only closed 3600-second windows enter the chart', () => {
  const env = environment();
  const response = {
    generated_at: '2026-12-07T00:30:00Z',
    hours: [
      hour(),
      hour({ start: '2026-12-07T01:06:00+01:00', end: '2026-12-07T02:06:00+01:00' }),
      hour({ end: '2026-12-07T00:36:00+01:00' }),
      hour({ start: 'bad timestamp' }),
    ],
  };
  assert.equal(env.evaluate('bscClosedHours(input)', response).length, 1);
});

test('unavailable hours remain gaps; a measured zero remains valid', () => {
  const env = environment();
  assert.deepEqual(env.evaluate('bscSegments(input)', hour({
    status: 'missing_data', total_cost: null,
  })), []);
  assert.equal(env.evaluate('bscUsable(input)', hour({
    total_cost: 0, devices: [], unallocated_cost: 0,
  })), true);
});

test('consistent equipment and unallocated cost are kept without rescaling', () => {
  const env = environment();
  const segments = env.evaluate('bscSegments(input)', hour());
  assert.deepEqual(segments.map((segment) => segment.cost), [0.1, 0.2]);
});

test('inconsistent equipment totals show the independent general meter', () => {
  const env = environment();
  const input = hour({
    devices: [{ id: 'sensor.fridge', status: 'ok', cost: 0.4 }],
    unallocated_cost: -0.1, breakdown_status: 'inconsistent',
  });
  const segments = env.evaluate('bscSegments(input)', input);
  assert.deepEqual(segments.map((segment) => [segment.id, segment.cost]), [['__total', 0.3]]);
  assert.equal(input.devices[0].cost, 0.4);
  assert.equal(input.unallocated_cost, -0.1);
});

test('subscription is a separate stack and never changes equipment or unallocated consumption', () => {
  const env = environment();
  const input = hour({ subscription_cost: 0.05, subscription_status: 'ok', bill_cost: 0.35, bill_status: 'ok' });
  const before = JSON.stringify(input);
  assert.equal(env.evaluate('bscDisplayCost(input, true)', input), 0.35);
  assert.deepEqual(env.evaluate('bscDisplaySegments(input, true)', input).map((part) => [part.id, part.cost]), [
    ['__subscription', 0.05], ['sensor.fridge', 0.1], ['__unallocated', 0.2],
  ]);
  assert.equal(env.evaluate('bscDisplayCost(input, false)', input), 0.3);
  assert.deepEqual(env.evaluate('bscDisplaySegments(input, false)', input).map((part) => part.cost), [0.1, 0.2]);
  assert.equal(JSON.stringify(input), before);
});

test('subscription-only closed hours stay visible and clearly partial when consumption is missing', () => {
  const env = environment();
  const input = hour({
    status: 'missing_data', total_cost: null, total_energy_kwh: null, devices: [], unallocated_cost: null,
    subscription_cost: 0.05, subscription_status: 'ok', bill_cost: 0.05, bill_status: 'partial',
  });
  assert.equal(env.evaluate('bscDisplayCost(input, true)', input), 0.05);
  assert.equal(env.evaluate('bscDisplayCost(input, false)', input), null);
  assert.equal(env.evaluate('bscDisplayPartial(input, true)', input), true);
  assert.deepEqual(env.evaluate('bscDisplaySegments(input, true)', input).map((part) => part.id), ['__subscription']);
  const card = new env.Card();
  const chart = card._chartMarkup([input]);
  const detail = card._detailMarkup(input, {});
  assert.match(chart, /data-series="__subscription"/);
  assert.match(chart, /partial-outline/);
  assert.match(detail, /Consommation indisponible.*Seul l’abonnement connu/s);
  assert.match(detail, /Total connu/);
  assert.match(detail, /class="subscription-row"[\s\S]*?<td>—<\/td><td>0,05/);
});

test('zero subscription is known while missing and pretracking subscription stay null', () => {
  const env = environment();
  const zero = hour({ subscription_cost: 0, subscription_status: 'ok', bill_cost: 0.3, bill_status: 'ok' });
  assert.equal(env.evaluate('bscSubscriptionCost(input)', zero), 0);
  assert.equal(env.evaluate('bscDisplayPartial(input, true)', zero), false);
  for (const status of ['missing_data', 'not_tracked']) {
    const input = hour({ subscription_cost: null, subscription_status: status, bill_cost: 0.3, bill_status: 'partial' });
    assert.equal(env.evaluate('bscSubscriptionCost(input)', input), null);
    assert.equal(env.evaluate('bscDisplayCost(input, true)', input), 0.3);
    assert.equal(env.evaluate('bscDisplayPartial(input, true)', input), true);
    const detail = new env.Card()._detailMarkup(input, {});
    assert.match(detail, /class="subscription-row"[\s\S]*?<td>—<\/td><td>—<\/td>/);
  }
});

test('future and wholly untracked amounts do not become zero or display a fabricated bill', () => {
  const env = environment();
  for (const status of ['future', 'not_tracked', 'missing_data']) {
    const input = hour({
      status: 'future', total_cost: null, subscription_cost: null, subscription_status: status,
      bill_cost: null, bill_status: status,
    });
    assert.equal(env.evaluate('bscDisplayCost(input, true)', input), null);
    assert.deepEqual(env.evaluate('bscDisplaySegments(input, true)', input), []);
  }
  const response = {
    generated_at: '2026-12-07T01:00:00+01:00',
    buckets: [hour({ subscription_cost: 0.05, subscription_status: 'ok', bill_cost: 0.35, bill_status: 'ok' })],
  };
  assert.deepEqual(env.evaluate("bscDisplayBuckets(input, 'hour')", response), [], 'current hour is still excluded');
});

test('card subscription opt-out is boolean, defaults on, and keeps consumption-only tables', () => {
  const env = environment();
  const card = new env.Card();
  card._render = () => {};
  card.setConfig({});
  assert.equal(card._includesSubscription(), true);
  card.setConfig({ include_subscription: false });
  assert.equal(card._includesSubscription(), false);
  const input = hour({ subscription_cost: 0.05, subscription_status: 'ok', bill_cost: 0.35, bill_status: 'ok' });
  assert.doesNotMatch(card._tableMarkup(input, {}), /Abonnement/);
  assert.doesNotMatch(card._chartMarkup([input]), /__subscription/);
  assert.throws(() => card.setConfig({ include_subscription: 'false' }), /include_subscription/);
});

test('range summary displays the backend bill and subscription coverage independently of consumption', () => {
  const env = environment();
  const card = new env.Card();
  const summary = hour({
    status: 'partial', total_cost: 9, total_energy_kwh: 36,
    subscription_cost: 1, subscription_status: 'partial', bill_cost: 10, bill_status: 'partial',
    subscription_coverage: { expected_seconds: 86400, known_seconds: 43200, missing_seconds: 21600, not_tracked_seconds: 21600 },
  });
  const markup = card._summaryMarkup({ summary });
  assert.match(markup, /12 h couvertes.*6 h sans historique.*6 h avant le suivi/);
  assert.match(markup, /class="total-row"[\s\S]*?10,00/);
  assert.match(markup, /class="subscription-row"[\s\S]*?1,00/);
});

test('labels are escaped and repeated DST hours retain their distinct offsets', () => {
  const env = environment();
  const unsafe = '<img src=x onerror="alert(1)"> & \'test\'';
  const escaped = env.evaluate('bscEscape(input)', unsafe);
  assert.equal(escaped.includes('<'), false);
  assert.equal(escaped.includes('"'), false);
  assert.ok(escaped.includes('&lt;img'));
  const first = '2026-10-25T02:06:00+02:00';
  const second = '2026-10-25T02:06:00+01:00';
  assert.equal(env.evaluate('bscClock(input)', first), env.evaluate('bscClock(input)', second));
  assert.notEqual(env.evaluate('bscOffset(input)', first), env.evaluate('bscOffset(input)', second));
});

test('request uses unified hourly view with Energy devices and no obsolete precision mode', async () => {
  const env = environment();
  const card = new env.Card();
  card._render = () => {};
  card._config = { devices: 'energy' };
  card._date = '2026-12-07';
  card._entryId = 'entry';
  let command;
  card._hass = {
    callWS: async (value) => {
      command = value;
      return { date: value.date, generated_at: '2026-12-08T00:00:00Z', hours: [] };
    },
  };
  await card._load(true);
  assert.deepEqual(JSON.parse(JSON.stringify(command)), {
    type: 'bsc_teleinfo_cost/periods', aggregation: 'hour',
    date: '2026-12-07', devices: 'energy', entry_id: 'entry',
  });
});

test('calendar navigation clamps month and year boundaries and keeps the anchor valid', () => {
  const env = environment();
  assert.equal(env.evaluate("bscShiftPeriod('2026-01-31', 1, 'day')"), '2026-02-28');
  assert.equal(env.evaluate("bscShiftPeriod('2024-02-29', 1, 'month')"), '2025-02-28');
  assert.equal(env.evaluate("bscShiftPeriod('2026-12-08', 1, 'day')"), '2027-01-08');
  assert.equal(env.evaluate("bscScopeKey('2026-12-08', 'day')"), '2026-12');
  assert.equal(env.evaluate("bscScopeKey('2026-12-08', 'month')"), '2026');
});

test('daily and monthly YAML views are optional and validated', () => {
  const env = environment();
  const card = new env.Card();
  card._render = () => {};
  card.setConfig({ view: 'daily' });
  assert.equal(card._aggregation, 'day');
  card.setConfig({ view: 'monthly' });
  assert.equal(card._aggregation, 'month');
  card.setConfig({});
  assert.equal(card._aggregation, 'hour');
  assert.throws(() => card.setConfig({ view: 'weekly' }), /view/);
});

test('grouped partial values remain known subtotals and future values never become zero', () => {
  const env = environment();
  const partial = hour({
    end: '2026-12-08T00:06:00+01:00',
    status: 'partial', in_progress: true,
    coverage: { expected_hours: 24, completed_hours: 16, counted_hours: 15, missing_hours: 1, pending_hours: 8 },
    devices: [{ id: 'sensor.fridge', status: 'partial', cost: 0.1 }],
  });
  const future = hour({
    start: '2026-12-09T00:06:00+01:00',
    end: '2026-12-10T00:06:00+01:00',
    status: 'future', total_cost: null, devices: [], unallocated_cost: null,
  });
  assert.equal(env.evaluate('bscUsable(input)', partial), true);
  assert.equal(env.evaluate('bscUsable(input)', future), false);
  assert.deepEqual(env.evaluate('bscSegments(input)', partial).map((item) => item.cost), [0.1, 0.2]);
  assert.equal(env.evaluate("bscDisplayBuckets(input, 'day').length", { buckets: [partial, future] }), 2);
  assert.equal(env.evaluate('bscDefaultIndex(input)', [partial, future]), 0);
  assert.match(env.evaluate('bscCoverageText(input)', partial), /15 h valorisées.*16 h terminées.*1 h sans données/);
});

test('grouped chart and detail do not assign one HP or HC tariff to mixed daily costs', () => {
  const env = environment();
  const card = new env.Card();
  card._aggregation = 'day';
  const bucket = hour({
    end: '2026-12-08T00:06:00+01:00',
    period: null, unit_price: null,
    devices: [{ id: 'sensor.fridge', name: 'Fridge', status: 'ok', cost: 0.1, energy_kwh: 0.5 }],
  });
  const chart = card._chartMarkup([bucket]);
  const detail = card._detailMarkup(bucket, { devices: [] });
  assert.equal(chart.includes('class="tariff-band"'), false);
  assert.equal(detail.includes('class="tariff-chip'), false);
  assert.equal(detail.includes('€/kWh'), false);
  assert.match(detail, /7 décembre 2026/);
});

test('equipment range totals use backend summary values and retain partial coverage', () => {
  const env = environment();
  const card = new env.Card();
  card._date = '2026-12-07';
  card._aggregation = 'month';
  const html = card._summaryMarkup({
    devices: [{ id: 'sensor.fridge', name: 'Fridge' }],
    summary: {
      status: 'partial', total_cost: 99, total_energy_kwh: 400, in_progress: true,
      devices: [{
        id: 'sensor.fridge', name: 'Fridge', status: 'partial', energy_kwh: 180, cost: 42,
        coverage: { counted_hours: 20, completed_hours: 24, missing_hours: 4 },
      }],
      coverage: { counted_hours: 24, completed_hours: 24, missing_hours: 0, pending_hours: 1 },
    },
  });
  assert.match(html, /Équipements sur la période/);
  assert.match(html, /42,00/);
  assert.match(html, /99,00/);
  assert.match(html, /Partiel.*20 h valorisées.*4 h sans données/);
});

test('inconsistent range totals expose the signed remainder and possible cancellation', () => {
  const env = environment();
  const card = new env.Card();
  card._date = '2026-12-07';
  card._aggregation = 'day';
  const html = card._summaryMarkup({
    summary: {
      status: 'ok', total_cost: 10, total_energy_kwh: 40, devices: [],
      breakdown_status: 'inconsistent', unallocated_cost: -1.25, unallocated_energy_kwh: -5,
    },
  });
  assert.match(html, /Écart non attribué sur la consommation/);
  assert.match(html, /-1,25/);
  assert.match(html, /-5,000/);
  assert.match(html, /même s’ils se compensent/);
});

test('a late hourly response cannot overwrite the monthly view for the same date', async () => {
  const env = environment();
  const card = new env.Card();
  card._render = () => {};
  card._config = { devices: 'energy' };
  card._date = '2026-12-07';
  const pending = [];
  card._hass = { callWS: (command) => new Promise((resolve) => pending.push({ command, resolve })) };
  const first = card._load(true);
  card._aggregation = 'month';
  card._invalidate();
  pending[0].resolve({ aggregation: 'hour', date: card._date, generated_at: '2026-12-08T00:00:00Z', buckets: [] });
  await first;
  assert.equal(card._data, null);
  assert.equal(pending[1].command.aggregation, 'month');
  pending[1].resolve({ aggregation: 'month', date: card._date, buckets: [] });
  await new Promise(setImmediate);
  assert.equal(card._data.aggregation, 'month');
});

test('a late response from the previous day cannot replace the selected day', async () => {
  const env = environment();
  const card = new env.Card();
  card._render = () => {};
  card._config = { devices: 'energy' };
  card._date = '2026-12-06';
  const pending = [];
  card._hass = { callWS: (command) => new Promise((resolve) => pending.push({ command, resolve })) };
  const first = card._load(true);
  card._date = '2026-12-07';
  card._invalidate();
  pending[0].resolve({ date: '2026-12-06', generated_at: '2026-12-08T00:00:00Z', hours: [] });
  await first;
  assert.equal(card._data, null);
  assert.equal(pending.length, 2);
  assert.equal(pending[1].command.date, '2026-12-07');
  pending[1].resolve({ date: '2026-12-07', generated_at: '2026-12-08T00:00:00Z', hours: [] });
  await new Promise(setImmediate);
  assert.equal(card._data.date, '2026-12-07');
});
