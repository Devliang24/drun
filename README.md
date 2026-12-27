# Drun · API testing for developers and AI agents

[![PyPI](https://img.shields.io/pypi/v/drun)](https://pypi.org/project/drun/)
[![Monthly downloads](https://img.shields.io/pypi/dm/drun)](https://pypistats.org/packages/drun)
[![Python](https://img.shields.io/pypi/pyversions/drun)](https://pypi.org/project/drun/)
[![CI](https://github.com/Devliang24/drun/actions/workflows/publish-pypi.yml/badge.svg?branch=main)](https://github.com/Devliang24/drun/actions/workflows/publish-pypi.yml)
[![License](https://img.shields.io/badge/license-MIT-green)](https://github.com/Devliang24/drun/blob/main/LICENSE)

[Documentation](https://devliang24.github.io/drun/) · [中文指南](https://github.com/Devliang24/drun/blob/main/README.zh-CN.md) · [Examples](https://github.com/Devliang24/drun/tree/main/examples) · [Releases](https://github.com/Devliang24/drun/releases)

Describe an HTTP request and its checks in YAML. Run the same file in a terminal, a CI job or an agent. Share an HTML report with your team or read the failing step and its source line from JSON.

## Quick start

Install the CLI with `python -m pip install drun` (Python 3.10+). To try the local examples with matching source, run these commands in an isolated Python environment.

```bash
git clone https://github.com/Devliang24/drun.git
cd drun
python -m pip install -e .
python examples/demo.py --report demo.html
```

The demo starts a loopback server, checks three cases and introduces one wrong expectation in a temporary copy. It prints the failing line, restores the expectation and reruns the suite. No account, API key or external test service is needed. Choose a new report filename for each run.

```text
Preview: 3 cases
Intentional mismatch: tc_health.yaml line 5
Repaired and rerun: 3 passed (health, polling, chat stream)
```

The first case, [tc_health.yaml](https://github.com/Devliang24/drun/blob/main/examples/tc_health.yaml), uses the local URL supplied by the demo.

```yaml
config:
  name: Service readiness
  base_url: ${ENV(BASE_URL)}
steps:
  - name: Read health
    request: {method: GET, path: /health}
    check:
      - eq: [status_code, 200]
      - eq: [$.state, ready]
```

![Three passing cases in the Drun HTML report](https://raw.githubusercontent.com/Devliang24/drun/main/examples/report.png)

## Why Drun

- **Test an asynchronous workflow.** Extract a job ID from one response, poll its status and stop on success or a failure condition.
- **Check streaming APIs.** Validate the end event and output length of a simulated chat completion without spending tokens.
- **Review before execution.** Preview the request plan and identify templates that require runtime data.
- **Diagnose failures.** Give a coding agent the case, step and check location. Verify the API contract before editing expectations.

## Agent workflow

From the checkout, inspect the schema and check the YAML before running it. The preview below sends no requests.

```bash
drun schema --json
drun c examples --json
drun r examples -env-file examples/demo.env -dry-run --json -secrets mask
```

Inspect `outcome` and the process exit status. An envelope with `ok: true` can still describe failed assertions. See the [agent exercise and CI recipe](https://github.com/Devliang24/drun/blob/main/examples/README.md).

## Highlights

- YAML DSL: write tests with `config`, `steps`, `extract`, `check`, and `caseflow`.
- Template system: supports `$var`, `${ENV(KEY)}`, `${uuid()}`, and other dynamic expressions.
- Rich checks: built-in checks such as `eq`, `contains`, `regex`, `len_eq`, and `gt`.
- Test orchestration: supports suites, `invoke`, step `retry`, and tag filtering.
- Sleep steps: supports explicit wait DSL such as `sleep: 2000`, using milliseconds.
- Outputs: HTML, JSON, Allure reports, logs, and generated code snippets.
- Debug-friendly: `drun q` for quick requests, plus converters from cURL, Postman, HAR, and OpenAPI.

## Task runs

Preview with `drun r tcases -dry-run --json -secrets mask`. Add `--record --progress` to an actual run for local instance history. Use `drun history` to find the run ID. Resume unstarted independent reads with `--resume ID` or retry failed reads with `--rerun ID`. Review uncertain outcomes before any replay.

See the [task guide](https://github.com/Devliang24/drun/blob/main/drun-usage/references/agent-usage.md) for concurrency, scoped actors, polling, SSE checks, saved reports and the embedded transport interface.

## Installation

Python 3.10+ is recommended.

```bash
pip install drun
```

If you prefer `uv`:

```bash
uv venv
source .venv/bin/activate
uv pip install drun
```

## Commands

Common operations use a single letter. Task and schema commands have full names.

| Letter | What it does                                |
|--------|----------------------------------------------|
| `i`    | Initialize a project scaffold                |
| `r`    | Run test cases or suites                    |
| `c`    | Check YAML syntax/DSL diagnostics            |
| `f`    | Auto-fix YAML formatting                     |
| `t`    | List all tags used in your test cases        |
| `q`    | Quick HTTP request debug (no YAML needed)    |
| `o`    | Convert `.curl` / `.har` / `.json` to YAML   |
| `w`    | Convert OpenAPI spec to YAML test skeleton   |
| `e`    | Export tests to `curl` commands              |
| `s`    | Start a web server to view test reports      |
| `history` | Inspect recorded tasks and compare runs |
| `notify` | Preview report delivery before sending |
| `schema` | Print agent-friendly JSON schema / machine contract |

`schema` is intentionally long-form because it describes the machine-readable agent contract rather than a day-to-day test operation.

> Migrating from v8.0 or earlier? `drun <long-name>` still produces a
> clear hint: `Error: Command 'init' has been renamed to single-letter form. Use 'drun i' instead.`

## Connect your own API

The following patterns assume your own service and test data. Replace the placeholder host before running.

### 1. Initialize a Project

```bash
drun i myproject
cd myproject
```

Default scaffold:

```text
myproject/
├── tcases/
├── tsuites/
├── data/
├── converts/
├── logs/
├── reports/
├── snippets/
├── .env
└── dhook.py
```

### 2. Configure Environment Variables

`.env`

```bash
BASE_URL=https://api.example.com
API_KEY=demo-token
```

### 3. Write Your First Test

`tcases/tc_user_api.yaml`

```yaml
config:
  name: User API Test
  base_url: ${ENV(BASE_URL)}
  tags: [smoke, user]

steps:
  - name: Create User
    request:
      method: POST
      path: /users
      headers:
        Authorization: Bearer ${ENV(API_KEY)}
      body:
        username: test_${uuid()}
        email: test@example.com
    extract:
      userId: $.data.id
    check:
      - eq: [status_code, 201]
      - regex: [$.data.id, '^\d+$']

  - name: Get User
    request:
      method: GET
      path: /users/$userId
      headers:
        Authorization: Bearer ${ENV(API_KEY)}
    check:
      - eq: [status_code, 200]
```

### 4. Run Tests

```bash
drun r tcases/tc_user_api.yaml -env-file .env -secrets mask -html reports/report.html
```

Notes:

- `.yaml` can be omitted in run targets.
- Temporary single-file runs write only one log file to the current directory.
- Scaffolded project runs keep outputs in `logs/`, `reports/`, and `snippets/`.
- `drun r` prints a preflight Run Plan before execution and a final Artifacts block that lists HTML, JSON, Allure, log, and snippet outputs.

## Common Patterns

### Single Test File

```yaml
config:
  name: Login API
  base_url: ${ENV(BASE_URL)}

steps:
  - name: Login
    request:
      method: POST
      path: /login
      body:
        username: admin
        password: ${ENV(DEMO_PASSWORD)}
    extract:
      token: $.data.token
    check:
      - eq: [status_code, 200]
```

### Suite File

Save this under `tsuites/ts_smoke.yaml` with matching `tcases/tc_login.yaml` and `tcases/tc_profile.yaml` files.

```yaml
config:
  name: Smoke Suite

caseflow:
  - name: Login
    invoke: tc_login

  - name: Profile
    invoke: tc_profile
```

### Data-Driven Execution

Provide a UTF-8 file at `data/users.csv` with columns `username,email`.

```yaml
config:
  name: Batch Registration
  parameters:
    - csv:
        path: data/users.csv

steps:
  - name: Register $username
    request:
      method: POST
      path: /register
      body:
        username: $username
        email: $email
    check:
      - eq: [status_code, 201]
```

### Retry Steps

Since v10, use `retry` for failed requests or checks. An integer counts extra attempts. The object form `{max: 3, every: 1s}` includes the first attempt. Success stops retries. For fixed repetitions use `config.parameters`. Review idempotency before retrying writes.

```yaml
steps:
  - name: Retry Health Check
    retry: 3
    request:
      method: GET
      path: /health
    check:
      - eq: [status_code, 200]
```

### Sleep Steps

```yaml
steps:
  - name: Wait for stabilization
    sleep: 2000

  - name: Wait from variable
    sleep: ${wait_ms}
```

## Common Commands

### Run and Debug

```bash
drun r PATH -env dev
drun q https://api.example.com/ping
drun q https://api.example.com/users -X POST -d '{"name":"alice"}'
drun t tcases
drun c tcases
drun f tcases
```

`drun c` aggregates YAML/DSL authoring diagnostics with stable error codes such as `DRUN-YAML-003`, file locations, fix hints, and minimal examples. `drun r` still stops quickly on blocking YAML errors.

### Agent-friendly JSON

Coding agents and automation can request stable JSON on stdout:

```bash
drun c tcases/tc_user_api.yaml --json --quiet
drun r tcases/tc_user_api.yaml -env dev --json --quiet
drun r tcases/tc_user_api.yaml -env dev --json --quiet --all
drun r tcases/tc_user_api.yaml -env dev -dry-run --json --quiet
drun r . -env dev --changed --json --quiet
drun q https://api.example.com/ping --json
drun schema --json
```

`drun r --json` defaults to failed cases only; add `--all` for full case output. Failed steps/checks include source metadata when available, such as `source_file` and `source_line`. Responses include `size_bytes`; use `--max-response-size` to truncate large response bodies.

### Format Conversion

```bash
drun o sample.curl -outfile out.yaml
drun w spec/openapi/ecommerce_api.json -output-mode split -outfile converted/ecommerce.yaml
drun e curl tcases/tc_user_api.yaml -outfile request.curl
```

### Report Server

```bash
drun s
drun s -port 8080
```

After startup, you can browse the report list and detail pages in the browser.

## Reports and Outputs

- HTML: good for local viewing and sharing.
- JSON: good for CI pipelines and machine consumption.
- Allure: good for integration with test platforms.
- Snippets: generates Shell or Python request scripts for replaying requests.

Examples:

```bash
drun r tcases -env dev -html reports/report.html
drun r tcases -env dev -allure-results allure-results
allure serve allure-results
```

## Develop from Source

```bash
git clone https://github.com/Devliang24/drun.git
cd drun
pip install -e ".[dev]"
python -m pytest -q
python -m drun.cli --version
```

Repository overview:

- `drun/`: core implementation.
- `tests/`: regression tests.
- `examples/`: local HTTP and streaming exercises.
- `RELEASES.md`: release notes.
- `drun-usage/`: local deep-usage skill for AI coding assistants, covering `drun` YAML, CLI usage, conversion, and troubleshooting.
- `AGENTS.md`: contributor rules and local development notes.

## AI Assistant Collaboration

Starting with 10.3.0, run `drun skill install` in the project and check `drun skill doctor`. Use `--agent claude` for Claude Code or `--scope user` for a user installation. After upgrading Drun, preview with `drun skill update --dry-run` and run `drun skill update`. Review `drun skill list` before `drun skill uninstall`. Manual copies of the exact 10.2.0 release can be registered with `drun skill install --adopt`. See the [management guide](drun-usage/references/agent-usage.md#skill-management).
This repository includes a local skill at `drun-usage/`. Its purpose is to help AI coding assistants answer `drun` questions using the repository's actual CLI and DSL behavior, and to return runnable YAML, CLI commands, and troubleshooting guidance instead of generic API testing advice.

Typical use cases:

- Generate `drun` YAML cases
- Explain `invoke`, `invoke_case_name`, `invoke_case_names`, `retry`, and `sleep`
- Design `drun r`, `drun q`, `drun o`, `drun w`, and `drun e curl` commands
- Explain HTML / JSON / Allure / snippet / `server`
- Troubleshoot `drun` errors

### Claude Code

If you use `Claude Code`, the safest approach is to mention the skill explicitly or ask it to read the skill files before working.

Example prompts:

```text
Use drun-usage to generate a drun testsuite for login and profile lookup.
```

```text
Read drun-usage/SKILL.md first, then convert this curl command into drun YAML and provide the run command.
```

### Codex

If you use `Codex`, explicitly naming `drun-usage` works well. Natural trigger phrases such as "drun YAML", "drun invoke", or "drun troubleshooting" are also useful. When collaborating in this repository, read `AGENTS.md` first.

Example prompts:

```text
Use drun-usage to explain the difference between invoke_case_name and invoke_case_names, and give me a runnable example.
```

```text
Help me debug this drun error, and consult drun-usage/references/troubleshooting.md if needed.
```

### OpenCode

If you use `OpenCode` and your workflow does not automatically discover local skills, explicitly ask it to read `drun-usage/SKILL.md` first, then load the matching file under `references/` as needed.

Example prompts:

```text
Read drun-usage/SKILL.md first, then generate a drun YAML case for file upload and provide the matching run command.
```

```text
Read drun-usage/references/debug-convert-export.md and give me a drun w command for this spec.
```

### Usage Tips

- If you want runnable YAML and commands, mention `drun-usage` explicitly
- If you only need one DSL concept, ask directly, for example: "Explain drun retry"
- If you change CLI, DSL, reporting, or troubleshooting behavior, update `drun-usage/` accordingly

## Use Cases

- HTTP API regression testing
- Smoke testing and release verification
- Data-driven execution
- API debugging and request replay
- CI/CD quality gates for interfaces

## Contributing

Before opening a PR, run at least:

```bash
python -m pytest -q
drun --help
```

See the [contribution guide](https://github.com/Devliang24/drun/blob/main/CONTRIBUTING.md), [roadmap](https://github.com/Devliang24/drun/blob/main/ROADMAP.md) and [security policy](https://github.com/Devliang24/drun/blob/main/SECURITY.md).

## Task controls and migration

Use `--no-retry` to cap request and invoke attempts at one. Polling is a separate GET/HEAD observation loop. Combine a global `--rate` and per-actor `--actor-rate` to throttle independent reads. Both limits are per process. Use `drun history ID --diff OTHER` to inspect newly failing, recovered and persistently failing instances. Saved runs with the older fingerprint format remain readable but require a fresh baseline for replay. Generated report names include a unique suffix.

Inspect a recorded task with `drun history RUN_ID --handoff`. Check `execution`, `outcome` and `next_actions` separately. Add `--instance 'audit#1'` for all step receipts in that branch. To retry a permitted read, use the action’s run ID and instance with `drun r tcases --rerun RUN_ID --instance 'audit#1' --no-retry`. Use `--resume` for unstarted instances. Inspect the child run for remaining work.

For targeted replay, give each step an ID. Use `depends_on: []` for an independent read and `depends_on: [lookup]` for a step requiring an earlier lookup. Declare implicit session and cookie dependencies too. Undeclared targets preserve the full session. Required writes, file outputs and hooks block replay. Recording and replay isolate extracted values per instance and cannot be combined with `-persist-env`. See the [worked example](https://github.com/Devliang24/drun/blob/main/drun-usage/references/agent-usage.md).

For SSE, `request.stream_limit` defaults to 4 MiB. Collection also limits lines, events and JSON complexity. Set `request.stream_deadline` in seconds for a total budget checked between chunks and at EOF. A pending read can overrun this budget. Set `stream_timeout` for idle reads. Inspect `stream.error` and `stream.limit_reason` on failure. Report trimming preserves diagnostics.

For interrupted runs, inspect `unknown_outcome` against the upstream receipt before taking action. Local history is in the working directory. Use `drun history --older-than 30` for a cleanup preview. Use `drun notify report.json email` to preview delivery of a saved report and add `--send` only for an intended delivery.

## License

MIT

## Optional API contracts

Install the `contracts` extra for schema validation. Keep a reviewed OpenAPI file inside the project. Preview registration with `drun api import contracts/order.json --namespace shop`, then use `--apply` to register it. Inspect `drun api list` and use `drun api scaffold shop.getOrder` to print a case template. Existing inline requests and `drun w` continue to work. Run `drun coverage design --path tcases` to inspect explicit links. Review `drun api impact --base-ref HEAD` before selecting whole cases with `--impacted`. See the [contract guide](drun-usage/references/contracts.md) for validation modes, recording and metric definitions.
