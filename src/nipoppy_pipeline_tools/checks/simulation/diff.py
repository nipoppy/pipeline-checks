"""Compare rendered command lines flag by flag."""

from __future__ import annotations

import re
import shlex
from collections import Counter, defaultdict

STUDY_PLACEHOLDER = "<study>"
VERSION_PLACEHOLDER = "<version>"
_NUMBER = re.compile(r"^-\d")


def normalize_command(command: str, study_root: str, version: str) -> str:
    """Replace the study root and, in study paths, the pipeline version.

    This keeps paths that differ only because the bundle and the reference were
    installed in different studies, at different versions, out of the diff.
    """
    tokens = []
    for token in _split(command.replace(study_root, STUDY_PLACEHOLDER)):
        if STUDY_PLACEHOLDER in token and version:
            token = token.replace(version, VERSION_PLACEHOLDER)
        tokens.append(token)
    return shlex.join(tokens)


def parse_flags(command: str) -> dict[str, list[str]]:
    """Map each flag of ``command`` to its values, in order of appearance.

    Tokens before the first flag are positional and keyed ``#0``, ``#1``, ...
    A flag's values are the tokens up to the next flag; a repeated flag
    collects all of them. A flag without values maps to ``[""]``.
    """
    flags: dict[str, list[str]] = defaultdict(list)
    current: str | None = None
    position = 0
    pending: list[str] = []

    def close() -> None:
        if current is not None:
            flags[current].append(" ".join(pending))

    for token in _split(command):
        if token.startswith("-") and not _NUMBER.match(token) and token != "-":
            close()
            current, _, inline = token.partition("=")
            pending = [inline] if inline else []
        elif current is None:
            flags[f"#{position}"].append(token)
            position += 1
        else:
            pending.append(token)
    close()
    return dict(flags)


def diff_commands(new: str, old: str) -> list[str]:
    """Return the flags added, removed or changed from ``old`` to ``new``.

    Each line starts with ``+`` (added), ``-`` (removed) or ``~`` (changed).
    For a repeated flag, each added or removed value gets its own line.
    """
    new_flags, old_flags = parse_flags(new), parse_flags(old)
    lines = []
    for flag, values in new_flags.items():
        if flag not in old_flags:
            lines.append(f"+ {_show(flag, values)}")
        elif len(values) == len(old_flags[flag]) == 1:
            if values != old_flags[flag]:
                lines.append(f"~ {flag}: {old_flags[flag][0]} -> {values[0]}")
        else:
            # A repeated flag (e.g. --bind): report the values added and removed.
            added = Counter(values) - Counter(old_flags[flag])
            removed = Counter(old_flags[flag]) - Counter(values)
            lines += [f"+ {_show(flag, [v])}" for v in added.elements()]
            lines += [f"- {_show(flag, [v])}" for v in removed.elements()]
    for flag, values in old_flags.items():
        if flag not in new_flags:
            lines.append(f"- {_show(flag, values)}")
    return lines


def _show(flag: str, values: list[str]) -> str:
    shown = " | ".join(v for v in values if v)
    return f"{flag} {shown}" if shown else flag


def _split(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()
