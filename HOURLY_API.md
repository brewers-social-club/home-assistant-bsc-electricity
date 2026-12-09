# Cost views and archive contract

## Fixed subscription charges — version 0.5.0

The `/periods` response adds fixed-charge fields to every bucket and its summary. Existing `total_cost`, equipment costs, `unallocated_cost` and tariff totals remain **consumption-only** for compatibility. The bundled card defaults to the combined `bill_cost` and draws subscription as its own series; `include_subscription: false` is a client-side display option, not a WebSocket request parameter.

```json
{
  "total_cost": 0.20,
  "subscription_cost": 0.04335403225806452,
  "subscription_status": "ok",
  "subscription_coverage": {
    "expected_seconds": 3600,
    "known_seconds": 3600,
    "missing_seconds": 0,
    "not_tracked_seconds": 0
  },
  "bill_cost": 0.24335403225806452,
  "bill_status": "ok"
}
```

`subscription_cost` is the known fixed-charge subtotal, or null when no covered interval is known. Its status is `ok`, `partial`, `missing_data`, `future` or `not_tracked`. The combined `bill_cost` sums only known components and `bill_status` stays partial whenever either component lacks coverage. A known zero remains numeric zero. A known subscription with missing consumption is visible but is never described as a complete bill. Subscription has no kWh and never enters equipment costs or the unallocated consumption balance.

The common cutoff is the latest **completed :06 hour** of the selected range. Future and unfinished hours are not charged by the graph. The separate cumulative ledger still accrues through its most recent update. Calendar-month prorating uses actual elapsed seconds and the historical billing time zone, including leap years, DST and month boundaries. Chart periods remain :06-based and may straddle a midnight billing-month boundary.

`Ledger.subscription_snapshot()` returns a detached journal of fixed-charge intervals and its known current rate. `subscription.calculate_subscription(snapshot, start, end, now)` computes a read-only historical subtotal, capped at `now`. `periods.add_subscription_costs(analyzed, now, snapshot)` adds it to consumption aggregates without changing the source arrays or the ledger.

Each new accrual records the same previous rate and calendar used by the existing ledger, coalescing adjacent unchanged intervals. Old snapshots migrate without changing accumulated amounts; their journal starts at their last saved fixed-charge checkpoint. Earlier hourly subscription amounts remain unknown. The first TIC observation date must not be used as a subscription start, and today's rate must not be applied retroactively to fill that gap.

Top-level `subscription` metadata reports `available`, `method: calendar_month_seconds`, `basis: completed_hours`, the current billing `time_zone`, `history_complete`, `known_since`, `tracking_started_at`, `recorded_until` and `counted_until`. The caller must be allowed to read both fixed cumulative cost and monthly subscription entities before the backend snapshots this journal. Missing or restricted fixed sources leave the authorized consumption view intact, with null subscription values and no subscription tracking dates. Permissions are checked again after asynchronous work.

## Hours, days and months — version 0.4.0

The bundled card now uses `bsc_teleinfo_cost/periods`. The legacy `/hourly` command described below remains available.

```json
{
  "type": "bsc_teleinfo_cost/periods",
  "aggregation": "day",
  "date": "2026-12-08",
  "devices": "energy"
}
```

`aggregation` is `hour`, `day` or `month`. The selected range is respectively the date's day, month or year. Entry and device selection follow the legacy command. The new response exposes `buckets` and `summary.devices`, with historical euro/kWh totals, rather than recomputing previous consumption at today's price. Each bucket and the summary carry `coverage`:

```json
{
  "expected_hours": 24,
  "completed_hours": 16,
  "counted_hours": 15,
  "missing_hours": 1,
  "pending_hours": 8
}
```

`in_progress` distinguishes the current day/month from a completed one. Grouped buckets may be `ok`, `partial`, `missing_data` or `future`; a partial numeric total means the known sum of completed hours, never an extrapolation. No counted hours means null totals. Each equipment has its own coverage on the same globally valid hour basis. Daily and monthly buckets have no single `period` or `unit_price`: they sum mixed tariff hours. Signed discrepancies and any underlying inconsistency remain visible even if values cancel over a larger range.

Tariff days remain 00:06 to the next 00:06 in Europe/Paris. Months and years are built from those days; elapsed-hour counts handle DST. A range equipment summary uses the same hierarchy and eligible hours as its bars.

### Persistent hourly archive

A separate archive manager runs after the sensor platforms load. It collects inclusive equipment values with raw Recorder observations and historical prices, then stores results in per-entry monthly storage files. It never mutates the accumulated billing ledger. The native Energy sources and authorized manual sources join a bounded tracked-source union; one card's selection cannot overwrite another card's measurements.

The initial catch-up is bounded by Recorder's retention, the ledger tracking start, and at most 366 days. Catch-up is incremental; `archive.backfill_pending` reports that more available history is being processed. Period queries read archived months and do not launch an unbounded year of Recorder queries. Sources added later can only backfill retained raw history. Collected results have no automatic expiry.

Historical source identity, tariff and unit price are retained. Recent observations can finish or refine pending hours without repricing them; preserved observation timestamps prevent omitted unchanged Recorder events from manufacturing new allocation boundaries. Sensor replacement and rename must not combine different meters.

The archive stores values before hierarchy subtraction. Every query checks current source permissions, filters equipment and inaccessible parent references, projects the requested hierarchy and only then aggregates. An archived source becoming temporarily unavailable does not erase its older data. Storage startup failure leaves ordinary cost accounting active and makes the archive-backed command return `archive_unavailable`.

`periods.project_hours(hours, devices)` projects inclusive rows to the requested exclusive contributions. `periods.aggregate_hours(aggregation, date, now, hours, devices)` groups those projected rows and calculates coverage/totals without repricing. Duplicate timestamps cannot be counted twice.

The existing custom-element name and YAML remain valid. Optional `view: hourly`, `view: daily` or `view: monthly` chooses the initial tab; the default remains hourly.

## Legacy hourly view

The hourly view reads raw Recorder history. It never mutates the accounting ledger or reconstructs offset hours from hourly statistics. Display timezone is `Europe/Paris`; windows start at minute 06 and last 3,600 elapsed seconds. Only windows whose end has elapsed are returned. The configured distributor calendar must keep one period throughout the window; its historical per-period unit price must remain valid and constant. The live TIC period remains independent.

## Request

WebSocket command `bsc_teleinfo_cost/hourly`:

```json
{
  "type": "bsc_teleinfo_cost/hourly",
  "date": "2026-12-08",
  "devices": "energy"
}
```

`entry_id` is optional when exactly one readable integration entry is loaded. With several entries and no selection, return `selection_required: true` and readable `entries: [{entry_id, name}]`.

`devices` defaults to `"energy"` and reads the native Energy dashboard's device-consumption configuration. Alternatively it is a list of `{entity, name?, included_in_stat?}`. Only actual cumulative-energy sensor entities can be used; external statistics and power-only sensors must be reported as unsupported. Limit to 30 devices. `included_in_stat` is the parent sensor whose energy already includes this sensor.

Allocation is `dominant_overlap`: every increment between adjacent real observations belongs wholly to the globally overlapping hour with the longest duration; a tie goes to the latest hour. The winner is never clipped to the requested day or forced into a completed hour. There is no interpolation or proportional split. The general cost is the recorded monetary increment, preserved without repricing; devices use assigned energy times the chosen hour's historical rate. Synthetic Recorder start snapshots must not manufacture real sampling intervals. Counter decreases, unknown readings and incompatible units remain missing data.

## Response

```json
{
  "schema_version": 1,
  "entry_id": "example",
  "title": "Local",
  "date": "2026-12-08",
  "time_zone": "Europe/Paris",
  "offset_minutes": 6,
  "allocation_method": "dominant_overlap",
  "tariff_source": "configured_calendar",
  "generated_at": "2026-12-08T12:00:00+00:00",
  "tracking_status": {"ready": true, "period": "HPH"},
  "devices": [{"id": "sensor.fridge_energy", "name": "Fridge", "parent_id": null}],
  "hours": [
    {
      "start": "2026-12-08T00:06:00+01:00",
      "end": "2026-12-08T01:06:00+01:00",
      "period": "HCH",
      "unit_price": 0.22914,
      "status": "ok",
      "total_energy_kwh": 1.0,
      "total_cost": 0.22914,
      "devices": [
        {"id": "sensor.fridge_energy", "name": "Fridge", "status": "ok", "energy_kwh": 0.2, "cost": 0.045828}
      ],
      "unallocated_energy_kwh": 0.8,
      "unallocated_cost": 0.183312,
      "breakdown_status": "ok",
      "quality": {"max_gap_seconds": 30, "allocated_cross_boundary_count": 0},
      "issues": []
    }
  ],
  "summary": {"completed_hours": 1, "displayed_hours": 1, "total_cost": 0.22914},
  "warnings": []
}
```

An invalid hour keeps its start/end and status, but numeric totals are `null`; it is rendered as a gap, never as zero. Status values include `missing_data`, `boundary_uncertain`, `mixed_tariff`, `counter_reset`, `invalid_unit`. Hour device results can be individually unavailable while the general total remains valid. Never infer unavailable device costs or coerce missing values to zero.

For hierarchical devices, display the parent's own contribution after subtracting known direct children, and each child's contribution separately. If a necessary child is unavailable, the parent's exclusive contribution is unavailable. Invalid hierarchy or negative exclusive values are flagged. The general counter minus known exclusive contributions is `Non attribué`. If known device totals exceed the general meter, set `breakdown_status: "inconsistent"`, expose the signed difference and do not rescale/clamp the equipment values. The frontend shows the discrepancy instead of an apparently reconciled stack.

## Pure analysis input

`hourly.analyze_day(day, now, streams, devices, allocation_method="dominant_overlap", calendar_config=config)` returns `hours`, `summary` and `warnings`. `day` is an ISO date string, `now` an aware datetime. `streams` keys are `total_cost`, `total_energy`, `price_hph`, `price_hch`, `price_hpb`, `price_hcb`, and `device:<entity_id>`. Each stream is a list of `{at: Unix seconds, state: string, unit: string|null, synthetic: bool}` sorted by time. `devices` uses the response metadata shape above. Include actual observations before/after the requested windows where available. Unit and state validation belongs in the analyzer.

The backend resolves total-cost/energy/per-period-price sensors using their entity-registry unique IDs for the selected config entry, rather than assuming entity names. Enforce the caller's entity read permissions before reading history. Query a lookback before the day's first boundary and distinguish the synthetic initial sample; never treat it as a new physical reading. Numeric streams may use actual neighboring observations with their original timestamps. The distributor calendar is editable even when a TIC source drives the current price. Raw Recorder retention limits available history; no replacement with coarser statistics is allowed.

The card is `custom:bsc-electricity-hourly-card`. The integration serves its local JavaScript and registers a persistent versioned Lovelace module resource in storage mode. `frontend.add_extra_js_url` remains a fallback for YAML resource mode or registration failures; user-managed YAML is never edited. No external chart library is needed. Equipment colours are stable; HC/HP uses a separate green/orange band. Clicking a window reveals the exact interval, unit price, equipment table and sampling quality.
