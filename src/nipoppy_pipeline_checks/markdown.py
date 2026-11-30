"""Markdown summary of a report, for PR comments and job summaries."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from nipoppy_pipeline_checks.findings import (
    TIER_ORDER,
    BundleReport,
    Finding,
    TierResult,
    TierStatus,
)

if TYPE_CHECKING:
    from nipoppy_pipeline_checks.findings import Report

# GitHub rejects comments over 65,536 characters; stay below with some margin.
MAX_CHARS = 60_000
MAX_TABLE_ROWS = 100
MAX_MESSAGE_CHARS = 500
MAX_CELL_CHARS = 120
# Space kept for truncation notes.
_RESERVE = 1_000

_STATUS_LABELS = {
    TierStatus.PASSED: "passed",
    TierStatus.FAILED: "**failed**",
    TierStatus.SKIPPED: "skipped",
}


def render_markdown(report: Report, max_chars: int = MAX_CHARS) -> str:
    """Return the Markdown summary of ``report``, at most ``max_chars`` long.

    Sections are written in priority order (table, blocking findings, warnings,
    details); each one gets what the earlier ones left, and is cut with a note
    when it doesn't fit.
    """
    head = _heading(report) + _table(report)
    remaining = max_chars - len(head) - _RESERVE
    parts = [head]
    sections = (
        (
            "Blocking findings",
            [_finding_line(b, f) for b, f in _findings(report, blocking=True)],
        ),
        (
            "Warnings",
            [_finding_line(b, f) for b, f in _findings(report, blocking=False)],
        ),
        ("Details", _details(report)),
    )
    for title, items in sections:
        if not items:
            continue
        text, used = _fit(title, items, remaining)
        remaining -= used
        parts.append(text)
    return "".join(parts)[:max_chars].rstrip() + "\n"


def _heading(report: Report) -> str:
    verdict = "blocking findings" if report.blocking else "no blocking findings"
    commit = f"`{report.git_commit[:10]}`" if report.git_commit else "unknown"
    if report.git_dirty:
        commit += " (uncommitted changes)"
    lines = [
        f"## Pipeline checks: {verdict}",
        "",
        f"nipoppy-pipeline-checks {report.tool_version}, "
        f"Nipoppy {report.nipoppy_version}, commit {commit}, "
        f"tiers: {', '.join(report.tiers_requested)}",
        "",
    ]
    lines.extend(f"> {_inline(w, MAX_MESSAGE_CHARS)}" for w in report.warnings)
    if report.warnings:
        lines.append("")
    return "\n".join(lines) + "\n"


def _table(report: Report) -> str:
    if not report.bundles:
        return "No bundles were checked.\n"
    tiers = [
        t.value for t in TIER_ORDER if any(t.value in b.tiers for b in report.bundles)
    ]
    rows = ["| Bundle | " + " | ".join(tiers) + " |"]
    rows.append("| --- |" + " --- |" * len(tiers))
    for bundle in report.bundles[:MAX_TABLE_ROWS]:
        cells = [_status(bundle.tiers.get(t)) for t in tiers]
        rows.append(f"| `{_cell(bundle.path)}` | " + " | ".join(cells) + " |")
    text = "\n".join(rows) + "\n"
    omitted = len(report.bundles) - MAX_TABLE_ROWS
    if omitted > 0:
        text += f"\n{omitted} more bundles are not shown. See the JSON report.\n"
    return text


def _status(result: TierResult | None) -> str:
    if result is None:
        return "-"
    label = _STATUS_LABELS[result.status]
    if result.status == TierStatus.FAILED:
        count = sum(f.blocking for f in result.findings)
        return f"{label} ({count})"
    if result.status == TierStatus.SKIPPED and result.skipped_reason:
        return f"{label}: {_cell(result.skipped_reason)}"
    return label


def _findings(report: Report, blocking: bool) -> list[tuple[BundleReport, Finding]]:
    return [
        (bundle, finding)
        for bundle in report.bundles
        for result in bundle.tiers.values()
        for finding in result.findings
        if finding.blocking == blocking and (blocking or not finding.exempted)
    ]


def _finding_line(bundle: BundleReport, finding: Finding) -> str:
    where = bundle.path + (f"/{finding.file}" if finding.file else "")
    message = _inline(finding.message, MAX_MESSAGE_CHARS)
    return f"- `{finding.check_id}` in `{_cell(where)}`: {message}\n"


def _details(report: Report) -> list[str]:
    blocks = []
    for bundle in report.bundles:
        for name, result in bundle.tiers.items():
            diff = result.extras.get("command_diff")
            if diff:
                blocks.append(_diff_block(bundle.path, diff))
            if result.extras.get("steps"):
                blocks.append(_steps_block(bundle.path, name, result.extras))
    return blocks


def _diff_block(path: str, diff: dict[str, str]) -> str:
    body = "\n".join(f"# {step}\n{text}" for step, text in diff.items())
    return _details_block(f"Command diff: {_cell(path)}", _fence(body, "diff"))


def _steps_block(path: str, tier: str, extras: dict[str, Any]) -> str:
    lines = []
    for key in ("dataset", "participant_id", "session_id", "image_digest"):
        if extras.get(key):
            lines.append(f"- {key}: `{_cell(str(extras[key]))}`")
    lines += ["", "| Step | Exit code | Runtime (s) | Peak memory (MB) |"]
    lines.append("| --- | --- | --- | --- |")
    for step, run in extras["steps"].items():
        keys = ("exit_code", "runtime_seconds", "peak_memory_mb")
        cells = [_number(run.get(k)) for k in keys]
        lines.append(f"| `{_cell(step)}` | " + " | ".join(cells) + " |")
    untracked = extras.get("untracked_outputs")
    if untracked:
        lines += ["", "Untracked outputs:", ""]
        lines += [f"- `{_cell(p)}`" for p in untracked]
    return _details_block(f"{tier}: {_cell(path)}", "\n".join(lines) + "\n")


def _details_block(summary: str, body: str) -> str:
    return f"<details>\n<summary>{summary}</summary>\n\n{body}\n</details>\n\n"


def _fit(title: str, items: list[str], budget: int) -> tuple[str, int]:
    """Return a titled section with as many ``items`` as fit in ``budget``."""
    header = f"\n### {title}\n\n"
    text, used = header, len(header)
    for index, item in enumerate(items):
        note = f"\n{len(items) - index} more not shown. See the JSON report.\n"
        if used + len(item) + len(note) > budget:
            return text + note, used + len(note)
        text += item
        used += len(item)
    return text, used


def _fence(text: str, language: str = "") -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text}\n{fence}\n"


def _number(value: Any) -> str:
    if value is None:
        return "-"
    return f"{value:g}" if isinstance(value, float) else str(value)


def _inline(text: str, limit: int | None = None) -> str:
    """Return ``text`` on one line, cut at ``limit`` and with HTML escaped."""
    text = " ".join(str(text).split())
    if limit and len(text) > limit:
        text = text[: limit - 3] + "..."
    return text.replace("<", "&lt;").replace(">", "&gt;")


def _cell(text: str) -> str:
    """Return ``text`` safe inside a table cell or an inline code span."""
    return _inline(text, MAX_CELL_CHARS).replace("|", "\\|").replace("`", "'")
