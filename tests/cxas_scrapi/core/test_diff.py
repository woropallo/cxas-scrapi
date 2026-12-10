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

"""Offline unit tests for cxas_scrapi.core.diff."""

from __future__ import annotations

import datetime
import io
import json
import shutil
import subprocess
import tarfile
import types
import zipfile
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
import yaml

from cxas_scrapi.core.diff import (
    CES_APP_ROOT_DIRS,
    CES_APP_ROOT_FILES,
    CES_UUID_RESOURCE_RE,
    EVAL_TOP_DIRS,
    UUID_RE,
    AppDiffer,
    ChangelogHint,
    DiffError,
    DriftReport,
    FileDiff,
    SymbolDiff,
    describe_local_source,
    detect_app_manifest,
    diff_file_symbols,
    diff_python_symbols,
    export_remote_app,
    fetch_recent_changelogs,
    stage_local_app,
)

if TYPE_CHECKING:
    from pathlib import Path


def _write_files(root: Path, files: dict[str, str | bytes]) -> Path:
    """Create a directory tree from a relative-path -> content mapping."""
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
    """Build an in-memory ZIP archive from a relative-path -> content mapping."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _make_minimal_json_app(
    root: Path,
    *,
    display_name: str = "SupportBot",
    app_name_field: str | None = None,
    variables: list[dict[str, Any]] | None = None,
    extra_app_fields: dict[str, Any] | None = None,
    extra_files: dict[str, str | bytes] | None = None,
) -> Path:
    """Create a minimal valid synthetic JSON CXAS app directory."""
    app_cfg: dict[str, Any] = {
        "displayName": display_name,
        "rootAgent": "root_agent",
    }
    if app_name_field is not None:
        app_cfg["name"] = app_name_field
    if variables is not None:
        app_cfg["variableDeclarations"] = variables
    if extra_app_fields:
        app_cfg.update(extra_app_fields)

    files: dict[str, str | bytes] = {
        "app.json": json.dumps(app_cfg, indent=2) + "\n",
        "global_instruction.txt": "Always be helpful and concise.\n",
        "agents/root_agent/root_agent.json": json.dumps(
            {
                "displayName": "root_agent",
                "instruction": "agents/root_agent/instruction.txt",
            },
            indent=2,
        )
        + "\n",
        "agents/root_agent/instruction.txt": "Greet the caller politely.\n",
    }
    if extra_files:
        files.update(extra_files)
    return _write_files(root, files)


def _git(repo: Path, *args: str) -> str:
    """Run a git command inside a temporary repository."""
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


# ---------------------------------------------------------------------------
# 1. Constants, Models, & Manifest Detection
# ---------------------------------------------------------------------------


def test_constants_and_dataclasses() -> None:
    """Core constants and dataclass serialization follow contract."""
    assert "app.json" in CES_APP_ROOT_FILES
    assert "app.yaml" in CES_APP_ROOT_FILES
    assert "pythonEnvFiles" in CES_APP_ROOT_DIRS
    assert ".github" not in CES_APP_ROOT_DIRS
    assert {"evaluations", "evaluationDatasets", "evaluationExpectations"} == (
        EVAL_TOP_DIRS
    )

    sym = SymbolDiff(
        name="handle_request()",
        kind="func",
        status="modified",
        lines_added=2,
        lines_removed=1,
        chars_added=40,
        chars_removed=12,
    )
    fd = FileDiff(
        path="tools/helper/python_function/python_code.py",
        status="modified",
        lines_added=2,
        lines_removed=1,
        chars_added=40,
        chars_removed=12,
        symbols=[sym],
        diff_lines=["--- remote/a.py", "+++ local/a.py", "-x = 1", "+x = 2"],
    )
    hint = ChangelogHint(
        display_name="root_agent",
        action="UPDATE",
        actor="dev@example.com",
        create_time="2026-01-02T03:04:05Z",
        resource_type="Agent",
    )
    report = DriftReport(
        local_source="working tree (main @ abc1234)",
        app_manifest_rel="SupportBot/app.json",
        remote_app="projects/p/locations/us/apps/a",
        remote_display_name="SupportBot",
        remote_version=None,
        export_format="JSON",
        normalized=True,
        modified=[fd],
        recent_changelogs=[hint],
    )
    assert report.has_drift is True

    concise = report.to_dict(verbose=False)
    assert concise["has_drift"] is True
    assert concise["summary"]["modified"] == 1
    assert "diff" not in concise["modified"][0]
    assert concise["modified"][0]["symbols"][0]["name"] == "handle_request()"
    assert concise["recent_changelogs"][0]["actor"] == "dev@example.com"

    verbose = report.to_dict(verbose=True)
    assert "-x = 1" in verbose["modified"][0]["diff"]

    clean = DriftReport(
        local_source="local",
        app_manifest_rel="app.json",
        remote_app=None,
        remote_display_name=None,
        remote_version=None,
        export_format="JSON",
        normalized=True,
    )
    assert clean.has_drift is False
    assert "recent_changelogs" not in clean.to_dict()


def test_detect_app_manifest_direct_nested_and_errors(tmp_path: Path) -> None:
    """detect_app_manifest resolves direct, single child, and errors."""
    # Direct app.json
    direct_json = _write_files(tmp_path / "direct_json", {"app.json": "{}"})
    assert detect_app_manifest(direct_json) == (
        direct_json.relative_to(direct_json) / "app.json",
        "JSON",
    )

    # Direct app.yaml
    direct_yaml = _write_files(
        tmp_path / "direct_yaml", {"app.yaml": "displayName: Demo\n"}
    )
    rel, fmt = detect_app_manifest(direct_yaml)
    assert rel.as_posix() == "app.yaml"
    assert fmt == "YAML"

    # Both app.json and app.yaml -> prefers app.json
    both = _write_files(
        tmp_path / "both",
        {"app.json": "{}", "app.yaml": "displayName: Demo\n"},
    )
    rel_both, fmt_both = detect_app_manifest(both)
    assert rel_both.as_posix() == "app.json"
    assert fmt_both == "JSON"

    # Single child app directory (skipping tests/ and .git/)
    repo = _write_files(
        tmp_path / "repo",
        {
            ".git/HEAD": "ref: refs/heads/main\n",
            "tests/app.json": "{}",
            "SupportBot/app.json": "{}",
        },
    )
    rel_child, fmt_child = detect_app_manifest(repo)
    assert rel_child.as_posix() == "SupportBot/app.json"
    assert fmt_child == "JSON"

    # Multiple child apps -> DiffError
    multi = _write_files(
        tmp_path / "multi",
        {"AppA/app.json": "{}", "AppB/app.yaml": "displayName: B\n"},
    )
    with pytest.raises(DiffError, match="AppA"):
        detect_app_manifest(multi)

    # No manifest -> DiffError
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(DiffError):
        detect_app_manifest(empty)

    # Nonexistent directory -> DiffError
    with pytest.raises(DiffError):
        detect_app_manifest(tmp_path / "does_not_exist")


# ---------------------------------------------------------------------------
# 2. JSON Canonicalization
# ---------------------------------------------------------------------------


def test_json_canonicalization_zero_drift_and_real_diff(tmp_path: Path) -> None:
    """Protobuf whitespace and key order produce zero drift; real edits fail."""
    remote = _write_files(
        tmp_path / "remote",
        {
            "app.json": (
                '{\n  "rootAgent": "root_agent",\n'
                '  "displayName": "SupportBot",\n'
                '  "modelSettings": {\n  },\n'
                '  "guardrails": [{\n    "a": 1,\n    "b": 2\n  }]\n}'
            )
        },
    )
    local = _write_files(
        tmp_path / "local",
        {
            "app.json": json.dumps(
                {
                    "displayName": "SupportBot",
                    "guardrails": [{"b": 2, "a": 1}],
                    "modelSettings": {},
                    "rootAgent": "root_agent",
                }
            )
        },
    )

    differ = AppDiffer(normalized=True)
    report = differ.diff_directories(local, remote)
    assert report.has_drift is False
    assert report.modified == []

    # Mutate a real field and verify diff direction (remote -> local)
    (local / "app.json").write_text(
        json.dumps(
            {
                "displayName": "SupportBot v2",
                "guardrails": [{"b": 2, "a": 1}],
                "modelSettings": {},
                "rootAgent": "root_agent",
            }
        ),
        encoding="utf-8",
    )
    drifted = differ.diff_directories(local, remote)
    assert drifted.has_drift is True
    assert len(drifted.modified) == 1
    fd = drifted.modified[0]
    assert fd.path == "app.json"
    assert fd.lines_added == 1
    assert fd.lines_removed == 1
    assert fd.chars_added > 0
    assert fd.chars_removed > 0
    diff_text = "\n".join(fd.diff_lines)
    assert "--- remote/app.json" in diff_text
    assert "+++ local/app.json" in diff_text
    assert '-  "displayName": "SupportBot",' in diff_text
    assert '+  "displayName": "SupportBot v2",' in diff_text


# ---------------------------------------------------------------------------
# 3. YAML Canonicalization & OpenAPI YAML Readability
# ---------------------------------------------------------------------------


def test_yaml_canonicalization_and_openapi_readability(tmp_path: Path) -> None:
    """Resource YAML canonicalizes cleanly; OpenAPI preserves readable order."""
    remote = _write_files(
        tmp_path / "remote",
        {
            "app.yaml": ("rootAgent: root_agent\ndisplayName: 'SupportBot'\n"),
            "agents/root_agent/root_agent.yaml": (
                "instruction: agents/root_agent/instruction.txt\n"
                "displayName: root_agent\n"
            ),
            "toolsets/orders/open_api_toolset/open_api_schema.yaml": (
                "openapi: 3.0.3\n"
                "info:\n"
                "  title: Orders API\n"
                "  version: '1.0'\n"
                "servers:\n"
                "  - url: 'https://api.example.com/v1'\n"
                "paths:\n"
                "  /orders:\n"
                "    get:\n"
                "      operationId: listOrders\n"
            ),
        },
    )
    local = _write_files(
        tmp_path / "local",
        {
            "app.yaml": ("displayName: SupportBot\nrootAgent: root_agent\n"),
            "agents/root_agent/root_agent.yaml": (
                "displayName: root_agent\n"
                "instruction: agents/root_agent/instruction.txt\n"
            ),
            # Semantically identical OpenAPI YAML with different quoting/spacing
            "toolsets/orders/open_api_toolset/open_api_schema.yaml": (
                "openapi: 3.0.3\n"
                "info:\n"
                '  title: "Orders API"\n'
                '  version: "1.0"\n'
                "servers:\n"
                "  - url: https://api.example.com/v1\n"
                "paths:\n"
                "  /orders:\n"
                "    get:\n"
                "      operationId: listOrders\n"
            ),
        },
    )

    differ = AppDiffer(normalized=True)
    clean = differ.diff_directories(local, remote)
    assert clean.has_drift is False

    # Real edit to OpenAPI schema keeps readable order (openapi before paths)
    schema_path = (
        local / "toolsets/orders/open_api_toolset/open_api_schema.yaml"
    )
    schema_path.write_text(
        "openapi: 3.0.3\n"
        "info:\n"
        "  title: Orders API\n"
        "  version: '1.0'\n"
        "servers:\n"
        "  - url: https://api-v2.example.com/v1\n"
        "paths:\n"
        "  /orders:\n"
        "    get:\n"
        "      operationId: listOrders\n",
        encoding="utf-8",
    )
    drifted = differ.diff_directories(local, remote)
    assert drifted.has_drift is True
    assert [f.path for f in drifted.modified] == [
        "toolsets/orders/open_api_toolset/open_api_schema.yaml"
    ]
    diff_blob = "\n".join(drifted.modified[0].diff_lines)
    assert "api-v2.example.com" in diff_blob
    # Readable OpenAPI section order preserved (info/servers appear before paths)
    assert diff_blob.find("servers:") < diff_blob.find("paths:")


# ---------------------------------------------------------------------------
# 4. UUID "name" Stripping vs Non-UUID Drift
# ---------------------------------------------------------------------------


def test_uuid_name_stripping_and_non_uuid_detection(tmp_path: Path) -> None:
    """UUID and CES-UUID resource names strip; non-UUID names detect drift."""
    uuid_a = "11111111-2222-3333-4444-555555555555"
    uuid_b = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    child_uuid_a = "12345678-1234-1234-1234-1234567890ab"
    child_uuid_b = "abcdef12-5678-5678-5678-1234567890cd"

    assert UUID_RE.match(uuid_a)
    assert CES_UUID_RESOURCE_RE.match(f"projects/p1/locations/us/apps/{uuid_a}")
    assert CES_UUID_RESOURCE_RE.match(
        f"projects/p1/locations/us/apps/custom-app-id/agents/{child_uuid_a}"
    )

    remote = _write_files(
        tmp_path / "remote",
        {
            "app.json": json.dumps(
                {
                    "name": f"projects/proj-prod/locations/us/apps/{uuid_a}",
                    "displayName": "SupportBot",
                }
            ),
            "agents/root_agent/root_agent.json": json.dumps(
                {
                    "name": (
                        "projects/proj-prod/locations/us/apps/my-named-app/"
                        f"agents/{child_uuid_a}"
                    ),
                    "displayName": "root_agent",
                }
            ),
            "tools/lookup/lookup.json": json.dumps(
                {
                    "name": uuid_a,
                    "displayName": "lookup",
                }
            ),
            "guardrails/safe/safe.json": json.dumps(
                {
                    "name": uuid_a,
                    "displayName": "safe",
                }
            ),
        },
    )
    local = _write_files(
        tmp_path / "local",
        {
            "app.json": json.dumps(
                {
                    "name": f"projects/proj-dev/locations/us/apps/{uuid_b}",
                    "displayName": "SupportBot",
                }
            ),
            "agents/root_agent/root_agent.json": json.dumps(
                {
                    "name": (
                        "projects/proj-dev/locations/us/apps/my-dev-app/"
                        f"agents/{child_uuid_b}"
                    ),
                    "displayName": "root_agent",
                }
            ),
            "tools/lookup/lookup.json": json.dumps(
                {
                    "name": uuid_b,
                    "displayName": "lookup",
                }
            ),
            "guardrails/safe/safe.json": json.dumps(
                {
                    "name": uuid_b,
                    "displayName": "safe",
                }
            ),
        },
    )

    differ = AppDiffer(normalized=True)
    assert differ.diff_directories(local, remote).has_drift is False

    # Non-UUID name change MUST be detected as drift
    (local / "tools/lookup/lookup.json").write_text(
        json.dumps({"name": "lookup_v2", "displayName": "lookup"}),
        encoding="utf-8",
    )
    (remote / "tools/lookup/lookup.json").write_text(
        json.dumps({"name": "lookup_v1", "displayName": "lookup"}),
        encoding="utf-8",
    )
    drifted = differ.diff_directories(local, remote)
    assert drifted.has_drift is True
    assert [f.path for f in drifted.modified] == ["tools/lookup/lookup.json"]


# ---------------------------------------------------------------------------
# 5. "default": null Stripping vs Real Default Value Change
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["json", "yaml"])
def test_null_default_stripping_vs_real_default_change(
    tmp_path: Path, fmt: str
) -> None:
    """Strips schema.default=None in app.{json,yaml}, preserves real values."""
    filename = f"app.{fmt}"

    def _dump(data: dict[str, Any]) -> str:
        return (
            json.dumps(data, indent=2)
            if fmt == "json"
            else yaml.safe_dump(data)
        )

    remote_data = {
        "displayName": "SupportBot",
        "variableDeclarations": [
            {
                "name": "customer_tier",
                "schema": {"type": "STRING", "default": None},
            },
            {
                "name": "retry_count",
                "schema": {"type": "INTEGER", "default": 0},
            },
        ],
    }
    local_same = {
        "displayName": "SupportBot",
        "variableDeclarations": [
            {
                "name": "customer_tier",
                "schema": {"type": "STRING"},
            },
            {
                "name": "retry_count",
                "schema": {"type": "INTEGER", "default": 0},
            },
        ],
    }

    remote = _write_files(
        tmp_path / f"remote_{fmt}", {filename: _dump(remote_data)}
    )
    local = _write_files(
        tmp_path / f"local_{fmt}", {filename: _dump(local_same)}
    )

    differ = AppDiffer(normalized=True)
    assert differ.diff_directories(local, remote).has_drift is False

    # Non-null falsy defaults ("", 0, False) MUST NOT be stripped
    for real_default in ("", False, "gold"):
        local_changed = {
            "displayName": "SupportBot",
            "variableDeclarations": [
                {
                    "name": "customer_tier",
                    "schema": {"type": "STRING", "default": real_default},
                },
                {
                    "name": "retry_count",
                    "schema": {"type": "INTEGER", "default": 0},
                },
            ],
        }
        (local / filename).write_text(_dump(local_changed), encoding="utf-8")
        rep = differ.diff_directories(local, remote)
        assert rep.has_drift is True, (
            f"Failed to detect default={real_default!r}"
        )


# ---------------------------------------------------------------------------
# 6. $env_var Resolution & environment.json Pre-Partition Parity
# ---------------------------------------------------------------------------


def test_env_var_openapi_toolset_and_tool_parity_and_mismatch(
    tmp_path: Path,
) -> None:
    """OpenAPI toolset & tool $env_var resolve cleanly; URL mismatch caught."""
    url_a = "https://api-dev.example.com/v1"
    url_b = "https://api-prod.example.com/v1"

    def _build_env_app(root: Path, url: str) -> Path:
        return _write_files(
            root,
            {
                "app.json": json.dumps({"displayName": "SupportBot"}),
                "toolsets/orders_ts/orders_ts.json": json.dumps(
                    {
                        "displayName": "orders_ts",
                        "openApiToolset": {
                            "openApiSchema": (
                                "toolsets/orders_ts/open_api_toolset/"
                                "open_api_schema.yaml"
                            ),
                        },
                    }
                ),
                "toolsets/orders_ts/open_api_toolset/open_api_schema.yaml": (
                    "openapi: 3.0.3\n"
                    "info:\n"
                    "  title: Orders\n"
                    "  version: '1.0'\n"
                    "servers:\n"
                    "  - url: $env_var\n"
                    "paths: {}\n"
                ),
                "tools/billing_tool/billing_tool.json": json.dumps(
                    {
                        "displayName": "billing_tool",
                        "openApiTool": {
                            "name": "billing_tool",
                            "openApiSchema": (
                                "tools/billing_tool/open_api_tool/"
                                "open_api_schema.yaml"
                            ),
                        },
                    }
                ),
                "tools/billing_tool/open_api_tool/open_api_schema.yaml": (
                    "openapi: 3.0.3\n"
                    "info:\n"
                    "  title: Billing\n"
                    "  version: '1.0'\n"
                    "servers:\n"
                    "  - url: $env_var\n"
                    "paths: {}\n"
                ),
                "environment.json": json.dumps(
                    {
                        "toolsets": {
                            "orders_ts": {"openApiToolset": {"url": url}}
                        },
                        "tools": {
                            "billing_tool": {"openApiTool": {"url": url}}
                        },
                    }
                ),
            },
        )

    local_src = _build_env_app(tmp_path / "local_src", url_a)
    remote_src = _build_env_app(tmp_path / "remote_src", url_a)

    differ = AppDiffer(normalized=True)
    report_same, _ = differ.diff_app(local_src, remote_dir=remote_src)
    assert report_same.has_drift is False

    # Override via --env-file with URL B -> catches drift in environment.json & schemas
    env_b = tmp_path / "prod.env.json"
    env_b.write_text(
        json.dumps(
            {
                "toolsets": {"orders_ts": {"openApiToolset": {"url": url_b}}},
                "tools": {"billing_tool": {"openApiTool": {"url": url_b}}},
            }
        ),
        encoding="utf-8",
    )
    report_diff, _ = differ.diff_app(
        local_src, remote_dir=remote_src, env_file=env_b
    )
    assert report_diff.has_drift is True
    assert report_diff.env_file_applied is True
    mod_paths = {f.path for f in report_diff.modified}
    assert "environment.json" in mod_paths
    assert (
        "toolsets/orders_ts/open_api_toolset/open_api_schema.yaml" in mod_paths
    )
    assert "tools/billing_tool/open_api_tool/open_api_schema.yaml" in mod_paths

    # Verify original local_src and remote_src were never mutated
    assert "$env_var" in (
        local_src / "toolsets/orders_ts/open_api_toolset/open_api_schema.yaml"
    ).read_text(encoding="utf-8")
    assert "$env_var" in (
        remote_src / "toolsets/orders_ts/open_api_toolset/open_api_schema.yaml"
    ).read_text(encoding="utf-8")


def test_env_var_app_variables_and_two_level_booleans_pre_partition_omission(
    tmp_path: Path,
) -> None:
    """Client-side-only environment.json is omitted pre-partition when empty."""
    local_src = _write_files(
        tmp_path / "local_src",
        {
            "app.json": json.dumps(
                {
                    "displayName": "SupportBot",
                    "variableDeclarations": [
                        {
                            "name": "env_name",
                            "schema": {"type": "STRING", "default": "$env_var"},
                        }
                    ],
                    "loggingSettings": {
                        "bigqueryExportSettings": {"enabled": "$env_var"}
                    },
                }
            ),
            "tools/orders_api/orders_api.json": json.dumps(
                {
                    "displayName": "orders_api",
                    "openApiTool": {
                        "name": "orders_api",
                        "ignoreUnknownFields": "$env_var",
                    },
                }
            ),
        },
    )

    # Remote export has concrete resolved values and NO environment.json
    remote_src = _write_files(
        tmp_path / "remote_src",
        {
            "app.json": json.dumps(
                {
                    "displayName": "SupportBot",
                    "variableDeclarations": [
                        {
                            "name": "env_name",
                            "schema": {"type": "STRING", "default": "staging"},
                        }
                    ],
                    "loggingSettings": {
                        "bigqueryExportSettings": {"enabled": True}
                    },
                }
            ),
            "tools/orders_api/orders_api.json": json.dumps(
                {
                    "displayName": "orders_api",
                    "openApiTool": {
                        "name": "orders_api",
                        "ignoreUnknownFields": True,
                    },
                }
            ),
        },
    )

    env_match = tmp_path / "match.env.json"
    env_match.write_text(
        json.dumps(
            {
                "app": {
                    "variableDeclarations": [
                        {
                            "name": "env_name",
                            "schema": {"type": "STRING", "default": "staging"},
                        }
                    ],
                    "loggingSettings": {
                        "bigqueryExportSettings": {"enabled": True}
                    },
                },
                "tools": {
                    "orders_api": {"openApiTool": {"ignoreUnknownFields": True}}
                },
            }
        ),
        encoding="utf-8",
    )

    differ = AppDiffer(normalized=True)
    report_ok, _ = differ.diff_app(
        local_src, remote_dir=remote_src, env_file=env_match
    )
    assert report_ok.has_drift is False
    assert report_ok.only_in_local == []

    # Changing variable value produces drift ONLY on app.json (no bogus env file)
    env_mismatch = tmp_path / "mismatch.env.json"
    env_mismatch.write_text(
        json.dumps(
            {
                "app": {
                    "variableDeclarations": [
                        {
                            "name": "env_name",
                            "schema": {"type": "STRING", "default": "prod"},
                        }
                    ],
                    "loggingSettings": {
                        "bigqueryExportSettings": {"enabled": True}
                    },
                },
                "tools": {
                    "orders_api": {"openApiTool": {"ignoreUnknownFields": True}}
                },
            }
        ),
        encoding="utf-8",
    )
    report_diff, _ = differ.diff_app(
        local_src, remote_dir=remote_src, env_file=env_mismatch
    )
    assert report_diff.has_drift is True
    assert report_diff.only_in_local == []
    assert [f.path for f in report_diff.modified] == ["app.json"]


def test_missing_env_file_and_unresolved_env_var_raise_diff_error(
    tmp_path: Path,
) -> None:
    """Missing --env-file and unresolved local $env_var fail fast."""
    local_src = _write_files(
        tmp_path / "local_src",
        {
            "app.json": json.dumps(
                {
                    "displayName": "SupportBot",
                    "variableDeclarations": [
                        {
                            "name": "api_region",
                            "schema": {"type": "STRING", "default": "$env_var"},
                        }
                    ],
                }
            )
        },
    )

    with pytest.raises(DiffError, match="Environment file not found"):
        stage_local_app(
            local_src,
            tmp_path / "stage_missing",
            env_file=tmp_path / "nope.json",
        )

    with pytest.raises(DiffError, match=r"\$env_var"):
        stage_local_app(local_src, tmp_path / "stage_unresolved")


# ---------------------------------------------------------------------------
# 7. --raw Mode
# ---------------------------------------------------------------------------


def test_raw_mode_disables_all_normalizations(tmp_path: Path) -> None:
    """normalized=False surfaces JSON formatting, UUIDs, null defaults, CRLF."""
    uuid_a = "11111111-2222-3333-4444-555555555555"
    uuid_b = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

    remote = _write_files(
        tmp_path / "remote",
        {
            "app.json": json.dumps(
                {
                    "name": uuid_a,
                    "displayName": "SupportBot",
                    "variableDeclarations": [
                        {
                            "name": "x",
                            "schema": {"type": "STRING", "default": None},
                        }
                    ],
                }
            ),
            "global_instruction.txt": b"Be helpful.\r\n",
        },
    )
    local = _write_files(
        tmp_path / "local",
        {
            "app.json": json.dumps(
                {
                    "displayName": "SupportBot",
                    "name": uuid_b,
                    "variableDeclarations": [
                        {"name": "x", "schema": {"type": "STRING"}}
                    ],
                },
                indent=2,
            ),
            "global_instruction.txt": b"Be helpful.\n",
        },
    )

    assert (
        AppDiffer(normalized=True).diff_directories(local, remote).has_drift
        is False
    )

    raw_report = AppDiffer(normalized=False).diff_directories(local, remote)
    assert raw_report.has_drift is True
    assert raw_report.normalized is False
    assert {f.path for f in raw_report.modified} == {
        "app.json",
        "global_instruction.txt",
    }


# ---------------------------------------------------------------------------
# 8. --evals auto | include | ignore
# ---------------------------------------------------------------------------


def test_evals_modes_auto_include_ignore(tmp_path: Path) -> None:
    """--evals auto skips remote-only evals, diffs when local tracks evals."""
    local = _make_minimal_json_app(tmp_path / "local")
    remote = _make_minimal_json_app(
        tmp_path / "remote",
        extra_files={
            "evaluations/smoke/smoke.json": '{"displayName": "smoke"}\n',
            "evaluationDatasets/ds1/ds1.json": '{"displayName": "ds1"}\n',
            "evaluationExpectations/ex1/ex1.json": '{"displayName": "ex1"}\n',
        },
    )

    # auto with no local evals -> skips and records skipped_eval_files
    auto_rep = AppDiffer(evals_mode="auto").diff_directories(local, remote)
    assert auto_rep.has_drift is False
    assert len(auto_rep.skipped_eval_files) == 3

    # include -> surfaces remote evals as only_in_remote
    inc_rep = AppDiffer(evals_mode="include").diff_directories(local, remote)
    assert inc_rep.has_drift is True
    assert len(inc_rep.only_in_remote) == 3
    assert inc_rep.skipped_eval_files == []

    # ignore -> skips remote evals
    ign_rep = AppDiffer(evals_mode="ignore").diff_directories(local, remote)
    assert ign_rep.has_drift is False
    assert len(ign_rep.skipped_eval_files) == 3

    # Add a local eval -> auto now diffs evals; ignore still skips
    _write_files(
        local,
        {"evaluations/local_only/local_only.json": '{"displayName": "l"}\n'},
    )
    auto_with_local = AppDiffer(evals_mode="auto").diff_directories(
        local, remote
    )
    assert auto_with_local.has_drift is True
    assert auto_with_local.skipped_eval_files == []
    assert [f.path for f in auto_with_local.only_in_local] == [
        "evaluations/local_only/local_only.json"
    ]

    ign_with_local = AppDiffer(evals_mode="ignore").diff_directories(
        local, remote
    )
    assert ign_with_local.has_drift is False
    assert len(ign_with_local.skipped_eval_files) == 4

    with pytest.raises(DiffError):
        AppDiffer(evals_mode="invalid_mode").diff_directories(local, remote)


# ---------------------------------------------------------------------------
# 9. --exclude Globs & CES valid_roots Scoping
# ---------------------------------------------------------------------------


def test_valid_roots_scoping_and_exclude_globs(tmp_path: Path) -> None:
    """Non-CES repo files are ignored; valid roots, dynamic remote roots, and globs work."""
    local = _make_minimal_json_app(
        tmp_path / "local",
        extra_files={
            "README.md": "# Internal docs\n",
            "deploy/release.py": "print('deploy')\n",
            ".github/workflows/ci.yml": "name: ci\n",
            "tests/test_bot.py": "def test_ok(): pass\n",
            "pythonEnvFiles/requirements.txt": "requests==2.32.0\n",
            "examples/demo/demo.json": '{"displayName": "demo"}\n',
            "futureCesDir/item.json": '{"v": 2}\n',
        },
    )
    remote = _make_minimal_json_app(
        tmp_path / "remote",
        extra_files={
            "pythonEnvFiles/requirements.txt": "requests==2.32.0\n",
            "examples/demo/demo.json": '{"displayName": "demo_old"}\n',
            "futureCesDir/item.json": '{"v": 1}\n',
        },
    )

    rep = AppDiffer().diff_directories(local, remote)
    # Non-CES files never appear in only_in_local
    assert rep.only_in_local == []
    # Dynamic remote top-level dir and CES examples dir ARE diffed
    assert {f.path for f in rep.modified} == {
        "examples/demo/demo.json",
        "futureCesDir/item.json",
    }

    # Exclude by directory prefix, relative path glob, and basename glob
    rep_excluded = AppDiffer(
        exclude_patterns=("examples/", "futureCesDir/*", "*.txt")
    ).diff_directories(local, remote)
    assert rep_excluded.has_drift is False


# ---------------------------------------------------------------------------
# 10. Python AST Symbol Extraction
# ---------------------------------------------------------------------------


def test_python_ast_symbol_extraction() -> None:
    """Extracts funcs, async funcs, methods, decorated funcs, classes, consts, <module>."""
    remote_code = (
        "import os\n"
        "\n"
        "TIMEOUT = 10\n"
        "MAX_RETRIES: int = 3\n"
        "\n"
        "def old_helper() -> int:\n"
        "    return 1\n"
        "\n"
        "@staticmethod\n"
        "def decorated_fn(x: int) -> int:\n"
        "    return x + 1\n"
        "\n"
        "async def fetch_order(order_id: str) -> dict:\n"
        "    return {'id': order_id}\n"
        "\n"
        "class OrderClient:\n"
        "    BASE = 'https://a.example.com'\n"
        "\n"
        "    def get(self, oid: str) -> str:\n"
        "        return oid\n"
        "\n"
        "    async def aget(self, oid: str) -> str:\n"
        "        return oid\n"
    )
    local_code = (
        "import os\n"
        "import sys\n"
        "\n"
        "TIMEOUT = 30\n"
        "MAX_RETRIES: int = 5\n"
        "\n"
        "def new_helper() -> int:\n"
        "    return 2\n"
        "\n"
        "@classmethod\n"
        "def decorated_fn(x: int) -> int:\n"
        "    return x + 1\n"
        "\n"
        "async def fetch_order(order_id: str) -> dict:\n"
        "    return {'id': order_id, 'ok': True}\n"
        "\n"
        "class OrderClient:\n"
        "    BASE = 'https://b.example.com'\n"
        "\n"
        "    def get(self, oid: str) -> str:\n"
        "        return f'order:{oid}'\n"
        "\n"
        "    async def aget(self, oid: str) -> str:\n"
        "        return oid\n"
    )

    syms = diff_python_symbols(remote_code, local_code)
    by_name = {s.name: (s.kind, s.status) for s in syms}

    assert by_name["TIMEOUT"] == ("const", "modified")
    assert by_name["MAX_RETRIES"] == ("const", "modified")
    assert by_name["new_helper()"] == ("func", "added")
    assert by_name["old_helper()"] == ("func", "removed")
    assert by_name["decorated_fn()"] == ("func", "modified")
    assert by_name["fetch_order()"] == ("func", "modified")
    assert by_name["class OrderClient"] == ("class", "modified")
    assert by_name["OrderClient.get()"] == ("method", "modified")
    assert "OrderClient.aget()" not in by_name
    assert by_name["<module>"] == ("module", "modified")


def test_python_ast_syntax_error_fallback() -> None:
    """SyntaxError in Python source falls back cleanly to empty symbol list."""
    assert diff_python_symbols("def ok(): pass\n", "def broken(:\n") == []
    assert diff_python_symbols("def broken(:\n", "def ok(): pass\n") == []


# ---------------------------------------------------------------------------
# 11. JSON & YAML Symbol Extraction
# ---------------------------------------------------------------------------


def test_json_and_yaml_symbol_extraction() -> None:
    """Extracts app variableDeclarations (incl. None vs list) & nested dict keys."""
    # Adding first variable (None -> list)
    remote_app = json.dumps({"displayName": "SupportBot"})
    local_app = json.dumps(
        {
            "displayName": "SupportBot",
            "variableDeclarations": [
                {
                    "name": "region",
                    "schema": {"type": "STRING", "default": "us"},
                }
            ],
        }
    )
    syms_add = diff_file_symbols("app.json", remote_app, local_app)
    assert [(s.name, s.kind, s.status) for s in syms_add] == [
        ("variable:region", "variable", "added")
    ]

    # Removing last variable (list -> None)
    syms_rem = diff_file_symbols("app.json", local_app, remote_app)
    assert [(s.name, s.kind, s.status) for s in syms_rem] == [
        ("variable:region", "variable", "removed")
    ]

    # Modifying, adding, removing variables in app.yaml
    remote_yaml = yaml.safe_dump(
        {
            "displayName": "SupportBot",
            "variableDeclarations": [
                {
                    "name": "tier",
                    "schema": {"type": "STRING", "default": "free"},
                },
                {
                    "name": "legacy",
                    "schema": {"type": "BOOLEAN", "default": False},
                },
            ],
        }
    )
    local_yaml = yaml.safe_dump(
        {
            "displayName": "SupportBot",
            "variableDeclarations": [
                {
                    "name": "tier",
                    "schema": {"type": "STRING", "default": "pro"},
                },
                {
                    "name": "region",
                    "schema": {"type": "STRING", "default": "eu"},
                },
            ],
        }
    )
    yaml_syms = {
        s.name: (s.kind, s.status)
        for s in diff_file_symbols("app.yaml", remote_yaml, local_yaml)
    }
    assert yaml_syms == {
        "variable:tier": ("variable", "modified"),
        "variable:region": ("variable", "added"),
        "variable:legacy": ("variable", "removed"),
    }

    # Nested dict 1-level drill-down (environment.json & tool config)
    env_remote = json.dumps(
        {
            "toolsets": {
                "orders_ts": {
                    "openApiToolset": {"url": "https://a.example.com"}
                },
                "old_ts": {
                    "openApiToolset": {"url": "https://old.example.com"}
                },
            }
        }
    )
    env_local = json.dumps(
        {
            "toolsets": {
                "orders_ts": {
                    "openApiToolset": {"url": "https://b.example.com"}
                },
            }
        }
    )
    env_syms = {
        s.name: (s.kind, s.status)
        for s in diff_file_symbols("environment.json", env_remote, env_local)
    }
    assert env_syms == {
        "toolsets.orders_ts": ("key", "modified"),
        "toolsets.old_ts": ("key", "removed"),
    }

    tool_remote = json.dumps(
        {"pythonFunction": {"name": "lookup", "description": "Old desc"}}
    )
    tool_local = json.dumps(
        {"pythonFunction": {"name": "lookup", "description": "New desc"}}
    )
    tool_syms = diff_file_symbols(
        "tools/lookup/lookup.json", tool_remote, tool_local
    )
    assert [(s.name, s.kind, s.status) for s in tool_syms] == [
        ("pythonFunction.description", "key", "modified")
    ]

    # Unsupported extension & invalid JSON return []
    assert diff_file_symbols("global_instruction.txt", "a", "b") == []
    assert diff_file_symbols("app.json", "{bad", "{}") == []


# ---------------------------------------------------------------------------
# 12. Git --ref Staging
# ---------------------------------------------------------------------------


def test_git_ref_staging_commits_dirty_tree_and_injection_guard(
    tmp_path: Path,
) -> None:
    """Git --ref extracts exact commit via git archive and blocks option injection."""
    repo = tmp_path / "repo"
    app_sub = repo / "apps" / "SupportBot"
    _make_minimal_json_app(app_sub)

    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "v1 baseline")

    # Feature branch with instruction edit
    _git(repo, "checkout", "-b", "feature")
    (app_sub / "global_instruction.txt").write_text(
        "Feature branch instruction.\n", encoding="utf-8"
    )
    _git(repo, "commit", "-am", "v2 feature")

    # Switch back to main and leave working tree dirty
    _git(repo, "checkout", "main")
    (app_sub / "global_instruction.txt").write_text(
        "Uncommitted dirty edit.\n", encoding="utf-8"
    )

    remote_v1 = _make_minimal_json_app(tmp_path / "remote_v1")

    # describe_local_source checks
    wt_desc = describe_local_source(app_sub)
    assert "[dirty]" in wt_desc
    assert "main" in wt_desc

    ref_desc = describe_local_source(app_sub, ref="main")
    assert ref_desc.startswith("git ref main (")

    differ = AppDiffer(normalized=True)

    # Dirty working tree drifts against remote_v1
    rep_dirty, _ = differ.diff_app(app_sub, remote_dir=remote_v1)
    assert rep_dirty.has_drift is True
    assert rep_dirty.app_manifest_rel == "apps/SupportBot/app.json"

    # --ref main matches remote_v1 with consistent repo-relative app_manifest_rel
    rep_main, _ = differ.diff_app(app_sub, remote_dir=remote_v1, ref="main")
    assert rep_main.has_drift is False
    assert rep_main.app_manifest_rel == "apps/SupportBot/app.json"

    # --ref feature sees feature commit diff
    rep_feat, _ = differ.diff_app(app_sub, remote_dir=remote_v1, ref="feature")
    assert rep_feat.has_drift is True
    assert [f.path for f in rep_feat.modified] == ["global_instruction.txt"]

    # Invalid ref raises DiffError
    with pytest.raises(DiffError):
        differ.diff_app(app_sub, remote_dir=remote_v1, ref="nonexistent-ref")

    # Leading '-' option injection rejected in both describe and stage
    with pytest.raises(DiffError):
        describe_local_source(app_sub, ref="--upload-pack=evil")
    with pytest.raises(DiffError):
        stage_local_app(app_sub, tmp_path / "stage_bad_ref", ref="-n")


# ---------------------------------------------------------------------------
# 13. --stage-cmd Isolation & Quote-Aware {app_dir}
# ---------------------------------------------------------------------------


def test_stage_cmd_isolation_quote_aware_and_error(tmp_path: Path) -> None:
    """--stage-cmd runs on temp copy only, handles spaces/quotes, fails cleanly."""
    source = _make_minimal_json_app(tmp_path / "my app dir")
    stage_root = tmp_path / "stage with spaces"

    # Test both quoted "{app_dir}/global_instruction.txt" and unquoted {app_dir}
    cmd = (
        'python3 -c "import os, pathlib, sys; '
        "p = pathlib.Path(sys.argv[1]); "
        "assert os.environ['CXAS_STAGE_APP_DIR'] == str(p); "
        "assert os.environ['CXAS_STAGE_ROOT']; "
        "pathlib.Path(sys.argv[2]).write_text('Transformed!\\n', encoding='utf-8')\" "
        '{app_dir} "{app_dir}/global_instruction.txt"'
    )
    staged_dir, _, _, _ = stage_local_app(source, stage_root, stage_cmd=cmd)

    assert (staged_dir / "global_instruction.txt").read_text(
        encoding="utf-8"
    ) == "Transformed!\n"
    # Original working tree untouched!
    assert (source / "global_instruction.txt").read_text(
        encoding="utf-8"
    ) == "Always be helpful and concise.\n"

    # Non-zero exit raises DiffError
    with pytest.raises(DiffError, match="--stage-cmd failed"):
        stage_local_app(
            source,
            tmp_path / "stage_fail",
            stage_cmd="python3 -c 'import sys; sys.stderr.write(\"boom\"); sys.exit(3)'",
        )


# ---------------------------------------------------------------------------
# 14. Edge Cases: Binary, Empty, CRLF/EOF, Zip-Slip, Tar-Slip
# ---------------------------------------------------------------------------


def test_binary_empty_crlf_and_eof_edge_cases(tmp_path: Path) -> None:
    """Handles binary files, empty files, CRLF/CR, and missing EOF newline."""
    remote = _write_files(
        tmp_path / "remote",
        {
            "app.json": '{"displayName": "SupportBot"}\n',
            "global_instruction.txt": b"Line 1\r\nLine 2",
            "pythonEnvFiles/empty.txt": b"",
            "pythonEnvFiles/same.bin": b"\x00\x01\x02\xff",
            "pythonEnvFiles/diff.bin": b"\x00\x01\x02",
            "pythonEnvFiles/bad_utf8.dat": b"\x80\x81\x82",
        },
    )
    local = _write_files(
        tmp_path / "local",
        {
            "app.json": '{"displayName": "SupportBot"}',
            "global_instruction.txt": b"Line 1\nLine 2\n",
            "pythonEnvFiles/empty.txt": b"",
            "pythonEnvFiles/same.bin": b"\x00\x01\x02\xff",
            "pythonEnvFiles/diff.bin": b"\x00\x01\x03",
            "pythonEnvFiles/bad_utf8.dat": b"\x80\x81\x83",
        },
    )

    rep = AppDiffer(normalized=True).diff_directories(local, remote)
    assert rep.has_drift is True
    mod_by_path = {f.path: f for f in rep.modified}
    assert set(mod_by_path) == {
        "pythonEnvFiles/diff.bin",
        "pythonEnvFiles/bad_utf8.dat",
    }
    for rel, fd in mod_by_path.items():
        assert fd.binary is True
        assert fd.lines_added == 0
        assert fd.lines_removed == 0
        assert fd.chars_added == 0
        assert fd.chars_removed == 0
        assert fd.symbols == []
        assert (
            f"Binary files remote/{rel} and local/{rel} differ" in fd.diff_lines
        )


def test_zip_slip_and_symlink_protection_in_export_remote_app(
    tmp_path: Path,
) -> None:
    """export_remote_app rejects path traversal and symlink entries in ZIP."""

    def _mock_apps(zip_bytes: bytes) -> MagicMock:
        apps = MagicMock()
        op = MagicMock()
        op.result.return_value = types.SimpleNamespace(app_content=zip_bytes)
        apps.export_app.return_value = op
        return apps

    # 1. Path traversal (../evil.txt)
    evil_zip = _make_zip_bytes({"app.json": "{}", "../evil.txt": "pwned"})
    with pytest.raises(DiffError):
        export_remote_app(
            _mock_apps(evil_zip),
            "projects/p/locations/us/apps/a",
            tmp_path / "dest_traversal",
        )
    assert not (tmp_path / "evil.txt").exists()

    # 2. Symlink entry in ZIP
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("app.json", "{}")
        info = zipfile.ZipInfo("link.txt")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(DiffError):
        export_remote_app(
            _mock_apps(buf.getvalue()),
            "projects/p/locations/us/apps/a",
            tmp_path / "dest_symlink",
        )

    # 3. Empty app_content raises DiffError
    empty_apps = _mock_apps(b"")
    with pytest.raises(DiffError):
        export_remote_app(
            empty_apps,
            "projects/p/locations/us/apps/a",
            tmp_path / "dest_empty",
        )


def test_tar_slip_and_symlink_protection_in_git_archive_staging(
    tmp_path: Path,
) -> None:
    """Git archive extraction rejects ../ path traversal and symlink members."""
    repo = tmp_path / "repo"
    _make_minimal_json_app(repo)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")

    def _build_malicious_tar(*, symlink: bool) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            if symlink:
                ti = tarfile.TarInfo(name="bad_link")
                ti.type = tarfile.SYMTYPE
                ti.linkname = "/etc/passwd"
                tf.addfile(ti)
            else:
                data = b"pwned"
                ti = tarfile.TarInfo(name="../escaped.txt")
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
        return buf.getvalue()

    real_run = subprocess.run

    for is_symlink in (False, True):
        malicious_bytes = _build_malicious_tar(symlink=is_symlink)

        def _fake_run(
            cmd: Any,
            *args: Any,
            _payload: bytes = malicious_bytes,
            **kwargs: Any,
        ) -> Any:
            if isinstance(cmd, list) and "archive" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=_payload, stderr=b""
                )
            return real_run(cmd, *args, **kwargs)

        with (
            patch(
                "cxas_scrapi.core.diff.subprocess.run", side_effect=_fake_run
            ),
            pytest.raises(DiffError),
        ):
            stage_local_app(
                repo, tmp_path / f"stage_tar_{is_symlink}", ref="main"
            )
    assert not (tmp_path / "escaped.txt").exists()


# ---------------------------------------------------------------------------
# 15. Changelog Attachment, --remote-dir Wrapper, & keep_temp Lifecycle
# ---------------------------------------------------------------------------


def test_fetch_recent_changelogs_author_and_dict_fallback() -> None:
    """Maps CES protobuf `author` and dict fallback, sorts descending, limits."""
    ts_old = datetime.datetime(
        2026, 1, 1, 10, 0, 0, tzinfo=datetime.timezone.utc
    )
    ts_new = datetime.datetime(
        2026, 1, 2, 12, 30, 0, tzinfo=datetime.timezone.utc
    )

    proto_entry = types.SimpleNamespace(
        display_name="root_agent",
        action="UPDATE",
        author="alice@example.com",
        create_time=ts_new,
        resource_type="Agent",
    )
    dict_entry = {
        "displayName": "lookup_order",
        "action": "CREATE",
        "actor": "bob@example.com",
        "create_time": ts_old.isoformat(),
        "resourceType": "Tool",
    }
    oldest_entry = types.SimpleNamespace(
        display_name="SupportBot",
        action="UPDATE",
        author="carol@example.com",
        create_time="2025-12-31T00:00:00+00:00",
        resource_type="App",
    )

    mock_client = MagicMock()
    mock_client.list_changelogs.return_value = [
        oldest_entry,
        dict_entry,
        proto_entry,
    ]

    with patch(
        "cxas_scrapi.core.changelogs.Changelogs", return_value=mock_client
    ) as mock_cls:
        hints = fetch_recent_changelogs(
            "projects/p/locations/us/apps/a", limit=2
        )

    mock_cls.assert_called_once_with(
        app_name="projects/p/locations/us/apps/a", creds=None
    )
    assert len(hints) == 2
    assert hints[0].actor == "alice@example.com"
    assert hints[0].display_name == "root_agent"
    assert hints[1].actor == "bob@example.com"
    assert hints[1].display_name == "lookup_order"


def test_remote_dir_wrapper_discovery_mutual_exclusion_and_keep_temp(
    tmp_path: Path,
) -> None:
    """--remote-dir discovers wrapper app dir, enforces exclusivity, honors keep_temp."""
    local = _make_minimal_json_app(tmp_path / "local_app")
    # Wrapper directory mimicking `cxas pull --target-dir`
    remote_wrapper = tmp_path / "pulled_wrapper"
    _make_minimal_json_app(remote_wrapper / "SupportBot")

    differ = AppDiffer(full_new_files=True)
    report, kept = differ.diff_app(
        local, remote_dir=remote_wrapper, keep_temp=False
    )
    assert report.has_drift is False
    assert kept is None
    assert report.remote_display_name == "SupportBot"
    assert report.remote_app is not None

    # keep_temp=True preserves work root; clean up afterward to avoid /tmp leaks
    kept_dir: Path | None = None
    try:
        report_kept, kept_dir = differ.diff_app(
            local, remote_dir=remote_wrapper, keep_temp=True
        )
        assert report_kept.has_drift is False
        assert kept_dir is not None
        assert kept_dir.is_dir()
    finally:
        if kept_dir is not None and kept_dir.exists():
            shutil.rmtree(kept_dir)

    # Mutual exclusions with remote_dir
    with pytest.raises(DiffError):
        differ.diff_app(
            local,
            remote_dir=remote_wrapper,
            app_name="projects/p/locations/us/apps/a",
        )
    with pytest.raises(DiffError):
        differ.diff_app(local, remote_dir=remote_wrapper, version_id="v1")
    with pytest.raises(DiffError):
        differ.diff_app(
            local, remote_dir=remote_wrapper, include_changelog=True
        )


def test_only_in_local_and_only_in_remote_with_full_new_files(
    tmp_path: Path,
) -> None:
    """Separates only_in_local vs only_in_remote with exact deltas & hunks."""
    local = _make_minimal_json_app(
        tmp_path / "local",
        extra_files={
            "tools/new_tool/new_tool.json": '{"displayName": "new"}\n'
        },
    )
    remote = _make_minimal_json_app(
        tmp_path / "remote",
        extra_files={
            "guardrails/old_guard/old_guard.json": '{"displayName": "old"}\n'
        },
    )

    rep_no_full = AppDiffer(full_new_files=False).diff_directories(
        local, remote
    )
    assert [f.path for f in rep_no_full.only_in_local] == [
        "tools/new_tool/new_tool.json"
    ]
    assert [f.path for f in rep_no_full.only_in_remote] == [
        "guardrails/old_guard/old_guard.json"
    ]
    assert rep_no_full.only_in_local[0].lines_added > 0
    assert rep_no_full.only_in_local[0].chars_added > 0
    assert rep_no_full.only_in_local[0].diff_lines == []
    assert rep_no_full.only_in_remote[0].lines_removed > 0
    assert rep_no_full.only_in_remote[0].chars_removed > 0
    assert rep_no_full.only_in_remote[0].diff_lines == []

    rep_full = AppDiffer(full_new_files=True).diff_directories(local, remote)
    assert any(
        "+++ local/tools/new_tool/new_tool.json" in line
        for line in rep_full.only_in_local[0].diff_lines
    )
    assert any(
        "--- remote/guardrails/old_guard/old_guard.json" in line
        for line in rep_full.only_in_remote[0].diff_lines
    )


# ---------------------------------------------------------------------------
# 16. Adversarial Edge-Case Regressions
# ---------------------------------------------------------------------------


def test_openapi_yaml_mixed_int_and_str_response_keys_no_crash(
    tmp_path: Path,
) -> None:
    """OpenAPI 3.0 YAML with int (200) + str ('default') keys does not crash."""
    base_oa = (
        "openapi: 3.0.0\n"
        "info:\n"
        "  title: Pets\n"
        "  version: '1.0'\n"
        "paths:\n"
        "  /pets:\n"
        "    get:\n"
        "      responses:\n"
        "        200:\n"
        "          description: OK\n"
        "        default:\n"
        "          description: Err\n"
    )
    remote = _write_files(
        tmp_path / "remote",
        {
            "app.json": '{"displayName": "Demo"}\n',
            "toolsets/petstore/open_api_schema.yaml": base_oa,
        },
    )
    local = _write_files(
        tmp_path / "local",
        {
            "app.json": '{"displayName": "Demo"}\n',
            "toolsets/petstore/open_api_schema.yaml": base_oa.replace(
                "description: OK", "description: OK Updated"
            ),
        },
    )

    report = AppDiffer(normalized=True).diff_directories(local, remote)
    assert report.has_drift is True
    assert [f.path for f in report.modified] == [
        "toolsets/petstore/open_api_schema.yaml"
    ]
    assert any(s.name == "paths./pets" for s in report.modified[0].symbols)


def test_yaml_symbols_mixed_nonstring_top_and_nested_keys() -> None:
    """YAML mappings with mixed int/bool/str keys extract symbols without TypeError."""
    remote = "name: test\n200: ok\non: true\nnested:\n  1: a\n  b: c\n"
    local = "name: test\n200: changed\non: false\nnested:\n  1: a2\n  b: c\n"
    syms = diff_file_symbols("tools/x/x.yaml", remote, local)
    names = {s.name for s in syms}
    assert "200" in names
    assert "True" in names
    assert "nested.1" in names


def test_archive_rejects_dot_regular_file_as_diff_error(tmp_path: Path) -> None:
    """Regular archive members named '.' or './.' raise DiffError, not IsADirectoryError."""
    for bad_name in (".", "./."):
        # ZIP path via export_remote_app
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as zf:
            zf.writestr(zipfile.ZipInfo(bad_name), b"payload")
        mock_apps = MagicMock()
        mock_op = MagicMock()
        mock_op.result.return_value = types.SimpleNamespace(
            app_content=zbuf.getvalue()
        )
        mock_apps.export_app.return_value = mock_op
        with pytest.raises(DiffError):
            export_remote_app(
                mock_apps,
                "projects/p/locations/us/apps/a",
                tmp_path / f"zip_dot_{abs(hash(bad_name))}",
            )

    # TAR path via stage_local_app with mocked git archive payload
    repo = tmp_path / "repo_dot"
    _make_minimal_json_app(repo)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")

    real_run = subprocess.run
    for bad_name in (".", "./."):
        tbuf = io.BytesIO()
        with tarfile.open(fileobj=tbuf, mode="w") as tf:
            payload = b"payload"
            ti = tarfile.TarInfo(name=bad_name)
            ti.size = len(payload)
            tf.addfile(ti, io.BytesIO(payload))
        tar_bytes = tbuf.getvalue()

        def _fake_run(
            cmd: Any, *args: Any, _payload: bytes = tar_bytes, **kwargs: Any
        ) -> Any:
            if isinstance(cmd, list) and "archive" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=_payload, stderr=b""
                )
            return real_run(cmd, *args, **kwargs)

        with (
            patch(
                "cxas_scrapi.core.diff.subprocess.run", side_effect=_fake_run
            ),
            pytest.raises(DiffError),
        ):
            stage_local_app(
                repo,
                tmp_path / f"tar_dot_{abs(hash(bad_name))}",
                ref="main",
            )


def test_exclude_directory_prefix_without_trailing_slash(
    tmp_path: Path,
) -> None:
    """--exclude dir without trailing slash matches subdir files but not sibling prefix."""
    local = _make_minimal_json_app(
        tmp_path / "local",
        extra_files={
            "agents/experimental/agent.json": '{"displayName": "exp_new"}\n',
            "agents/experimental_v2/agent.json": '{"displayName": "v2_new"}\n',
        },
    )
    remote = _make_minimal_json_app(
        tmp_path / "remote",
        extra_files={
            "agents/experimental/agent.json": '{"displayName": "exp_old"}\n',
            "agents/experimental_v2/agent.json": '{"displayName": "v2_old"}\n',
        },
    )

    rep = AppDiffer(exclude_patterns=("agents/experimental",)).diff_directories(
        local, remote
    )
    assert rep.has_drift is True
    assert [f.path for f in rep.modified] == [
        "agents/experimental_v2/agent.json"
    ]


def test_json_yaml_and_openapi_distinguish_bool_from_int(
    tmp_path: Path,
) -> None:
    """bool vs int (1 vs True, 0 vs False) is detected in symbols and OpenAPI equality."""
    json_syms = diff_file_symbols(
        "tools/x/x.json",
        '{"flag": 1, "nested": {"v": 0}}',
        '{"flag": true, "nested": {"v": false}}',
    )
    assert {s.name for s in json_syms} == {"flag", "nested.v"}

    yaml_syms = diff_file_symbols(
        "tools/x/x.yaml",
        "flag: 1\nnested:\n  v: 0\n",
        "flag: true\nnested:\n  v: false\n",
    )
    assert {s.name for s in yaml_syms} == {"flag", "nested.v"}

    local = _write_files(
        tmp_path / "local",
        {
            "app.json": '{"displayName": "A"}\n',
            "toolsets/ts/open_api_schema.yaml": (
                "openapi: 3.0.0\nx-flag: true\nx-zero: false\n"
            ),
        },
    )
    remote = _write_files(
        tmp_path / "remote",
        {
            "app.json": '{"displayName": "A"}\n',
            "toolsets/ts/open_api_schema.yaml": (
                "openapi: 3.0.0\nx-flag: 1\nx-zero: 0\n"
            ),
        },
    )
    rep = AppDiffer(normalized=True).diff_directories(local, remote)
    assert rep.has_drift is True
    assert [f.path for f in rep.modified] == [
        "toolsets/ts/open_api_schema.yaml"
    ]


def test_stage_cmd_escapes_quotes_dollars_and_spaces_in_app_dir(
    tmp_path: Path,
) -> None:
    """Quoted {app_dir} safely escapes single quotes, $, double quotes, and spaces."""
    for idx, dirname in enumerate(("Bob's App", "App$HOME", 'App "Quoted"')):
        src = _make_minimal_json_app(tmp_path / dirname)
        stage_root = tmp_path / f"stage_{idx}"
        cmd = (
            'python3 -c "import pathlib, sys; '
            "assert pathlib.Path(sys.argv[1]).is_file(); "
            "assert pathlib.Path(sys.argv[2]).is_file(); "
            'assert sys.argv[1] == sys.argv[2]" '
            "'{app_dir}/app.json' \"{app_dir}/app.json\""
        )
        staged, _, _, _ = stage_local_app(
            src, stage_root, stage_cmd=cmd, resolve_env_vars=False
        )
        assert (staged / "app.json").is_file()


def test_resource_yaml_mixed_type_keys_different_order_no_drift(
    tmp_path: Path,
) -> None:
    """Semantically identical resource YAML with mixed-type keys in different orders yields NO DRIFT."""
    remote = _write_files(
        tmp_path / "remote",
        {
            "app.yaml": "displayName: Demo\n",
            "tools/mixed/mixed.yaml": (
                "z: 1\n"
                "200: ok\n"
                "on: true\n"
                "null: nil\n"
                "nested:\n"
                "  b: two\n"
                "  10: ten\n"
                "  off: false\n"
            ),
        },
    )
    local = _write_files(
        tmp_path / "local",
        {
            "app.yaml": "displayName: Demo\n",
            "tools/mixed/mixed.yaml": (
                "null: nil\n"
                "on: true\n"
                "200: ok\n"
                "z: 1\n"
                "nested:\n"
                "  off: false\n"
                "  10: ten\n"
                "  b: two\n"
            ),
        },
    )

    differ = AppDiffer(normalized=True)
    assert differ.diff_directories(local, remote).has_drift is False

    # Mutating a mixed-type key value is still detected as drift
    (local / "tools/mixed/mixed.yaml").write_text(
        "null: nil\n"
        "on: true\n"
        "200: changed\n"
        "z: 1\n"
        "nested:\n"
        "  off: false\n"
        "  10: ten\n"
        "  b: two\n",
        encoding="utf-8",
    )
    drifted = differ.diff_directories(local, remote)
    assert drifted.has_drift is True
    assert [f.path for f in drifted.modified] == ["tools/mixed/mixed.yaml"]
