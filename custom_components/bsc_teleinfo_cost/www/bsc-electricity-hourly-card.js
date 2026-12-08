/* BSC Électricité — local, dependency-free hourly cost card. */

const BSC_CARD_TAG = 'bsc-electricity-hourly-card';
const BSC_ZONE = 'Europe/Paris';
const BSC_PALETTE = [
  '#5687dc', '#ab70c8', '#35a3a4', '#d47c68', '#8e9c48', '#bd6b94',
  '#6495a8', '#bd934d', '#8085c9', '#51a887', '#b57c4d', '#9c84a1',
];
const BSC_STATUS = {
  ok: 'Disponible',
  missing_data: 'Relevés manquants',
  boundary_uncertain: 'Mesure indisponible à la limite du créneau',
  mixed_tariff: 'Changement de tarif pendant le créneau',
  counter_reset: 'Remise à zéro du compteur',
  invalid_unit: 'Unité de mesure incompatible',
  invalid_value: 'Mesure non exploitable',
  invalid_hierarchy: 'Équipements imbriqués incohérents',
  inconsistent: 'Les sous-compteurs ne correspondent pas au total',
  unavailable: 'Mesure indisponible',
  unsupported: 'Mesure non prise en charge',
  unsupported_statistic: 'Cet équipement ne fournit pas de compteur d’énergie',
  unsupported_entity: 'Cet équipement ne fournit pas de compteur d’énergie',
  parent_unavailable: 'Détail du sous-compteur indisponible',
  child_unavailable: 'Détail du sous-compteur indisponible',
  missing_child: 'Détail du sous-compteur indisponible',
  negative_exclusive: 'Sous-compteurs supérieurs au compteur parent',
  no_energy_devices: 'Aucun équipement individuel n’est configuré dans le tableau de bord Énergie.',
  recorder_unavailable: 'L’historique Home Assistant n’est pas disponible.',
};

function bscEscape(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, function (char) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char];
  });
}

function bscNumber(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

function bscMoney(value, detailed) {
  if (!bscNumber(value)) return '—';
  const digits = detailed || (value !== 0 && Math.abs(value) < 0.01) ? 4 : 2;
  return new Intl.NumberFormat('fr-FR', {
    style: 'currency', currency: 'EUR', minimumFractionDigits: 2,
    maximumFractionDigits: digits,
  }).format(value);
}

function bscQuantity(value, digits) {
  if (!bscNumber(value)) return '—';
  return new Intl.NumberFormat('fr-FR', {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  }).format(value);
}

function bscDuration(seconds) {
  if (!bscNumber(seconds)) return '—';
  if (seconds >= 3600) return bscQuantity(seconds / 3600, 1) + ' h';
  if (seconds >= 60) return bscQuantity(seconds / 60, 1) + ' min';
  return bscQuantity(seconds, 0) + ' s';
}

function bscToday(now) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: BSC_ZONE, year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(now || new Date());
  const find = (name) => parts.find((part) => part.type === name).value;
  return find('year') + '-' + find('month') + '-' + find('day');
}

function bscDayLabel(day) {
  return new Intl.DateTimeFormat('fr-FR', {
    timeZone: 'UTC', weekday: 'long', day: 'numeric', month: 'long',
  }).format(new Date(day + 'T12:00:00Z'));
}

function bscValidDate(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(value + 'T12:00:00Z');
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

function bscShiftDay(day, amount) {
  const value = new Date(day + 'T12:00:00Z');
  value.setUTCDate(value.getUTCDate() + amount);
  return value.toISOString().slice(0, 10);
}

function bscClock(value) {
  return new Intl.DateTimeFormat('fr-FR', {
    timeZone: BSC_ZONE, hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(new Date(value));
}

function bscOffset(value) {
  const match = String(value).match(/([+-]\d{2}:\d{2}|Z)$/);
  return match ? (match[1] === 'Z' ? 'UTC' : 'UTC' + match[1]) : BSC_ZONE;
}

function bscRange(hour) {
  return bscClock(hour.start) + ' – ' + bscClock(hour.end);
}

function bscTariff(period) {
  const values = {
    HCH: ['HC', 'Heures creuses · saison haute', 'hc'],
    HCB: ['HC', 'Heures creuses · saison basse', 'hc'],
    HPH: ['HP', 'Heures pleines · saison haute', 'hp'],
    HPB: ['HP', 'Heures pleines · saison basse', 'hp'],
  };
  return values[period] || ['—', 'Tarif non déterminé', 'unknown'];
}

function bscColor(id) {
  let hash = 0;
  for (const char of String(id)) hash = ((hash << 5) - hash + char.charCodeAt(0)) | 0;
  return BSC_PALETTE[(hash >>> 0) % BSC_PALETTE.length];
}

function bscIssue(value) {
  if (typeof value === 'string') return BSC_STATUS[value] || value;
  if (!value || typeof value !== 'object') return '';
  const message = value.message || value.description || BSC_STATUS[value.code] || value.code || '';
  const subject = value.name || value.entity || value.entity_id;
  return subject ? String(subject) + ' : ' + String(message) : String(message);
}

function bscUsable(hour) {
  return hour.status === 'ok' && bscNumber(hour.total_cost) && hour.total_cost >= 0;
}

function bscClosedHours(data) {
  const asOf = Date.parse(data.generated_at);
  const limit = Number.isFinite(asOf) ? asOf : Date.now();
  return (Array.isArray(data.hours) ? data.hours : []).filter((hour) => {
    const start = Date.parse(hour.start);
    const end = Date.parse(hour.end);
    return Number.isFinite(start) && Number.isFinite(end)
      && Math.abs(end - start - 3600000) < 1 && end <= limit;
  });
}

function bscSegments(hour) {
  if (!bscUsable(hour)) return [];
  if (hour.breakdown_status === 'inconsistent') {
    return [{ id: '__total', name: 'Total du compteur', cost: hour.total_cost, color: '#7894b2' }];
  }
  const segments = (Array.isArray(hour.devices) ? hour.devices : [])
    .filter((device) => device.status === 'ok' && bscNumber(device.cost) && device.cost > 0)
    .map((device) => ({
      id: device.id, name: device.name || device.id, cost: device.cost, color: bscColor(device.id),
    }));
  if (bscNumber(hour.unallocated_cost) && hour.unallocated_cost > 0) {
    segments.push({
      id: '__unallocated', name: 'Non attribué', cost: hour.unallocated_cost, color: '#9299a3',
    });
  }
  const sum = segments.reduce((total, segment) => total + segment.cost, 0);
  // Never create a falsely reconciled stack from malformed or inconsistent data.
  const tolerance = Math.max(1e-8, Math.abs(hour.total_cost) * 1e-6);
  if (Math.abs(sum - hour.total_cost) > tolerance) {
    return [{ id: '__total', name: 'Total du compteur', cost: hour.total_cost, color: '#7894b2' }];
  }
  return segments;
}

const BSC_STYLES = [
  ':host{display:block;color:var(--primary-text-color,#20252c);font-family:var(--paper-font-body1_-_font-family,Roboto,Arial,sans-serif)}',
  '*{box-sizing:border-box}ha-card{display:block;overflow:hidden;padding:20px 0 0;background:var(--ha-card-background,var(--card-background-color,#fff));border-radius:var(--ha-card-border-radius,16px)}',
  '.head,.controls,.summary,.notes,.detail,.device-legend,.tariff-legend,.entry-picker,.warnings{margin-left:20px;margin-right:20px}',
  '.head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}.head h2{margin:0;font-size:20px;line-height:1.35;font-weight:600}.local{margin-top:4px;color:var(--secondary-text-color,#666);font-size:13px}',
  'button,input,select{font:inherit;color:inherit}button{cursor:pointer}button:disabled{opacity:.35;cursor:default}',
  '.icon-button{width:36px;height:36px;border:1px solid var(--divider-color,#d7dce2);border-radius:50%;background:transparent;font-size:22px;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0}',
  'button:focus-visible,input:focus-visible,select:focus-visible,.hour:focus{outline:2px solid var(--primary-color,#168bd2);outline-offset:3px}',
  '.controls{display:flex;align-items:center;gap:9px;margin-top:18px}.date-wrap{flex:1;min-width:0}.date-label{text-align:center;font-size:14px;font-weight:600;text-transform:capitalize}.date-input{display:block;margin:4px auto 0;max-width:145px;width:100%;border:0;background:transparent;color:var(--secondary-text-color,#666);font-size:12px;text-align:center;color-scheme:light dark}',
  '.today{margin-left:4px;padding:7px 10px;background:transparent;border:1px solid var(--divider-color,#d7dce2);border-radius:8px;font-size:12px}',
  '.summary{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;margin-top:20px}.amount{font-size:32px;line-height:1.2;font-weight:600;letter-spacing:-.7px}.summary-label{margin-top:4px;color:var(--secondary-text-color,#666);font-size:12px;line-height:1.45}.hour-count{font-size:12px;color:var(--secondary-text-color,#666);text-align:right;padding-bottom:3px}',
  '.notes{font-size:12px;line-height:1.55;color:var(--secondary-text-color,#666);margin-top:14px;margin-bottom:12px}.notes strong{font-weight:500}',
  '.tariff-legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;margin-top:12px}.legend-item{display:inline-flex;align-items:center;gap:6px}.swatch{display:inline-block;width:10px;height:10px;border-radius:3px;flex-shrink:0}.hc-swatch{background:#239b70}.hp-swatch{background:#d58b23}.gap-swatch{border:1px dashed var(--secondary-text-color,#777);background:transparent}',
  '.chart-scroll{overflow-x:auto;overflow-y:hidden;overscroll-behavior-x:contain;margin-top:5px;padding:0 6px;scrollbar-width:thin}.chart{display:block;max-width:none}.grid-line{stroke:var(--divider-color,#dce0e5);stroke-width:1;stroke-dasharray:3 4}.axis-label,.hour-label{fill:var(--secondary-text-color,#68727e);font-family:inherit;font-size:10px}.hour{cursor:pointer;outline:none}.hit-area{fill:transparent}.selected-outline{fill:none;stroke:transparent;stroke-width:2}.hour.is-selected .selected-outline,.hour:focus .selected-outline{stroke:var(--primary-color,#168bd2)}.hour:hover .hit-area{fill:var(--divider-color,rgba(0,0,0,.05))}.gap-mark{fill:none;stroke:var(--secondary-text-color,#87909b);stroke-dasharray:3 3;stroke-width:1}.zero-mark{stroke:var(--secondary-text-color,#87909b);stroke-width:2}',
  '.device-legend{display:flex;gap:8px 14px;flex-wrap:wrap;font-size:11px;line-height:1.45;margin-top:4px;margin-bottom:16px;max-height:76px;overflow:auto}.device-legend .legend-item{max-width:100%}.device-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:220px}',
  '.detail{border-top:1px solid var(--divider-color,#dce0e5);padding-top:16px;padding-bottom:20px;min-height:110px}.detail-heading{display:flex;align-items:center;justify-content:space-between;gap:8px}.detail h3{margin:0;font-size:17px;font-weight:600}.tariff-chip{border-radius:6px;padding:4px 7px;font-size:12px;font-weight:600;white-space:nowrap}.tariff-chip.hc{background:rgba(35,155,112,.14);border:1px solid rgba(35,155,112,.5)}.tariff-chip.hp{background:rgba(213,139,35,.15);border:1px solid rgba(213,139,35,.5)}.tariff-chip.unknown{background:var(--divider-color,#ddd)}',
  '.detail-meta{font-size:12px;line-height:1.6;color:var(--secondary-text-color,#666);margin-top:6px}.detail-price{margin-top:8px;font-size:13px}.table-scroll{overflow:auto;max-height:340px;margin-top:14px}table{width:100%;border-collapse:collapse;table-layout:auto;font-size:12px}th{text-align:left;font-size:11px;color:var(--secondary-text-color,#666);font-weight:500;padding:0 0 8px}th:nth-child(n+2),td:nth-child(n+2){text-align:right;white-space:nowrap;padding-left:9px}td{padding:9px 0;border-top:1px solid var(--divider-color,#e4e6e8);vertical-align:top}.device-cell{display:flex;align-items:flex-start;gap:7px;line-height:1.4}.device-cell .swatch{margin-top:3px}.small{display:block;font-size:10px;color:var(--secondary-text-color,#666);margin-top:2px}.total-row{font-weight:600}.unavailable{color:var(--secondary-text-color,#666)}',
  '.message{margin:16px 20px 20px;padding:16px;border-radius:10px;background:var(--secondary-background-color,#f3f5f7);font-size:13px;line-height:1.6}.message h3{margin:0 0 6px;font-size:15px}.message p{margin:0}.alert{border-left:3px solid #d58b23;background:rgba(213,139,35,.10);padding:10px 12px;border-radius:5px;margin-top:12px;font-size:12px;line-height:1.55}.error{border-left:3px solid var(--error-color,#db4437)}',
  '.entry-picker{margin-top:16px;font-size:13px}.entry-picker label{display:block;margin-bottom:6px}.entry-picker select{width:100%;padding:10px;border:1px solid var(--divider-color,#ccc);border-radius:8px;background:var(--card-background-color,#fff)}',
  '.warnings{margin-top:0;margin-bottom:16px;font-size:12px;color:var(--secondary-text-color,#666);line-height:1.55}.warnings summary{cursor:pointer}.warnings ul{padding-left:18px;margin-bottom:0}.loading-line{height:2px;background:var(--divider-color,#ddd);overflow:hidden;margin-top:12px}.loading-line:after{content:"";display:block;width:35%;height:100%;background:var(--primary-color,#168bd2);animation:bsc-loading 1.2s ease-in-out infinite}@keyframes bsc-loading{from{transform:translateX(-100%)}to{transform:translateX(400%)}}',
  '@media(prefers-reduced-motion:reduce){.loading-line:after{animation:none;width:100%;opacity:.5}}',
  '@media(max-width:420px){ha-card{padding-top:16px}.head,.controls,.summary,.notes,.detail,.device-legend,.tariff-legend,.entry-picker,.warnings{margin-left:14px;margin-right:14px}.head h2{font-size:18px}.amount{font-size:29px}.controls{gap:6px}.today{padding:7px 8px}.detail h3{font-size:16px}th:nth-child(n+2),td:nth-child(n+2){padding-left:7px}.message{margin-left:14px;margin-right:14px}}',
].join('\n');

class BSCElectricityHourlyCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._date = bscToday();
    this._entryId = null;
    this._data = null;
    this._dataKey = '';
    this._error = '';
    this._loading = false;
    this._inflight = false;
    this._queued = false;
    this._generation = 0;
    this._lastFetch = 0;
    this._selected = -1;
    this._entries = [];
    this._width = 0;
    this._scrollToEnd = true;
    this.shadowRoot.addEventListener('click', (event) => this._onClick(event));
    this.shadowRoot.addEventListener('change', (event) => this._onChange(event));
    this.shadowRoot.addEventListener('keydown', (event) => this._onKey(event));
    this.shadowRoot.addEventListener('pointerover', (event) => {
      if (event.pointerType === 'touch') return;
      const target = event.target.closest && event.target.closest('[data-hour]');
      if (target) this._showDetail(Number(target.dataset.hour), false);
    });
    this.shadowRoot.addEventListener('pointerout', (event) => {
      const target = event.target.closest && event.target.closest('.chart');
      if (target && (!event.relatedTarget || !target.contains(event.relatedTarget))) {
        this._showDetail(this._selected, false);
      }
    });
  }

  static getStubConfig() {
    return { type: 'custom:' + BSC_CARD_TAG, devices: 'energy' };
  }

  setConfig(config) {
    if (!config || typeof config !== 'object') throw new Error('Configuration de carte invalide.');
    const devices = config.devices === undefined ? 'energy' : config.devices;
    if (devices !== 'energy' && (!Array.isArray(devices) || devices.length > 30
      || devices.some((device) => !device || typeof device.entity !== 'string'))) {
      throw new Error('devices doit être "energy" ou une liste de 30 compteurs au maximum.');
    }
    this._config = { ...config, devices };
    this._entryId = typeof config.entry_id === 'string' && config.entry_id ? config.entry_id : null;
    this._invalidate();
  }

  set hass(value) {
    this._hass = value;
    if (this.isConnected && this._config
      && (!this._data || Date.now() - this._lastFetch >= 60000)) this._load();
  }

  get hass() { return this._hass; }

  getCardSize() { return 9; }

  getGridOptions() {
    return { columns: 12, rows: 'auto', min_columns: 6 };
  }

  connectedCallback() {
    this._render();
    this._timer = window.setInterval(() => this._load(true), 60000);
    if (typeof ResizeObserver !== 'undefined') {
      this._resizeObserver = new ResizeObserver((entries) => {
        const width = Math.round(entries[0].contentRect.width);
        if (width > 0 && Math.abs(width - this._width) > 2) {
          this._width = width;
          this._render();
        }
      });
      this._resizeObserver.observe(this);
    }
    this._load();
  }

  disconnectedCallback() {
    window.clearInterval(this._timer);
    this._timer = null;
    if (this._resizeObserver) this._resizeObserver.disconnect();
    this._resizeObserver = null;
    this._generation += 1;
    this._queued = false;
  }

  _key() {
    return JSON.stringify([this._date, this._entryId, this._config && this._config.devices]);
  }

  _invalidate() {
    this._generation += 1;
    this._lastFetch = 0;
    this._selected = -1;
    this._error = '';
    this._scrollToEnd = this._date === bscToday();
    this._render();
    this._load(true);
  }

  async _load(force) {
    if (!this.isConnected || !this._hass || !this._config) return;
    if (!force && this._dataKey === this._key() && Date.now() - this._lastFetch < 55000) return;
    if (this._inflight) {
      this._queued = true;
      return;
    }
    const generation = this._generation;
    const key = this._key();
    const command = {
      type: 'bsc_teleinfo_cost/hourly', date: this._date, devices: this._config.devices,
    };
    if (this._entryId) command.entry_id = this._entryId;
    this._inflight = true;
    this._loading = true;
    this._error = '';
    this._render();
    let timeout;
    try {
      const response = await Promise.race([
        this._hass.callWS(command),
        new Promise((resolve, reject) => {
          timeout = window.setTimeout(
            () => reject(new Error('Le chargement prend trop de temps. Réessaie dans quelques instants.')),
            30000,
          );
        }),
      ]);
      if (generation !== this._generation || key !== this._key() || !this.isConnected) return;
      if (!response || typeof response !== 'object') throw new Error('Réponse horaire non disponible.');
      this._data = response;
      this._dataKey = key;
      this._lastFetch = Date.now();
      if (Array.isArray(response.entries)) this._entries = response.entries;
      this._hours = bscClosedHours(response);
      if (this._selected < 0 || this._selected >= this._hours.length) {
        this._selected = this._hours.length - 1;
      }
    } catch (error) {
      if (generation === this._generation && key === this._key() && this.isConnected) {
        this._error = error && error.message
          ? error.message : 'Le suivi horaire est momentanément indisponible.';
      }
    } finally {
      window.clearTimeout(timeout);
      this._inflight = false;
      this._loading = false;
      if (this.isConnected) this._render();
      if (this._queued) {
        this._queued = false;
        this._load(true);
      }
    }
  }

  _onClick(event) {
    const target = event.target.closest && event.target.closest('[data-action],[data-hour]');
    if (!target || target.disabled) return;
    if (target.dataset.hour !== undefined) {
      this._showDetail(Number(target.dataset.hour), true);
      return;
    }
    switch (target.dataset.action) {
      case 'previous': this._date = bscShiftDay(this._date, -1); this._invalidate(); break;
      case 'next':
        if (this._date < bscToday()) { this._date = bscShiftDay(this._date, 1); this._invalidate(); }
        break;
      case 'today': this._date = bscToday(); this._invalidate(); break;
      case 'refresh': this._load(true); break;
      default: break;
    }
  }

  _onChange(event) {
    if (event.target.dataset.action === 'date') {
      const value = event.target.value;
      if (bscValidDate(value) && value <= bscToday()) {
        this._date = value;
        this._invalidate();
      }
    } else if (event.target.dataset.action === 'entry') {
      this._entryId = event.target.value || null;
      this._invalidate();
    }
  }

  _onKey(event) {
    const target = event.target.closest && event.target.closest('[data-hour]');
    if (!target || !this._hours || !this._hours.length) return;
    const index = Number(target.dataset.hour);
    let next = index;
    if (event.key === 'ArrowRight') next = Math.min(this._hours.length - 1, index + 1);
    else if (event.key === 'ArrowLeft') next = Math.max(0, index - 1);
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = this._hours.length - 1;
    else if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    this._showDetail(next, true);
    const focus = this.shadowRoot.querySelector('[data-hour="' + next + '"]');
    if (focus) focus.focus();
  }

  _showDetail(index, select) {
    const data = this._dataKey === this._key() ? this._data : null;
    if (!data || !this._hours || !this._hours[index]) return;
    if (select) this._selected = index;
    const detail = this.shadowRoot.querySelector('.detail');
    if (detail) detail.innerHTML = this._detailMarkup(this._hours[index], data);
    this.shadowRoot.querySelectorAll('[data-hour]').forEach((item) => {
      const selected = Number(item.dataset.hour) === this._selected;
      item.classList.toggle('is-selected', selected);
      item.setAttribute('aria-pressed', String(selected));
      item.setAttribute('tabindex', selected ? '0' : '-1');
    });
  }

  _entryMarkup(data) {
    if (!this._entries.length && !(data && data.selection_required)) return '';
    const options = ['<option value="">Choisir un local…</option>'];
    for (const entry of this._entries) {
      options.push('<option value="' + bscEscape(entry.entry_id) + '"'
        + (entry.entry_id === this._entryId ? ' selected' : '') + '>'
        + bscEscape(entry.name || entry.entry_id) + '</option>');
    }
    return '<div class="entry-picker"><label for="bsc-local">Local suivi</label>'
      + '<select id="bsc-local" data-action="entry">' + options.join('') + '</select></div>';
  }

  _chartMarkup(hours) {
    const width = Math.max(300, (this._width || this.getBoundingClientRect().width || 620) - 12,
      hours.length * 25 + 58);
    const left = 48;
    const right = 10;
    const plotTop = 15;
    const plotHeight = 178;
    const bottom = plotTop + plotHeight;
    const slot = (width - left - right) / Math.max(1, hours.length);
    const barWidth = Math.min(30, Math.max(10, slot - 7));
    const maximum = Math.max(0, ...hours.filter(bscUsable).map((hour) => hour.total_cost));
    const magnitude = maximum > 0 ? Math.pow(10, Math.floor(Math.log10(maximum))) : 0.01;
    const ceiling = maximum > 0 ? Math.ceil(maximum / magnitude * 2) * magnitude / 2 : 0.01;
    const html = ['<svg class="chart" width="' + width + '" height="253" viewBox="0 0 '
      + width + ' 253" role="group" aria-label="Coût des heures terminées, de six minutes à six minutes">'];
    for (let tick = 0; tick <= 4; tick += 1) {
      const value = ceiling * tick / 4;
      const y = bottom - plotHeight * tick / 4;
      html.push('<line class="grid-line" x1="' + left + '" x2="' + (width - right)
        + '" y1="' + y + '" y2="' + y + '"></line><text class="axis-label" text-anchor="end" x="'
        + (left - 7) + '" y="' + (y + 3) + '">'
        + bscEscape(bscQuantity(value, ceiling < 0.1 ? 3 : 2)) + '</text>');
    }
    html.push('<text class="axis-label" x="10" y="12">€ TTC</text>');
    hours.forEach((hour, index) => {
      const x = left + index * slot + (slot - barWidth) / 2;
      const center = left + (index + 0.5) * slot;
      const valid = bscUsable(hour);
      const tariff = bscTariff(hour.period);
      const description = bscRange(hour) + ', ' + tariff[1] + ', '
        + (valid ? bscMoney(hour.total_cost, true) : bscIssue(hour.status));
      html.push('<g class="hour' + (index === this._selected ? ' is-selected' : '')
        + '" data-hour="' + index + '" tabindex="' + (index === this._selected ? '0' : '-1')
        + '" role="button" aria-pressed="' + String(index === this._selected)
        + '" aria-label="' + bscEscape(description) + '"><title>' + bscEscape(description)
        + '</title><rect class="hit-area" x="' + (left + index * slot) + '" y="10" width="'
        + slot + '" height="209" rx="4"></rect>');
      if (valid) {
        let level = bottom;
        for (const segment of bscSegments(hour)) {
          const height = Math.max(0, segment.cost / ceiling * plotHeight);
          level -= height;
          html.push('<rect x="' + x + '" y="' + level + '" width="' + barWidth
            + '" height="' + height + '" fill="' + segment.color + '"></rect>');
        }
        if (hour.total_cost === 0) {
          html.push('<line class="zero-mark" x1="' + x + '" x2="' + (x + barWidth)
            + '" y1="' + bottom + '" y2="' + bottom + '"></line>');
        }
      } else {
        html.push('<rect class="gap-mark" x="' + x + '" y="' + (bottom - 14)
          + '" width="' + barWidth + '" height="14" rx="2"></rect>');
      }
      const band = tariff[2] === 'hc' ? '#239b70' : tariff[2] === 'hp' ? '#d58b23' : '#9a9fa7';
      html.push('<rect x="' + x + '" y="203" width="' + barWidth + '" height="5" rx="2" fill="'
        + band + '"></rect><rect class="selected-outline" x="' + (x - 3)
        + '" y="10" width="' + (barWidth + 6) + '" height="203" rx="4"></rect></g>');
      const showLabel = hours.length <= 12 || index % 2 === 0 || index === hours.length - 1;
      if (showLabel) {
        html.push('<text class="hour-label" x="' + center + '" y="232" text-anchor="middle">'
          + bscEscape(bscClock(hour.start)) + '</text>');
      }
    });
    html.push('</svg>');
    return html.join('');
  }

  _legendMarkup(hours, data) {
    const visible = new Map();
    hours.forEach((hour) => bscSegments(hour).forEach((segment) => {
      visible.set(segment.id, segment);
    }));
    if (!visible.size && Array.isArray(data.devices)) {
      data.devices.forEach((device) => visible.set(device.id, {
        id: device.id, name: device.name || device.id, color: bscColor(device.id),
      }));
    }
    return Array.from(visible.values()).map((segment) => '<span class="legend-item">'
      + '<span class="swatch" style="background:' + segment.color + '"></span>'
      + '<span class="device-name">' + bscEscape(segment.name) + '</span></span>').join('');
  }

  _detailMarkup(hour, data) {
    const tariff = bscTariff(hour.period);
    let html = '<div class="detail-heading"><h3>' + bscEscape(bscRange(hour))
      + '</h3><span class="tariff-chip ' + tariff[2] + '">' + bscEscape(hour.period || '—')
      + '</span></div><div class="detail-meta">' + bscEscape(tariff[1])
      + '<br>' + bscEscape(BSC_ZONE + ' · ' + bscOffset(hour.start)
        + (bscOffset(hour.end) !== bscOffset(hour.start) ? ' → ' + bscOffset(hour.end) : ''))
      + '</div>';
    if (!bscUsable(hour)) {
      return html + '<div class="alert">Ce créneau n’est pas valorisé : '
        + bscEscape(bscIssue(hour.status)) + '. Les données manquantes ne sont pas comptées comme zéro.</div>';
    }
    html += '<div class="detail-price">Tarif : <strong>'
      + bscEscape(bscQuantity(hour.unit_price, 5)) + ' €/kWh TTC</strong></div>';
    const devices = Array.isArray(hour.devices) ? hour.devices : [];
    const metadata = Array.isArray(data.devices) ? data.devices : [];
    const parents = new Set(metadata.map((device) => device.parent_id).filter(Boolean));
    const names = new Map(metadata.map((device) => [device.id, device.name || device.id]));
    const parentById = new Map(metadata.map((device) => [device.id, device.parent_id]));
    const rows = devices.map((device) => {
      const available = bscNumber(device.cost) && bscNumber(device.energy_kwh);
      const regular = available && device.status === 'ok';
      let note = '';
      if (parents.has(device.id)) note = 'Hors sous-compteurs détaillés ci-dessous';
      else if (parentById.get(device.id)) note = 'Inclus dans ' + (names.get(parentById.get(device.id))
        || parentById.get(device.id));
      if (!regular) note = bscIssue(device.status) || 'Détail indisponible';
      if (device.quality && device.quality.max_interval_seconds > 3600) {
        note += (note ? ' · ' : '') + 'Relevés espacés jusqu’à '
          + bscDuration(device.quality.max_interval_seconds);
      }
      return '<tr class="' + (regular ? '' : 'unavailable') + '"><td><span class="device-cell">'
        + '<span class="swatch" style="background:' + bscColor(device.id) + '"></span><span>'
        + bscEscape(device.name || names.get(device.id) || device.id)
        + (note ? '<span class="small">' + bscEscape(note) + '</span>' : '')
        + '</span></span></td><td>' + (available ? bscEscape(bscQuantity(device.energy_kwh, 3)) : '—')
        + '</td><td>' + (available ? bscEscape(bscMoney(device.cost, true)) : '—') + '</td></tr>';
    });
    if (hour.breakdown_status !== 'inconsistent' && bscNumber(hour.unallocated_cost)) {
      rows.push('<tr><td><span class="device-cell"><span class="swatch" style="background:#9299a3"></span>'
        + '<span>Non attribué</span></span></td><td>' + bscEscape(bscQuantity(hour.unallocated_energy_kwh, 3))
        + '</td><td>' + bscEscape(bscMoney(hour.unallocated_cost, true)) + '</td></tr>');
    }
    rows.push('<tr class="total-row"><td>Total du compteur</td><td>'
      + bscEscape(bscQuantity(hour.total_energy_kwh, 3)) + '</td><td>'
      + bscEscape(bscMoney(hour.total_cost, true)) + '</td></tr>');
    html += '<div class="table-scroll"><table><thead><tr><th>Équipement</th><th>kWh</th>'
      + '<th>Coût TTC</th></tr></thead><tbody>' + rows.join('') + '</tbody></table></div>';
    if (hour.breakdown_status === 'inconsistent') {
      const difference = bscNumber(hour.unallocated_cost)
        ? ' Écart non attribué : ' + bscMoney(hour.unallocated_cost, true) + '.' : '';
      html += '<div class="alert">Les mesures des équipements ne concordent pas avec le compteur général.'
        + bscEscape(difference) + ' La barre affiche le total du compteur, sans ajuster les équipements.</div>';
    }
    if (hour.quality && hour.quality.approximate_time_allocation) {
      html += '<div class="detail-meta">Des relevés ont été rattachés au créneau majoritaire.'
        + (bscNumber(hour.quality.max_interval_seconds)
          ? ' Intervalle de mesure le plus long : ' + bscEscape(bscDuration(hour.quality.max_interval_seconds)) + '.'
          : '') + '</div>';
    }
    const issues = Array.isArray(hour.issues) ? hour.issues.map(bscIssue).filter(Boolean) : [];
    if (issues.length) html += '<div class="alert">' + issues.map(bscEscape).join('<br>') + '</div>';
    return html;
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const oldScroll = this.shadowRoot.querySelector('.chart-scroll');
    const scrollPosition = oldScroll ? oldScroll.scrollLeft : 0;
    const data = this._dataKey === this._key() ? this._data : null;
    const hours = data ? bscClosedHours(data) : [];
    this._hours = hours;
    if (hours.length && (this._selected < 0 || this._selected >= hours.length)) {
      this._selected = hours.length - 1;
    }
    const valid = hours.filter(bscUsable);
    const title = this._config.title || 'Coût par heure';
    const today = bscToday();
    let html = '<style>' + BSC_STYLES + '</style><ha-card><div class="head"><div><h2>'
      + bscEscape(title) + '</h2>' + (data && data.title
        ? '<div class="local">' + bscEscape(data.title) + '</div>' : '')
      + '</div><button class="icon-button" data-action="refresh" aria-label="Actualiser les coûts"'
      + (this._loading ? ' disabled' : '') + '>↻</button></div>';
    html += this._entryMarkup(data);
    html += '<div class="controls"><button class="icon-button" data-action="previous" aria-label="Jour précédent">‹</button>'
      + '<div class="date-wrap"><div class="date-label">' + bscEscape(bscDayLabel(this._date))
      + '</div><input class="date-input" type="date" data-action="date" aria-label="Date des consommations" value="'
      + bscEscape(this._date) + '" max="' + today + '"></div><button class="icon-button" data-action="next"'
      + ' aria-label="Jour suivant"' + (this._date >= today ? ' disabled' : '') + '>›</button>'
      + '<button class="today" data-action="today"' + (this._date === today ? ' disabled' : '')
      + '>Aujourd’hui</button></div>';
    if (this._loading) html += '<div class="loading-line" role="status" aria-label="Chargement des coûts"></div>';
    if (this._error) {
      html += '<div class="message error" role="alert"><h3>Chargement indisponible</h3><p>'
        + bscEscape(this._error) + '</p></div>';
    }
    if (data && data.selection_required) {
      html += '<div class="message">Sélectionne le local à afficher.</div>';
    } else if (data) {
      if (data.tracking_status && data.tracking_status.ready === false) {
        html += '<div class="notes">Le suivi actuel est incomplet. Les heures ci-dessous reposent sur l’historique disponible.</div>';
      }
      const total = valid.reduce((sum, hour) => sum + hour.total_cost, 0);
      html += '<div class="summary"><div><div class="amount">'
        + (valid.length ? bscEscape(bscMoney(total)) : '—')
        + '</div><div class="summary-label">Total des heures affichées<br>Consommation TTC · hors abonnement</div>'
        + '</div><div class="hour-count">' + valid.length + ' heure' + (valid.length === 1 ? '' : 's')
        + ' affichée' + (valid.length === 1 ? '' : 's') + '<br>sur ' + hours.length + ' terminée'
        + (hours.length === 1 ? '' : 's') + '</div></div>';
      html += '<div class="notes"><strong>De :06 à :06</strong> · Calendrier distributeur.'
        + '<br>Seules les heures terminées avec un tarif unique sont affichées.</div>';
      if (hours.length) {
        html += '<div class="tariff-legend"><span class="legend-item"><span class="swatch hc-swatch"></span>'
          + 'Heures creuses</span><span class="legend-item"><span class="swatch hp-swatch"></span>'
          + 'Heures pleines</span>' + (valid.length !== hours.length
            ? '<span class="legend-item"><span class="swatch gap-swatch"></span>Non valorisé</span>' : '')
          + '</div><div class="chart-scroll">' + this._chartMarkup(hours)
          + '</div><div class="device-legend">' + this._legendMarkup(hours, data) + '</div>';
        html += '<div class="detail" aria-live="polite">' + this._detailMarkup(hours[this._selected], data) + '</div>';
      } else {
        html += '<div class="message"><h3>Aucune heure terminée à afficher</h3><p>'
          + 'Un créneau est complet à six minutes après chaque heure. Les premières barres apparaîtront '
          + 'lorsque les relevés correspondants seront disponibles.</p></div>';
      }
      if (Array.isArray(data.devices) && !data.devices.length && this._config.devices === 'energy') {
        html += '<div class="notes">Pour détailler les équipements, ajoute leurs compteurs dans la section '
          + '« Appareils individuels » du tableau de bord Énergie.</div>';
      }
      html += '<details class="warnings"><summary>Répartition des relevés</summary>'
        + '<p>Entre deux relevés, toute la consommation est affectée au créneau avec lequel l’intervalle '
        + 'a le plus de temps en commun. En cas d’égalité, elle est affectée au créneau le plus récent.</p></details>';
      const warnings = Array.isArray(data.warnings) ? data.warnings.map(bscIssue).filter(Boolean) : [];
      if (warnings.length) {
        html += '<details class="warnings"><summary>' + warnings.length + ' information'
          + (warnings.length === 1 ? '' : 's') + ' sur les mesures</summary><ul>'
          + Array.from(new Set(warnings)).map((warning) => '<li>' + bscEscape(warning) + '</li>').join('')
          + '</ul></details>';
      }
    } else if (!this._loading && !this._error) {
      html += '<div class="message">Connexion au suivi électrique…</div>';
    }
    html += '</ha-card>';
    this.shadowRoot.innerHTML = html;
    const chart = this.shadowRoot.querySelector('.chart-scroll');
    if (chart) {
      chart.scrollLeft = this._scrollToEnd ? chart.scrollWidth : scrollPosition;
      this._scrollToEnd = false;
    }
  }
}

if (!customElements.get(BSC_CARD_TAG)) customElements.define(BSC_CARD_TAG, BSCElectricityHourlyCard);
window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === BSC_CARD_TAG)) {
  window.customCards.push({
    type: BSC_CARD_TAG,
    name: 'BSC · Coût par heure',
    description: 'Coûts de :06 à :06, couleurs HP/HC et détail des équipements du tableau Énergie.',
    preview: true,
  });
}
