#!/usr/bin/env bash
# Technique: State Transition / Error Guessing — a fresh clone, a linked
# worktree sharing its config, a stale `bd hook` shim in .git/hooks, and a
# tracked hook that lost its bd call.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
script="$repo_root/scripts/install-git-hooks.sh"

scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

git -C "$scratch" init -q -b main repo
cd "$scratch/repo"
mkdir -p .beads/hooks
for hook in pre-commit prepare-commit-msg post-checkout post-merge pre-push; do
    printf '#!/bin/sh\nbd hooks run %s "$@"\n' "$hook" > ".beads/hooks/$hook"
    chmod +x ".beads/hooks/$hook"
done
printf '#!/bin/sh\nexec bd hook post-checkout "$@"\n' > .git/hooks/post-checkout
chmod +x .git/hooks/post-checkout
git add -A && git -c user.name=t -c user.email=t@t -c core.hooksPath=/dev/null commit -qm init

output="$(bash "$script" 2>&1)"
[[ "$(git config core.hooksPath)" == "$scratch/repo/.beads/hooks" ]]
grep -F "$scratch/repo/.git/hooks/post-checkout" <<<"$output" >/dev/null

# A linked worktree shares the setting and resolves to the main worktree.
git worktree add -q "$scratch/wt" -b wt
(cd "$scratch/wt" && bash "$script" >/dev/null 2>&1)
[[ "$(git -C "$scratch/wt" config core.hooksPath)" == "$scratch/repo/.beads/hooks" ]]

# A tracked hook without its bd call is refused and the config is left alone.
git config --unset core.hooksPath
printf '#!/bin/sh\n' > .beads/hooks/pre-push
if bash "$script" >/dev/null 2>&1; then
    echo "a hook without 'bd hooks run' was accepted" >&2
    exit 1
fi
if git config core.hooksPath >/dev/null; then
    echo "core.hooksPath was set despite the refused hook" >&2
    exit 1
fi
printf 'install-git-hooks: hooksPath, worktree and broken-hook guard OK\n'
