# Hourly view contract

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

The card is `custom:bsc-electricity-hourly-card`. The integration serves its local JavaScript and registers the versioned URL with `frontend.add_extra_js_url`. No external chart library or manual Lovelace resource registration is needed. Equipment colours are stable; HC/HP uses a separate green/orange band. Clicking a window reveals the exact interval, unit price, equipment table and sampling quality.
