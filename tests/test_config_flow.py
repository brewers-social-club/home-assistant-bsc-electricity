"""Isolated config/options-flow logic checks, NOT Home Assistant integration tests.

These tests execute the flow's Python logic with deliberately small form/state
stubs. They do not verify Home Assistant imports, selector rendering, lifecycle,
or frontend behavior. They require only the Python standard library and never
register fake Home Assistant packages in sys.modules, so test_core imports remain
independent. Run: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import ast
import math
from pathlib import Path
import re
from types import SimpleNamespace
import unittest


PACKAGE_PATH = (
    Path(__file__).resolve().parents[1] / "custom_components" / "bsc_teleinfo_cost"
)
UNSET = object()


class Marker:
    def __init__(self, key, default=UNSET):
        self.key = key
        self.default = default


class Schema:
    def __init__(self, schema):
        self.schema = schema
        self.suggestions = {}


class Selector:
    def __init__(self, config=None):
        self.config = config or {}


class FlowBase:
    def __init_subclass__(cls, **kwargs):
        pass

    def async_create_entry(self, **kwargs):
        return {"type": "create_entry", **kwargs}

    def async_show_form(self, **kwargs):
        return {"type": "form", **kwargs}

    def add_suggested_values_to_schema(self, schema, values):
        schema.suggestions = dict(values)
        return schema


def load_flow_logic():
    """Load only flow logic, replacing imports with local test doubles."""
    constants = {}
    const_path = PACKAGE_PATH / "const.py"
    exec(compile(const_path.read_text(), str(const_path), "exec"), constants)
    path = PACKAGE_PATH / "config_flow.py"
    tree = ast.parse(path.read_text())
    tree.body = [
        node
        for node in tree.body
        if not isinstance(node, (ast.Import, ast.ImportFrom))
        or (isinstance(node, ast.ImportFrom) and node.module == "__future__")
    ]
    namespace = {
        "math": math,
        "re": re,
        "vol": SimpleNamespace(Schema=Schema, Required=Marker, Optional=Marker),
        "config_entries": SimpleNamespace(
            ConfigFlow=FlowBase, OptionsFlow=FlowBase, ConfigEntry=object
        ),
        "selector": SimpleNamespace(
            EntitySelector=Selector,
            EntitySelectorConfig=lambda **kwargs: kwargs,
            TextSelector=Selector,
            SelectSelector=Selector,
            SelectSelectorConfig=lambda **kwargs: kwargs,
            SelectSelectorMode=SimpleNamespace(DROPDOWN="dropdown"),
            NumberSelector=Selector,
            NumberSelectorMode=SimpleNamespace(BOX="box"),
        ),
        "DOMAIN": constants["DOMAIN"],
        "DEFAULTS": constants["DEFAULTS"],
        "PERIODS": constants["PERIODS"],
        "STATE_UNKNOWN": "unknown",
        "STATE_UNAVAILABLE": "unavailable",
        "callback": lambda function: function,
    }
    exec(compile(tree, str(path), "exec"), namespace)
    return namespace


class ConfigFlowLogicTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.namespace = load_flow_logic()

    def setUp(self):
        self.states = {
            f"sensor.e{i}": SimpleNamespace(
                state="1000", attributes={"unit_of_measurement": "Wh"}
            )
            for i in range(1, 5)
        }
        self.states.update(
            {
                "sensor.power": SimpleNamespace(
                    state="1200", attributes={"unit_of_measurement": "W"}
                ),
                "sensor.va": SimpleNamespace(
                    state="1300", attributes={"unit_of_measurement": "VA"}
                ),
                "sensor.stge": SimpleNamespace(state="00000000", attributes={}),
                "sensor.label": SimpleNamespace(state="BASE", attributes={}),
            }
        )
        self.inputs = {
            "name": "Brasserie",
            **dict(
                zip(
                    self.namespace["INDEX_KEYS"],
                    [f"sensor.e{i}" for i in range(1, 5)],
                    strict=True,
                )
            ),
        }
        self.mapping = dict(
            zip(
                self.namespace["MAPPING_KEYS"],
                self.namespace["PERIODS"],
                strict=True,
            )
        )

    def make_flow(self, options=False):
        class_name = (
            "BSCTeleinfoCostOptionsFlow" if options else "BSCTeleinfoCostConfigFlow"
        )
        result = self.namespace[class_name]()
        result.hass = SimpleNamespace(states=SimpleNamespace(get=self.states.get))
        return result

    async def test_valid_energy_inputs_advance(self):
        result = await self.make_flow().async_step_user(self.inputs)
        self.assertEqual(result["step_id"], "period")
        self.assertFalse(result["errors"])

    async def test_distinct_energy_sensors_required(self):
        result = await self.make_flow().async_step_user(
            {**self.inputs, "index_hcb": "sensor.e1"}
        )
        self.assertEqual(result["errors"]["index_hcb"], "duplicate_index")

    async def test_energy_units_must_be_explicit(self):
        self.states["sensor.e1"].attributes = {}
        result = await self.make_flow().async_step_user(self.inputs)
        self.assertEqual(result["errors"]["index_hph"], "invalid_energy_unit")

    async def test_unavailable_energy_with_known_unit_allowed(self):
        self.states["sensor.e1"].state = "unavailable"
        result = await self.make_flow().async_step_user(self.inputs)
        self.assertFalse(result["errors"])

    async def test_invalid_energy_states_rejected(self):
        for value in ("nan", "inf", "-1", "bad"):
            with self.subTest(value=value):
                self.states["sensor.e1"].state = value
                result = await self.make_flow().async_step_user(self.inputs)
                self.assertEqual(
                    result["errors"]["index_hph"], "invalid_numeric_state"
                )

    async def test_apparent_power_is_not_treated_as_watts(self):
        result = await self.make_flow().async_step_user(
            {**self.inputs, "power_entity": "sensor.va"}
        )
        self.assertEqual(result["errors"]["power_entity"], "invalid_power_unit")

    async def test_real_power_is_optional_and_supported(self):
        result = await self.make_flow().async_step_user(
            {**self.inputs, "power_entity": "sensor.power"}
        )
        self.assertFalse(result["errors"])

    async def test_period_none_needs_no_sensor(self):
        result = await self.make_flow().async_step_period({"period_format": "none"})
        self.assertEqual(result["step_id"], "rates")

    async def test_period_sensor_required_for_other_formats(self):
        result = await self.make_flow().async_step_period({"period_format": "label"})
        self.assertEqual(
            result["errors"]["period_entity"], "period_entity_required"
        )

    async def test_supplier_base_label_is_not_accepted(self):
        result = await self.make_flow().async_step_period(
            {"period_format": "label", "period_entity": "sensor.label"}
        )
        self.assertEqual(result["errors"]["period_entity"], "invalid_period_label")

    async def test_explicit_period_label_is_normalized(self):
        self.states["sensor.label"].state = " hph "
        result = await self.make_flow().async_step_period(
            {"period_format": "label", "period_entity": "sensor.label"}
        )
        self.assertEqual(result["step_id"], "rates")

    async def test_stge_requires_explicit_mapping_without_defaults(self):
        flow = self.make_flow()
        result = await flow.async_step_period(
            {"period_format": "stge_hex", "period_entity": "sensor.stge"}
        )
        self.assertEqual(result["step_id"], "mapping")
        self.assertTrue(
            all(marker.default is UNSET for marker in result["data_schema"].schema)
        )
        self.assertFalse(any(key in flow._values for key in self.mapping))

    async def test_decimal_stge_bounds_checked(self):
        self.states["sensor.stge"].state = "4294967296"
        result = await self.make_flow().async_step_period(
            {"period_format": "stge_decimal", "period_entity": "sensor.stge"}
        )
        self.assertEqual(result["errors"]["period_entity"], "invalid_period_value")

    async def test_distributor_index_leading_zero_allowed(self):
        self.states["sensor.stge"].state = "01"
        result = await self.make_flow().async_step_period(
            {"period_format": "distributor_index", "period_entity": "sensor.stge"}
        )
        self.assertEqual(result["step_id"], "mapping")

    async def test_each_mapping_period_is_unique(self):
        result = await self.make_flow().async_step_mapping(
            dict.fromkeys(self.mapping, "HPH")
        )
        self.assertIn("duplicate_mapping", result["errors"].values())

    async def test_valid_mapping_advances(self):
        result = await self.make_flow().async_step_mapping(self.mapping)
        self.assertEqual(result["step_id"], "rates")

    async def test_rate_percentages_and_finiteness_checked(self):
        for key, value in (("vat", 101), ("cta", -1), ("supply", float("inf"))):
            with self.subTest(key=key, value=value):
                result = await self.make_flow().async_step_rates(
                    {**self.namespace["RATE_DEFAULTS"], key: value}
                )
                self.assertEqual(result["errors"][key], "invalid_rate")

    async def test_complete_options_preserve_overrides_and_allow_clearing(self):
        flow = self.make_flow(options=True)
        flow.config_entry = SimpleNamespace(
            data={
                **self.inputs,
                "power_entity": "sensor.power",
                "period_entity": "sensor.stge",
                "period_format": "stge_hex",
                **self.mapping,
            },
            options={"supply": 0.2},
        )
        await flow.async_step_init()
        self.assertEqual(flow._values["supply"], 0.2)
        await flow.async_step_user(self.inputs)
        await flow.async_step_period({"period_format": "none"})
        result = await flow.async_step_rates(
            {**self.namespace["RATE_DEFAULTS"], "supply": 0.2}
        )
        self.assertEqual(result["type"], "create_entry")
        self.assertEqual(result["data"]["power_entity"], "")
        self.assertEqual(result["data"]["period_entity"], "")
        self.assertEqual(result["data"]["supply"], 0.2)
        self.assertEqual(result["data"]["index_hph"], "sensor.e1")
        self.assertTrue(set(self.namespace["DEFAULTS"]) <= result["data"].keys())

    async def test_form_error_does_not_restore_cleared_optional_power(self):
        flow = self.make_flow()
        flow._values = {
            **self.namespace["DEFAULTS"],
            **self.inputs,
            "power_entity": "sensor.power",
        }
        result = await flow.async_step_user({**self.inputs, "name": " "})
        self.assertNotIn("power_entity", result["data_schema"].suggestions)


if __name__ == "__main__":
    unittest.main()
