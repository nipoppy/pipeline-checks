"""Tests for the Markdown report and the --markdown and --changed-since options."""

import json
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from nipoppy_pipeline_tools.cli import main
from nipoppy_pipeline_tools.findings import (
    Finding,
    PipelineReport,
    Report,
    Severity,
    Tier,
    TierResult,
    TierStatus,
)
from nipoppy_pipeline_tools.markdown import MAX_CHARS, render_markdown
from nipoppy_pipeline_tools.tiers import base, runner

BUNDLE = "pipelines/processing/tool-1.0.0"


def finding(check_id="static/nipoppy/config", message="bad", blocking=True, **fields):
    return Finding(
        check_id,
        message,
        severity=Severity.ERROR if blocking else Severity.WARNING,
        blocking=blocking,
        **fields,
    )


def make_report(bundles=None) -> Report:
    return Report(
        tool_version="1.2.3",
        nipoppy_version="4.5.6",
        tiers_requested=["static", "simulation"],
        git_commit="0123456789abcdef",
        git_dirty=False,
        pipelines=bundles or [],
    )


def make_bundle_report(path=BUNDLE, **tiers) -> PipelineReport:
    return PipelineReport(
        path=path,
        pipeline_type="processing",
        pipeline_name="tool",
        pipeline_version="1.0.0",
        files={},
        tiers=tiers,
    )


def tier_result(tier, status, findings=(), **fields) -> TierResult:
    return TierResult(tier=tier, status=status, findings=list(findings), **fields)


class TestRenderMarkdown:
    def test_provenance(self):
        report = make_report()
        report.git_dirty = True
        text = report.to_markdown()
        for expected in ("1.2.3", "4.5.6", "`0123456789`", "uncommitted changes"):
            assert expected in text
        assert "No pipelines were checked" in text

    def test_statuses_and_skip_reasons(self):
        bundle = make_bundle_report(
            static=tier_result(
                Tier.STATIC, TierStatus.FAILED, [finding(file="config.json")]
            ),
            simulation=tier_result(
                Tier.SIMULATION, TierStatus.SKIPPED, skipped_reason="no variables"
            ),
        )
        text = make_report([bundle]).to_markdown()
        assert f"| `{BUNDLE}` | **failed** (1) | skipped: no variables |" in text
        assert "checks failed" in text.splitlines()[0]

    def test_passed(self):
        bundle = make_bundle_report(static=tier_result(Tier.STATIC, TierStatus.PASSED))
        text = make_report([bundle]).to_markdown()
        assert "| passed |" in text
        assert "all checks passed" in text
        assert "### " not in text

    def test_blocking_findings_then_warnings(self):
        findings = [
            finding(message="broken", file="config.json"),
            finding("static/convention/x", "style", blocking=False),
            finding("static/convention/y", "old", blocking=False, exempted=True),
        ]
        bundle = make_bundle_report(
            static=tier_result(Tier.STATIC, TierStatus.FAILED, findings)
        )
        text = make_report([bundle]).to_markdown()
        blocking = text.index("### Failures")
        warnings = text.index("### Warnings")
        assert blocking < text.index("broken") < warnings < text.index("style")
        assert f"{BUNDLE}/config.json" in text
        assert "static/convention/y" not in text

    def test_message_is_one_line_and_escaped(self):
        bundle = make_bundle_report(
            static=tier_result(
                Tier.STATIC, TierStatus.FAILED, [finding(message="a\n<script>\nb")]
            )
        )
        text = make_report([bundle]).to_markdown()
        assert "a &lt;script&gt; b" in text

    def test_details_for_diff_and_steps(self):
        bundle = make_bundle_report(
            simulation=tier_result(
                Tier.SIMULATION,
                TierStatus.PASSED,
                extras={"command_diff": {"run": "+--flag\n~--x ```"}},
            ),
            **{
                "end-to-end": tier_result(
                    Tier.END_TO_END,
                    TierStatus.PASSED,
                    extras={
                        "dataset": "openneuro:ds1@1",
                        "steps": {"run": {"exit_code": 0, "runtime_seconds": 12.5}},
                        "untracked_outputs": ["out.txt"],
                    },
                )
            },
        )
        text = make_report([bundle]).to_markdown()
        assert text.count("<details>") == 2 == text.count("</details>")
        assert "+--flag" in text
        assert "````diff" in text  # fence longer than the backticks inside
        assert "| `run` | 0 | 12.5 | - |" in text
        assert "openneuro:ds1@1" in text and "out.txt" in text

    def test_truncation_keeps_head_and_stays_under_limit(self):
        findings = [finding(message="m" * 400, file=f"f{i}") for i in range(500)]
        bundles = [
            make_bundle_report(
                f"pipelines/processing/tool-{i}",
                static=tier_result(Tier.STATIC, TierStatus.FAILED, findings[:5]),
                simulation=tier_result(
                    Tier.SIMULATION,
                    TierStatus.PASSED,
                    extras={"command_diff": {"s": "+x" * 5000}},
                ),
            )
            for i in range(300)
        ]
        bundles[0].tiers["static"].findings = findings
        text = make_report(bundles).to_markdown()
        assert len(text) <= MAX_CHARS < 65_536
        assert "more pipelines are not shown" in text
        assert "more not shown" in text
        assert "### Failures" in text

    def test_small_limit_cuts_hard(self):
        bundle = make_bundle_report(
            static=tier_result(Tier.STATIC, TierStatus.FAILED, [finding()])
        )
        assert len(render_markdown(make_report([bundle]), max_chars=300)) <= 301


def git(repo: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@x.org",
            *args,
        ],
        check=True,
        capture_output=True,
    )


@pytest.fixture(autouse=True)
def no_checks(request, monkeypatch):
    """Run the CLI tests with an empty check registry; only the bundles matter."""
    if request.cls is not TestRenderMarkdown:
        monkeypatch.setattr(base, "REGISTRY", {})
        monkeypatch.setattr(runner, "load_tier", lambda tier: None)


@pytest.fixture
def repo(tmp_path) -> Path:
    """A git repo with two committed bundles."""
    root = tmp_path / "repo"
    for name in ("a", "b"):
        path = root / "pipelines" / "processing" / f"{name}-1.0.0"
        path.mkdir(parents=True)
        config = {"NAME": name, "VERSION": "1.0.0", "PIPELINE_TYPE": "processing"}
        (path / "config.json").write_text(json.dumps(config))
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "init")
    return root


def check(repo: Path, *args):
    return CliRunner().invoke(
        main, ["check", "--repo-root", str(repo), *map(str, args)]
    )


def reported_paths(path: Path) -> list[str]:
    return [b.path for b in Report.read_json(path).pipelines]


class TestCheckMarkdown:
    def test_writes_markdown(self, repo, tmp_path):
        out = tmp_path / "out.md"
        result = check(repo, "--markdown", out)
        assert result.exit_code == 0, result.output
        text = out.read_text()
        assert "pipelines/processing/a-1.0.0" in text
        assert "pipelines/processing/b-1.0.0" in text


class TestChangedSince:
    def test_only_changed_bundles(self, repo, tmp_path):
        (repo / "pipelines/processing/b-1.0.0/new.json").write_text("{}")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "change b")
        report = tmp_path / "r.json"
        result = check(repo, "--changed-since", "HEAD~1", "--report", report)
        assert result.exit_code == 0, result.output
        assert reported_paths(report) == ["pipelines/processing/b-1.0.0"]

    def test_uncommitted_changes_count(self, repo, tmp_path):
        (repo / "pipelines/processing/a-1.0.0/new.json").write_text("{}")
        git(repo, "add", ".")
        report = tmp_path / "r.json"
        assert check(repo, "--changed-since", "HEAD", "--report", report).exit_code == 0
        assert reported_paths(report) == ["pipelines/processing/a-1.0.0"]

    def test_config_change_checks_every_pipeline(self, repo, tmp_path):
        (repo / ".nipoppy-pipeline-tools").mkdir(exist_ok=True)
        (repo / ".nipoppy-pipeline-tools" / "setup.yml").write_text(
            "e2e_defaults: {}\n"
        )
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "change setup")
        report = tmp_path / "r.json"
        result = check(repo, "--changed-since", "HEAD~1", "--report", report)
        assert result.exit_code == 0, result.output
        assert "checking every selected pipeline" in result.output
        assert reported_paths(report) == [
            "pipelines/processing/a-1.0.0",
            "pipelines/processing/b-1.0.0",
        ]

    def test_no_changed_bundles_is_not_an_error(self, repo, tmp_path):
        (repo / "README.md").write_text("x")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "docs")
        report, markdown = tmp_path / "r.json", tmp_path / "r.md"
        result = check(
            repo,
            "--changed-since",
            "HEAD~1",
            "--report",
            report,
            "--markdown",
            markdown,
        )
        assert result.exit_code == 0, result.output
        assert "No pipelines changed" in result.output
        assert reported_paths(report) == []
        assert "No pipelines were checked" in markdown.read_text()

    @pytest.mark.parametrize("ref", ["no-such-ref", "--output=x"])
    def test_bad_ref_exits_2(self, repo, ref):
        assert check(repo, "--changed-since", ref).exit_code == 2

    def test_outside_git_repo_exits_2(self, tmp_path):
        path = tmp_path / "pipelines" / "processing" / "a-1.0.0"
        path.mkdir(parents=True)
        (path / "config.json").write_text("{}")
        assert check(tmp_path, "--changed-since", "HEAD").exit_code == 2
