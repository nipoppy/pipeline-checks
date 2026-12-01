"""``compatibility/nipoppy-warnings``: errors and warnings from Nipoppy's validation.

Runs the installed Nipoppy's bundle validation with Python warnings turned into
errors, and reports every error and warning (e.g. deprecations). To check a
bundle against an upcoming Nipoppy, run this tier in an environment with that
Nipoppy installed; the GitHub workflow does this as a separate, report-only job.
"""

from __future__ import annotations

import logging
import warnings
from importlib.metadata import version

from nipoppy.pipeline_validation import check_pipeline_bundle

from nipoppy_pipeline_tools.bundle import Bundle
from nipoppy_pipeline_tools.findings import Finding
from nipoppy_pipeline_tools.tiers.base import CheckContext, register_check

CHECK_ID = "compatibility/nipoppy-warnings"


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


@register_check(CHECK_ID)
def check_nipoppy_warnings(bundle: Bundle, ctx: CheckContext) -> list[Finding]:
    """Report each error and warning of the installed Nipoppy's validation."""
    prefix = f"Nipoppy {version('nipoppy')}"
    error = _strict_error(bundle)
    messages = [("error", error)] if error is not None else []
    messages += [("warning", m) for m in dict.fromkeys(_warnings(bundle)) if m != error]
    root = f"{bundle.path.resolve()}/"
    return [
        Finding(CHECK_ID, f"{prefix} {kind}: {message.replace(root, '')}")
        for kind, message in messages
    ]
