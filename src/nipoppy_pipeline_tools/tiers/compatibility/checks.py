"""The ``compatibility/*`` checks.

``compatibility/deprecated-fields`` reports bundle content that a Nipoppy
version drops. The rules are in ``deprecations.yml``. A rule matches a
top-level or step-level field of ``config.json``, a file name in the bundle, or
a ``SCHEMA_VERSION``.

``compatibility/nipoppy-warnings`` runs the installed Nipoppy's bundle
validation with Python warnings turned into errors, and reports every error and
warning (e.g. deprecations). To check a bundle against an upcoming Nipoppy, run
this tier in an environment with that Nipoppy installed; the GitHub workflow
does this as a separate, report-only job.
"""

from __future__ import annotations

import logging
import warnings
from importlib.metadata import version
from pathlib import Path
from typing import Literal

import yaml
from nipoppy.pipeline_validation import check_pipeline_bundle
from nipoppy.utils.utils import load_json
from pydantic import BaseModel, ConfigDict

from nipoppy_pipeline_tools.bundle import CONFIG_FILENAME, Bundle
from nipoppy_pipeline_tools.findings import Finding
from nipoppy_pipeline_tools.tiers.base import CheckContext, register_check

DEPRECATED_FIELDS_ID = "compatibility/deprecated-fields"
NIPOPPY_WARNINGS_ID = "compatibility/nipoppy-warnings"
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


@register_check(DEPRECATED_FIELDS_ID)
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
                    DEPRECATED_FIELDS_ID,
                    f"{rule.name} is dropped in Nipoppy {rule.removed_in}: "
                    f"{rule.message}",
                    file=rule.name if rule.kind == "file" else CONFIG_FILENAME,
                    subject=rule.name,
                )
            )
    return findings


class _Collector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _strict_error(bundle: Bundle) -> str | None:
    """Return the error of a strict validation with warnings as errors, if any."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            check_pipeline_bundle(bundle.path, strict=True)
    except (Exception, SystemExit) as error:
        return str(error) or repr(error)
    return None


def _warnings(bundle: Bundle) -> list[str]:
    """Return the Python and log warnings of a non-strict validation."""
    collector = _Collector()
    logger = logging.getLogger()
    logger.addHandler(collector)
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            try:
                check_pipeline_bundle(bundle.path, strict=False)
            except (Exception, SystemExit):
                pass
    finally:
        logger.removeHandler(collector)
    return [str(w.message) for w in caught] + collector.messages


@register_check(NIPOPPY_WARNINGS_ID)
def check_nipoppy_warnings(bundle: Bundle, ctx: CheckContext) -> list[Finding]:
    """Report each error and warning of the installed Nipoppy's validation."""
    prefix = f"Nipoppy {version('nipoppy')}"
    error = _strict_error(bundle)
    messages = [("error", error)] if error is not None else []
    messages += [("warning", m) for m in dict.fromkeys(_warnings(bundle)) if m != error]
    root = f"{bundle.path.resolve()}/"
    return [
        Finding(NIPOPPY_WARNINGS_ID, f"{prefix} {kind}: {message.replace(root, '')}")
        for kind, message in messages
    ]
