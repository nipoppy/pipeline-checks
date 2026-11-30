"""Shared test setup."""

import importlib

import pytest

from nipoppy_pipeline_tools.checks import TIER_MODULES


@pytest.fixture(scope="session", autouse=True)
def _import_tier_modules():
    """Import every tier module before any test patches the registry."""
    for module in TIER_MODULES.values():
        importlib.import_module(f"nipoppy_pipeline_tools.checks.{module}")
