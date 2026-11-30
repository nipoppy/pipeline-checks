"""Data formats shared between repos: the mirror and authoring repos' record maps."""

from nipoppy_pipeline_tools.schemas.mirror import (
    FILES_DIRNAME,
    INDEX_FILENAME,
    INDEX_SCHEMA_VERSION,
    RECORD_FILENAME,
    VOLATILE_RECORD_FIELDS,
    IndexEntry,
    MirroredFile,
    MirrorIndex,
    files_dir,
    record_dir,
    strip_volatile_fields,
)
from nipoppy_pipeline_tools.schemas.zenodo_ids import ZenodoIdEntry, ZenodoIds

__all__ = [
    "FILES_DIRNAME",
    "INDEX_FILENAME",
    "INDEX_SCHEMA_VERSION",
    "RECORD_FILENAME",
    "VOLATILE_RECORD_FIELDS",
    "IndexEntry",
    "MirrorIndex",
    "MirroredFile",
    "ZenodoIdEntry",
    "ZenodoIds",
    "files_dir",
    "record_dir",
    "strip_volatile_fields",
]
