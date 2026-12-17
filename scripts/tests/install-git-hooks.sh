#!/usr/bin/env bash
# Technique: State Transition / Error Guessing — a fresh clone, a linked
# worktree sharing its config, the same repository under another path (host and
# devcontainer), a stale `bd hook` shim in .git/hooks, and a tracked hook that
# lost its bd call.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
script="$repo_root/scripts/install-git-hooks.sh"

scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

# The fixture hooks call bd: a stub records the calls, so the test neither needs
# the real tool nor touches its store.
mkdir "$scratch/bin"
cat > "$scratch/bin/bd" <<'STUB'
#!/bin/sh
echo "$PWD $*" >> "$BD_STUB_LOG"
STUB
chmod +x "$scratch/bin/bd"
export BD_STUB_LOG="$scratch/bd.log" PATH="$scratch/bin:$PATH"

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
[[ "$(git config core.hooksPath)" == ".beads/hooks" ]]
grep -F "$scratch/repo/.git/hooks/post-checkout" <<<"$output" >/dev/null

# A linked worktree shares the setting and runs its own tracked hooks: adding it
# fires post-checkout there.
: > "$BD_STUB_LOG"
git worktree add -q "$scratch/wt" -b wt
grep -F "$scratch/wt hooks run post-checkout" "$BD_STUB_LOG" >/dev/null
(cd "$scratch/wt" && bash "$script" >/dev/null 2>&1)
[[ "$(git -C "$scratch/wt" config core.hooksPath)" == ".beads/hooks" ]]
git worktree remove "$scratch/wt"

# The config keeps working when the repository has another absolute path, as the
# bind-mounted checkout does on the host.
mv "$scratch/repo" "$scratch/host"
cd "$scratch/host"
: > "$BD_STUB_LOG"
git checkout -q -b moved
grep -F "$scratch/host hooks run post-checkout" "$BD_STUB_LOG" >/dev/null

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
printf 'install-git-hooks: hooksPath, worktree, moved repository and broken-hook guard OK\n'
