"""Check registration and the context passed to checks.

A check is a function ``(bundle, ctx) -> list[Finding]`` registered with
:func:`register_check` under an id from the catalog.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nipoppy.zenodo_api import ZenodoAPI

from nipoppy_pipeline_tools.bundle import Bundle
from nipoppy_pipeline_tools.catalog import CHECK_CATALOG
from nipoppy_pipeline_tools.config import ChecksConfig
from nipoppy_pipeline_tools.findings import (
    Finding,
    Report,
    Severity,
    Tier,
    TierResult,
)


class SkipTier(Exception):
    """Raised by a check when a precondition of the whole tier isn't met.

    The remaining checks of the tier don't run and the tier is SKIPPED. Set
    ``not_applicable`` if the bundle has nothing for the tier to check, e.g. no
    step to simulate; such a skip satisfies ``required_tiers``.
    """

    def __init__(self, reason: str, not_applicable: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.not_applicable = not_applicable


class SkipCheck(Exception):
    """Raised by a check that can't run on this bundle; other checks still run."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class CheckContext:
    """Inputs shared by all checks in a run.

    ``bundles`` are all bundles found in the repo. ``reference`` is the bundle to
    diff against, if any. ``prior_results`` holds the results of tiers already
    run on this bundle. Checks write tier outputs to ``extras``, which becomes
    ``TierResult.extras``.

    The publication tier uses the rest. ``validated_report`` is the report of the
    validation being published. ``zenodo_ids_path`` is ``zenodo_ids.json``
    (default: in the repo root). ``default_branch`` is the branch to publish from,
    and ``require_clean_tree`` turns that and the uncommitted-changes check on or
    off. ``zenodo`` is the client used to look up the latest version (default: an
    unauthenticated ``ZenodoClient``).
    """

    repo_root: Path
    config: ChecksConfig = field(default_factory=ChecksConfig)
    bundles: list[Bundle] = field(default_factory=list)
    reference: Bundle | None = None
    mirror_root: Path | None = None
    work_dir: Path | None = None
    prior_results: dict[Tier, TierResult] = field(default_factory=dict)
    extras: dict[str, Any] = field(default_factory=dict)
    validated_report: Report | None = None
    zenodo_ids_path: Path | None = None
    default_branch: str = "main"
    require_clean_tree: bool = True
    zenodo: ZenodoAPI | None = None


CheckFunction = Callable[[Bundle, CheckContext], list[Finding]]


@dataclass(frozen=True)
class CheckSpec:
    """A registered check, with its tier and severity from the catalog."""

    check_id: str
    tier: Tier
    severity: Severity
    function: CheckFunction


REGISTRY: dict[str, CheckSpec] = {}


def register_check(check_id: str) -> Callable[[CheckFunction], CheckFunction]:
    """Register the decorated function as catalog check ``check_id``.

    Raises ValueError if ``check_id`` isn't in the catalog or is already
    registered.
    """
    if check_id not in CHECK_CATALOG:
        raise ValueError(f"Check {check_id} is not in the catalog.")
    tier, severity, _ = CHECK_CATALOG[check_id]

    def decorator(function: CheckFunction) -> CheckFunction:
        if check_id in REGISTRY:
            raise ValueError(f"Check {check_id} is already registered.")
        REGISTRY[check_id] = CheckSpec(check_id, tier, severity, function)
        return function

    return decorator
