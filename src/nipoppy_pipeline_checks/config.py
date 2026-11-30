"""Schemas of ``.pipeline-checks/policy.yml`` and ``.pipeline-checks/setup.yml``.

The policy decides what passes, so changing it can weaken safety; protect it with
CODEOWNERS. The setup only holds inputs for running the checks and is the
file that bots edit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator

from nipoppy_pipeline_checks.catalog import EXEMPTABLE_CHECK_IDS, OVERRIDABLE_CHECK_IDS
from nipoppy_pipeline_checks.findings import Severity, Tier

CONFIG_DIRNAME = ".pipeline-checks"
POLICY_FILENAME = "policy.yml"
SETUP_FILENAME = "setup.yml"
VALIDATION_TIERS = (Tier.STATIC, Tier.SIMULATION, Tier.END_TO_END)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _repo_relative(value: str) -> str:
    """Return ``value`` as a normalized POSIX path inside the repo.

    Raises ValueError for absolute paths and paths with ``..``.
    """
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Path must be relative to the repo root: {value}")
    return str(path)


# --- policy.yml -----------------------------------------------------------


class Exemption(_Model):
    """One reviewed exemption for one finding subject on one bundle."""

    check_id: str
    bundle: str = Field(description="Bundle path relative to the repo root.")
    subject: str = Field(
        min_length=1,
        description="Exact finding subject, e.g. the image repository for "
        "safety/image-registry.",
    )
    reason: str = Field(min_length=1)

    @field_validator("check_id")
    @classmethod
    def _exemptable(cls, value: str) -> str:
        if value not in EXEMPTABLE_CHECK_IDS:
            raise ValueError(
                f"Check {value} can't be exempted; only "
                f"{sorted(EXEMPTABLE_CHECK_IDS)} can."
            )
        return value

    @field_validator("bundle")
    @classmethod
    def _normalize_bundle(cls, value: str) -> str:
        return _repo_relative(value)


class Policy(_Model):
    """Contents of ``policy.yml``."""

    registry_allowlist: list[str] = Field(
        default_factory=list,
        description="Allowed image repository prefixes ending in '/', after "
        "normalization, e.g. docker.io/nipreps/.",
    )
    fail_on_warning: bool = False
    severity_overrides: dict[str, Severity] = Field(
        default_factory=dict,
        description="Check id to severity, e.g. {convention/no-default-values: info}. "
        "Only convention/* checks.",
    )
    script_pipelines: list[str] = Field(
        default_factory=list,
        description="Pipeline names whose command line starts with "
        "'python [SCRIPT_PATH]' (convention/command-start).",
    )
    exemptions: list[Exemption] = Field(default_factory=list)
    required_tiers: list[Tier] = Field(
        default_factory=lambda: [Tier.STATIC, Tier.SIMULATION],
        description="Tiers that must have passed before publishing "
        "(publication/required-tiers). Add end-to-end to require it.",
    )

    @field_validator("required_tiers")
    @classmethod
    def _validation_tiers(cls, value: list[Tier]) -> list[Tier]:
        bad = [t.value for t in value if t not in VALIDATION_TIERS]
        if bad:
            raise ValueError(
                f"Required tiers must be one of static, simulation, "
                f"end-to-end; got {bad}."
            )
        return value

    @field_validator("registry_allowlist")
    @classmethod
    def _trailing_slash(cls, value: list[str]) -> list[str]:
        bad = [entry for entry in value if not entry.endswith("/")]
        if bad:
            raise ValueError(f"Allowlist entries must end with '/': {bad}")
        return value

    @field_validator("severity_overrides")
    @classmethod
    def _overridable(cls, value: dict[str, Severity]) -> dict[str, Severity]:
        bad = sorted(set(value) - OVERRIDABLE_CHECK_IDS)
        if bad:
            raise ValueError(
                f"Severity can't be overridden for {bad}; only for convention/*."
            )
        return value


# --- setup.yml -------------------------------------------------------


# Where the end-to-end job container mounts the VM's caches. Use these paths as
# pipeline variable values in setup.yml, e.g.
# /opt/pipeline-checks/licenses/freesurfer.txt.
E2E_MOUNT_ROOT = PurePosixPath("/opt/pipeline-checks")
E2E_LICENSES_DIR = E2E_MOUNT_ROOT / "licenses"
E2E_TEMPLATEFLOW_DIR = E2E_MOUNT_ROOT / "templateflow"
E2E_DATA_DIR = E2E_MOUNT_ROOT / "data"
E2E_CONTAINERS_DIR = E2E_MOUNT_ROOT / "containers"  # <sha256 of image>.sif


class OpenNeuroData(_Model):
    """An OpenNeuro dataset, downloaded at a fixed version."""

    type: Literal["openneuro"]
    dataset_id: str = Field(description="OpenNeuro dataset id, e.g. ds000114.")
    dataset_version: str = Field(description="Dataset version, e.g. 1.0.2.")


# Test data sources. New source types are added to this union, each with its own
# ``type`` value.
DataSource = Annotated[OpenNeuroData, Field(discriminator="type")]


class EndToEndSetup(_Model):
    """End-to-end tier settings for one pipeline.

    Bidsification pipelines aren't supported yet.
    """

    data: DataSource
    participant_id: str = Field(description="Participant to run, without sub-.")
    session_id: str | None = Field(
        default=None, description="Session to run, without ses-."
    )
    steps: list[str] | None = Field(
        default=None, description="Steps to run, in order. Default: all steps."
    )
    invocation_overrides: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="Step name to Boutiques input ids and values merged over the "
        "step's invocation for the real run only, e.g. {default: {sloppy: true}}.",
    )
    timeout_minutes: PositiveInt | None = Field(
        default=None, description="Default: e2e_defaults.timeout_minutes."
    )


class PipelineSetup(_Model):
    """Setup for a pipeline, or for one of its versions."""

    variables: dict[str, str] = Field(
        default_factory=dict,
        description="Pipeline variable values, as paths seen by Nipoppy in the "
        "end-to-end job container (e.g. under /opt/pipeline-checks). The "
        "simulation tier only renders them.",
    )
    reference: str | None = Field(
        default=None,
        description="Reference bundle for the command-line diff, relative to the "
        "repo root. Default: the previous version among the repo's bundles.",
    )
    e2e: EndToEndSetup | None = None

    @field_validator("reference")
    @classmethod
    def _relative_reference(cls, value: str | None) -> str | None:
        return None if value is None else _repo_relative(value)


class PipelineEntry(PipelineSetup):
    """Setup for every version of a pipeline, keyed by pipeline name.

    An entry in ``versions`` replaces this setup entirely for that version. Quote
    version keys in YAML, e.g. ``"24.1"``. The entry applies to every pipeline
    type with this name; use ``versions`` to tell them apart.
    """

    versions: dict[str, PipelineSetup] = Field(default_factory=dict)


class EndToEndDefaults(_Model):
    """Repo-wide end-to-end settings."""

    timeout_minutes: PositiveInt = 720


class Setup(_Model):
    """Contents of ``setup.yml``."""

    bundle_globs: list[str] = Field(
        default_factory=lambda: ["pipelines/*/*"],
        description="Globs of bundle directories, relative to the repo root.",
    )

    @field_validator("bundle_globs")
    @classmethod
    def _relative_globs(cls, value: list[str]) -> list[str]:
        return [_repo_relative(glob) for glob in value]

    mirror_path: str | None = Field(
        default=None,
        description="Local checkout of pipeline-store-mirror, used to find "
        "extraction dependencies that aren't in this repo.",
    )
    e2e_defaults: EndToEndDefaults = Field(default_factory=EndToEndDefaults)
    pipelines: dict[str, PipelineEntry] = Field(default_factory=dict)

    def for_pipeline(self, name: str, version: str) -> PipelineSetup | None:
        """Return the setup for pipeline ``name`` at ``version``.

        A ``versions`` entry wins over the pipeline-level setup. Returns None if
        the pipeline has no entry.
        """
        entry = self.pipelines.get(name)
        if entry is None:
            return None
        if version in entry.versions:
            return entry.versions[version]
        return PipelineSetup(
            variables=entry.variables, reference=entry.reference, e2e=entry.e2e
        )

    def unmatched_entries(self, pipelines: set[tuple[str, str]]) -> list[str]:
        """Return entries that match none of the ``(name, version)`` pairs."""
        names = {name for name, _ in pipelines}
        unmatched = []
        for name, entry in self.pipelines.items():
            if name not in names:
                unmatched.append(name)
                continue
            unmatched.extend(
                f"{name} {version}"
                for version in entry.versions
                if (name, version) not in pipelines
            )
        return unmatched


# --- loading --------------------------------------------------------------


@dataclass
class ChecksConfig:
    """The policy and setup of a repo.

    ``*_path`` is None when the file doesn't exist and defaults are used.
    """

    policy: Policy = field(default_factory=Policy)
    setup: Setup = field(default_factory=Setup)
    policy_path: Path | None = None
    setup_path: Path | None = None


def load_config(config_dir: str | Path) -> ChecksConfig:
    """Load ``policy.yml`` and ``setup.yml`` from ``config_dir``.

    A missing or empty file gives that file's defaults. Raises ValueError (or
    its subclass ValidationError) if a file is invalid.
    """
    config_dir = Path(config_dir)
    policy_path = config_dir / POLICY_FILENAME
    setup_path = config_dir / SETUP_FILENAME
    return ChecksConfig(
        policy=Policy.model_validate(_read_yaml(policy_path)),
        setup=Setup.model_validate(_read_yaml(setup_path)),
        policy_path=policy_path if policy_path.is_file() else None,
        setup_path=setup_path if setup_path.is_file() else None,
    )


def _read_yaml(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as error:
        raise ValueError(f"{path} is not valid YAML: {error}") from None
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping, not {type(data).__name__}")
    return data
