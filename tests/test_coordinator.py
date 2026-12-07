"""Coordinator regressions with fake HA APIs, not a Home Assistant runtime test.

The actual CostManager class is compiled from the production AST. Only its HA
boundaries are substituted. Accounting uses the real core in a private package;
no homeassistant/voluptuous modules are inserted into sys.modules.
"""

from __future__ import annotations

import ast
import asyncio
from collections import deque
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "bsc_teleinfo_cost"
PACKAGE = "_bsc_coordinator_regression_core"
package = ModuleType(PACKAGE)
package.__path__ = [str(COMPONENT)]
sys.modules[PACKAGE] = package
spec = importlib.util.spec_from_file_location(f"{PACKAGE}.core", COMPONENT / "core.py")
assert spec is not None and spec.loader is not None
core = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = core
spec.loader.exec_module(core)
calendar_spec = importlib.util.spec_from_file_location(
    f"{PACKAGE}.tariff_calendar", COMPONENT / "tariff_calendar.py"
)
assert calendar_spec is not None and calendar_spec.loader is not None
tariff_calendar = importlib.util.module_from_spec(calendar_spec)
sys.modules[calendar_spec.name] = tariff_calendar
calendar_spec.loader.exec_module(tariff_calendar)
T0 = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)


class Harness:
    """Explicit in-memory state, timer-registration, clock and storage doubles."""

    def __init__(self, *, snapshot=None, fail_save=False):
        self.now = T0
        self.registrations = []
        self.saved = []
        self.initial_snapshot = snapshot
        self.fail_save = fail_save
        self.states = {}
        for period in core.PERIODS:
            self.set_index(period, 100)
        self.hass = SimpleNamespace(
            states=self.states,
            config=SimpleNamespace(time_zone="Europe/Paris"),
            bus=SimpleNamespace(async_listen_once=self.register),
        )
        self.entry = SimpleNamespace(
            entry_id="test-meter",
            data={f"index_{p.lower()}": f"sensor.{p.lower()}" for p in core.PERIODS},
            options={},
        )

    def set_index(self, period, kwh):
        self.states[f"sensor.{period.lower()}"] = SimpleNamespace(
            state=str(kwh),
            attributes={"unit_of_measurement": "kWh"},
            last_reported=self.now,
        )

    def register(self, *args):
        token = object()
        self.registrations.append(token)

        def unsubscribe():
            self.registrations.remove(token)

        return unsubscribe

    def make_manager(self):
        fixture = self

        class FakeStore:
            def __init__(self, *args):
                pass

            async def async_load(self):
                return deepcopy(fixture.initial_snapshot)

            async def async_save(self, snapshot):
                if fixture.fail_save:
                    raise OSError("simulated disk write failure")
                fixture.saved.append(deepcopy(snapshot))

        namespace = {
            "asyncio": asyncio,
            "deque": deque,
            "timedelta": timedelta,
            "Decimal": Decimal,
            "EVENT_HOMEASSISTANT_STOP": "homeassistant_stop",
            "callback": lambda function: function,
            "ConfigEntryError": RuntimeError,
            "HomeAssistantError": RuntimeError,
            "er": SimpleNamespace(async_get=lambda hass: SimpleNamespace(async_get=lambda entity: None)),
            "async_track_state_change_event": self.register,
            "async_track_time_interval": self.register,
            "Store": FakeStore,
            "dt_util": SimpleNamespace(utcnow=lambda: self.now),
            "DEFAULTS": core.DEFAULTS,
            "DOMAIN": "bsc_teleinfo_cost",
            "PERIODS": core.PERIODS,
            "Ledger": core.Ledger,
            "decode_period": core.decode_period,
            "parse_power": core.parse_power,
            "TariffCalendar": tariff_calendar.TariffCalendar,
            "CALENDAR_DEFAULTS": tariff_calendar.CALENDAR_DEFAULTS,
            "_LOGGER": Mock(),
        }
        tree = ast.parse((COMPONENT / "coordinator.py").read_text(encoding="utf-8"))
        production_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "CostManager")
        module = ast.fix_missing_locations(ast.Module(body=[production_class], type_ignores=[]))
        exec(compile(module, str(COMPONENT / "coordinator.py"), "exec"), namespace)
        return namespace["CostManager"](self.hass, self.entry)


class CoordinatorRegressions(unittest.IsolatedAsyncioTestCase):
    async def test_calendar_price_changes_without_meter_updates(self):
        fixture = Harness()
        fixture.entry.data["period_format"] = "calendar"
        manager = fixture.make_manager()
        await manager.async_start()
        self.assertEqual(manager.period, "HPH")  # 13:00 in Paris
        self.assertEqual(manager.period_source, "calendar")
        fixture.now = datetime(2026, 12, 7, 13, 6, tzinfo=timezone.utc)
        await manager._on_tick(fixture.now)
        self.assertEqual(manager.period, "HCH")  # 14:06 in Paris
        fixture.now = datetime(2026, 12, 7, 15, 6, tzinfo=timezone.utc)
        await manager._on_tick(fixture.now)
        self.assertEqual(manager.period, "HPH")  # 16:06 in Paris
        await manager.async_stop()
        self.assertEqual(fixture.registrations, [])

    async def test_calendar_never_reallocates_register_consumption(self):
        fixture = Harness()
        fixture.entry.data["period_format"] = "calendar"
        manager = fixture.make_manager()
        await manager.async_start()
        self.assertEqual(manager.period, "HPH")
        fixture.now += timedelta(seconds=10)
        # A newly reported HCH delta may cover a past off-peak interval.
        fixture.set_index("HCH", 101)
        manager._on_source(None)
        self.assertEqual(manager.period, "HPH")
        self.assertEqual(manager.ledger.total_energy, Decimal("1"))
        self.assertEqual(manager.ledger.cost_ttc, Decimal("0.22914"))
        await manager.async_stop()

    async def test_calendar_uses_paris_even_if_home_assistant_uses_another_zone(self):
        fixture = Harness()
        fixture.entry.data["period_format"] = "calendar"
        fixture.hass.config.time_zone = "America/New_York"
        fixture.now = datetime(2026, 12, 7, 13, 6, tzinfo=timezone.utc)
        manager = fixture.make_manager()
        await manager.async_start()
        self.assertEqual(manager.period, "HCH")
        await manager.async_stop()

    async def test_selected_meter_source_is_not_overridden_by_calendar_defaults(self):
        fixture = Harness()
        fixture.entry.data.update(period_format="label", period_entity="sensor.period")
        fixture.states["sensor.period"] = SimpleNamespace(state="HCB")
        manager = fixture.make_manager()
        await manager.async_start()
        self.assertIsNone(manager.calendar)
        self.assertEqual(manager.period, "HCB")
        self.assertEqual(manager.period_source, "meter")
        await manager.async_stop()

    async def test_missing_or_degraded_meter_does_not_silently_use_calendar(self):
        for raw in ("unavailable", "00010000"):
            with self.subTest(raw=raw):
                fixture = Harness()
                fixture.entry.data.update(period_format="stge_hex", period_entity="sensor.period")
                fixture.entry.data.update({f"index{i}_period": p for i, p in enumerate(core.PERIODS, 1)})
                fixture.states["sensor.period"] = SimpleNamespace(state=raw)
                manager = fixture.make_manager()
                await manager.async_start()
                self.assertIsNone(manager.period)
                self.assertEqual(manager.period_source, "unavailable")
                await manager.async_stop()

    async def test_invalid_calendar_does_not_start_or_overwrite_saved_state(self):
        fixture = Harness()
        fixture.entry.data.update(period_format="calendar", winter_offpeak_1_end="invalid")
        manager = fixture.make_manager()
        with self.assertRaisesRegex(RuntimeError, "calendrier distributeur est invalide"):
            await manager.async_start()
        self.assertEqual(fixture.registrations, [])
        self.assertEqual(fixture.saved, [])

    async def test_continuous_quarter_second_updates_keep_average_anchor(self):
        fixture = Harness()
        manager = fixture.make_manager()
        await manager.async_start()
        # One Wh per 0.25 seconds = 14.4 kW; no pause long enough to satisfy
        # a one-second gate measured against the immediately preceding event.
        for step in range(1, 245):
            fixture.now = T0 + timedelta(seconds=step / 4)
            fixture.set_index("HPH", Decimal("100") + Decimal(step) / 1000)
            manager._on_source(None)
        self.assertGreater(len(manager._samples), 1)
        self.assertEqual(manager._samples[0][0], T0.timestamp())
        self.assertIsNotNone(manager.mean_rate_ttc)
        self.assertEqual(manager.mean_rate_ttc, Decimal("14.4") * Decimal("0.2727"))
        await manager.async_stop()

    async def test_failed_initial_save_registers_no_listeners(self):
        fixture = Harness(fail_save=True)
        manager = fixture.make_manager()
        with self.assertRaisesRegex(OSError, "simulated disk"):
            await manager.async_start()
        self.assertEqual(fixture.registrations, [])
        self.assertEqual(manager._unsubscribers, [])
        self.assertTrue(manager._dirty)

    async def test_stop_flushes_and_restart_recovers_only_new_energy(self):
        fixture = Harness()
        manager = fixture.make_manager()
        await manager.async_start()
        self.assertEqual(len(fixture.registrations), 3)
        fixture.now = T0 + timedelta(seconds=30)
        fixture.set_index("HPH", 101)
        manager._on_source(None)
        await manager.async_stop()
        self.assertEqual(fixture.registrations, [])
        self.assertEqual(manager.ledger.cost_ttc, Decimal("0.2727"))
        snapshot = fixture.saved[-1]
        self.assertEqual(snapshot["records"]["HPH"]["baseline"], "101")
        resumed = Harness(snapshot=snapshot)
        resumed.now = T0 + timedelta(minutes=5)
        for period in core.PERIODS:
            resumed.set_index(period, 102 if period == "HPH" else 100)
        replacement = resumed.make_manager()
        await replacement.async_start()
        self.assertEqual(replacement.ledger.total_energy, Decimal("2"))
        self.assertEqual(replacement.ledger.cost_ttc, Decimal("0.5454"))
        await replacement.async_stop()
        self.assertEqual(resumed.registrations, [])


if __name__ == "__main__":
    unittest.main()
