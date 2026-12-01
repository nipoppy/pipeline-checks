"""The ``static/nipoppy/*`` checks: Nipoppy's own bundle validation.

``check_pipeline_bundle(strict=True)`` stops at the first error. The error is
reported under the check id of the Nipoppy validation function that raised it.
Checks whose files Nipoppy didn't reach skip themselves.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from nipoppy import pipeline_validation
from nipoppy.pipeline_validation import check_pipeline_bundle

from nipoppy_pipeline_tools.bundle import CONFIG_FILENAME, Bundle
from nipoppy_pipeline_tools.findings import Finding
from nipoppy_pipeline_tools.tiers.base import CheckContext, SkipCheck, register_check

CONFIG, DESCRIPTOR, INVOCATION, STEP_FILES, LAYOUT = (
    "static/nipoppy/config",
    "static/nipoppy/descriptor",
    "static/nipoppy/invocation",
    "static/nipoppy/step-files",
    "static/nipoppy/pipeline-layout",
)

# Check id of each function in nipoppy.pipeline_validation that can raise.
# Only the names are used, to find where in the traceback the error came from.
STAGES = {
    "_load_pipeline_config_file": CONFIG,
    "_check_descriptor_file": DESCRIPTOR,
    "_check_invocation_file": INVOCATION,
    "_check_hpc_config_file": STEP_FILES,
    "_check_tracker_config_file": STEP_FILES,
    "_check_pybids_ignore_file": STEP_FILES,
    "_check_self_contained": LAYOUT,
    "_check_no_subdirectories": LAYOUT,
}
# Checks Nipoppy didn't finish when it stopped at an error of a given check.
# Steps are validated one by one, so an error in one step file leaves the other
# step file kinds of later steps unchecked.
NOT_REACHED = {
    CONFIG: {DESCRIPTOR, INVOCATION, STEP_FILES, LAYOUT},
    DESCRIPTOR: {INVOCATION, STEP_FILES, LAYOUT},
    INVOCATION: {DESCRIPTOR, STEP_FILES, LAYOUT},
    STEP_FILES: {DESCRIPTOR, INVOCATION, LAYOUT},
    LAYOUT: set(),
}


@dataclass(frozen=True)
class NipoppyError:
    """The first error Nipoppy's validation raised for a bundle."""

    check_id: str
    message: str
    file: str | None


def nipoppy_error(bundle: Bundle) -> NipoppyError | None:
    """Return the first error of Nipoppy's strict validation of ``bundle``."""
    path = bundle.path.resolve()
    fingerprint = tuple(
        (p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in sorted(path.iterdir())
    )
    return _validate(path, fingerprint)


@functools.lru_cache(maxsize=32)
def _validate(path: Path, fingerprint: tuple) -> NipoppyError | None:
    # ``fingerprint`` is only part of the cache key, so edited bundles revalidate.
    try:
        check_pipeline_bundle(path, strict=True)
    except (Exception, SystemExit) as error:
        check_id, file = _origin(error.__traceback__, path)
        message = str(error).replace(f"{path}/", "") or repr(error)
        return NipoppyError(check_id, message, file)
    return None


def _origin(traceback: TracebackType | None, bundle_dir: Path) -> tuple[str, str]:
    """Return the check id and bundle file of the innermost validation stage.

    Errors from an unknown stage go to ``static/nipoppy/config``.
    """
    check_id, file = CONFIG, CONFIG_FILENAME
    while traceback is not None:
        frame = traceback.tb_frame
        name = frame.f_code.co_name
        if (
            frame.f_globals.get("__name__") == pipeline_validation.__name__
            and name in STAGES
        ):
            check_id = STAGES[name]
            file = _stage_file(frame.f_locals, frame.f_code.co_varnames, bundle_dir)
        traceback = traceback.tb_next
    return check_id, file


def _stage_file(local_vars: dict, arg_names: tuple, bundle_dir: Path) -> str:
    """Return the file a validation stage was checking, relative to the bundle."""
    for name in ("path", "fpath", arg_names[0] if arg_names else None):
        value = local_vars.get(name) if name else None
        if value is None:
            continue
        try:
            return Path(value).resolve().relative_to(bundle_dir).as_posix()
        except ValueError:
            # A referenced file outside the bundle: the reference is in config.json.
            return CONFIG_FILENAME
    return CONFIG_FILENAME


def _report(check_id: str, bundle: Bundle) -> list[Finding]:
    error = nipoppy_error(bundle)
    if error is None:
        return []
    if error.check_id == check_id:
        return [Finding(check_id, error.message, file=error.file)]
    if check_id in NOT_REACHED[error.check_id]:
        raise SkipCheck(f"Nipoppy's validation stopped at {error.check_id}.")
    return []


@register_check(CONFIG)
def check_config(bundle: Bundle, ctx: CheckContext) -> list[Finding]:
    """Report Nipoppy's error for ``config.json``."""
    return _report(CONFIG, bundle)


@register_check(DESCRIPTOR)
def check_descriptor(bundle: Bundle, ctx: CheckContext) -> list[Finding]:
    """Report Nipoppy's error for a Boutiques descriptor."""
    return _report(DESCRIPTOR, bundle)


@register_check(INVOCATION)
def check_invocation(bundle: Bundle, ctx: CheckContext) -> list[Finding]:
    """Report Nipoppy's error for a Boutiques invocation."""
    return _report(INVOCATION, bundle)


@register_check(STEP_FILES)
def check_step_files(bundle: Bundle, ctx: CheckContext) -> list[Finding]:
    """Report Nipoppy's error for an HPC, tracker or PyBIDS ignore file."""
    return _report(STEP_FILES, bundle)


@register_check(LAYOUT)
def check_bundle_layout(bundle: Bundle, ctx: CheckContext) -> list[Finding]:
    """Report Nipoppy's error for files outside the bundle or subdirectories."""
    return _report(LAYOUT, bundle)
