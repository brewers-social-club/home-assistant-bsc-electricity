"""Configuration for local four-period electricity accounting."""

DOMAIN = "bsc_teleinfo_cost"
NAME = "BSC Électricité 4 saisons"
VERSION = "0.1.0"
PERIODS = ("HPH", "HCH", "HPB", "HCB")
DEFAULTS = {
    "name": "Local BSC",
    "period_format": "none",
    "period_entity": "",
    "power_entity": "",
    "supply": 0.10218,
    "guarantees": 0.00267,
    "obligations": 0.01458,
    "distribution_hph": 0.07720,
    "distribution_hch": 0.04090,
    "distribution_hpb": 0.01710,
    "distribution_hcb": 0.01200,
    "subscription_supply": 14.08,
    "subscription_distribution": 11.13,
    "excise": 0.03062,
    "vat": 20.0,
    "cta": 15.0,
}
