"""Run Nipoppy's command-line interface in a subprocess."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from nipoppy.utils.utils import FPATH_DEFAULT_LAYOUT

# Keeps Nipoppy's console output on one line per message and free of colour
# codes, so messages can be read back from it.
CONSOLE_ENV = {"COLUMNS": "10000", "NO_COLOR": "1"}
BOX_CHARACTERS = " \t│─╭╮╰╯"

# Given explicitly so that NIPOPPY_LAYOUT, from the environment or a .env file,
# doesn't change where Nipoppy puts the study's files.
LAYOUT_ARGS = ("--layout", str(FPATH_DEFAULT_LAYOUT))


class NipoppyCLIError(Exception):
    """A Nipoppy command exited with an error."""


def executable(name: str) -> str:
    """Return the path of command ``name`` next to the Python interpreter, if any.

    Otherwise returns ``name``, to be found on PATH. The interpreter's directory
    comes first so that ``nipoppy`` and ``bosh`` are the installed versions.
    """
    candidate = Path(sys.executable).parent / name
    return str(candidate) if candidate.exists() else name


def nipoppy_env() -> dict[str, str]:
    """Return the environment for Nipoppy commands."""
    return {**os.environ, **CONSOLE_ENV}


def run_nipoppy(*args: str) -> None:
    """Run ``nipoppy`` with ``args``.

    Raises NipoppyCLIError with the subcommand (the arguments before the first
    option) and the last line of its output if it fails.
    """
    process = subprocess.run(
        [executable("nipoppy"), *args],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env=nipoppy_env(),
    )
    if process.returncode != 0:
        # Nipoppy prints errors in boxes; keep the text inside them.
        lines = [
            text
            for line in (process.stdout + process.stderr).splitlines()
            if (text := line.strip(BOX_CHARACTERS))
        ]
        command = []
        for arg in args:
            if arg.startswith("-"):
                break
            command.append(arg)
        detail = lines[-1] if lines else "no output"
        raise NipoppyCLIError(
            f"nipoppy {' '.join(command)} exited with {process.returncode}: {detail}"
        )


def container_store(study_root: Path) -> Path:
    """Return the folder that ``init_study`` links ``study_root``'s containers to."""
    return study_root.with_name(f"{study_root.name}-containers")


def init_study(study_root: Path, *args: str) -> None:
    """Create a study at ``study_root`` with Nipoppy's default config and layout.

    Its ``containers`` folder links to the empty folder ``<study_root>-containers``,
    which is created anew. ``args`` are added to ``nipoppy init``.
    """
    # An explicit store overrides NIPOPPY_CONTAINER_STORE, which would link the
    # study to a shared folder of images.
    store = container_store(study_root)
    if store.is_symlink() or store.is_file():
        store.unlink()
    elif store.exists():
        shutil.rmtree(store)
    store.mkdir(parents=True)
    run_nipoppy(
        "init",
        "--study",
        str(study_root),
        "--default-config",
        "--container-store",
        str(store),
        *LAYOUT_ARGS,
        *args,
    )


def install_pipeline(study_root: Path, source: Path) -> None:
    """Install the bundle at ``source`` in the study, without its container."""
    run_nipoppy(
        "pipeline",
        "install",
        "--study",
        str(study_root),
        "--skip-container",
        *LAYOUT_ARGS,
        str(source),
    )


def upload_pipeline(
    pipeline_dir: Path,
    password_file: Path,
    zenodo_id: str | None = None,
    community: bool = False,
) -> bool:
    """Upload ``pipeline_dir`` to Zenodo with ``nipoppy pipeline upload --yes``.

    Nipoppy's output goes to the terminal. Returns whether the upload succeeded.
    """
    args = ["pipeline", "upload", "--password-file", str(password_file), "--yes"]
    if zenodo_id is not None:
        args += ["--zenodo-id", zenodo_id]
    if community:
        args.append("--community")
    args.append(str(pipeline_dir))
    process = subprocess.run(
        [executable("nipoppy"), *args], stdin=subprocess.DEVNULL, check=False
    )
    return process.returncode == 0
