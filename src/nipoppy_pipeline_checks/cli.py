"""Command-line interface: ``nipoppy-pipeline-check``.

Exit codes: 0 if nothing blocks, 1 if any finding blocks, 2 for usage, setup or
internal errors.
"""

from __future__ import annotations

import hashlib
import subprocess
from contextlib import ExitStack
from importlib.metadata import version as package_version
from pathlib import Path
from tempfile import TemporaryDirectory

import click
from nipoppy.exceptions import TerminatedByUserError
from nipoppy.workflows.pipeline_store.upload import PipelineUploadWorkflow

from nipoppy_pipeline_checks import __version__
from nipoppy_pipeline_checks.bundle import (
    Bundle,
    bundle_files,
    discover_bundles,
    relative_path,
    resolve_reference,
)
from nipoppy_pipeline_checks.checks import CheckContext, run_tier
from nipoppy_pipeline_checks.config import (
    CONFIG_DIRNAME,
    POLICY_FILENAME,
    SETUP_FILENAME,
    ChecksConfig,
    load_config,
)
from nipoppy_pipeline_checks.findings import TIER_ORDER, BundleReport, Report, Tier
from nipoppy_pipeline_checks.sync import (
    DEFAULT_MIRROR,
    Mirror,
    SyncError,
    sync_from_mirror,
)
from nipoppy_pipeline_checks.zenodo import ZenodoClient

EXIT_OK, EXIT_BLOCKING, EXIT_USAGE = 0, 1, 2
TIER_NAMES = ", ".join(t.value for t in TIER_ORDER)


class SetupError(click.ClickException):
    """A problem with the inputs that stops the run before any check."""

    exit_code = EXIT_USAGE


def _parse_tiers(ctx: click.Context, param: click.Parameter, value: str) -> list[Tier]:
    names = [t.strip() for t in value.split(",") if t.strip()]
    if not names:
        raise click.BadParameter("Give at least one tier.")
    try:
        tiers = {Tier(name) for name in names}
    except ValueError as error:
        raise click.BadParameter(f"{error}. Tiers: {TIER_NAMES}.") from None
    return [t for t in TIER_ORDER if t in tiers]


def _sha256(path: Path | None) -> str | None:
    if path is None:
        return None
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _git(repo_root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout.strip()


def _changed_files(repo_root: Path, ref: str) -> list[str]:
    """Return files changed since the merge base with ``ref``, relative to the root."""
    if ref.startswith("-"):
        raise SetupError(f"--changed-since: invalid ref {ref!r}.")
    if ref.startswith("-"):
        raise SetupError(f"--changed-since: invalid ref {ref!r}.")
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "diff", "--name-only", "-z", "--relative"]
            + ["--merge-base", ref, "--"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", "") or error
        raise SetupError(f"--changed-since {ref}: {str(detail).strip()}") from None
    return [name for name in result.stdout.split("\0") if name]


def _is_under(file: str, directory: str) -> bool:
    return file.startswith(directory.rstrip("/") + "/")


def _require_parent(path: Path | None, option: str) -> None:
    if path is not None and not path.parent.is_dir():
        raise SetupError(f"{option}: directory {path.parent} doesn't exist.")


def _publication_options(function):
    """Add the options that configure the publication tier."""
    for option in reversed(
        [
            click.option(
                "--zenodo-ids",
                "zenodo_ids_path",
                type=click.Path(dir_okay=False, path_type=Path),
                help="zenodo_ids.json for publication/latest-base. Default: "
                "<repo root>/zenodo_ids.json.",
            ),
            click.option(
                "--default-branch",
                default="main",
                show_default=True,
                help="Branch that publication/clean-tree requires HEAD to be on.",
            ),
            click.option(
                "--no-clean-tree-check",
                is_flag=True,
                help="Skip publication/clean-tree, e.g. in CI on a fresh checkout.",
            ),
        ]
    ):
        function = option(function)
    return function


def _load_report(path: Path | None) -> Report | None:
    if path is None:
        return None
    try:
        return Report.read_json(path)
    except (OSError, ValueError, KeyError) as error:
        raise SetupError(f"--validated-report {path}: {error}") from None


@click.group()
@click.version_option(__version__)
def main() -> None:
    """Validate Nipoppy pipeline config bundles and publish them."""


@main.command()
@click.argument("bundles", nargs=-1)
@click.option(
    "--tiers",
    default="static,simulation",
    show_default=True,
    callback=_parse_tiers,
    help=f"Comma-separated tiers to run. Tiers: {TIER_NAMES}.",
)
@click.option(
    "--repo-root",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=".",
    show_default=True,
    help="Repo root. Bundle globs are relative to it, and bundles must be inside it.",
)
@click.option(
    "--config-dir",
    type=click.Path(file_okay=False, path_type=Path),
    help=f"Directory with policy.yml and setup.yml. Default: <repo root>/"
    f"{CONFIG_DIRNAME}. Missing files mean default settings.",
)
@click.option(
    "--reference",
    help="Reference bundle directory for the command-line diff. Only valid with a "
    "single bundle. Default: the reference in setup.yml, then the previous version.",
)
@click.option(
    "--work-dir",
    type=click.Path(file_okay=False, path_type=Path),
    help="Directory for temporary studies and logs. Default: a temporary directory "
    "that is deleted afterwards.",
)
@click.option(
    "--report",
    "report_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write the JSON report to this path.",
)
@click.option(
    "--markdown",
    "markdown_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write a Markdown summary to this path.",
)
@click.option(
    "--changed-since",
    metavar="REF",
    help="Only check bundles with files changed since git ref REF (compared from "
    "the merge base, including uncommitted changes). No changed bundles is not "
    "an error.",
)
@click.option(
    "--validated-report",
    type=click.Path(dir_okay=False, exists=True, path_type=Path),
    help="Report of the validation being published, read by the publication tier.",
)
@_publication_options
def check(
    bundles: tuple[str, ...],
    tiers: list[Tier],
    repo_root: Path,
    config_dir: Path | None,
    reference: str | None,
    work_dir: Path | None,
    report_path: Path | None,
    markdown_path: Path | None,
    changed_since: str | None,
    validated_report: Path | None,
    zenodo_ids_path: Path | None,
    default_branch: str,
    no_clean_tree_check: bool,
) -> None:
    """Run validation tiers on BUNDLES and write a report.

    BUNDLES are bundle directories inside the repo root. Default: every bundle
    matched by bundle_globs in setup.yml.
    """
    _require_parent(report_path, "--report")
    _require_parent(markdown_path, "--markdown")
    if config_dir is not None and not config_dir.is_dir():
        raise SetupError(f"Config directory not found: {config_dir}")
    config_dir = config_dir or repo_root / CONFIG_DIRNAME
    try:
        config = load_config(config_dir)
        all_bundles = discover_bundles(repo_root, config.setup.bundle_globs)
        if any(b.startswith("zenodo:") for b in bundles):
            raise SetupError("zenodo:<id> bundles aren't supported yet.")
        selected = [Bundle.from_dir(b) for b in bundles] if bundles else all_bundles
        bundle_paths = {b.path: relative_path(b.path, repo_root) for b in selected}
    except (ValueError, FileNotFoundError) as error:
        raise SetupError(str(error)) from None
    if not selected:
        raise SetupError(
            f"No bundles found under {repo_root} for {config.setup.bundle_globs}."
        )
    if reference and len(selected) != 1:
        raise SetupError("--reference needs exactly one bundle.")
    if changed_since:
        changed = _changed_files(repo_root, changed_since)
        selected = [
            b
            for b in selected
            if any(_is_under(f, bundle_paths[b.path]) for f in changed)
        ]
        if not selected:
            click.echo(f"No bundles changed since {changed_since}; nothing to check.")
    publication = _publication_context(
        _load_report(validated_report),
        zenodo_ids_path,
        default_branch,
        no_clean_tree_check,
    )

    try:
        with ExitStack() as stack:
            if work_dir is None:
                work_dir = Path(stack.enter_context(TemporaryDirectory()))
            report = _run(
                config,
                config_dir,
                tiers,
                repo_root,
                all_bundles,
                selected,
                bundle_paths,
                reference,
                work_dir,
                publication,
            )
    except click.ClickException:
        raise
    except Exception as error:
        raise SetupError(f"Internal error: {error!r}") from error

    if report_path:
        report.write_json(report_path)
    if markdown_path:
        markdown_path.write_text(report.to_markdown())
    raise SystemExit(EXIT_BLOCKING if report.blocking else EXIT_OK)


def _run(
    config: ChecksConfig,
    config_dir: Path,
    tiers: list[Tier],
    repo_root: Path,
    all_bundles: list[Bundle],
    selected: list[Bundle],
    bundle_paths: dict[Path, str],
    reference: str | None,
    work_dir: Path,
    publication: dict | None = None,
) -> Report:
    """Run ``tiers`` on the ``selected`` bundles and return the report.

    ``publication`` holds the publication tier's ``CheckContext`` fields.
    """
    warnings = [
        f"No {path}; default settings were used."
        for path, loaded in (
            (config_dir / POLICY_FILENAME, config.policy_path),
            (config_dir / SETUP_FILENAME, config.setup_path),
        )
        if loaded is None
    ]
    warnings.extend(
        f"Setup entry matches no bundle: {entry}"
        for entry in config.setup.unmatched_entries(
            {(b.pipeline_name, b.pipeline_version) for b in all_bundles}
        )
    )
    status = _git(repo_root, "status", "--porcelain")
    report = Report(
        tool_version=__version__,
        nipoppy_version=package_version("nipoppy"),
        tiers_requested=[t.value for t in tiers],
        git_commit=_git(repo_root, "rev-parse", "HEAD") or None,
        git_dirty=None if status is None else bool(status),
        policy_sha256=_sha256(config.policy_path),
        setup_sha256=_sha256(config.setup_path),
        warnings=warnings,
    )
    for index, bundle in enumerate(selected):
        settings = config.setup.for_pipeline(
            bundle.pipeline_name, bundle.pipeline_version
        )
        try:
            reference_bundle = resolve_reference(
                bundle,
                repo_root,
                all_bundles,
                cli_reference=reference,
                config_reference=settings.reference if settings else None,
            )
        except (NotImplementedError, FileNotFoundError) as error:
            raise SetupError(f"Reference for {bundle.path}: {error}") from None
        bundle_work_dir = work_dir / f"{index:03d}"
        bundle_work_dir.mkdir(parents=True, exist_ok=True)
        ctx = CheckContext(
            repo_root=repo_root,
            config=config,
            bundles=all_bundles,
            reference=reference_bundle,
            mirror_root=(
                repo_root / config.setup.mirror_path
                if config.setup.mirror_path
                else None
            ),
            work_dir=bundle_work_dir,
            **(publication or {}),
        )
        try:
            files = bundle_files(bundle.path)
        except ValueError:
            files = None  # nipoppy/bundle-layout reports the subdirectory
        bundle_report = BundleReport(
            path=bundle_paths[bundle.path],
            pipeline_type=bundle.pipeline_type.value if bundle.pipeline_type else "",
            pipeline_name=bundle.pipeline_name,
            pipeline_version=bundle.pipeline_version,
            files=files,
        )
        for tier in tiers:
            run_tier(tier, bundle, ctx)
        # Includes tiers run as preconditions, e.g. static before end-to-end.
        bundle_report.tiers = {
            tier.value: ctx.prior_results[tier]
            for tier in TIER_ORDER
            if tier in ctx.prior_results
        }
        report.bundles.append(bundle_report)
    return report


def _publication_context(
    validated_report: Report | None,
    zenodo_ids_path: Path | None,
    default_branch: str,
    no_clean_tree_check: bool,
) -> dict:
    return {
        "validated_report": validated_report,
        "zenodo_ids_path": zenodo_ids_path,
        "default_branch": default_branch,
        "require_clean_tree": not no_clean_tree_check,
    }


def _add_end_to_end(report: Report, end_to_end: Report) -> None:
    """Copy the end-to-end result of ``end_to_end`` into ``report``.

    Raises SetupError if the report has no end-to-end result for the bundle or
    was made on different files.
    """
    entry = report.bundles[0]
    for other in end_to_end.bundles:
        if other.path != entry.path:
            continue
        result = other.tiers.get(Tier.END_TO_END.value)
        if result is None:
            break
        if other.files != entry.files:
            raise SetupError(
                f"The end-to-end report was made on different files of {entry.path}."
            )
        entry.tiers[Tier.END_TO_END.value] = result
        return
    raise SetupError(
        f"The end-to-end report has no end-to-end result for {entry.path}."
    )


def _blocking_lines(report: Report) -> list[str]:
    return [
        f"  {bundle.path}: {finding.check_id}: {finding.message}"
        for bundle in report.bundles
        for result in bundle.tiers.values()
        for finding in result.findings
        if finding.blocking
    ]


@main.command()
@click.argument("bundle", type=click.Path(file_okay=False, path_type=Path))
@click.option(
    "--password-file",
    type=click.Path(dir_okay=False, exists=True, path_type=Path),
    required=True,
    help="File with your Zenodo token.",
)
@click.option("--zenodo-id", help="Concept or record id to publish a new version of.")
@click.option("--community", is_flag=True, help="Request Nipoppy community inclusion.")
@click.option(
    "--repo-root",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=".",
    show_default=True,
    help="Repo root. BUNDLE must be inside it.",
)
@click.option(
    "--config-dir",
    type=click.Path(file_okay=False, path_type=Path),
    help=f"Directory with policy.yml and setup.yml. Default: <repo root>/"
    f"{CONFIG_DIRNAME}.",
)
@click.option(
    "--work-dir",
    type=click.Path(file_okay=False, path_type=Path),
    help="Directory for temporary studies and logs. Default: a temporary directory.",
)
@click.option(
    "--report",
    "report_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write the JSON report (validation and publication tiers) to this path.",
)
@click.option(
    "--end-to-end-report",
    type=click.Path(dir_okay=False, exists=True, path_type=Path),
    help="Report with the end-to-end result for BUNDLE. Needed when policy.yml "
    "requires end-to-end; its file checksums must match the bundle.",
)
@click.option("--yes", is_flag=True, help="Don't ask for confirmation before upload.")
@_publication_options
def publish(
    bundle: Path,
    password_file: Path,
    zenodo_id: str | None,
    community: bool,
    repo_root: Path,
    config_dir: Path | None,
    work_dir: Path | None,
    report_path: Path | None,
    end_to_end_report: Path | None,
    yes: bool,
    zenodo_ids_path: Path | None,
    default_branch: str,
    no_clean_tree_check: bool,
) -> None:
    """Check BUNDLE, then upload it with nipoppy pipeline upload and your token.

    Runs the static and simulation tiers, then the publication tier on their
    report. Nothing is uploaded if a finding blocks. The upload is permanent.
    """
    _require_parent(report_path, "--report")
    if config_dir is not None and not config_dir.is_dir():
        raise SetupError(f"Config directory not found: {config_dir}")
    config_dir = config_dir or repo_root / CONFIG_DIRNAME
    e2e_report = _load_report(end_to_end_report)
    try:
        config = load_config(config_dir)
        all_bundles = discover_bundles(repo_root, config.setup.bundle_globs)
        selected = Bundle.from_dir(bundle)
        bundle_paths = {selected.path: relative_path(selected.path, repo_root)}
    except (ValueError, FileNotFoundError) as error:
        raise SetupError(str(error)) from None

    try:
        with ExitStack() as stack:
            if work_dir is None:
                work_dir = Path(stack.enter_context(TemporaryDirectory()))

            def run(tiers, subdir, publication=None):
                return _run(
                    config,
                    config_dir,
                    tiers,
                    repo_root,
                    all_bundles,
                    [selected],
                    bundle_paths,
                    None,
                    work_dir / subdir,
                    publication,
                )

            validation = run([Tier.STATIC, Tier.SIMULATION], "validation")
            if e2e_report is not None:
                _add_end_to_end(validation, e2e_report)
            publication = run(
                [Tier.PUBLICATION],
                "publication",
                _publication_context(
                    validation, zenodo_ids_path, default_branch, no_clean_tree_check
                ),
            )
    except click.ClickException:
        raise
    except Exception as error:
        raise SetupError(f"Internal error: {error!r}") from error

    report = validation
    report.tiers_requested = [t.value for t in (Tier.STATIC, Tier.SIMULATION)] + [
        Tier.PUBLICATION.value
    ]
    for entry, published in zip(report.bundles, publication.bundles, strict=True):
        entry.tiers.update(published.tiers)
    if report_path:
        report.write_json(report_path)
    if report.blocking:
        click.echo("Not publishing; these findings block:", err=True)
        click.echo("\n".join(_blocking_lines(report)), err=True)
        raise SystemExit(EXIT_BLOCKING)

    entry = report.bundles[0]
    click.echo(
        f"All checks passed for {entry.path} "
        f"({entry.pipeline_name} {entry.pipeline_version})."
    )
    if zenodo_id:
        click.echo(
            f"It will be uploaded as a new version of Zenodo record {zenodo_id}."
        )
    else:
        click.echo("It will be uploaded as a new Zenodo record.")
    click.echo("The upload is permanent and publishes immediately.")
    if not yes and not click.confirm("Upload now?"):
        raise click.Abort()

    workflow = PipelineUploadWorkflow(
        dpath_pipeline=selected.path,
        zenodo_api=ZenodoClient(password_file=password_file),
        record_id=zenodo_id,
        assume_yes=True,
        community=community,
    )
    try:
        workflow.run()
    except TerminatedByUserError as error:
        raise click.Abort() from error
    except Exception as error:
        raise SetupError(f"Upload failed: {error}") from error
    click.echo(f"Record id: {workflow.record_id}")


@main.command("sync-from-mirror")
@click.option(
    "--repo-root",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=".",
    show_default=True,
    help="Repo root. Bundle globs and --zenodo-ids are relative to it.",
)
@click.option(
    "--mirror",
    default=DEFAULT_MIRROR,
    show_default=True,
    help="Local checkout of pipeline-store-mirror, or base URL of its raw files.",
)
@click.option(
    "--zenodo-ids",
    type=click.Path(dir_okay=False, path_type=Path),
    default="zenodo_ids.json",
    show_default=True,
    help="zenodo_ids.json, relative to the repo root.",
)
@click.option(
    "--dry-run", is_flag=True, help="Report what would change; write nothing."
)
@click.option(
    "--summary",
    "summary_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write a Markdown summary (for a PR body) to this path.",
)
def sync_from_mirror_command(
    repo_root: Path,
    mirror: str,
    zenodo_ids: Path,
    dry_run: bool,
    summary_path: Path | None,
) -> None:
    """Update bundles and zenodo_ids.json from the mirror, without calling Zenodo.

    Exits 0 after printing a summary; non-zero only for errors.
    """
    _require_parent(summary_path, "--summary")
    try:
        config = load_config(repo_root / CONFIG_DIRNAME)
        result = sync_from_mirror(
            repo_root,
            Mirror(mirror),
            repo_root / zenodo_ids,
            config.setup.bundle_globs,
            dry_run=dry_run,
        )
    except (SyncError, ValueError) as error:
        raise SetupError(str(error)) from None
    summary = result.to_markdown(dry_run)
    click.echo(summary)
    if summary_path:
        summary_path.write_text(summary)
