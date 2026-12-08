"""Configuration regressions against installed Home Assistant, without stubs.

Run separately from the dependency-free suite:
    python -m unittest discover -s tests_ha -v

Home Assistant supplies the actual selectors, validators, form helpers and
frontend-schema serializer used below. These tests do not start an HA server
or connect to a real meter.
"""

from __future__ import annotations

from decimal import Decimal
import json
import unittest

import probatio

from homeassistant import config_entries, data_entry_flow
from homeassistant.helpers import config_validation as cv, selector

from custom_components.bsc_teleinfo_cost.config_flow import (
    BSCTeleinfoCostConfigFlow,
    BSCTeleinfoCostOptionsFlow,
    RATE_DEFAULTS,
    _rates_schema,
)
from custom_components.bsc_teleinfo_cost.const import DOMAIN
from custom_components.bsc_teleinfo_cost.tariff_calendar import CALENDAR_DEFAULTS


METER_MAPPING = {
    "index1_period": "HCB",
    "index2_period": "HPB",
    "index3_period": "HCH",
    "index4_period": "HPH",
}


def serialize_form_schema(schema):
    """Use the same serializer and visibility handling as HA's flow HTTP view."""
    serialized = probatio.to_field_list(schema, custom_serializer=cv.custom_serializer)
    data_entry_flow.add_visible_conditions_to_serialized_schema(schema, serialized)
    # Ensure the schema can actually be sent to the frontend as JSON.
    return json.loads(json.dumps(serialized))


class RatesSchemaRuntimeTests(unittest.TestCase):
    """Exercise NumberSelector's real configuration and value validation."""

    def test_rates_schema_constructs_and_serializes_with_real_selectors(self):
        schema = _rates_schema()
        self.assertTrue(
            all(isinstance(value, selector.NumberSelector) for value in schema.schema.values())
        )
        fields = {field["name"]: field for field in serialize_form_schema(schema)}
        self.assertEqual(set(fields), set(RATE_DEFAULTS))
        for key, default in RATE_DEFAULTS.items():
            with self.subTest(rate=key):
                number = fields[key]["selector"]["number"]
                self.assertEqual(number["mode"], "box")
                self.assertEqual(fields[key]["default"], default)
                if key not in {"vat", "cta"} and not key.startswith("subscription_"):
                    self.assertEqual(number["step"], "any")

    def test_rate_validation_keeps_five_decimal_inputs(self):
        # A non-default five-decimal input proves that the form accepts fine
        # precision instead of merely serializing existing suggested values.
        inputs = {**RATE_DEFAULTS, "supply": 0.12345, "excise": 0.03062}
        validated = _rates_schema()(inputs)
        for key, expected in inputs.items():
            with self.subTest(rate=key):
                self.assertEqual(Decimal(str(validated[key])), Decimal(str(expected)))


class MappingFlowRuntimeTests(unittest.IsolatedAsyncioTestCase):
    """Reproduce the mapping-to-prices transition with the real ConfigFlow."""

    async def test_valid_mapping_reaches_serializable_prices_and_saves_exact_rates(self):
        flow = BSCTeleinfoCostConfigFlow()
        flow.flow_id = "mapping-prices-regression"
        flow.handler = DOMAIN
        flow.context = {"source": config_entries.SOURCE_USER}

        calendar = await flow.async_step_mapping(METER_MAPPING)
        self.assertEqual(calendar["step_id"], "calendar")
        result = await flow.async_step_calendar(dict(CALENDAR_DEFAULTS))
        self.assertEqual(result["type"], data_entry_flow.FlowResultType.FORM)
        self.assertEqual(result["step_id"], "rates")
        self.assertEqual(result["errors"], {})
        serialized = serialize_form_schema(result["data_schema"])
        self.assertEqual({field["name"] for field in serialized}, set(RATE_DEFAULTS))

        inputs = {**RATE_DEFAULTS, "supply": 0.12345}
        validated = result["data_schema"](inputs)
        completed = await flow.async_step_rates(validated)
        self.assertEqual(completed["type"], data_entry_flow.FlowResultType.CREATE_ENTRY)
        # Entry values must remain JSON-safe and retain both the selected
        # distributor mapping and the unrounded five-decimal prices.
        saved = json.loads(json.dumps(completed["data"]))
        for key, expected in METER_MAPPING.items():
            self.assertEqual(saved[key], expected)
        for key, expected in inputs.items():
            self.assertEqual(Decimal(str(saved[key])), Decimal(str(expected)))

    async def test_options_mapping_reaches_prices_and_keeps_existing_precise_rates(self):
        flow = BSCTeleinfoCostOptionsFlow()
        flow.flow_id = "options-prices-regression"
        flow.handler = "existing-config-entry"
        flow.context = {}
        # Enter at the mapping step with the values already restored by the
        # options flow. This scopes the regression to the reported transition,
        # without replacing any Home Assistant selector or form implementation.
        inputs = {**RATE_DEFAULTS, "supply": 0.15432}
        flow._values = {"name": "Existing local", **inputs, **METER_MAPPING}

        calendar = await flow.async_step_mapping(METER_MAPPING)
        self.assertEqual(calendar["step_id"], "calendar")
        result = await flow.async_step_calendar(dict(CALENDAR_DEFAULTS))
        self.assertEqual(result["type"], data_entry_flow.FlowResultType.FORM)
        self.assertEqual(result["step_id"], "rates")
        self.assertEqual(result["errors"], {})
        fields = {
            field["name"]: field
            for field in serialize_form_schema(result["data_schema"])
        }
        self.assertEqual(fields["supply"]["description"]["suggested_value"], 0.15432)

        completed = await flow.async_step_rates(result["data_schema"](inputs))
        self.assertEqual(completed["type"], data_entry_flow.FlowResultType.CREATE_ENTRY)
        self.assertEqual(completed["data"]["supply"], 0.15432)
        for key, expected in METER_MAPPING.items():
            self.assertEqual(completed["data"][key], expected)


if __name__ == "__main__":
    unittest.main()
