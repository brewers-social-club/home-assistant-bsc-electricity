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

function environment() {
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
    window: { setTimeout, clearTimeout, setInterval, clearInterval, customCards: [] },
  });
  vm.runInContext(source, context);
  return {
    context,
    Card: registry.get('bsc-electricity-hourly-card'),
    evaluate(expression, input) {
      context.input = input;
      return JSON.parse(vm.runInContext('JSON.stringify(' + expression + ')', context));
    },
  };
}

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

test('request uses Energy devices and sends no obsolete precision-mode option', async () => {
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
    type: 'bsc_teleinfo_cost/hourly', date: '2026-12-07', devices: 'energy', entry_id: 'entry',
  });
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
