# Contributing to cosalette

Thank you for your interest in contributing to cosalette! This guide covers everything
you need to get a development environment running and start making changes.

## Prerequisites

- Python ≥ 3.14
- Docker Engine with the Buildx plugin (BuildKit) — see
  [DevContainer host requirements](#devcontainer-host-requirements)
- VS Code with DevContainers extension

## Setup

```bash
# Clone the repository
git clone https://github.com/ff-fab/cosalette.git
cd cosalette

# Open in VS Code
code .

# In VS Code: Ctrl+Shift+P → "Dev Containers: Reopen in Container"
# DevContainer will start automatically, install dependencies, and configure everything
```

That's it! You're ready to develop.

The first build of the DevContainer image can take 30 minutes or more on a cold cache.
Later starts reuse the local BuildKit cache. While the window shows "Opening Remote...",
run **Dev Containers: Show Container Log** to follow the build. Do not reload the
window: a reload cancels the build, and the next attempt resumes from the last completed
layer.

### DevContainer host requirements

**Buildx (BuildKit) is required.** The Dockerfile uses `COPY --chmod`, which the legacy
builder rejects. Without Buildx, the Dev Containers extension falls back to the legacy
builder, rebuilds without cache, and fails after the long apt layer with
`the --chmod option requires BuildKit`. Check on the host before opening the container:

```bash
docker buildx version   # must print a version, not "unknown command"
```

**Docker runs rootless inside the container**, so the container is not privileged.
`devcontainer.json` starts it with:

- `--security-opt=seccomp=unconfined`, `--security-opt=apparmor=unconfined` and
  `--security-opt=systempaths=unconfined`, so rootlesskit can create a user namespace
  and mount `/proc` in it
- `--device=/dev/net/tun` for slirp4netns networking; the host must provide
  `/dev/net/tun`
- a tmpfs at `/run/user` for the daemon runtime directory

The host engine must accept these options. CI validates them with Docker Engine on
GitHub Actions runners (`.devcontainer/tests/rootless-docker.sh`). Engines that cannot
pass a TUN device or disable seccomp and AppArmor for the container, such as rootless
Podman or locked-down hosted environments, are not supported. The inner daemon keeps its
data on the named volume `dind-rootless-docker-<id>`. The OpenAI Codex extension keeps
its login and config in `~/.codex` on the named volume `codex-home-<id>`, so they
survive rebuilds; `post-start.sh` repairs its ownership and sets mode 700. That volume
holds your Codex login tokens and outlives the container: run `codex logout` or
`docker volume rm codex-home-<id>` when you discard the container.

#### WSL2: stale Docker Desktop plugin links

With Docker Desktop's WSL integration enabled, the distribution gets symlinks into
`/mnt/wsl/docker-desktop/cli-tools`: `/usr/local/lib/docker/cli-plugins/docker-*` and
`/usr/bin/docker-compose`. If Docker Desktop stops or the integration is turned off,
that mount becomes unreadable and the links break. The Docker CLI looks in
`/usr/local/lib/docker/cli-plugins` before `/usr/libexec/docker/cli-plugins`, so a
broken link hides a working `docker-buildx-plugin` package. `docker buildx version` then
reports `unknown command` and `docker info` warns `fork/exec ... input/output error`.

Fix it in one of two ways:

- If you use Docker Desktop: quit it, run `wsl --shutdown` from Windows, and start
  Docker Desktop again.
- If you use a Docker Engine installed in the distribution: disable the WSL integration
  for the distribution in Docker Desktop, remove the broken links
  (`sudo rm /usr/local/lib/docker/cli-plugins/docker-* /usr/bin/docker-compose` after
  checking that each one points into `/mnt/wsl/docker-desktop`), and remove
  `"credsStore": "desktop.exe"` from `~/.docker/config.json`.

### Docker credentials in the DevContainer

On startup, the DevContainer checks Docker credential helpers configured by VS Code. If
a helper is missing or its bridge fails, startup removes only references to that helper
from `~/.docker/config.json`. This lets public pulls and local Docker commands work
again; existing `auths` entries and working helpers remain intact. For a private
registry that relied on the removed helper, run `docker login <registry>` inside the
DevContainer to restore access.

## Architecture at a glance

cosalette uses **hexagonal architecture** (ports & adapters). Understanding this model
saves time when navigating the codebase and deciding where new code belongs.

```
┌────────────────────────────────────────────────────────────┐
│                   App  (composition root)                  │
│                                                            │
│   User code               Wiring / bootstrap               │
│  @app.device    ────────▶  resolve deps, register         │
│  @app.command              adapters, start runners         │
│  @app.telemetry                                            │
│                                    │                       │
│              ┌─────────────────────┼─────────────┐         │
│              ▼                     ▼              ▼        │
│           Runners               Ports          Adapters    │
│   (telemetry, stream,       (Protocol ABCs)  (MQTT impl,   │
│    command, health)         MqttPort, Clock   hardware)    │
└────────────────────────────────────────────────────────────┘
```

- **Ports** (`_mqtt/`, `_persistence/`, `_health/`) are PEP 544 `Protocol` classes. The
  domain depends only on protocol shapes — never on concrete driver imports.
- **Adapters** satisfy a port contract and register via `app.adapter()`. Hardware
  libraries use string-based lazy import paths so dev machines work without GPIO/BLE.
- **Runners** (`_runners/`) are long-lived asyncio tasks: telemetry polling, stream
  reads, command dispatch, health heartbeats. They depend only on ports.
- **Wiring** (`_wiring/`) resolves the dependency graph and connects everything before
  the event loop starts.
- **User code** lives in `@app.device`, `@app.command`, and `@app.telemetry` decorators
  and never touches framework internals directly.

→ See [ADR-006](docs/adr/ADR-006-hexagonal-architecture.md) for the full decision
record.

## Common Commands

**Quick reference (via [Taskfile](https://taskfile.dev)):**

```bash
task test              # Run all tests (unit + integration + coverage)
task test:unit         # Run unit tests only
task lint              # Lint all code (Ruff check + format)
task lint:fix          # Auto-fix lint issues
task lint:prettier     # Prettier check (JS, TS, JSON, Markdown, YAML)
task lint:lock         # Fail if uv.lock is out of date with pyproject.toml
task typecheck         # Type check (ty strict)
task check             # Run all checks (lint + typecheck + test)
task pre-pr            # Full pre-PR quality gate
task docs:serve        # Serve documentation site locally
task --list            # Show all available tasks
```

## Integration Tests

Integration tests are split into two suites based on external service requirements:

| Task                         | Requires Docker                    | Runs on PR / push |
| ---------------------------- | ---------------------------------- | ----------------- |
| `task test:integration`      | No                                 | Yes               |
| `task test:mqtt`             | Yes (Mosquitto via testcontainers) | No                |
| `task test:integration:full` | Yes                                | No                |

- **`task test:integration`** -- fast, no external services; covered by PR, push, and
  `task pre-pr` gates. MQTT tests are excluded via the `-m 'not mqtt'` pytest marker.
- **`task test:mqtt`** -- spins up a real Mosquitto broker via testcontainers; requires
  a Docker Engine socket. Run inside the DevContainer, which runs a rootless Docker
  daemon.
- **`task test:integration:full`** -- runs both suites together.

MQTT tests are intentionally excluded from default PR/push/`task pre-pr` gates. Full
MQTT validation runs via manual CI workflow dispatch (**Actions -> Integration Tests**)
and as the Release Please full-suite gate before GitHub release publication and
TestPyPI.

### Running MQTT tests locally

The DevContainer runs a rootless Docker daemon (no privileged mode), so no extra setup
is needed:

```bash
task test:mqtt              # MQTT suite only (Mosquitto via testcontainers)
task test:integration:full  # All integration tests including MQTT
```

### CI job architecture

All code CI jobs (lint, prettier, unit, integration, complexity) run inside the
DevContainer via `.github/actions/devcontainer-run`. This keeps Python 3.14,
Rust/maturin, and uv versions identical between local development and CI, with a single
toolchain source of truth. `docs.yml` also runs inside the DevContainer (Docker login +
Buildx + devcontainers/ci) to use the same build toolchain. Only `codeql` and
`dependency-submission` run on bare runners.

Fast gates do not require Docker at the command level: `task test` and
`task ci:test:integration` run plain `uv run` invocations that exclude the `mqtt`
marker. The devcontainer-run wrapper adds Docker only as the job execution environment.

**Why all code jobs use devcontainer-run (not bare runners):** The maturin native
extension must compile against the exact Python ABI baked into the devcontainer image.
Splitting toolchain setup across the Dockerfile and individual workflow steps creates a
duplicated version-pinning surface (Python, Rust, uv, task) and risks maturin wheel-ABI
drift -- "works in devcontainer, fails in CI" failures that are expensive to diagnose.
Keeping all code jobs in the devcontainer ensures devcontainer and CI behavior stay
identical by construction. Devcontainer cache overhead is bounded (~60-120s warm, ~5-8
min on cold cache) and is triggered by `.devcontainer/**` changes, scheduled rebuilds,
or manual dispatch -- not routine PRs.

**Revisit condition:** Split lint/unit jobs to bare runners only after a small prototype
or CI benchmark demonstrates that bare-runner toolchain setup is simpler and faster
_without_ introducing maturin/ABI parity regressions. The full analysis and option
comparison are in `.github/planning/cos-4a2-optional-docker-final-gate-plan.md`.

## Testing strategy

### Unit vs integration

| Question                                              | Write a …          |
| ----------------------------------------------------- | ------------------ |
| Does this pure logic work correctly?                  | unit test          |
| Does the App start, route, and publish correctly?     | integration test   |
| Does a real MQTT broker receive the expected payload? | `mqtt` marker test |

**Unit tests** (`tests/unit/`) run fast with no external services and cover individual
modules in isolation. Fixtures in `tests/unit/conftest.py` are automatically inherited
by every subdirectory — add shared mocks and factories there.

Test files mirror the source structure: tests for `_runners/` live in
`tests/unit/runners/`, tests for `_app/` live in `tests/unit/app/`, and so on.

**Integration tests** (`tests/integration/`) exercise the full App lifecycle — startup,
MQTT routing, device handler invocation, shutdown — without a real broker.

### AppHarness

`AppHarness` (from `cosalette.testing`) is the primary integration test tool. It runs
the complete App lifecycle inside a test with a mock MQTT client and a deterministic
`FakeClock`:

```python
from cosalette.testing import AppHarness


async def test_my_device(harness: AppHarness) -> None:
    async with harness.run(app) as h:
        await h.inject_command("set_power", {"state": "on"})
        assert h.published("home/device/power") == [{"state": "on"}]
```

`AppHarness` provides `inject_command()`, `published()`, and `assert_published()` so
tests describe behaviour in terms of MQTT messages, not internal state.

→ See [ADR-007](docs/adr/ADR-007-testing-strategy.md) for the full decision record.

## Project Structure

```
cosalette/
├── .devcontainer/              # DevContainer configuration
│   ├── devcontainer.json       # Container setup + VS Code settings
│   ├── Dockerfile              # Container image
│   └── post-create.sh          # Auto-setup script
├── .github/
│   ├── agents/                 # AI agent configurations
│   ├── skills/                 # AI skill definitions
│   ├── workflows/              # CI/CD (tests, docs, release)
│   └── ...                     # Additional GitHub automation, prompts, templates, etc.
├── crates/
│   └── cosalette-filters-rs/   # Rust signal filters (PyO3)
├── packages/
│   ├── src/cosalette/          # Framework source code
│   │   ├── __init__.py         # Public API surface
│   │   ├── _app/               # App orchestrator (composition root, ~12 modules)
│   │   ├── _ai_content/        # AI help content (topics, prime, what's-new)
│   │   ├── _commands/          # Command runner implementation
│   │   ├── _context/           # Device, app, and sub-entity contexts
│   │   ├── _cron/              # Quartz cron scheduling
│   │   ├── _health/            # Health reporting, heartbeats, LWT
│   │   ├── _injection.py       # Type-based dependency injection
│   │   ├── _json.py            # JSON serialization utilities
│   │   ├── _logging.py         # Structured JSON logging
│   │   ├── _mcp/               # MCP server for AI tooling
│   │   ├── _mqtt/              # MQTT port, client, router
│   │   ├── _package_cli/       # `cosalette package` CLI sub-commands
│   │   ├── _persistence/       # Persistence port + save policies
│   │   ├── _registration/      # Decorator registration + validation
│   │   ├── _router/            # Public router API + composition
│   │   ├── _runners/           # Telemetry, stream, command runners + primitives
│   │   ├── _schema/            # AsyncAPI schema enforcement
│   │   ├── _settings/          # Pydantic settings
│   │   ├── _strategies/        # Publish strategies + signal filters
│   │   ├── _wiring/            # Dependency wiring, bootstrap, reactors, adapter lifecycle
│   │   ├── testing/            # Test utilities, AppHarness, doubles
│   │   ├── _cli.py             # Typer CLI builder
│   │   ├── _command.py         # Command dataclass + routing
│   │   ├── _constants.py       # Shared constants
│   │   ├── _errors.py          # Structured error publishing
│   │   ├── _retry.py           # Retry/backoff logic
│   │   └── _utils.py           # General utilities
│   ├── tests/
│   │   ├── unit/               # Unit tests (no external dependencies)
│   │   │   ├── conftest.py     # Shared fixtures (inherited by all sub-dirs)
│   │   ├── integration/        # Full-lifecycle integration tests
│   │   ├── benchmarks/         # Performance benchmarks
│   │   └── fixtures/           # Shared test data
│   └── pyproject.toml          # Python project configuration
├── docs/                       # Documentation (Zensical)
│   ├── getting-started/        # Quickstart & setup
│   ├── concepts/               # Architecture & design explanations
│   ├── guides/                 # How-to guides
│   ├── reference/              # API reference & schemas
│   └── adr/                    # Architecture Decision Records
├── Cargo.toml                  # Rust workspace configuration
├── renovate.json               # Automated dependency updates
└── zensical.toml               # Documentation site config
```

## Code Quality

- **Linting & formatting**: [Ruff](https://docs.astral.sh/ruff/) (88-char line length,
  double quotes)
- **Type checking**: [ty](https://github.com/astral-sh/ty) (strict mode)
- **Testing**: [pytest](https://docs.pytest.org/) with pytest-asyncio
- **Coverage**: ≥80% threshold (lines and branches)
- **Pre-commit**: EditorConfig, trailing whitespace, codespell, Prettier, Ruff, ty
- **Prettier in CI**: the `Prettier` job (`task ci:prettier`) syncs the venv from
  `uv.lock` (`uv sync --locked`) and runs the Prettier hook on all tracked files. It
  runs whenever a JS, TS, JSON, Markdown or YAML file changes, docs-only PRs included.
- **Lockfile**: `uv.lock` is the single source of truth. The Lint job runs
  `task lint:lock` (`uv lock --check`) and fails when `uv.lock` is out of date with
  `pyproject.toml`; devcontainer setup syncs with `uv sync --locked` and never rewrites
  it. After changing dependencies, run `uv lock` and commit `uv.lock`.

All tools are **auto-configured in DevContainer** via `.devcontainer/devcontainer.json`.
Format on save is enabled by default.

## Architecture Decision Records

The `docs/adr/` directory is the primary design record for cosalette. Every significant
architecture choice — from hexagonal structure to the module layout — is captured there
with full context, options considered, and rationale.

**Before starting major work, read the ADR index** (`docs/adr/`) and at minimum:

| ADR                                                   | Topic                                                |
| ----------------------------------------------------- | ---------------------------------------------------- |
| [ADR-006](docs/adr/ADR-006-hexagonal-architecture.md) | Hexagonal architecture (ports & adapters)            |
| [ADR-007](docs/adr/ADR-007-testing-strategy.md)       | Testing strategy (`AppHarness`, sociable unit tests) |

**Creating a new ADR:** use `task adr:create -- <input.json>`. Never write ADR Markdown
directly — the renderer enforces the schema and auto-numbers the file.

## Project scaffolding (copier template)

This repo is scaffolded from
[`ff-fab/tmpl_python_project_kickstart`](https://github.com/ff-fab/tmpl_python_project_kickstart)
and pulls template changes via `task update:template`. The template assumes a plain
Python application, so a number of files — the maturin build backend, `docs.yml`,
`renovate.json`, `scripts/qa-task.sh` — deliberately do not match what it renders and
conflict on every update.

**Before running a template update, read
[`docs/maintenance/copier-template-divergence.md`](docs/maintenance/copier-template-divergence.md).**
It is the register of accepted deviations and carries an update checklist.

## Workflow

This project follows **GitHub Flow**:

1. Create a feature branch from `main`
2. Make changes with [conventional commits](https://www.conventionalcommits.org/)
   (`feat:`, `fix:`, `docs:`, `chore:`, etc.)
3. Run `task pre-pr` to pass all quality gates
4. Open a pull request — never push directly to `main`

## License

By contributing, you agree that your contributions will be licensed under the
[MIT License](LICENSE).
