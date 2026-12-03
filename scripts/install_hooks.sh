#!/usr/bin/env sh
# Install the repository's git hooks. The pre-commit hook runs the privacy guard over every
# tracked file (including files staged for this commit) and blocks the commit on any hit.
#
# Hooks are shared by every worktree of the clone, and a worktree may hold a branch without
# the guard (an orphan branch of PR assets, say). So the hook runs the guard and the denylist
# of the main checkout against the worktree that is committing.
set -eu

root=$(git rev-parse --show-toplevel)
hooks_dir=$(git rev-parse --git-path hooks)
mkdir -p "$hooks_dir"

cat > "$hooks_dir/pre-commit" <<'HOOK'
#!/usr/bin/env sh
# Installed by scripts/install_hooks.sh
set -eu
main=$(cd "$(git rev-parse --git-common-dir)/.." && pwd)
exec uv run --quiet --project "$main" python "$main/scripts/privacy_guard.py" \
    --root "$(git rev-parse --show-toplevel)" --denylist "$main/.privacy-denylist"
HOOK
chmod +x "$hooks_dir/pre-commit"

echo "Installed pre-commit hook in $hooks_dir (repo: $root)"
