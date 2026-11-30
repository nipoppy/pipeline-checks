"""Bring an authoring repo in line with Zenodo through the mirror.

The mirror (``schemas/mirror.py``) is read from a local checkout or from a base URL
of raw files; Zenodo is never called. For ``zenodo_ids.json`` this:

- applies a newer latest version of a concept to its bundle and updates ``record_id``;
- reports concepts that are removed from, or missing in, the mirror;
- adds bundles without an id that match exactly one index entry (same type, name,
  version and file checksums), i.e. records the maintainers published;
- reports bundles whose files differ from their recorded version.
"""

from __future__ import annotations

import hashlib
import shutil
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from nipoppy_pipeline_tools.bundle import bundle_files, discover_bundles, relative_path
from nipoppy_pipeline_tools.schemas.mirror import (
    INDEX_FILENAME,
    IndexEntry,
    MirrorIndex,
)
from nipoppy_pipeline_tools.schemas.zenodo_ids import ZenodoIdEntry, ZenodoIds

DEFAULT_MIRROR = "https://raw.githubusercontent.com/nipoppy/pipeline-store-mirror/main"
FETCH_TIMEOUT_SECONDS = 60


class SyncError(Exception):
    """The mirror can't be read or is inconsistent."""


class Mirror:
    """Read-only access to the mirror's files by path relative to its root."""

    def __init__(self, location: str):
        self.location = location.rstrip("/")
        self.is_url = self.location.startswith(("http://", "https://"))

    def read_bytes(self, relative: str) -> bytes:
        """Return the contents of ``relative``. Raises SyncError if unreadable."""
        source = f"{self.location}/{relative}"
        try:
            if self.is_url:
                with urllib.request.urlopen(source, timeout=FETCH_TIMEOUT_SECONDS) as r:
                    return r.read()
            return Path(source).read_bytes()
        except (OSError, urllib.error.URLError) as error:
            raise SyncError(f"Can't read {source}: {error}") from None

    def read_index(self) -> MirrorIndex:
        """Return the mirror's ``index.json``."""
        try:
            return MirrorIndex.model_validate_json(self.read_bytes(INDEX_FILENAME))
        except ValueError as error:
            raise SyncError(f"Invalid {INDEX_FILENAME}: {error}") from None


@dataclass
class SyncResult:
    """What a sync did, or would do with ``dry_run``. Lines are Markdown."""

    updated: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unpublished: list[str] = field(default_factory=list)
    unchanged: int = 0

    @property
    def changed(self) -> bool:
        """Whether ``zenodo_ids.json`` or any bundle changes."""
        return bool(self.updated or self.added)

    def to_markdown(self, dry_run: bool = False) -> str:
        """Return a summary for a pull request body."""
        sections = [
            ("Updated to a newer Zenodo version", self.updated),
            ("Added to zenodo_ids.json (published by maintainers)", self.added),
            ("Removed from or missing in the mirror (nothing changed)", self.removed),
            ("Local changes not published (nothing changed)", self.unpublished),
        ]
        lines = ["# Pull from the mirror" + (" (dry run)" if dry_run else ""), ""]
        for title, items in sections:
            if items:
                lines += [f"## {title}", "", *(f"- {item}" for item in items), ""]
        lines.append(f"Up to date: {self.unchanged} bundle(s).")
        return "\n".join(lines) + "\n"


def pull_from_mirror(
    repo_root: Path,
    mirror: Mirror,
    zenodo_ids_path: Path,
    bundle_globs: list[str],
    dry_run: bool = False,
) -> SyncResult:
    """Sync the repo's bundles and ``zenodo_ids.json`` with the mirror.

    Nothing is written when ``dry_run`` is set. Raises SyncError if the mirror
    can't be read or a mirrored file doesn't match its checksum, and ValueError
    if ``zenodo_ids.json`` is invalid.
    """
    index = mirror.read_index()
    by_concept = {entry.concept_id: entry for entry in index.concepts}
    ids = ZenodoIds.read(zenodo_ids_path)
    result = SyncResult()

    for concept_id, recorded in sorted(ids.records.items()):
        entry = by_concept.get(concept_id)
        label = f"`{recorded.path}` (concept {concept_id})"
        if entry is None:
            result.removed.append(f"{label}: not in the mirror")
        elif entry.latest_record_id in entry.removed_record_ids:
            result.removed.append(
                f"{label}: latest version {entry.latest_record_id} was removed"
            )
        elif _is_newer(entry, recorded.record_id):
            _apply(entry, repo_root / recorded.path, mirror, dry_run)
            result.updated.append(
                f"{label}: {recorded.record_id} -> {entry.latest_record_id}"
            )
            ids.records[concept_id] = ZenodoIdEntry(
                path=recorded.path, record_id=entry.latest_record_id
            )
        elif recorded.record_id in entry.removed_record_ids:
            result.removed.append(f"{label}: version {recorded.record_id} was removed")
        elif _differs(repo_root / recorded.path, entry):
            result.unpublished.append(f"{label}: files differ from the record")
        else:
            result.unchanged += 1

    for bundle in discover_bundles(repo_root, bundle_globs):
        path = relative_path(bundle.path, repo_root)
        if ids.by_path(path) is not None or bundle.pipeline_type is None:
            continue
        try:
            files = bundle_files(bundle.path)
        except ValueError:
            continue
        key = (
            bundle.pipeline_type.value,
            bundle.pipeline_name,
            bundle.pipeline_version,
        )
        matches = [
            e
            for e in index.concepts
            if (e.pipeline_type, e.pipeline_name, e.pipeline_version) == key
            and _md5s(e) == files
            and e.concept_id not in ids.records
        ]
        if len(matches) == 1:
            match = matches[0]
            ids.records[match.concept_id] = ZenodoIdEntry(
                path=path, record_id=match.latest_record_id
            )
            result.added.append(
                f"`{path}`: concept {match.concept_id}, record {match.latest_record_id}"
            )

    if result.changed and not dry_run:
        ids.write(zenodo_ids_path)
    return result


def _md5s(entry: IndexEntry) -> dict[str, str]:
    return {f.key: f.md5 for f in entry.files}


def _is_newer(entry: IndexEntry, record_id: str) -> bool:
    """Whether the latest version is newer than ``record_id``."""
    if entry.latest_record_id == record_id:
        return False
    ids = entry.record_ids
    if record_id in ids and entry.latest_record_id in ids:
        return ids.index(record_id) < ids.index(entry.latest_record_id)
    return True


def _differs(path: Path, entry: IndexEntry) -> bool:
    """Whether the bundle at ``path`` differs from the latest version's files."""
    try:
        return bundle_files(path) != _md5s(entry)
    except (OSError, ValueError):
        return True


def _apply(entry: IndexEntry, bundle_dir: Path, mirror: Mirror, dry_run: bool) -> None:
    """Make ``bundle_dir`` hold exactly the latest version's files."""
    contents = {}
    for file in entry.files:
        if "/" in file.key or file.key in ("", ".", ".."):
            raise SyncError(f"Unsupported file name in {entry.concept_id}: {file.key}")
        data = mirror.read_bytes(f"{entry.path.rstrip('/')}/{file.key}")
        if hashlib.md5(data).hexdigest() != file.md5:
            raise SyncError(f"Checksum mismatch for {entry.path}/{file.key}")
        contents[file.key] = data
    if dry_run:
        return
    bundle_dir.mkdir(parents=True, exist_ok=True)
    for existing in bundle_dir.iterdir():
        if existing.name not in contents:
            if existing.is_dir():
                shutil.rmtree(existing)
            else:
                existing.unlink()
    for name, data in contents.items():
        (bundle_dir / name).write_bytes(data)
