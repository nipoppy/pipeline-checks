"""``compatibility/deprecated-fields``: bundle content that a Nipoppy version drops.

The rules are in ``deprecations.yml``. A rule matches a top-level or step-level
field of ``config.json``, a file name in the bundle, or a ``SCHEMA_VERSION``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from nipoppy.utils.utils import load_json
from pydantic import BaseModel, ConfigDict

from nipoppy_pipeline_tools.bundle import CONFIG_FILENAME, Bundle
from nipoppy_pipeline_tools.findings import Finding
from nipoppy_pipeline_tools.tiers.base import CheckContext, register_check

CHECK_ID = "compatibility/deprecated-fields"
RULES_PATH = Path(__file__).with_name("deprecations.yml")
SCHEMA_VERSION_FIELD = "SCHEMA_VERSION"


class Rule(BaseModel):
    """One deprecation."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["config_field", "file", "schema_version"]
    name: str
    removed_in: str
    message: str


def load_rules(path: Path = RULES_PATH) -> list[Rule]:
    """Load and validate the rules in ``path``."""
    data = yaml.safe_load(path.read_text()) or {}
    return [Rule.model_validate(rule) for rule in data.get("rules", [])]


def _config_fields(config: object) -> set[str]:
    if not isinstance(config, dict):
        return set()
    fields = set(config)
    steps = config.get("STEPS")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict):
                fields |= set(step)
    return fields


@register_check(CHECK_ID)
def check_deprecated_fields(bundle: Bundle, ctx: CheckContext) -> list[Finding]:
    """Report each bundle field, file or schema version that a rule matches."""
    try:
        config = load_json(bundle.path / CONFIG_FILENAME, allow_json5=True)
    except (OSError, ValueError):
        config = None
    fields = _config_fields(config)
    schema_version = (
        str(config.get(SCHEMA_VERSION_FIELD)) if isinstance(config, dict) else None
    )
    files = {p.name for p in bundle.path.iterdir()}
    findings = []
    for rule in load_rules():
        hit = (
            (rule.kind == "config_field" and rule.name in fields)
            or (rule.kind == "file" and rule.name in files)
            or (rule.kind == "schema_version" and rule.name == schema_version)
        )
        if hit:
            findings.append(
                Finding(
                    CHECK_ID,
                    f"{rule.name} is dropped in Nipoppy {rule.removed_in}: "
                    f"{rule.message}",
                    file=rule.name if rule.kind == "file" else CONFIG_FILENAME,
                    subject=rule.name,
                )
            )
    return findings
