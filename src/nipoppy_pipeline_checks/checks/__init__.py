"""Check registry, policy and tier runner.

A check is a function ``(bundle, ctx) -> list[Finding]`` registered with
:func:`register_check` under an id from the catalog. The runner sets each
finding's severity from the catalog and the policy decides which findings block.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nipoppy.zenodo_api import ZenodoAPI

from nipoppy_pipeline_checks.bundle import Bundle, relative_path
from nipoppy_pipeline_checks.catalog import (
    CHECK_CATALOG,
    EXEMPTABLE_CHECK_IDS,
    OVERRIDABLE_CHECK_IDS,
    SAFETY_CHECK_IDS,
)
from nipoppy_pipeline_checks.config import ChecksConfig
from nipoppy_pipeline_checks.findings import (
    CRASH_CHECK_ID,
    Finding,
    Report,
    Severity,
    Tier,
    TierResult,
    TierStatus,
)

TIER_MODULES = {
    Tier.STATIC: "static",
    Tier.SIMULATION: "simulation",
    Tier.END_TO_END: "end_to_end",
    Tier.PUBLICATION: "publication",
    Tier.COMPATIBILITY: "compatibility",
}


class SkipTier(Exception):
    """Raised by a check when a precondition of the whole tier isn't met.

    The remaining checks of the tier don't run and the tier is SKIPPED.
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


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


def load_tier(tier: Tier) -> None:
    """Import the module of ``tier`` so that its checks are registered."""
    importlib.import_module(f"nipoppy_pipeline_checks.checks.{TIER_MODULES[tier]}")


def apply_policy(findings: list[Finding], bundle: Bundle, ctx: CheckContext) -> None:
    """Set ``severity``, ``exempted`` and ``blocking`` on ``findings`` in place.

    Crash findings always block. Severity overrides apply only to overridable
    checks. A safety finding is exempted if an exemption matches its check id,
    bundle path and subject exactly. Errors block unless exempted; warnings
    block only with ``fail_on_warning``.
    """
    bundle_path = relative_path(bundle.path, ctx.repo_root)
    for finding in findings:
        if finding.check_id == CRASH_CHECK_ID:
            finding.severity, finding.exempted, finding.blocking = (
                Severity.ERROR,
                False,
                True,
            )
            continue
        if finding.check_id in OVERRIDABLE_CHECK_IDS:
            finding.severity = ctx.config.policy.severity_overrides.get(
                finding.check_id, finding.severity
            )
        finding.exempted = (
            finding.check_id in EXEMPTABLE_CHECK_IDS
            and finding.subject is not None
            and any(
                e.check_id == finding.check_id
                and e.bundle == bundle_path
                and e.subject == finding.subject
                for e in ctx.config.policy.exemptions
            )
        )
        if finding.exempted:
            finding.blocking = False
        elif finding.severity == Severity.ERROR:
            finding.blocking = True
        elif finding.severity == Severity.WARNING:
            finding.blocking = ctx.config.policy.fail_on_warning
        else:
            finding.blocking = False


def run_tier(tier: Tier, bundle: Bundle, ctx: CheckContext) -> TierResult:
    """Run every registered check of ``tier`` on ``bundle`` and apply the policy.

    The tier is SKIPPED if it has no registered checks or a check raises
    :class:`SkipTier`. The end-to-end tier is also SKIPPED unless every safety
    check ran in the static tier and none blocks; the static tier runs first if
    it hasn't. The tier fails if any finding blocks. A check that crashes (also
    with ``SystemExit``), returns something other than a list of findings, or
    reports another check's id gets a blocking ``crash`` finding. The result is
    also stored in ``ctx.prior_results``.
    """
    load_tier(tier)
    specs = sorted(
        (s for s in REGISTRY.values() if s.tier == tier), key=lambda s: s.check_id
    )
    if not specs:
        return _store(ctx, _skipped(tier, "No checks are implemented for this tier."))
    if tier == Tier.END_TO_END:
        reason = _end_to_end_blocker(bundle, ctx)
        if reason is not None:
            return _store(ctx, _skipped(tier, f"Not running the container: {reason}"))

    ctx.extras = {}
    result = TierResult(tier=tier, status=TierStatus.PASSED)
    for spec in specs:
        try:
            reported = spec.function(bundle, ctx)
            _check_returned(reported, spec.check_id)
        except SkipTier as skip:
            result.skipped_reason = skip.reason
            break
        except SkipCheck as skip:
            result.skipped_checks[spec.check_id] = skip.reason
            continue
        except (Exception, SystemExit) as error:
            result.findings.append(
                Finding(CRASH_CHECK_ID, f"Check {spec.check_id} crashed: {error!r}")
            )
            continue
        result.checks_run.append(spec.check_id)
        for finding in reported:
            if finding.check_id != spec.check_id:
                result.findings.append(
                    Finding(
                        CRASH_CHECK_ID,
                        f"Check {spec.check_id} reported id {finding.check_id}.",
                    )
                )
                continue
            finding.severity = spec.severity
            result.findings.append(finding)
    apply_policy(result.findings, bundle, ctx)
    if any(f.blocking for f in result.findings):
        result.status = TierStatus.FAILED
    elif result.skipped_reason is not None:
        result.status = TierStatus.SKIPPED
    result.extras = ctx.extras
    return _store(ctx, result)


def _end_to_end_blocker(bundle: Bundle, ctx: CheckContext) -> str | None:
    """Return why the end-to-end tier must not run a container, or None."""
    static = ctx.prior_results.get(Tier.STATIC) or run_tier(Tier.STATIC, bundle, ctx)
    missing = sorted(SAFETY_CHECK_IDS - set(static.checks_run))
    if missing:
        return f"safety checks {missing} did not run."
    unsafe = sorted(
        {f.check_id for f in static.findings if f.blocking}
        & (SAFETY_CHECK_IDS | {CRASH_CHECK_ID})
    )
    if unsafe:
        return f"{unsafe} block."
    return None


def _check_returned(reported: object, check_id: str) -> None:
    if not isinstance(reported, list) or not all(
        isinstance(f, Finding) for f in reported
    ):
        raise TypeError(
            f"Check {check_id} returned {type(reported).__name__}, "
            "not a list of Finding."
        )


def _skipped(tier: Tier, reason: str) -> TierResult:
    return TierResult(tier=tier, status=TierStatus.SKIPPED, skipped_reason=reason)


def _store(ctx: CheckContext, result: TierResult) -> TierResult:
    ctx.prior_results[result.tier] = result
    return result
