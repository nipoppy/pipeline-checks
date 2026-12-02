"""Tests for running Nipoppy's CLI."""

import subprocess
from pathlib import Path

import pytest

from nipoppy_pipeline_tools import nipoppy_cli


class Commands(list):
    """Command lines run, answered with ``result``."""

    result = subprocess.CompletedProcess([], 0, stdout="", stderr="")


@pytest.fixture
def commands(monkeypatch) -> Commands:
    ran = Commands()

    def run(args, **kwargs):
        ran.append(args)
        return ran.result

    monkeypatch.setattr(nipoppy_cli.subprocess, "run", run)
    return ran


class TestUploadPipeline:
    def test_new_record(self, commands):
        ok = nipoppy_cli.upload_pipeline(Path("pipe"), Path("token"))
        assert ok
        ([_, *args],) = commands
        assert args == [
            "pipeline",
            "upload",
            "--password-file",
            "token",
            "--yes",
            "pipe",
        ]

    def test_new_version_in_community(self, commands):
        nipoppy_cli.upload_pipeline(
            Path("pipe"), Path("token"), zenodo_id="7", community=True
        )
        ([_, *args],) = commands
        assert args[-4:] == ["--zenodo-id", "7", "--community", "pipe"]

    def test_failure(self, commands):
        commands.result = subprocess.CompletedProcess([], 1)
        assert not nipoppy_cli.upload_pipeline(Path("pipe"), Path("token"))


class TestRunNipoppy:
    def test_error_names_subcommand_and_last_line(self, commands):
        commands.result = subprocess.CompletedProcess(
            [], 3, stdout="starting\n", stderr="ERROR bad source\n\n"
        )
        with pytest.raises(nipoppy_cli.NipoppyCLIError) as error:
            nipoppy_cli.run_nipoppy("pipeline", "install", "--study", "s", "src")
        assert str(error.value) == (
            "nipoppy pipeline install exited with 3: ERROR bad source"
        )

    def test_error_text_taken_out_of_its_box(self, commands):
        stderr = "╭─ Error ──────╮\n│ No such option '--study'. │\n╰──────────────╯\n"
        commands.result = subprocess.CompletedProcess([], 2, stdout="", stderr=stderr)
        with pytest.raises(nipoppy_cli.NipoppyCLIError) as error:
            nipoppy_cli.run_nipoppy("init", "--study", "s")
        assert str(error.value) == (
            "nipoppy init exited with 2: No such option '--study'."
        )


class TestStudyCommands:
    def test_init_pins_container_store_and_layout(self, commands, tmp_path):
        study_root = tmp_path / "study"
        store = tmp_path / "study-containers"
        store.mkdir()
        (store / "old.sif").touch()
        nipoppy_cli.init_study(study_root, "--bids-source", "bids")
        ([_, *args],) = commands
        assert args[args.index("--container-store") + 1] == str(store)
        assert args[args.index("--layout") + 1] == str(nipoppy_cli.FPATH_DEFAULT_LAYOUT)
        assert args[-2:] == ["--bids-source", "bids"]
        assert list(store.iterdir()) == []

    def test_install_pins_layout(self, commands):
        nipoppy_cli.install_pipeline(Path("study"), Path("bundle"))
        ([_, *args],) = commands
        assert "--layout" in args
        assert args[-1] == "bundle"
