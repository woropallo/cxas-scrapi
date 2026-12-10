# cxas diff

`cxas diff` compares a local or Git-tracked CX Agent Studio app directory against a live app, a specific version snapshot, or an offline exported directory — without pushing changes, modifying your working tree, or invoking any LLMs.

Because `cxas diff` uses only read-only control-plane APIs (`ExportApp`, `ListApps`, `ListVersions`, and optionally `ListChangelogs`), it runs at **$0 LLM cost** and is safe to run interactively before every `cxas push` or automatically in CI/CD pipelines.

## Quickstart

Compare your local app directory against a live app:

```bash
cxas diff ./my-agent \
  --to "My Support Agent" \
  --project-id my-gcp-project \
  --location us-central1
```

Include full colorized unified diffs in the terminal:

```bash
cxas diff ./my-agent \
  --to projects/my-gcp-project/locations/us-central1/apps/abc123 \
  -v
```

Compare against a previously pulled local export completely offline (no GCP calls):

```bash
cxas diff ./my-agent --remote-dir ./exports/my-agent
```

## Usage

```
cxas diff [app_dir]
          [--app-dir PATH]
          [--to APP_NAME_OR_DISPLAY_NAME]
          [--project-id PROJECT]
          [--location LOCATION]
          [--version-id VERSION]
          [--ref GIT_REF]
          [--env-file PATH]
          [--stage-cmd CMD]
          [--remote-dir PATH]
          [-v | --verbose]
          [--format {text,markdown,json}]
          [--web]
          [--output PATH]
          [--raw]
          [--evals {auto,include,ignore}]
          [--exclude GLOB]
          [--changelog]
          [--full-new-files]
          [-U | --context N]
          [--no-fail-on-drift]
          [--keep-temp]
          [--no-color]
```

## Arguments

| Argument  | Required | Description                                                                                                                                                                    |
| --------- | -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `app_dir` | No       | Local app directory (or parent directory containing a single app folder with `app.json` or `app.yaml`). Defaults to `.` (current directory). Cannot conflict with `--app-dir`. |

## Options

| Option                 | Required | Default                                     | Description                                                                                                                                                                                                                                                                                                    |
| ---------------------- | -------- | ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--app-dir PATH`       | No       | `.` (current directory)                     | Path to the local app directory to compare. Equivalent to the positional `app_dir` argument; passing both with different paths exits with code `2`.                                                                                                                                                            |
| `--to TARGET`          | No\*     | `$CXAS_APP_ID`                              | Remote CX Agent Studio app to compare against. Accepts either a full resource name (`projects/{project}/locations/{location}/apps/{app}`) or a display name (e.g., `"My Support Agent"`). Mutually exclusive with `--remote-dir`.                                                                              |
| `--project-id PROJECT` | No\*\*   | `$GCP_PROJECT_ID` / `$GOOGLE_CLOUD_PROJECT` | GCP project ID. Required when `--to` is a display name rather than a full resource name; inferred automatically from a full resource name.                                                                                                                                                                     |
| `--location LOCATION`  | No\*\*   | `$CXAS_LOCATION`                            | GCP location (e.g., `global`, `us`, `us-central1`). Required when `--to` is a display name; inferred automatically from a full resource name.                                                                                                                                                                  |
| `--version-id VERSION` | No       | Live draft                                  | Compare against a specific app version snapshot instead of the live draft. Accepts a version display name (e.g., `v1.0`), bare version ID, or full version resource name. Mutually exclusive with `--remote-dir`.                                                                                              |
| `--ref GIT_REF`        | No       | Working tree                                | Stage the local app from a Git ref (branch, tag, or commit SHA) via `git archive` without touching or checking out your working tree.                                                                                                                                                                          |
| `--env-file PATH`      | No       | —                                           | Path to a JSON environment file injected as `environment.json` into the temporary staged copy to resolve `"$env_var"` placeholders (matching `cxas push --env-file`). Never mutates your local working tree.                                                                                                   |
| `--stage-cmd CMD`      | No       | —                                           | Shell command executed on the temporary staged app copy before diffing (for example, template rendering or code generation). `{app_dir}` is substituted with the staged directory path, and `CXAS_STAGE_APP_DIR` / `CXAS_STAGE_ROOT` are exported in the command environment. Never mutates your working tree. |
| `--remote-dir PATH`    | No\*     | —                                           | Compare against an offline exported app directory (such as output from `cxas pull`) with zero GCP network calls. Mutually exclusive with `--to`, `--version-id`, and `--changelog`.                                                                                                                            |
| `-v`, `--verbose`      | No       | `false`                                     | Include full unified diffs in `text` output or `"diff"` fields in `json` output.                                                                                                                                                                                                                               |
| `--format FORMAT`      | No       | `text`                                      | Output format: `text` (concise terminal summary), `markdown` (PR-comment-ready summary table and collapsible diff blocks), or `json` (machine-readable report).                                                                                                                                                |
| `--web`                | No       | `false`                                     | Generate a self-contained interactive HTML diff report (defaults to `./cxas-diff-report.html`, or `--output PATH`) and open it in a browser when running in an interactive desktop terminal.                                                                                                                   |
| `--output PATH`        | No       | —                                           | Write the rendered output (plain `text`, `markdown`, `json`, or HTML when combined with `--web`) to `PATH`, creating parent directories as needed.                                                                                                                                                             |
| `--raw`                | No       | `false`                                     | Disable semantic normalization and `"$env_var"` resolution to compare raw UTF-8 text and raw bytes directly. CES root scoping, `--evals`, and `--exclude` still apply.                                                                                                                                         |
| `--evals MODE`         | No       | `auto`                                      | Control how evaluation folders (`evaluations/`, `evaluationDatasets/`, `evaluationExpectations/`) are diffed: `auto` skips remote-only evaluations when local has none and diffs them when local tracks evaluations; `include` always diffs evaluations; `ignore` always skips evaluations.                    |
| `--exclude GLOB`       | No       | `[]`                                        | Repeatable glob pattern to exclude matching relative paths from both local and remote trees (supports full relative globs like `agents/*/instruction.txt`, basename globs like `*.md`, and directory prefixes like `examples/`).                                                                               |
| `--changelog`          | No       | `false`                                     | Fetch recent CES app changelogs (`ListChangelogs`) and attach actor, action, resource type, and timestamp context to the drift report. Mutually exclusive with `--remote-dir`.                                                                                                                                 |
| `--full-new-files`     | No       | `false`                                     | Include full unified diff hunks for files that exist only in local or only in remote (in `-v`, `markdown`, and `--web` outputs).                                                                                                                                                                               |
| `-U N`, `--context N`  | No       | `3`                                         | Number of unified diff context lines (`N >= 0`).                                                                                                                                                                                                                                                               |
| `--no-fail-on-drift`   | No       | `false`                                     | Exit with code `0` even when drift is detected (errors still exit with code `2`).                                                                                                                                                                                                                              |
| `--keep-temp`          | No       | `false`                                     | Preserve the temporary staging and remote export directories on disk and print their paths to `stderr` for manual inspection.                                                                                                                                                                                  |
| `--no-color`           | No       | `false`                                     | Disable ANSI colors in `text` output (automatically disabled when `stdout` is not a TTY or when writing to `--output`).                                                                                                                                                                                        |

\*You must provide either `--to` (or set `CXAS_APP_ID`) or `--remote-dir`.

\*\*Required when `--to` is a display name rather than a full resource name.

## Environment Variables

In addition to the [global authentication variables](index.md#environment-variables), `cxas diff` supports these target resolution fallbacks:

| Variable               | Description                                                                                                                                |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `CXAS_APP_ID`          | Default remote target app when `--to` is omitted. Ignored when `--remote-dir` is explicitly provided so offline diffs always work cleanly. |
| `GCP_PROJECT_ID`       | Default GCP project ID when `--project-id` is omitted and `--to` is not a full resource name.                                              |
| `GOOGLE_CLOUD_PROJECT` | Secondary fallback for GCP project ID if `GCP_PROJECT_ID` is unset.                                                                        |
| `CXAS_LOCATION`        | Default GCP location when `--location` is omitted and `--to` is not a full resource name.                                                  |

## Diff Direction & Concise Summary

`cxas diff` treats the **remote environment** as the baseline (`--- remote/<path>`) and your **local directory or Git ref** as the candidate to push (`+++ local/<path>`), matching `git diff` and `kubectl diff`:

- **Only in local (`+`)** — Files that exist locally and would be added if pushed.
- **Only in remote (`-`)** — Files present remotely that are missing locally.
- **Modified (`~`)** — Files present in both trees whose normalized contents differ.

By default (`--format text` without `-v`), `cxas diff` prints a concise, review-friendly summary rather than a wall of unified diff text:

- **Header metadata**: local source (`working tree`, `git ref`, or local directory), repo-relative `App file` (`app.json` or `app.yaml`), remote target (plus `@ version` when `--version-id` is used), and normalization mode.
- **Per-file deltas**: exact `+lines/-lines, +chars/-chars` counts (or `[binary]` for binary files).
- **Deterministic symbol extraction** on modified files:
  - **Python (`.py`)**: module-level AST symbols — functions (`fn()`), async functions, class methods (`Class.method()`), non-method class body changes (`class Class`), top-level constants (`CONST`), and top-level statements (`<module>`), each with its own line and character delta.
  - **JSON / YAML (`.json`, `.yaml`, `.yml`)**: changed top-level and nested keys, plus `app.json` / `app.yaml` variable declarations reported individually as `variable:<name>`.

Pass `-v` / `--verbose` to append full colorized unified diffs beneath the summary.

## Normalization Behavior

By default (`normalized` mode), `cxas diff` removes harmless export artifacts and resolves environment bindings so that a freshly pushed app diffs cleanly (`NO DRIFT`, exit `0`). All staging and resolution happen inside a temporary directory — your working tree and `--remote-dir` are never modified.

1. **JSON and YAML canonicalization**:

   - JSON files are parsed and re-serialized with sorted keys and 2-space indentation, eliminating protobuf-style whitespace and key-order noise.
   - Resource YAML manifests (`app.yaml`, `agents/*/*.yaml`, `tools/*/*.yaml`, `toolsets/*/*.yaml`, `guardrails/*/*.yaml`) are parsed and canonically serialized with sorted keys and without spurious 80-column line wrapping.
   - OpenAPI schema files (`open_api_schema.yaml`, `open_api_schema.yml`) preserve human-readable formatting and ordering for unified diffs while checking semantic YAML equality first so quote or whitespace differences after `"$env_var"` substitution do not trigger false drift.
   - Line endings are normalized (`CRLF` / `CR` to `LF`) and non-empty text files receive a trailing newline.

1. **Per-environment UUID `"name"` stripping**:

   - Bare UUIDs and CES resource names ending in a UUID in `"name"` fields are stripped during normalization, allowing clean cross-environment and cross-app diffs without UUID noise.
   - Non-UUID `"name"` values are preserved so genuine resource renames are still reported.

1. **`"default": null` schema stripping**:

   - In `app.json` and `app.yaml` `variableDeclarations[].schema`, explicit `"default": null` entries (which CES omits on export) are stripped.
   - Real default values such as `""`, `0`, or `false` are preserved and diffed accurately.

1. **`"$env_var"` resolution & `--env-file` parity**:

   - When `--env-file PATH` is supplied, it is copied into the temporary staged app as `environment.json`.
   - `cxas diff` runs the same three-step resolution pipeline as `cxas push` — resolving `app.variableDeclarations` defaults, protobuf boolean overrides, and `tools/` / `toolsets/` `"$env_var"` bindings on both staged local and remote copies.
   - Client-side-only entries in `environment.json` (already-resolved `app.variableDeclarations` and protobuf boolean overrides) are stripped before partitioning files, and an empty normalized `environment.json` is omitted so apps that use `--env-file` strictly for client-side defaults match a remote export with no `environment.json`.
   - Native CES `"$env_var"` bindings (such as OpenAPI toolset URLs, connector connections, or MCP server addresses) remain in both `environment.json` and the resolved tool/toolset manifests so endpoint or connection mismatches always surface as drift.

1. **Custom staging via `--stage-cmd`**:

   - If your repository generates or transforms app files before deployment (for example, rendering templates or assembling instructions), pass `--stage-cmd`.
   - The command runs against the temporary staged copy after `--env-file` injection and before `"$env_var"` resolution. `{app_dir}` is substituted with the staged directory path (quote-aware, so both `"{app_dir}/app.json"` and unquoted `{app_dir}` work safely), and `CXAS_STAGE_APP_DIR` / `CXAS_STAGE_ROOT` are set in the subprocess environment.
   - A non-zero exit from `--stage-cmd` aborts the diff with exit code `2`.

1. **CES `valid_roots` scoping**:

   - Local scanning is scoped to standard CX Agent Studio roots (`app.yaml`, `app.json`, `global_instruction.txt`, `environment.json`, `agents/`, `tools/`, `examples/`, `guardrails/`, `toolsets/`, `evaluations/`, `evaluationDatasets/`, `evaluationExpectations/`, `pythonEnvFiles/`) unioned with any top-level entries present in the remote export.
   - Non-CES repository files (such as `README.md`, `tests/`, `docs/`, `deploy/`, `.github/workflows/`, `__pycache__/`, `.git/`) are automatically ignored so repository scaffolding never causes false `only_in_local` drift.

1. **Evaluation filtering (`--evals`)**:

   - `auto` (default): if your local app directory does not track `evaluations/`, `evaluationDatasets/`, or `evaluationExpectations/`, remote-only evaluation files are skipped (and counted in the summary note). If local tracks any evaluation files, evaluations are diffed on both sides.
   - `include`: always diff evaluation folders.
   - `ignore`: always skip evaluation folders on both sides.

1. **Path exclusions (`--exclude`)**:

   - Pass `--exclude GLOB` one or more times to ignore matching relative paths on both local and remote sides. Patterns match full relative paths (`agents/*/instruction.txt`), basenames when no `/` is present (`*.md`), or directory prefixes ending with `/` (`examples/`).

1. **Raw mode (`--raw`)**:

   - Passing `--raw` disables all semantic normalization (JSON/YAML canonicalization, UUID stripping, `"default": null` stripping, line-ending normalization, `environment.json` parity cleanup) and skips `"$env_var"` resolution.
   - CES `valid_roots` scoping, `--evals`, and `--exclude` remain active so raw diffs stay focused on app files.

## Output Formats

| Format / Flag             | Destination                                    | Best For                                                                                                                                                                                                                                                                                                                   |
| ------------------------- | ---------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--format text` (default) | `stdout` (or `--output PATH`)                  | Interactive terminal checks: concise summary with repo-relative `App file`, changed files, Python AST & JSON/YAML symbols, and line/char deltas. Add `-v` for colorized unified diffs.                                                                                                                                     |
| `--format markdown`       | `stdout` (or `--output PATH`)                  | Pull request comments and CI job summaries: renders a Markdown status banner, summary table (`Status \| File \| Details \| Delta`), optional changelog table, and collapsible `<details>` `diff` blocks for every modified file (plus added/removed files with `--full-new-files`).                                        |
| `--format json`           | `stdout` (or `--output PATH`)                  | Automation, dashboards, and policy checks: emits pure JSON on `stdout` with `has_drift`, `summary`, file lists, symbols, `skipped_eval_files`, and optional `recent_changelogs` (plus unified `diff` strings when `-v` is passed). All auxiliary notices go to `stderr`.                                                   |
| `--web`                   | `./cxas-diff-report.html` (or `--output PATH`) | Visual code review: generates a self-contained interactive HTML report with collapsible diff blocks and symbol badges. Automatically opens in a browser only in interactive desktop terminals (safe in headless/CI environments). Composes cleanly with `--format json` or `--format markdown` without polluting `stdout`. |

When `--output PATH` is used without `--web`, the formatted report (`text` without ANSI color codes, `markdown`, or `json`) is written to `PATH` and a confirmation message is printed to `stderr`.

## Exit Codes

| Exit Code | Meaning                                                                                                                                                                                                                            |
| --------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `0`       | No drift detected (or drift detected with `--no-fail-on-drift`).                                                                                                                                                                   |
| `1`       | Drift detected between local source and remote target.                                                                                                                                                                             |
| `2`       | Execution error (invalid arguments, missing directory/manifest/`--env-file`, invalid `--ref`, failed `--stage-cmd`, app or version not found, authentication/API error, or unsafe archive). Error details are written to `stderr`. |

## Examples

**Concise diff against a live app by display name:**

```bash
cxas diff ./my-agent \
  --to "My Support Agent" \
  --project-id my-gcp-project \
  --location us-central1
```

**Verbose diff with full unified hunks and 5 lines of context:**

```bash
cxas diff ./my-agent \
  --to projects/my-gcp-project/locations/us-central1/apps/abc123 \
  -v \
  -U 5
```

**Diff a Git branch, tag, or commit against live without changing your working tree:**

```bash
cxas diff ./my-agent \
  --ref main \
  --to projects/my-gcp-project/locations/us-central1/apps/abc123
```

**Diff local files against a specific app version snapshot:**

```bash
cxas diff ./my-agent \
  --to "My Support Agent" \
  --version-id "v1.2.0" \
  --project-id my-gcp-project \
  --location us-central1
```

**Diff with a stage-specific environment file (resolving `"$env_var"` placeholders):**

```bash
cxas diff ./my-agent \
  --to projects/my-gcp-project/locations/us-central1/apps/abc123 \
  --env-file ./secrets/env-prod.json
```

**Run a custom build or template hook on the temporary staged copy:**

```bash
cxas diff ./my-agent \
  --to projects/my-gcp-project/locations/us-central1/apps/abc123 \
  --env-file ./config/env-staging.json \
  --stage-cmd 'python scripts/render_prompts.py --dir "{app_dir}"'
```

**Offline diff against a previously pulled directory (zero GCP calls):**

```bash
cxas diff ./my-agent --remote-dir ./backups/my-agent-prod
```

**Emit machine-readable JSON for scripting:**

```bash
cxas diff ./my-agent \
  --to projects/my-gcp-project/locations/us-central1/apps/abc123 \
  --format json \
  --no-fail-on-drift | jq '.summary'
```

**Write a PR-ready Markdown report to a file (including full hunks for new/deleted files):**

```bash
cxas diff ./my-agent \
  --to projects/my-gcp-project/locations/us-central1/apps/abc123 \
  --format markdown \
  --full-new-files \
  --output ./reports/diff.md
```

**Generate an interactive HTML diff report:**

```bash
cxas diff ./my-agent \
  --to projects/my-gcp-project/locations/us-central1/apps/abc123 \
  --web \
  --output ./reports/diff.html
```

**Include recent CES changelog entries to see who last changed the remote app:**

```bash
cxas diff ./my-agent \
  --to projects/my-gcp-project/locations/us-central1/apps/abc123 \
  --changelog
```

**Include evaluations and exclude documentation files:**

```bash
cxas diff ./my-agent \
  --to projects/my-gcp-project/locations/us-central1/apps/abc123 \
  --evals include \
  --exclude "*.md" \
  --exclude "examples/"
```

## CI/CD Integration

Because `cxas diff` separates **no drift (`0`)**, **drift detected (`1`)**, and **errors (`2`)**, you can surface drift cleanly in pull requests or scheduled drift-detection jobs without confusing genuine drift with authentication or configuration failures.

### GitHub Actions

```yaml
name: CXAS Drift Check

on:
  pull_request:
    paths:
      - "my-agent/**"

jobs:
  diff:
    runs-on: ubuntu-latest
    permissions:
      id-token: write
      contents: read
    steps:
      - uses: actions/checkout@v4

      - uses: google-github-actions/auth@v2
        with:
          workload_identity_provider: ${{ secrets.WIF_PROVIDER }}
          service_account: ${{ secrets.WIF_SERVICE_ACCOUNT }}

      - name: Install cxas-scrapi
        run: pip install cxas-scrapi

      - name: Run cxas diff
        id: diff
        run: |
          set +e
          cxas diff ./my-agent \
            --to "${{ vars.CXAS_STAGING_APP }}" \
            --env-file ./config/env-staging.json \
            --format markdown \
            --changelog \
            --output diff.md
          code=$?
          if [ -f diff.md ]; then
            cat diff.md >> "$GITHUB_STEP_SUMMARY"
          fi
          if [ "$code" -eq 2 ]; then
            echo "cxas diff encountered an error (exit 2)" >&2
            exit 2
          fi
          echo "drift=$([ "$code" -eq 1 ] && echo true || echo false)" >> "$GITHUB_OUTPUT"
```

### GitLab CI

GitLab CI's `allow_failure.exit_codes` lets drift (`1`) show a non-blocking warning badge while hard errors (`2`) still fail the pipeline:

```yaml
cxas_diff_check:
  image: python:3.12-slim
  stage: test
  script:
    - pip install cxas-scrapi
    - cxas diff ./my-agent
        --to "$CXAS_APP_ID"
        --env-file ./config/env-prod.json
        --format markdown
        --web
        --output gl-cxas-diff.html
  allow_failure:
    exit_codes:
      - 1
  artifacts:
    when: always
    paths:
      - gl-cxas-diff.html
```

## `cxas diff` vs `cxas versions compare`

Both commands inspect differences in CX Agent Studio apps, but they solve different workflows:

| Capability                            | `cxas diff`                                                                                              | `cxas versions compare`                                                          |
| ------------------------------------- | -------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| **What it compares**                  | Local directory or Git `--ref` vs live app, version snapshot (`--version-id`), or offline `--remote-dir` | Two remote version snapshots (`--source` vs `--target`) within the same CXAS app |
| **Primary use case**                  | Pre-push review, PR drift checks, cross-environment drift detection, offline comparison                  | Release auditing and comparing historical snapshots already stored in CES        |
| **Git & local file support**          | Yes (working tree, `--ref`, `--env-file`, `--stage-cmd`, `--remote-dir`)                                 | No (remote snapshots only)                                                       |
| **`"$env_var"` & UUID normalization** | Yes (full parity with `cxas push`, plus `--raw` escape hatch)                                            | Compares remote snapshot protos directly                                         |
| **Python AST & JSON/YAML symbols**    | Yes (functions, methods, classes, constants, `variable:<name>`, nested keys)                             | Resource-level summary (`agents`, `tools`, `guardrails`, `toolsets`)             |
| **Output formats**                    | `text`, `-v`, `markdown`, `json`, interactive `--web` HTML                                               | Console summary, `--verbose`, interactive `--web` HTML, `.md` via `--output`     |
| **CI exit codes**                     | `0` (clean), `1` (drift, overridable via `--no-fail-on-drift`), `2` (error)                              | `0` (success), `1` (error)                                                       |
| **Cost**                              | `$0` (read-only control-plane APIs, zero LLMs)                                                           | `$0` (read-only control-plane APIs, zero LLMs)                                   |

## Related Commands

- [`cxas pull`](pull.md) — Export an app from CX Agent Studio to a local directory.
- [`cxas push`](push.md) — Upload local changes back to CX Agent Studio (uses the same `--env-file` and `"$env_var"` resolution rules).
- [`cxas lint`](lint.md) — Run fast, deterministic structural, schema, and configuration checks before pushing.
