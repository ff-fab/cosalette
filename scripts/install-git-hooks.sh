#!/usr/bin/env bash
# Point git at the tracked hooks in .beads/hooks/ (run by `task hooks:install`
# and by .devcontainer/post-create.sh).
#
# Each tracked hook runs bd's section (`bd hooks run <hook>`, present in bd 1.3.x
# and 1.4.x) and then chains to `pre-commit run --hook-stage <hook>`, so beads and
# the pre-commit hooks both run from one hooks directory. Nothing is generated:
# the hooks are committed, so this script only sets core.hooksPath.
#
# core.hooksPath is set to the absolute path of the main worktree's .beads/hooks,
# as `bd hooks install` does, so linked worktrees (which share the repository
# config) run the same hooks. Stale shims left in the git dir's own hooks/ folder
# (for example bd 0.55.x shims that call the removed `bd hook` command) are
# ignored by git once core.hooksPath is set; the script lists them so you can
# remove them.
#
# Do not run `bd hooks install` here: it rewrites the version markers in the
# tracked hooks and dirties the tree. After a bd upgrade (cos-yu8y), the
# maintainer runs it once; with core.hooksPath set it rewrites only the beads
# section of .beads/hooks/* in place, and the result is committed.
set -euo pipefail

HOOKS="pre-commit prepare-commit-msg post-checkout post-merge pre-push"

main_worktree="$(git worktree list --porcelain | sed -n '1s/^worktree //p')"
if [[ -z "$main_worktree" ]]; then
    echo "install-git-hooks: not inside a git repository" >&2
    exit 1
fi
hooks_dir="$main_worktree/.beads/hooks"

missing=0
for hook in $HOOKS; do
    if [[ ! -x "$hooks_dir/$hook" ]]; then
        echo "install-git-hooks: $hooks_dir/$hook is missing or not executable" >&2
        missing=1
    elif ! grep -q "bd hooks run $hook" "$hooks_dir/$hook"; then
        echo "install-git-hooks: $hooks_dir/$hook does not call 'bd hooks run $hook'" >&2
        missing=1
    fi
done
if [[ "$missing" -ne 0 ]]; then
    exit 1
fi

if ! command -v bd >/dev/null 2>&1; then
    echo "install-git-hooks: warning: bd not on PATH; the hooks will skip their beads section" >&2
elif ! bd hooks run --help >/dev/null 2>&1; then
    echo "install-git-hooks: warning: $(bd version 2>/dev/null | head -n 1) has no 'bd hooks run'" >&2
fi

git config core.hooksPath "$hooks_dir"
echo "core.hooksPath = $hooks_dir"

legacy_dir="$(git rev-parse --path-format=absolute --git-common-dir)/hooks"
stale=()
for hook in $HOOKS; do
    [[ -f "$legacy_dir/$hook" ]] && stale+=("$legacy_dir/$hook")
done
if [[ "${#stale[@]}" -gt 0 ]]; then
    echo "Ignored now that core.hooksPath is set (safe to remove): ${stale[*]}"
fi
