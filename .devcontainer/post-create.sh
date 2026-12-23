#!/bin/bash
# Post-create setup script for devcontainer
set -e

export PATH="/home/vscode/.local/bin:$PATH"

ensure_git_repo() {
    local repo_root="/workspace"

    if ! command -v git >/dev/null 2>&1; then
        echo "❌ git is required but not installed."
        return 1
    fi

    if git -C "$repo_root" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        return 0
    fi

    echo "❌ No Git repository found at ${repo_root}."
    echo "   Git-dependent setup cannot continue."
    echo "   Initialize one now with: git -C ${repo_root} init -b main"
    echo "   Tip: during scaffolding, set 'init_git_on_copy' to true to do this automatically."
    return 1
}

echo "🏠 Setting up cosalette development environment..."

# Python setup
echo "📦 Setting up Python..."
cd /workspace

# Check if venv exists but has broken symlinks (stale uv cache)
if [ -d ".venv" ]; then
    if ! uv pip check &>/dev/null; then
        echo "⚠️  Detected stale venv (broken symlinks), recreating..."
        rm -rf .venv
    fi
fi

# --locked: install exactly what uv.lock pins and fail on drift, so setup
# (locally and in every devcontainer-run CI job) never rewrites uv.lock behind
# your back. A checkout without a lock (e.g. a fresh scaffold) creates one first.
if [ ! -f uv.lock ]; then
    echo "⚠️  No uv.lock found; creating one with 'uv lock'..."
    uv lock
fi
if ! uv sync --locked --all-groups --all-extras; then
    echo "❌ uv.lock is out of date with pyproject.toml (or the sync failed)." >&2
    echo "   Run 'uv lock', commit uv.lock, then rerun .devcontainer/post-create.sh." >&2
    exit 1
fi
echo "✅ Python dependencies installed"

# Ensure git is available before git-dependent setup steps.
ensure_git_repo

# Install pre-commit hooks (if configured)
cd /workspace
if [ -f ".pre-commit-config.yaml" ]; then
    echo "🪝 Installing pre-commit hook environments..."
    # The tracked hooks in .beads/hooks/ run bd and chain to pre-commit, so we
    # only download hook environments here, not pre-commit's own git shims.
    if uv run --group dev pre-commit install-hooks; then
        echo "✅ Pre-commit hook environments installed successfully"
    else
        echo "⚠️  pre-commit install-hooks had issues, but continuing..."
    fi
fi

# Point git at .beads/hooks/. Nothing else sets core.hooksPath on a fresh clone
# (`bd init --skip-hooks` below only runs without .beads/), and without it git
# falls back to whatever shims sit in .git/hooks/.
echo "🪝 Pointing git at the tracked hooks..."
bash scripts/install-git-hooks.sh || echo "⚠️  Git hook setup had issues, continuing..."

# Install beads MCP server for Copilot integration (Python-based)
echo "🔮 Installing beads MCP server..."
uv tool install beads-mcp 2>/dev/null || echo "⚠️  beads-mcp install had issues, continuing..."

# Ensure beads.role is set BEFORE init so bd doesn't prompt for sole-maintainer
if ! git config beads.role >/dev/null 2>&1; then
    git config beads.role maintainer
    echo "✅ Set beads.role = maintainer"
fi

# Initialize beads issue tracker if not already done
cd /workspace
if [ ! -d ".beads" ]; then
    echo "🔮 Initializing beads issue tracker..."
    bd init --quiet --skip-hooks --server --prefix "cos"
    echo "✅ Beads initialized"
else
    echo "✅ Beads already initialized"
fi

# Install the beads Claude Code plugin (slash commands, hooks, MCP tools).
# `bd doctor` asks for this under INTEGRATIONS -> Claude Plugin.
# Everything the plugin writes is machine-local (~/.claude/plugins/ and
# ~/.claude/settings.local.json), so a rebuild reproduces it while nothing lands
# in the repo. The project's own SessionStart hook is tracked in
# .claude/settings.json and arrives with the clone, so it is not installed here.
# Both steps are tolerated on re-run, and CI images build without the claude
# binary, so a missing CLI is a skip rather than a failure.
if command -v claude >/dev/null 2>&1; then
    echo "🔌 Installing beads Claude Code plugin..."
    timeout 120 claude plugin marketplace add steveyegge/beads </dev/null >/dev/null 2>&1 || true
    # steveyegge/beads registers its marketplace as "beads-marketplace".
    if timeout 120 claude plugin install beads@beads-marketplace </dev/null >/dev/null 2>&1; then
        echo "✅ beads Claude Code plugin installed"
    else
        echo "⚠️  beads plugin install had issues (may already be installed), continuing..."
    fi
else
    # `claude` missing has two very different causes, and conflating them is how
    # the dangling-symlink bug (cos-9epi) stayed invisible for so long: a broken
    # image is a defect worth shouting about, while a deliberately claude-less CI
    # image is routine. Neither aborts postCreate — the rest of the setup is
    # independent of the plugin.
    _claude_link="/usr/local/bin/claude"
    if [ -L "${_claude_link}" ] && [ ! -e "${_claude_link}" ]; then
        echo "⚠️  WARNING: ${_claude_link} is a dangling symlink → $(readlink "${_claude_link}")" >&2
        echo "⚠️  The image's Claude Code install is broken; beads plugin NOT installed." >&2
        echo "⚠️  Fix the symlink target in .devcontainer/Dockerfile and rebuild the devcontainer." >&2
    elif [ -x /home/vscode/.local/bin/claude ]; then
        echo "⚠️  WARNING: claude exists at /home/vscode/.local/bin/claude but is not on PATH." >&2
        echo "⚠️  beads plugin NOT installed. PATH=${PATH}" >&2
        echo "⚠️  Check the /usr/local/bin/claude symlink in .devcontainer/Dockerfile." >&2
    else
        echo "ℹ️  claude CLI genuinely absent — skipping beads plugin install"
        echo "   (expected for CI images built with INSTALL_CLAUDE_CODE=false)"
    fi
fi

# SSH: seed known_hosts for GitHub so the first git push doesn't trigger a TOFU prompt.
# VS Code forwards the host's SSH agent automatically (SSH_AUTH_SOCK), so keys never
# enter the container. We just need known_hosts to be pre-populated and writable.
mkdir -p /home/vscode/.ssh
chmod 700 /home/vscode/.ssh
ssh-keyscan -t ed25519 github.com >> /home/vscode/.ssh/known_hosts 2>/dev/null
chmod 644 /home/vscode/.ssh/known_hosts
chown -R vscode:vscode /home/vscode/.ssh
echo "✅ SSH known_hosts seeded (agent forwarding handles authentication)"

# GitHub CLI: disable pager (prevents 'alternate buffer' issues with Copilot in VS Code)
# gh defaults to $PAGER (=less) when its own pager config is blank.
# GH_PAGER=cat is set via remoteEnv, but gh config persists across shell sessions.
gh config set pager cat 2>/dev/null || true


# Refresh opencode-go model list.
# The plan is in beta and the model list rotates; running --refresh once at
# container setup time warms the local cache so /models shows current options.
# Re-run manually at any time: opencode models opencode-go --refresh
if command -v opencode >/dev/null 2>&1; then
    echo "🤖 Refreshing opencode-go model list..."
    # OPENCODE_API_KEY may be absent from the process environment when the key
    # was supplied at scaffold time (written to .env) but is not set on the host
    # (remoteEnv would forward an empty string in that case).  Pluck it from
    # .env so both auth paths work reliably.
    if [ -z "${OPENCODE_API_KEY:-}" ] && [ -f ".env" ]; then
        _oc_key=$(grep -m1 '^OPENCODE_API_KEY=' .env | cut -d= -f2-)
        [ -n "${_oc_key}" ] && export OPENCODE_API_KEY="${_oc_key}"
        unset _oc_key
    fi
    if opencode models opencode-go --refresh 2>/dev/null; then
        echo "✅ opencode-go model cache updated"
    else
        echo "⚠️  Could not refresh opencode-go models (check OPENCODE_API_KEY)"
    fi
fi


# GitHub CLI authentication reminder
echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "✨ DevContainer ready! Development environment configured."
echo ""
echo "🔧 Maintenance:"
echo "   Update pre-commit hooks: ./scripts/update-precommit.sh"
echo ""
echo "GitHub CLI: Run 'gh auth login' if needed"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
