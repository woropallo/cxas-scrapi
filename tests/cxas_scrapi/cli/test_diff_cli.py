# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Offline CLI tests for `cxas diff` (`cxas_scrapi.cli.diff_cli`)."""

from __future__ import annotations

import datetime
import io
import json
import re
import shutil
import subprocess
import sys
import types
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from cxas_scrapi.cli import main as main_cli
from cxas_scrapi.cli.main import get_parser
from cxas_scrapi.cli.utils import LazyCallable

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _write_files(root: Path, files: dict[str, str | bytes]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    return root


def _make_zip_bytes(entries: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _make_app_pair(
    tmp_path: Path,
    *,
    with_drift: bool = True,
) -> tuple[Path, Path]:
    """Create synthetic local and remote app directories for CLI testing."""
    base_files: dict[str, str | bytes] = {
        "app.json": json.dumps(
            {
                "displayName": "SupportBot",
                "rootAgent": "root_agent",
                "variableDeclarations": [
                    {
                        "name": "tier",
                        "schema": {"type": "STRING", "default": "standard"},
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        "global_instruction.txt": "Be helpful and concise.\n",
        "agents/root_agent/root_agent.json": json.dumps(
            {
                "displayName": "root_agent",
                "instruction": "agents/root_agent/instruction.txt",
            },
            indent=2,
        )
        + "\n",
        "agents/root_agent/instruction.txt": "Greet the user.\n",
        "tools/lookup/lookup.json": json.dumps(
            {
                "displayName": "lookup",
                "pythonFunction": {
                    "name": "lookup",
                    "pythonCode": "tools/lookup/python_function/python_code.py",
                },
            },
            indent=2,
        )
        + "\n",
        "tools/lookup/python_function/python_code.py": (
            "TIMEOUT = 10\n\n"
            "def lookup(order_id: str) -> dict:\n"
            "    return {'id': order_id, 'status': 'open'}\n"
        ),
    }

    remote_files = dict(base_files)
    local_files = dict(base_files)

    if with_drift:
        remote_files["guardrails/legacy/legacy.json"] = (
            '{"displayName": "legacy"}\n'
        )
        local_files["tools/extra/extra.json"] = '{"displayName": "extra"}\n'
        local_files["tools/lookup/python_function/python_code.py"] = (
            "TIMEOUT = 25\n\n"
            "def lookup(order_id: str) -> dict:\n"
            "    return {'id': order_id, 'status': 'closed'}\n\n"
            "def format_reply(status: str) -> str:\n"
            "    return f'Status: {status}'\n"
        )

    local_dir = _write_files(tmp_path / "local" / "SupportBot", local_files)
    remote_dir = _write_files(tmp_path / "remote" / "SupportBot", remote_files)
    return local_dir, remote_dir


def _run_diff_cli(
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, str, str]:
    """Invoke the `diff` subcommand via main.get_parser() and capture outputs."""
    parser = get_parser()
    args = parser.parse_args(["diff", *argv])
    exit_code = 0
    try:
        args.func(args)
    except SystemExit as exc:
        exit_code = exc.code if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return exit_code, captured.out, captured.err


# ---------------------------------------------------------------------------
# 1. Parser Registration & All 22 Flags
# ---------------------------------------------------------------------------


def test_parser_registers_all_diff_flags_and_defaults() -> None:
    """get_parser() registers `diff` with all 22 options + positional app_dir."""
    parser = get_parser()

    # Defaults
    defaults = parser.parse_args(["diff"])
    assert defaults.command == "diff"
    assert defaults.app_dir is None
    assert defaults.to is None
    assert defaults.project_id is None
    assert defaults.location is None
    assert defaults.version_id is None
    assert defaults.ref is None
    assert defaults.env_file is None
    assert defaults.stage_cmd is None
    assert defaults.remote_dir is None
    assert defaults.verbose is False
    assert defaults.format == "text"
    assert defaults.web is False
    assert defaults.output is None
    assert defaults.raw is False
    assert defaults.evals == "auto"
    assert defaults.exclude == []
    assert defaults.changelog is False
    assert defaults.full_new_files is False
    assert defaults.context == 3
    assert defaults.no_fail_on_drift is False
    assert defaults.keep_temp is False
    assert defaults.no_color is False

    # Every option populated
    parsed = parser.parse_args(
        [
            "diff",
            "my_app",
            "--app-dir",
            "override_dir",
            "--to",
            "SupportBot",
            "--project-id",
            "proj-1",
            "--location",
            "us",
            "--version-id",
            "v1",
            "--ref",
            "main",
            "--env-file",
            "env.json",
            "--stage-cmd",
            "echo {app_dir}",
            "--remote-dir",
            "/tmp/remote",
            "-v",
            "--format",
            "markdown",
            "--web",
            "--output",
            "report.html",
            "--raw",
            "--evals",
            "include",
            "--exclude",
            "*.md",
            "--exclude",
            "examples/",
            "--changelog",
            "--full-new-files",
            "-U",
            "5",
            "--no-fail-on-drift",
            "--keep-temp",
            "--no-color",
        ]
    )
    assert parsed.app_dir == "my_app"
    assert getattr(parsed, "app_dir_flag", None) == "override_dir"
    assert parsed.to == "SupportBot"
    assert parsed.project_id == "proj-1"
    assert parsed.location == "us"
    assert parsed.version_id == "v1"
    assert parsed.ref == "main"
    assert parsed.env_file == "env.json"
    assert parsed.stage_cmd == "echo {app_dir}"
    assert parsed.remote_dir == "/tmp/remote"
    assert parsed.verbose is True
    assert parsed.format == "markdown"
    assert parsed.web is True
    assert parsed.output == "report.html"
    assert parsed.raw is True
    assert parsed.evals == "include"
    assert parsed.exclude == ["*.md", "examples/"]
    assert parsed.changelog is True
    assert parsed.full_new_files is True
    assert parsed.context == 5
    assert parsed.no_fail_on_drift is True
    assert parsed.keep_temp is True
    assert parsed.no_color is True


def test_diff_help_documents_exit_codes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`cxas diff --help` exits 0 and documents exit codes 0, 1, and 2."""
    parser = get_parser()
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["diff", "--help"])
    assert exc_info.value.code == 0
    help_text = capsys.readouterr().out
    assert "--remote-dir" in help_text
    assert "--no-fail-on-drift" in help_text
    assert "0" in help_text
    assert "1" in help_text
    assert "2" in help_text


# ---------------------------------------------------------------------------
# 2. Lazy Loading Verification
# ---------------------------------------------------------------------------


def test_lazy_loading_in_main_and_diff_cli() -> None:
    """diff_cli registration avoids importing heavy diff/CES/rich/jinja2 modules."""
    assert isinstance(main_cli.app_diff, LazyCallable)

    probe = (
        "import argparse, sys\n"
        "from cxas_scrapi.cli.diff_cli import register\n"
        "p = argparse.ArgumentParser()\n"
        "register(p.add_subparsers(), handler=lambda a: None)\n"
        "heavy = [\n"
        "    m for m in ('rich', 'jinja2', 'google.cloud.ces_v1beta',\n"
        "                'cxas_scrapi.core.diff')\n"
        "    if m in sys.modules\n"
        "]\n"
        "assert not heavy, f'Eagerly imported heavy modules: {heavy}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


# ---------------------------------------------------------------------------
# 3. Formatters: text, text -v, markdown, json, --web, --output
# ---------------------------------------------------------------------------


def test_text_concise_verbose_full_new_files_no_color_and_keep_temp(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Text mode renders concise summary, -v unified diff, --no-color, --keep-temp."""
    local_dir, remote_dir = _make_app_pair(tmp_path, with_drift=True)

    # Default concise text output -> exit 1
    code, out, _ = _run_diff_cli(
        [str(local_dir), "--remote-dir", str(remote_dir), "--no-color"],
        capsys,
    )
    assert code == 1
    assert not ANSI_RE.search(out)
    assert "app.json" in out
    assert "tools/lookup/python_function/python_code.py" in out
    assert "lookup()" in out
    assert "format_reply()" in out
    assert "TIMEOUT" in out
    assert "tools/extra/extra.json" in out
    assert "guardrails/legacy/legacy.json" in out
    assert "-v" in out or "--verbose" in out
    # Concise output does not dump full unified hunks
    assert "@@" not in out

    # Verbose + --full-new-files + -U 1 + --no-fail-on-drift -> exit 0
    err_v = ""
    try:
        code_v, out_v, err_v = _run_diff_cli(
            [
                str(local_dir),
                "--remote-dir",
                str(remote_dir),
                "-v",
                "--full-new-files",
                "-U",
                "1",
                "--no-fail-on-drift",
                "--keep-temp",
                "--no-color",
            ],
            capsys,
        )
        assert code_v == 0
        assert "--- remote/tools/lookup/python_function/python_code.py" in out_v
        assert "+++ local/tools/lookup/python_function/python_code.py" in out_v
        assert "+++ local/tools/extra/extra.json" in out_v
        assert "--- remote/guardrails/legacy/legacy.json" in out_v
        # --keep-temp notice goes to stderr
        assert err_v.strip() != ""
    finally:
        for kept_path_str in re.findall(r"(/[^\s]+cxas_diff_[^\s/]+)", err_v):
            kept_path = Path(kept_path_str)
            if kept_path.exists():
                shutil.rmtree(kept_path)


def test_markdown_and_json_formatters_and_output_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Markdown and JSON formatters produce clean, parseable output and --output works."""
    local_dir, remote_dir = _make_app_pair(tmp_path, with_drift=True)

    # Markdown formatter
    code_md, out_md, _ = _run_diff_cli(
        [
            str(local_dir),
            "--remote-dir",
            str(remote_dir),
            "--format",
            "markdown",
            "--full-new-files",
        ],
        capsys,
    )
    assert code_md == 1
    assert "## CXAS App Diff" in out_md
    assert "DRIFT DETECTED" in out_md
    assert "<details>" in out_md
    assert "```diff" in out_md
    assert "tools/lookup/python_function/python_code.py" in out_md

    # JSON formatter (concise vs verbose)
    code_j, out_j, _ = _run_diff_cli(
        [
            str(local_dir),
            "--remote-dir",
            str(remote_dir),
            "--format",
            "json",
        ],
        capsys,
    )
    assert code_j == 1
    payload = json.loads(out_j)
    assert payload["has_drift"] is True
    assert payload["summary"]["modified"] == 1
    assert payload["summary"]["only_in_local"] == 1
    assert payload["summary"]["only_in_remote"] == 1
    assert "diff" not in payload["modified"][0]

    code_jv, out_jv, _ = _run_diff_cli(
        [
            str(local_dir),
            "--remote-dir",
            str(remote_dir),
            "--format",
            "json",
            "-v",
        ],
        capsys,
    )
    assert code_jv == 1
    payload_v = json.loads(out_jv)
    assert "diff" in payload_v["modified"][0]

    # --output (without --web) writes file and sends confirmation to stderr
    out_file = tmp_path / "reports" / "diff.json"
    code_out, stdout_out, stderr_out = _run_diff_cli(
        [
            str(local_dir),
            "--remote-dir",
            str(remote_dir),
            "--format",
            "json",
            "--output",
            str(out_file),
        ],
        capsys,
    )
    assert code_out == 1
    assert out_file.is_file()
    assert json.loads(out_file.read_text(encoding="utf-8"))["has_drift"] is True
    assert str(out_file) in stderr_out
    assert stdout_out == ""
    assert "{" not in stderr_out


def test_web_html_report_drift_no_drift_xss_and_json_stdout_cleanliness(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--web produces self-contained HTML for drift/no-drift, escapes XSS, keeps JSON stdout clean."""
    monkeypatch.setenv("CI", "true")

    # 1. Drift case with XSS payload in modified file + only_in_local + only_in_remote
    local_dir, remote_dir = _make_app_pair(tmp_path / "xss", with_drift=True)
    xss_payload = '<script>alert("xss")</script>'
    (local_dir / "global_instruction.txt").write_text(
        f"Rule: {xss_payload}\n", encoding="utf-8"
    )

    html_drift = tmp_path / "out" / "drift.html"
    code, out, err = _run_diff_cli(
        [
            str(local_dir),
            "--remote-dir",
            str(remote_dir),
            "--web",
            "--format",
            "json",
            "--output",
            str(html_drift),
        ],
        capsys,
    )
    assert code == 1
    # Stdout MUST be pure valid JSON (HTML path / file:// goes ONLY to stderr!)
    parsed_stdout = json.loads(out)
    assert parsed_stdout["has_drift"] is True
    assert "file://" in err or str(html_drift) in err

    html_text = html_drift.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in html_text or "<html" in html_text
    assert "tools/extra/extra.json" in html_text
    assert "guardrails/legacy/legacy.json" in html_text
    assert "tools/lookup/python_function/python_code.py" in html_text
    # Raw <script> alert must be escaped, never injected verbatim
    assert xss_payload not in html_text
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in html_text

    # 2. NO DRIFT case -> still writes valid self-contained HTML and exits 0
    clean_local, clean_remote = _make_app_pair(
        tmp_path / "clean", with_drift=False
    )
    html_clean = tmp_path / "out" / "clean.html"
    code_c, _, _ = _run_diff_cli(
        [
            str(clean_local),
            "--remote-dir",
            str(clean_remote),
            "--web",
            "--output",
            str(html_clean),
        ],
        capsys,
    )
    assert code_c == 0
    clean_html = html_clean.read_text(encoding="utf-8")
    assert "<html" in clean_html
    assert "no drift" in clean_html.lower()


# ---------------------------------------------------------------------------
# 4. Rich [...] Markup Safety
# ---------------------------------------------------------------------------


def test_rich_markup_safety_with_brackets_in_diffs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Bracketed syntax like [0], ['foo'], [/], [bold red] never raises MarkupError."""
    local_dir, remote_dir = _make_app_pair(tmp_path, with_drift=False)
    (local_dir / "tools/lookup/python_function/python_code.py").write_text(
        'ITEMS = ["foo", "[0]", "[/]", "[bold red]unclosed"]\n'
        "def lookup(order_id: str) -> str:\n"
        '    return ITEMS[0] + "[/bold]"\n',
        encoding="utf-8",
    )

    code, out, err = _run_diff_cli(
        [
            str(local_dir),
            "--remote-dir",
            str(remote_dir),
            "-v",
        ],
        capsys,
    )
    assert code == 1
    assert "[bold red]unclosed" in out
    assert "MarkupError" not in err


# ---------------------------------------------------------------------------
# 5. --to Resolution, Env Var Fallbacks, --version-id, --changelog
# ---------------------------------------------------------------------------


def test_to_full_resource_name_version_id_and_changelog(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Resolves full resource name, --version-id, and --changelog via mocked clients."""
    local_dir, _ = _make_app_pair(tmp_path, with_drift=False)
    remote_zip = _make_zip_bytes(
        {
            "SupportBot/app.json": (local_dir / "app.json").read_text(
                encoding="utf-8"
            ),
            "SupportBot/global_instruction.txt": "Different remote prompt.\n",
            "SupportBot/agents/root_agent/root_agent.json": (
                local_dir / "agents/root_agent/root_agent.json"
            ).read_text(encoding="utf-8"),
            "SupportBot/agents/root_agent/instruction.txt": (
                local_dir / "agents/root_agent/instruction.txt"
            ).read_text(encoding="utf-8"),
            "SupportBot/tools/lookup/lookup.json": (
                local_dir / "tools/lookup/lookup.json"
            ).read_text(encoding="utf-8"),
            "SupportBot/tools/lookup/python_function/python_code.py": (
                local_dir / "tools/lookup/python_function/python_code.py"
            ).read_text(encoding="utf-8"),
        }
    )

    app_full = "projects/demo-proj/locations/us/apps/app-123"
    ver_full = f"{app_full}/versions/v1"

    mock_apps = MagicMock()
    mock_apps.creds = None
    mock_op = MagicMock()
    mock_op.result.return_value = types.SimpleNamespace(app_content=remote_zip)
    mock_apps.export_app.return_value = mock_op

    mock_versions = MagicMock()
    mock_versions.resolve_version_name.return_value = ver_full

    mock_changelogs = MagicMock()
    mock_changelogs.list_changelogs.return_value = [
        types.SimpleNamespace(
            display_name="SupportBot",
            action="UPDATE",
            author="editor@example.com",
            create_time=datetime.datetime(
                2026, 2, 1, 8, 0, tzinfo=datetime.timezone.utc
            ),
            resource_type="App",
        )
    ]

    with (
        patch(
            "cxas_scrapi.core.apps.Apps", return_value=mock_apps
        ) as m_apps_cls,
        patch("cxas_scrapi.core.versions.Versions", return_value=mock_versions),
        patch(
            "cxas_scrapi.core.changelogs.Changelogs",
            return_value=mock_changelogs,
        ),
    ):
        code, out, _ = _run_diff_cli(
            [
                str(local_dir),
                "--to",
                app_full,
                "--version-id",
                "v1",
                "--changelog",
                "--format",
                "json",
            ],
            capsys,
        )

    assert code == 1
    m_apps_cls.assert_called_once_with(project_id="demo-proj", location="us")
    mock_apps.get_app_by_display_name.assert_not_called()
    mock_versions.resolve_version_name.assert_called_once_with("v1")
    mock_apps.export_app.assert_called_once()
    assert mock_apps.export_app.call_args.kwargs["app_version"] == ver_full

    data = json.loads(out)
    assert data["has_drift"] is True
    assert data["recent_changelogs"][0]["actor"] == "editor@example.com"


def test_to_display_name_and_env_var_fallbacks(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Display name resolution and CXAS_APP_ID / GCP_PROJECT_ID / CXAS_LOCATION fallbacks."""
    local_dir, _ = _make_app_pair(tmp_path, with_drift=False)
    remote_zip = _make_zip_bytes(
        {
            "SupportBot/app.json": (local_dir / "app.json").read_text(
                encoding="utf-8"
            ),
            "SupportBot/global_instruction.txt": (
                local_dir / "global_instruction.txt"
            ).read_text(encoding="utf-8"),
            "SupportBot/agents/root_agent/root_agent.json": (
                local_dir / "agents/root_agent/root_agent.json"
            ).read_text(encoding="utf-8"),
            "SupportBot/agents/root_agent/instruction.txt": (
                local_dir / "agents/root_agent/instruction.txt"
            ).read_text(encoding="utf-8"),
            "SupportBot/tools/lookup/lookup.json": (
                local_dir / "tools/lookup/lookup.json"
            ).read_text(encoding="utf-8"),
            "SupportBot/tools/lookup/python_function/python_code.py": (
                local_dir / "tools/lookup/python_function/python_code.py"
            ).read_text(encoding="utf-8"),
        }
    )

    monkeypatch.setenv("CXAS_APP_ID", "SupportBot")
    monkeypatch.setenv("GCP_PROJECT_ID", "env-proj")
    monkeypatch.setenv("CXAS_LOCATION", "us")

    mock_apps = MagicMock()
    mock_apps.creds = None
    mock_apps.get_app_by_display_name.return_value = types.SimpleNamespace(
        name="projects/env-proj/locations/us/apps/resolved-id",
        display_name="SupportBot",
    )
    mock_op = MagicMock()
    mock_op.result.return_value = types.SimpleNamespace(app_content=remote_zip)
    mock_apps.export_app.return_value = mock_op

    with patch(
        "cxas_scrapi.core.apps.Apps", return_value=mock_apps
    ) as m_apps_cls:
        code, out, _ = _run_diff_cli(
            [str(local_dir), "--no-color"],
            capsys,
        )

    assert code == 0
    assert "NO DRIFT" in out
    m_apps_cls.assert_called_once_with(project_id="env-proj", location="us")
    mock_apps.get_app_by_display_name.assert_called_once_with("SupportBot")

    # --remote-dir MUST still work offline even when CXAS_APP_ID is exported!
    clean_local, clean_remote = _make_app_pair(
        tmp_path / "offline_with_env", with_drift=False
    )
    code_off, out_off, _ = _run_diff_cli(
        [str(clean_local), "--remote-dir", str(clean_remote), "--no-color"],
        capsys,
    )
    assert code_off == 0
    assert "NO DRIFT" in out_off


# ---------------------------------------------------------------------------
# 6. Error Handling & Exit Code 2
# ---------------------------------------------------------------------------


def test_error_conditions_return_exit_code_2_to_stderr(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All invalid arguments, mutual exclusions, and runtime errors exit 2."""
    monkeypatch.delenv("CXAS_APP_ID", raising=False)
    monkeypatch.delenv("GCP_PROJECT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("CXAS_LOCATION", raising=False)

    local_dir, remote_dir = _make_app_pair(tmp_path, with_drift=False)

    # 1. Neither --to nor --remote-dir
    code, _, err = _run_diff_cli([str(local_dir)], capsys)
    assert code == 2
    assert err.strip() != ""

    # 2. --remote-dir mutual exclusions with --to, --version-id, --changelog
    for bad_extra in (
        ["--to", "SupportBot"],
        ["--version-id", "v1"],
        ["--changelog"],
    ):
        code, _, err = _run_diff_cli(
            [str(local_dir), "--remote-dir", str(remote_dir), *bad_extra],
            capsys,
        )
        assert code == 2, f"Expected exit 2 for {bad_extra}"
        assert err.strip() != ""

    # 3. Conflicting positional app_dir and --app-dir
    code, _, err = _run_diff_cli(
        [
            str(local_dir),
            "--app-dir",
            str(remote_dir),
            "--remote-dir",
            str(remote_dir),
        ],
        capsys,
    )
    assert code == 2
    assert err.strip() != ""

    # 4. Negative -U / --context
    code, _, err = _run_diff_cli(
        [str(local_dir), "--remote-dir", str(remote_dir), "-U", "-1"],
        capsys,
    )
    assert code == 2
    assert err.strip() != ""

    # 5. Missing --env-file
    code, _, err = _run_diff_cli(
        [
            str(local_dir),
            "--remote-dir",
            str(remote_dir),
            "--env-file",
            str(tmp_path / "missing.json"),
        ],
        capsys,
    )
    assert code == 2
    assert err.strip() != ""

    # 6. Malformed full resource name
    code, _, err = _run_diff_cli(
        [str(local_dir), "--to", "projects/p/locations/us"],
        capsys,
    )
    assert code == 2
    assert err.strip() != ""

    # 7. Display name not found -> exit 2
    mock_apps = MagicMock()
    mock_apps.get_app_by_display_name.return_value = None
    with patch("cxas_scrapi.core.apps.Apps", return_value=mock_apps):
        code, _, err = _run_diff_cli(
            [
                str(local_dir),
                "--to",
                "MissingBot",
                "--project-id",
                "demo-proj",
                "--location",
                "us",
            ],
            capsys,
        )
    assert code == 2
    assert "MissingBot" in err


# ---------------------------------------------------------------------------
# 7. Adversarial Edge-Case Regressions
# ---------------------------------------------------------------------------


def test_empty_remote_dir_does_not_fall_through_to_live_gcp(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit --remote-dir '' exits 2 and never touches live GCP even with CXAS_APP_ID."""
    local_dir, _ = _make_app_pair(tmp_path, with_drift=False)
    monkeypatch.setenv("CXAS_APP_ID", "projects/p/locations/us/apps/fake")

    with patch("cxas_scrapi.core.apps.Apps") as mock_apps_cls:
        for empty_val in ("", "   "):
            code, _, err = _run_diff_cli(
                [str(local_dir), "--remote-dir", empty_val],
                capsys,
            )
            assert code == 2
            assert "remote-dir" in err.lower()
        mock_apps_cls.assert_not_called()


def test_no_drift_renderers_preserve_recent_changelogs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """text, markdown, json, and --web HTML all display recent_changelogs on NO DRIFT."""
    monkeypatch.setenv("CI", "true")
    local_dir, _ = _make_app_pair(tmp_path, with_drift=False)
    remote_zip = _make_zip_bytes(
        {
            f"SupportBot/{p.relative_to(local_dir).as_posix()}": p.read_bytes()
            for p in local_dir.rglob("*")
            if p.is_file()
        }
    )

    app_full = "projects/demo-proj/locations/us/apps/app-clean"
    mock_apps = MagicMock()
    mock_apps.creds = None
    mock_op = MagicMock()
    mock_op.result.return_value = types.SimpleNamespace(app_content=remote_zip)
    mock_apps.export_app.return_value = mock_op

    mock_changelogs = MagicMock()
    mock_changelogs.list_changelogs.return_value = [
        types.SimpleNamespace(
            display_name="root_agent",
            action="UPDATE",
            author="alice@example.com",
            create_time=datetime.datetime(
                2026, 2, 1, 8, 0, tzinfo=datetime.timezone.utc
            ),
            resource_type="AGENT",
        )
    ]

    with (
        patch("cxas_scrapi.core.apps.Apps", return_value=mock_apps),
        patch(
            "cxas_scrapi.core.changelogs.Changelogs",
            return_value=mock_changelogs,
        ),
    ):
        # Text
        code_t, out_t, _ = _run_diff_cli(
            [str(local_dir), "--to", app_full, "--changelog", "--no-color"],
            capsys,
        )
        assert code_t == 0
        assert "NO DRIFT" in out_t
        assert "alice@example.com" in out_t

        # Markdown
        code_m, out_m, _ = _run_diff_cli(
            [
                str(local_dir),
                "--to",
                app_full,
                "--changelog",
                "--format",
                "markdown",
            ],
            capsys,
        )
        assert code_m == 0
        assert "NO DRIFT" in out_m
        assert "alice@example.com" in out_m

        # JSON + --web HTML
        html_path = tmp_path / "no_drift_changelog.html"
        code_j, out_j, _ = _run_diff_cli(
            [
                str(local_dir),
                "--to",
                app_full,
                "--changelog",
                "--format",
                "json",
                "--web",
                "--output",
                str(html_path),
            ],
            capsys,
        )
        assert code_j == 0
        assert json.loads(out_j)["recent_changelogs"][0]["actor"] == (
            "alice@example.com"
        )
        assert "alice@example.com" in html_path.read_text(encoding="utf-8")


def test_web_empty_and_binary_only_in_local_remote_no_misleading_hint(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--web omits misleading '--full-new-files' hint for binary files and when already set."""
    monkeypatch.setenv("CI", "true")
    local_dir, remote_dir = _make_app_pair(tmp_path, with_drift=False)
    _write_files(
        local_dir,
        {
            "pythonEnvFiles/empty_local.txt": b"",
            "pythonEnvFiles/bin_local.dat": b"\x00\x01\x02\xff",
        },
    )
    _write_files(
        remote_dir,
        {
            "pythonEnvFiles/empty_remote.txt": b"",
            "pythonEnvFiles/bin_remote.dat": b"\x00\x09\x08\xff",
        },
    )

    # With --full-new-files: neither empty nor binary cards should tell user to re-run with --full-new-files
    html_full = tmp_path / "full.html"
    code_f, _, _ = _run_diff_cli(
        [
            str(local_dir),
            "--remote-dir",
            str(remote_dir),
            "--web",
            "--full-new-files",
            "--output",
            str(html_full),
        ],
        capsys,
    )
    assert code_f == 1
    body_full = html_full.read_text(encoding="utf-8")
    assert "pythonEnvFiles/empty_local.txt" in body_full
    assert "pythonEnvFiles/bin_local.dat" in body_full
    assert "pythonEnvFiles/empty_remote.txt" in body_full
    assert "pythonEnvFiles/bin_remote.dat" in body_full
    assert "Re-run with --full-new-files" not in body_full

    # Without --full-new-files on binary-only drift: binary cards should not advise --full-new-files
    local_bin, remote_bin = _make_app_pair(
        tmp_path / "bin_only", with_drift=False
    )
    _write_files(local_bin, {"pythonEnvFiles/blob.bin": b"\x00\xff"})
    _write_files(remote_bin, {"pythonEnvFiles/old.bin": b"\x00\xee"})
    html_bin = tmp_path / "bin_only.html"
    code_b, _, _ = _run_diff_cli(
        [
            str(local_bin),
            "--remote-dir",
            str(remote_bin),
            "--web",
            "--output",
            str(html_bin),
        ],
        capsys,
    )
    assert code_b == 1
    body_bin = html_bin.read_text(encoding="utf-8")
    assert "Re-run with --full-new-files" not in body_bin


def test_tilde_expansion_in_app_dir_positional_and_flag(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Literal '~/...' app_dir works both positionally and via --app-dir."""
    monkeypatch.setenv("HOME", str(tmp_path))
    _, remote_dir = _make_app_pair(tmp_path, with_drift=False)

    # Positional ~/...
    code_pos, out_pos, _ = _run_diff_cli(
        ["~/local/SupportBot", "--remote-dir", str(remote_dir), "--no-color"],
        capsys,
    )
    assert code_pos == 0
    assert "NO DRIFT" in out_pos

    # Flag --app-dir ~/...
    code_flag, out_flag, _ = _run_diff_cli(
        [
            "--app-dir",
            "~/local/SupportBot",
            "--remote-dir",
            str(remote_dir),
            "--no-color",
        ],
        capsys,
    )
    assert code_flag == 0
    assert "NO DRIFT" in out_flag
