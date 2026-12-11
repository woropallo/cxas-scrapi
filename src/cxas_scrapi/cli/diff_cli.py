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

"""CLI subcommand handler and formatters for ``cxas diff``.

Module top-level imports are restricted to the Python standard library so
``cxas --help`` and ``cxas diff --help`` incur zero heavy import overhead.
Rich, Jinja2, and ``cxas_scrapi.core.*`` are imported lazily inside functions.
"""

from __future__ import annotations

import argparse
import contextlib
import html
import io
import json
import os
import platform
import sys
import time
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from rich.console import Console

    from cxas_scrapi.core.apps import Apps
    from cxas_scrapi.core.diff import DriftReport, FileDiff, SymbolDiff

_DIFF_EPILOG = """\
Exit codes:
  0  No drift detected (or drift detected with --no-fail-on-drift)
  1  Drift detected between local app and remote target
  2  Error (invalid arguments, missing manifest/env file, git/API error)
"""

_TEMPLATE_DIR = Path(__file__).parent.parent / "utils"


def register(
    subparsers: argparse._SubParsersAction,
    *,
    handler: Callable[[argparse.Namespace], None] | None = None,
) -> argparse.ArgumentParser:
    """Registers the ``cxas diff`` subcommand on the top-level CLI parser."""
    parser_diff = subparsers.add_parser(
        "diff",
        help=(
            "Compare a local or Git-tracked app directory against a live "
            "CXAS app or version (read-only, $0)."
        ),
        description=(
            "Stateless, read-only ($0, zero-LLM) 2-way diff comparing a local "
            "or Git-tracked CX Agent Studio app against a live app, a version "
            "snapshot, or a local baseline directory (--remote-dir)."
        ),
        epilog=_DIFF_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser_diff.add_argument(
        "app_dir",
        nargs="?",
        default=None,
        help=(
            "Path to the local CXAS app directory or repository root "
            "(default: current directory)."
        ),
    )
    parser_diff.add_argument(
        "--app-dir",
        dest="app_dir_flag",
        default=None,
        metavar="PATH",
        help=(
            "Path to the local CXAS app directory or repository root "
            "(alternative to positional app_dir)."
        ),
    )
    parser_diff.add_argument(
        "--to",
        default=None,
        metavar="APP_NAME_OR_DISPLAY_NAME",
        help=(
            "Target remote app resource name "
            "(projects/.../locations/.../apps/...) or display name "
            "(fallback: CXAS_APP_ID env var)."
        ),
    )
    parser_diff.add_argument(
        "--project-id",
        default=None,
        metavar="PROJECT",
        help=(
            "GCP project ID when --to is a display name "
            "(fallback: GCP_PROJECT_ID or GOOGLE_CLOUD_PROJECT)."
        ),
    )
    parser_diff.add_argument(
        "--location",
        default=None,
        metavar="LOCATION",
        help=(
            "GCP location when --to is a display name "
            "(fallback: CXAS_LOCATION)."
        ),
    )
    parser_diff.add_argument(
        "--version-id",
        default=None,
        metavar="VERSION",
        help=(
            "Compare against a specific remote app version ID or version "
            "display name instead of the live draft."
        ),
    )
    parser_diff.add_argument(
        "--ref",
        default=None,
        metavar="GIT_REF",
        help=(
            "Stage the local app from a Git ref (branch, tag, or commit SHA) "
            "via git archive instead of the working tree."
        ),
    )
    parser_diff.add_argument(
        "--env-file",
        default=None,
        metavar="PATH",
        help=(
            "Path to an environment JSON file injected as environment.json "
            "into the staged local copy (never mutates the working tree)."
        ),
    )
    parser_diff.add_argument(
        "--stage-cmd",
        default=None,
        metavar="CMD",
        help=(
            "Shell command run against the staged temp copy before diffing; "
            "{app_dir} is replaced with the staged app directory."
        ),
    )
    parser_diff.add_argument(
        "--remote-dir",
        default=None,
        metavar="PATH",
        help=(
            "Compare against a local directory as the remote baseline "
            "(offline mode; mutually exclusive with --to, --version-id, "
            "and --changelog)."
        ),
    )
    parser_diff.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=False,
        help=(
            "Include full unified diffs in text output (or unified diff "
            "strings in JSON output)."
        ),
    )
    parser_diff.add_argument(
        "--format",
        choices=["text", "markdown", "json"],
        default="text",
        help="Output format: text (default), markdown, or json.",
    )
    parser_diff.add_argument(
        "--web",
        action="store_true",
        default=False,
        help=(
            "Generate a self-contained interactive HTML diff report and open "
            "it in a browser when interactive."
        ),
    )
    parser_diff.add_argument(
        "--output",
        default=None,
        metavar="PATH",
        help="Write rendered output (or HTML report when --web is set) to PATH.",
    )
    parser_diff.add_argument(
        "--raw",
        action="store_true",
        default=False,
        help=(
            "Disable semantic normalization (JSON/YAML canonicalization, "
            "UUID stripping, and $env_var resolution)."
        ),
    )
    parser_diff.add_argument(
        "--evals",
        choices=["auto", "include", "ignore"],
        default="auto",
        help=(
            "Evaluation files handling: auto (skip remote-only evals unless "
            "local tracks evals), include, or ignore (default: auto)."
        ),
    )
    parser_diff.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help=(
            "Exclude files matching GLOB (repeatable; supports relative path "
            "globs, basename globs, and dir/ prefixes)."
        ),
    )
    parser_diff.add_argument(
        "--changelog",
        action="store_true",
        default=False,
        help="Fetch and display recent CES changelogs for the remote app.",
    )
    parser_diff.add_argument(
        "--full-new-files",
        action="store_true",
        default=False,
        help=(
            "Include full unified diffs for files only in local or only "
            "in remote."
        ),
    )
    parser_diff.add_argument(
        "-U",
        "--context",
        type=int,
        default=3,
        metavar="N",
        help="Number of unified diff context lines (default: 3).",
    )
    parser_diff.add_argument(
        "--no-fail-on-drift",
        action="store_true",
        default=False,
        help="Exit 0 instead of 1 when drift is detected.",
    )
    parser_diff.add_argument(
        "--keep-temp",
        action="store_true",
        default=False,
        help=(
            "Preserve temporary staging/export directories and print their "
            "paths to stderr."
        ),
    )
    parser_diff.add_argument(
        "--no-color",
        action="store_true",
        default=False,
        help="Disable ANSI color output in text mode.",
    )
    parser_diff.set_defaults(func=handler or app_diff)
    return parser_diff


# ----------------------------------------------------------------- validation


def _resolve_app_dir(args: argparse.Namespace) -> Path:
    """Resolves the effective local app directory from positional/--app-dir."""
    from cxas_scrapi.core.diff import DiffError

    pos_dir = getattr(args, "app_dir", None)
    flag_dir = getattr(args, "app_dir_flag", None)
    if pos_dir and flag_dir:
        resolved_pos = Path(pos_dir).expanduser().resolve()
        resolved_flag = Path(flag_dir).expanduser().resolve()
        if resolved_pos != resolved_flag:
            raise DiffError(
                f"Conflicting app directories provided: positional "
                f"'{pos_dir}' and --app-dir '{flag_dir}'. Specify only one."
            )
    return Path(flag_dir or pos_dir or ".").expanduser()


def _validate_remote_dir_arg(
    args: argparse.Namespace, raw_remote_dir: object
) -> Path:
    """Validate ``--remote-dir`` and check for mutually exclusive live flags."""
    from cxas_scrapi.core.diff import DiffError

    if not isinstance(raw_remote_dir, str) or not raw_remote_dir.strip():
        raise DiffError("--remote-dir cannot be empty.")
    conflicts = [
        flag
        for attr, flag in (
            ("to", "--to"),
            ("version_id", "--version-id"),
            ("changelog", "--changelog"),
        )
        if getattr(args, attr, None)
    ]
    if conflicts:
        raise DiffError(
            f"--remote-dir cannot be combined with {', '.join(conflicts)}."
        )
    return Path(raw_remote_dir).expanduser()


def _validate_args(args: argparse.Namespace) -> tuple[Path, Path | None]:
    """Validates CLI flags and returns ``(source_path, remote_dir)``."""
    from cxas_scrapi.core.diff import DiffError

    if getattr(args, "context", 3) < 0:
        raise DiffError("--context / -U must be >= 0.")

    source_path = _resolve_app_dir(args)
    raw_env_file = getattr(args, "env_file", None)
    if raw_env_file is not None and (
        not isinstance(raw_env_file, str) or not raw_env_file.strip()
    ):
        raise DiffError("--env-file cannot be empty.")

    raw_remote_dir = getattr(args, "remote_dir", None)
    if raw_remote_dir is not None:
        return source_path, _validate_remote_dir_arg(args, raw_remote_dir)

    raw_to = getattr(args, "to", None)
    has_to = isinstance(raw_to, str) and bool(raw_to.strip())
    has_env_app = bool(os.environ.get("CXAS_APP_ID", "").strip())
    if not has_to and not has_env_app:
        raise DiffError(
            "Missing target app. Pass --to <app_resource_or_display_name>, "
            "set CXAS_APP_ID, or pass --remote-dir <path> for offline diff."
        )
    return source_path, None


def _resolve_diff_target(
    args: argparse.Namespace,
) -> tuple[Apps, str, str | None]:
    """Resolves remote Apps client, app resource name, and optional display name.

    Raises ``DiffError`` on any validation or lookup failure so ``cxas diff``
    consistently prints to ``stderr`` and exits with code ``2``.
    """
    from cxas_scrapi.core.apps import Apps
    from cxas_scrapi.core.common import Common
    from cxas_scrapi.core.diff import DiffError

    raw_to = getattr(args, "to", None)
    identifier = (
        raw_to.strip() if isinstance(raw_to, str) else ""
    ) or os.environ.get("CXAS_APP_ID", "").strip()
    if not identifier:
        raise DiffError(
            "Missing target app. Pass --to <app_resource_or_display_name>, "
            "set CXAS_APP_ID, or pass --remote-dir <path> for offline diff."
        )

    project_id = (
        Common._get_project_id(identifier)
        or (getattr(args, "project_id", None) or "").strip()
        or os.environ.get("GCP_PROJECT_ID", "").strip()
        or os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
        or None
    )
    location = (
        Common._get_location(identifier)
        or (getattr(args, "location", None) or "").strip()
        or os.environ.get("CXAS_LOCATION", "").strip()
        or None
    )

    if "projects/" in identifier:
        parts = identifier.split("/")
        extracted = Common._get_app_name(identifier)
        if (
            extracted != identifier
            or len(parts) != 6
            or not all(parts)
            or parts[0] != "projects"
            or parts[2] != "locations"
            or parts[4] != "apps"
        ):
            raise DiffError(
                f"Invalid app resource name '{identifier}'. Expected format: "
                "projects/<project>/locations/<location>/apps/<app_id>."
            )
        apps_client = Apps(project_id=parts[1], location=parts[3])
        return apps_client, identifier, None

    missing: list[str] = []
    if not project_id:
        missing.append(
            "--project-id (or GCP_PROJECT_ID / GOOGLE_CLOUD_PROJECT)"
        )
    if not location:
        missing.append("--location (or CXAS_LOCATION)")
    if missing:
        raise DiffError(
            f"Cannot resolve display name '{identifier}' without "
            f"{' and '.join(missing)}."
        )

    apps_client = Apps(project_id=project_id, location=location)
    app = apps_client.get_app_by_display_name(identifier)
    if app is None:
        raise DiffError(
            f"App '{identifier}' not found (or multiple apps share that "
            f"display name) in project '{project_id}' ({location}). "
            "Pass the full resource name to disambiguate."
        )
    return apps_client, app.name, app.display_name


# ----------------------------------------------------------- shared formatting


def _format_remote_target(report: DriftReport) -> str:
    if report.remote_display_name and report.remote_app:
        base = f"{report.remote_display_name} ({report.remote_app})"
    else:
        base = report.remote_display_name or report.remote_app or "unknown"
    if report.remote_version:
        return f"{base} @ version {report.remote_version}"
    return base


def _format_mode(report: DriftReport) -> str:
    mode = "normalized" if report.normalized else "raw"
    if report.env_file_applied:
        return f"{mode} (env-file applied)"
    return mode


def _format_file_delta(file_diff: FileDiff) -> str:
    if file_diff.binary:
        return "[binary]"
    if file_diff.status == "only_in_local":
        return f"+{file_diff.lines_added} lines, +{file_diff.chars_added} chars"
    if file_diff.status == "only_in_remote":
        return (
            f"-{file_diff.lines_removed} lines, "
            f"-{file_diff.chars_removed} chars"
        )
    return (
        f"+{file_diff.lines_added}/-{file_diff.lines_removed} lines, "
        f"+{file_diff.chars_added}/-{file_diff.chars_removed} chars"
    )


def _symbol_prefix(sym: SymbolDiff) -> str:
    if sym.status == "added":
        return "+"
    if sym.status == "removed":
        return "-"
    return "~"


def _format_symbol_delta(sym: SymbolDiff) -> str:
    if sym.status == "added":
        return f"+{sym.lines_added} lines, +{sym.chars_added} chars"
    if sym.status == "removed":
        return f"-{sym.lines_removed} lines, -{sym.chars_removed} chars"
    return (
        f"+{sym.lines_added}/-{sym.lines_removed} lines, "
        f"+{sym.chars_added}/-{sym.chars_removed} chars"
    )


def _escape_md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _code_fence_for(body: str) -> str:
    fence = "```"
    while fence in body:
        fence += "`"
    return fence


# --------------------------------------------------------------- text renderer


def _print_unified_diff_block(
    console: Console, file_diff: FileDiff, label: str
) -> None:
    from rich.text import Text

    console.print()
    console.print(
        Text.assemble(
            (f"=== {label}: ", "bold"),
            (file_diff.path, "bold cyan"),
            (f" ({_format_file_delta(file_diff)}) ===", "dim"),
        )
    )
    for line in file_diff.diff_lines:
        if line.startswith(("+++", "---")):
            console.print(Text(line, style="bold"))
        elif line.startswith("@@"):
            console.print(Text(line, style="cyan"))
        elif line.startswith("+"):
            console.print(Text(line, style="green"))
        elif line.startswith("-"):
            console.print(Text(line, style="red"))
        else:
            console.print(Text(line))


def _print_recent_changelogs(console: Console, report: DriftReport) -> None:
    from rich.text import Text

    if not report.recent_changelogs:
        return
    console.print()
    console.print(
        Text(
            f"Recent changelogs ({len(report.recent_changelogs)}):",
            style="bold blue",
        )
    )
    for entry in report.recent_changelogs:
        parts = [
            p
            for p in (
                entry.create_time,
                entry.actor,
                entry.action,
                entry.resource_type,
                entry.display_name,
            )
            if p
        ]
        console.print(Text(f"  - {' | '.join(parts)}"))


def _print_text_header(console: Console, report: DriftReport) -> None:
    """Print metadata header lines for ``DriftReport``."""
    from rich.text import Text

    console.print(
        Text.assemble(("Local source:   ", "bold"), (report.local_source, ""))
    )
    console.print(
        Text.assemble(
            ("App file:       ", "bold"), (report.app_manifest_rel, "")
        )
    )
    console.print(
        Text.assemble(
            ("Remote target:  ", "bold"), (_format_remote_target(report), "")
        )
    )
    console.print(
        Text.assemble(
            ("Mode:           ", "bold"),
            (_format_mode(report), ""),
            (f" ({report.export_format})", "dim"),
        )
    )
    if report.has_drift:
        console.print(
            Text.assemble(
                ("Diff direction: ", "bold"),
                ("--- remote (live)  /  +++ local (candidate)", "dim"),
            )
        )
    console.print()


def _print_skipped_evals_note(console: Console, report: DriftReport) -> None:
    """Print skipped-evaluations dim note when any eval files were skipped."""
    if not report.skipped_eval_files:
        return
    from rich.text import Text

    console.print()
    console.print(
        Text(
            f"Note: Skipped {len(report.skipped_eval_files)} "
            "evaluation file(s). Use --evals include to diff them.",
            style="dim",
        )
    )


def _print_one_sided_section(
    console: Console,
    title: str,
    items: list[FileDiff],
    marker: str,
    style: str,
) -> None:
    """Print an ``Only in local`` or ``Only in remote`` file list."""
    if not items:
        return
    from rich.text import Text

    console.print()
    console.print(Text(f"{title} ({len(items)}):", style=f"bold {style}"))
    for fd in items:
        console.print(
            Text.assemble(
                (f"  {marker} ", style),
                (fd.path, style),
                (f" ({_format_file_delta(fd)})", "dim"),
            )
        )


def _print_modified_section(console: Console, modified: list[FileDiff]) -> None:
    """Print modified files and their changed AST/JSON/YAML symbols."""
    if not modified:
        return
    from rich.text import Text

    console.print()
    console.print(
        Text(f"Modified files ({len(modified)}):", style="bold yellow")
    )
    for fd in modified:
        console.print(
            Text.assemble(
                ("  ~ ", "yellow"),
                (fd.path, "yellow"),
                (f" ({_format_file_delta(fd)})", "dim"),
            )
        )
        for sym in fd.symbols:
            prefix = _symbol_prefix(sym)
            sym_style = (
                "green"
                if sym.status == "added"
                else "red"
                if sym.status == "removed"
                else "cyan"
            )
            console.print(
                Text.assemble(
                    ("    ", ""),
                    (f"{prefix} {sym.name}", sym_style),
                    (f" ({_format_symbol_delta(sym)})", "dim"),
                )
            )


def _print_verbose_diffs(console: Console, report: DriftReport) -> None:
    """Print unified diff hunks for all file categories with diff lines."""
    sections = (
        ("Modified", report.modified),
        ("Only in local", report.only_in_local),
        ("Only in remote", report.only_in_remote),
    )
    for label, items in sections:
        for fd in items:
            if fd.diff_lines:
                _print_unified_diff_block(console, fd, label)


def _print_text_report(
    console: Console, report: DriftReport, *, verbose: bool = False
) -> None:
    """Renders ``DriftReport`` to a Rich Console using markup-safe Text objects."""
    from rich.text import Text

    _print_text_header(console, report)

    if not report.has_drift:
        console.print(
            Text(
                "NO DRIFT — local app matches remote target.",
                style="bold green",
            )
        )
        _print_recent_changelogs(console, report)
        _print_skipped_evals_note(console, report)
        return

    console.print(
        Text.assemble(
            ("DRIFT DETECTED: ", "bold yellow"),
            (
                f"{len(report.modified)} modified, "
                f"{len(report.only_in_local)} only in local, "
                f"{len(report.only_in_remote)} only in remote",
                "bold",
            ),
        )
    )
    _print_one_sided_section(
        console, "Only in local", report.only_in_local, "+", "green"
    )
    _print_one_sided_section(
        console, "Only in remote", report.only_in_remote, "-", "red"
    )
    _print_modified_section(console, report.modified)
    _print_recent_changelogs(console, report)
    _print_skipped_evals_note(console, report)

    if not verbose:
        console.print()
        console.print(
            Text(
                "Tip: Re-run with -v / --verbose for full unified diffs.",
                style="dim",
            )
        )
        return

    _print_verbose_diffs(console, report)


def render_text(
    report: DriftReport,
    *,
    verbose: bool = False,
    no_color: bool = True,
) -> str:
    """Renders ``DriftReport`` to a plain/ANSI text string."""
    from rich.console import Console

    buf = io.StringIO()
    console = Console(
        file=buf,
        no_color=no_color,
        highlight=False,
        soft_wrap=True,
    )
    _print_text_report(console, report, verbose=verbose)
    return buf.getvalue()


# ----------------------------------------------------------- markdown renderer


def _append_markdown_changelogs(lines: list[str], report: DriftReport) -> None:
    if not report.recent_changelogs:
        return
    lines.extend(
        [
            "",
            "### Recent Changelogs",
            "",
            "| Time | Actor | Action | Resource Type | Display Name |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for entry in report.recent_changelogs:
        lines.append(
            f"| {_escape_md_cell(entry.create_time)} "
            f"| {_escape_md_cell(entry.actor)} "
            f"| {_escape_md_cell(entry.action)} "
            f"| {_escape_md_cell(entry.resource_type)} "
            f"| {_escape_md_cell(entry.display_name)} |"
        )


def _append_markdown_skipped_evals(
    lines: list[str], report: DriftReport
) -> None:
    if not report.skipped_eval_files:
        return
    lines.extend(
        [
            "",
            (
                f"> Note: Skipped {len(report.skipped_eval_files)} "
                "evaluation file(s). Use `--evals include` to diff them."
            ),
        ]
    )


def _format_markdown_details(fd: FileDiff) -> str:
    if fd.symbols:
        return ", ".join(
            f"`{_symbol_prefix(s)} {_escape_md_cell(s.name)}`"
            for s in fd.symbols
        )
    return "binary" if fd.binary else "—"


def _append_markdown_summary_table(
    lines: list[str], report: DriftReport
) -> None:
    lines.extend(
        [
            "| Status | File | Details | Delta |",
            "| :--- | :--- | :--- | :--- |",
        ]
    )
    sections = (
        ("Modified", report.modified),
        ("Only in local", report.only_in_local),
        ("Only in remote", report.only_in_remote),
    )
    for status_label, items in sections:
        for fd in items:
            lines.append(
                f"| {status_label} | `{_escape_md_cell(fd.path)}` "
                f"| {_format_markdown_details(fd)} "
                f"| {_escape_md_cell(_format_file_delta(fd))} |"
            )


def _append_markdown_diff_blocks(
    lines: list[str], report: DriftReport, *, full_new_files: bool
) -> None:
    diff_entries: list[tuple[str, FileDiff]] = [
        ("Modified", fd) for fd in report.modified if fd.diff_lines
    ]
    for label, items in (
        ("Only in local", report.only_in_local),
        ("Only in remote", report.only_in_remote),
    ):
        if full_new_files or any(fd.diff_lines for fd in items):
            diff_entries.extend((label, fd) for fd in items if fd.diff_lines)

    for status_label, fd in diff_entries:
        diff_body = "\n".join(fd.diff_lines)
        fence = _code_fence_for(diff_body)
        summary_path = html.escape(fd.path, quote=True)
        summary_delta = html.escape(_format_file_delta(fd), quote=True)
        lines.extend(
            [
                "",
                "<details>",
                (
                    f"<summary><code>{summary_path}</code> "
                    f"({status_label}, {summary_delta})</summary>"
                ),
                "",
                f"{fence}diff",
                diff_body,
                fence,
                "",
                "</details>",
            ]
        )


def render_markdown(
    report: DriftReport, *, full_new_files: bool = False
) -> str:
    """Renders ``DriftReport`` as PR-comment-ready Markdown."""
    lines: list[str] = [
        "## CXAS App Diff",
        "",
        f"- **Local source**: `{report.local_source}`",
        f"- **App file**: `{report.app_manifest_rel}`",
        f"- **Remote target**: `{_format_remote_target(report)}`",
        f"- **Mode**: `{_format_mode(report)}` (`{report.export_format}`)",
        "",
    ]

    if not report.has_drift:
        lines.append("**NO DRIFT** — local app matches remote target.")
        _append_markdown_changelogs(lines, report)
        _append_markdown_skipped_evals(lines, report)
        return "\n".join(lines) + "\n"

    lines.extend(
        [
            (
                f"**DRIFT DETECTED** — {len(report.modified)} modified, "
                f"{len(report.only_in_local)} only in local, "
                f"{len(report.only_in_remote)} only in remote."
            ),
            "",
        ]
    )
    _append_markdown_summary_table(lines, report)
    _append_markdown_changelogs(lines, report)
    _append_markdown_skipped_evals(lines, report)
    _append_markdown_diff_blocks(lines, report, full_new_files=full_new_files)
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------- json renderer


def render_json(report: DriftReport, *, verbose: bool = False) -> str:
    """Renders ``DriftReport`` as formatted JSON."""
    return json.dumps(report.to_dict(verbose=verbose), indent=2) + "\n"


# --------------------------------------------------------------- html renderer


def _format_html_diff_lines(lines: list[str]) -> str:
    spans: list[str] = []
    for line in lines:
        escaped = html.escape(line, quote=True)
        if line.startswith("+") and not line.startswith("+++"):
            spans.append(f'<span class="line-addition">{escaped}</span>')
        elif line.startswith("-") and not line.startswith("---"):
            spans.append(f'<span class="line-deletion">{escaped}</span>')
        elif line.startswith(("@@", "---", "+++")):
            spans.append(f'<span class="line-header">{escaped}</span>')
        else:
            spans.append(f'<span class="line-context">{escaped}</span>')
    return "".join(spans)


def _format_single_sided_html(
    file_diff: FileDiff, *, side: str, full_new_files: bool
) -> str:
    if file_diff.diff_lines:
        return _format_html_diff_lines(file_diff.diff_lines)

    sign = "+" if side == "local" else "-"
    css_class = "line-addition" if side == "local" else "line-deletion"
    if file_diff.binary:
        note = html.escape(
            f"{sign} Only in {side} ([binary]). Binary file — diff omitted.",
            quote=True,
        )
        return f'<span class="{css_class}">{note}</span>'

    is_empty = (
        file_diff.lines_added == 0 and file_diff.chars_added == 0
        if side == "local"
        else file_diff.lines_removed == 0 and file_diff.chars_removed == 0
    )
    if is_empty:
        note = html.escape(
            f"{sign} Only in {side} (empty file, 0 lines).",
            quote=True,
        )
        return f'<span class="{css_class}">{note}</span>'

    delta = _format_file_delta(file_diff)
    if full_new_files:
        note = html.escape(f"{sign} Only in {side} ({delta}).", quote=True)
    else:
        note = html.escape(
            f"{sign} Only in {side} ({delta}). "
            "Re-run with --full-new-files to include file contents.",
            quote=True,
        )
    return f'<span class="{css_class}">{note}</span>'


def render_html(report: DriftReport, *, full_new_files: bool = False) -> str:
    """Renders a self-contained interactive HTML diff report."""
    from jinja2 import Environment, FileSystemLoader

    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATE_DIR), followlinks=True),
        autoescape=True,
    )
    block_tmpl = env.get_template("versions_diff_block_template.html")
    report_tmpl = env.get_template("diff_report_template.html")

    html_blocks: list[str] = []

    for fd in report.modified:
        delta = _format_file_delta(fd)
        parts: list[str] = []
        if fd.symbols:
            sym_summary = ", ".join(
                f"{_symbol_prefix(s)} {s.name} ({_format_symbol_delta(s)})"
                for s in fd.symbols
            )
            escaped_syms = html.escape(f"Symbols: {sym_summary}", quote=True)
            parts.append(f'<span class="line-header">{escaped_syms}</span>')
        if fd.diff_lines:
            parts.append(_format_html_diff_lines(fd.diff_lines))
        elif fd.binary:
            msg = html.escape(
                f"Binary files remote/{fd.path} and local/{fd.path} differ",
                quote=True,
            )
            parts.append(f'<span class="line-context">{msg}</span>')
        html_blocks.append(
            block_tmpl.render(
                title=f"Modified: {fd.path}",
                path=delta,
                content="".join(parts),
            )
        )

    for fd in report.only_in_local:
        delta = _format_file_delta(fd)
        content_html = _format_single_sided_html(
            fd, side="local", full_new_files=full_new_files
        )
        html_blocks.append(
            block_tmpl.render(
                title=f"Only in local: {fd.path}",
                path=delta,
                content=content_html,
            )
        )

    for fd in report.only_in_remote:
        delta = _format_file_delta(fd)
        content_html = _format_single_sided_html(
            fd, side="remote", full_new_files=full_new_files
        )
        html_blocks.append(
            block_tmpl.render(
                title=f"Only in remote: {fd.path}",
                path=delta,
                content=content_html,
            )
        )

    changelog_rows = [
        {
            "create_time": c.create_time,
            "actor": c.actor,
            "action": c.action,
            "resource_type": c.resource_type,
            "display_name": c.display_name,
        }
        for c in report.recent_changelogs
    ]

    return report_tmpl.render(
        timestamp=time.strftime("%Y-%m-%d %H:%M"),
        has_drift=report.has_drift,
        local_source=report.local_source,
        app_manifest_rel=report.app_manifest_rel,
        remote_target=_format_remote_target(report),
        mode_label=_format_mode(report),
        export_format=report.export_format,
        modified_count=len(report.modified),
        only_in_local_count=len(report.only_in_local),
        only_in_remote_count=len(report.only_in_remote),
        skipped_eval_count=len(report.skipped_eval_files),
        skipped_eval_files=report.skipped_eval_files,
        recent_changelogs=changelog_rows,
        diff_blocks="".join(html_blocks),
    )


def _is_interactive_desktop() -> bool:
    if not sys.stdout.isatty() or os.environ.get("CI"):
        return False
    system = platform.system()
    if system in ("Darwin", "Windows"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _write_web_report(
    report: DriftReport,
    output_path: str | None = None,
    *,
    full_new_files: bool = False,
) -> Path:
    report_path = (
        Path(output_path).expanduser().resolve()
        if output_path
        else (Path.cwd() / "cxas-diff-report.html").resolve()
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    html_content = render_html(report, full_new_files=full_new_files)
    report_path.write_text(html_content, encoding="utf-8")

    report_uri = report_path.as_uri()
    print(
        f"Wrote interactive HTML diff report to {report_path} ({report_uri})",
        file=sys.stderr,
    )
    if _is_interactive_desktop():
        with contextlib.suppress(Exception):
            webbrowser.open(report_uri)
    return report_path


def _emit_kept_temp(work_root: Path) -> None:
    print(f"Kept temporary workspace: {work_root}", file=sys.stderr)
    local_dir = work_root / "local"
    remote_dir = work_root / "remote"
    if local_dir.exists():
        print(f"  Staged local app: {local_dir}", file=sys.stderr)
    if remote_dir.exists():
        print(f"  Remote app: {remote_dir}", file=sys.stderr)
    if not local_dir.exists() and not remote_dir.exists():
        print(
            f"  Staged local app / Remote app under: {work_root}",
            file=sys.stderr,
        )


# ------------------------------------------------------------------ entrypoint


def _execute_diff(args: argparse.Namespace) -> tuple[DriftReport, Path | None]:
    """Validate CLI args, resolve target, and execute ``AppDiffer.diff_app``."""
    from cxas_scrapi.core.diff import AppDiffer

    source_path, remote_dir = _validate_args(args)
    apps_client: Apps | None = None
    app_name: str | None = None
    remote_display_name: str | None = None
    if remote_dir is None:
        apps_client, app_name, remote_display_name = _resolve_diff_target(args)

    differ = AppDiffer(
        normalized=not getattr(args, "raw", False),
        evals_mode=getattr(args, "evals", "auto"),
        exclude_patterns=getattr(args, "exclude", None) or (),
        context_lines=getattr(args, "context", 3),
        full_new_files=getattr(args, "full_new_files", False),
    )
    raw_env_file = getattr(args, "env_file", None)
    return differ.diff_app(
        source_path=source_path,
        apps_client=apps_client,
        app_name=app_name,
        remote_display_name=remote_display_name,
        remote_dir=remote_dir,
        version_id=getattr(args, "version_id", None),
        ref=getattr(args, "ref", None),
        env_file=(
            Path(raw_env_file).expanduser()
            if raw_env_file is not None
            else None
        ),
        stage_cmd=getattr(args, "stage_cmd", None),
        include_changelog=getattr(args, "changelog", False),
        keep_temp=getattr(args, "keep_temp", False),
    )


def _render_report_string(
    report: DriftReport,
    *,
    fmt: str,
    verbose: bool,
    full_new_files: bool,
) -> str:
    """Render ``report`` to a plain string in the requested output format."""
    if fmt == "json":
        return render_json(report, verbose=verbose)
    if fmt == "markdown":
        return render_markdown(report, full_new_files=full_new_files)
    return render_text(report, verbose=verbose, no_color=True)


def _emit_output(report: DriftReport, args: argparse.Namespace) -> None:
    """Write HTML/file outputs and render the primary report to ``stdout``."""
    fmt = getattr(args, "format", "text")
    verbose = getattr(args, "verbose", False)
    full_new_files = getattr(args, "full_new_files", False)
    web = getattr(args, "web", False)
    output_path = getattr(args, "output", None)
    no_color = getattr(args, "no_color", False)

    if web:
        _write_web_report(
            report, output_path=output_path, full_new_files=full_new_files
        )

    if output_path and not web:
        rendered = _render_report_string(
            report, fmt=fmt, verbose=verbose, full_new_files=full_new_files
        )
        dest = Path(output_path).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(rendered, encoding="utf-8")
        print(f"Wrote diff report to {dest}", file=sys.stderr)
        return

    if fmt in ("json", "markdown"):
        sys.stdout.write(
            _render_report_string(
                report,
                fmt=fmt,
                verbose=verbose,
                full_new_files=full_new_files,
            )
        )
        return

    from rich.console import Console

    console = Console(
        no_color=no_color or not sys.stdout.isatty(),
        highlight=False,
        soft_wrap=True,
    )
    _print_text_report(console, report, verbose=verbose)


def run_diff(args: argparse.Namespace) -> int:
    """Executes ``cxas diff`` and returns the exit code (0, 1, or 2)."""
    try:
        report, kept_temp = _execute_diff(args)
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if kept_temp is not None:
        _emit_kept_temp(kept_temp)

    try:
        _emit_output(report, args)
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if report.has_drift and not getattr(args, "no_fail_on_drift", False):
        return 1
    return 0


def app_diff(args: argparse.Namespace) -> None:
    """Handles the ``cxas diff`` CLI subcommand."""
    exit_code = run_diff(args)
    if exit_code != 0:
        sys.exit(exit_code)
