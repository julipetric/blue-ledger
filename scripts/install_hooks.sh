#!/usr/bin/env sh
# Install the repository's git hooks. The pre-commit hook runs the privacy guard over every
# tracked file (including files staged for this commit) and blocks the commit on any hit.
set -eu

root=$(git rev-parse --show-toplevel)
hooks_dir=$(git rev-parse --git-path hooks)
mkdir -p "$hooks_dir"

cat > "$hooks_dir/pre-commit" <<'EOF'
#!/usr/bin/env sh
# Installed by scripts/install_hooks.sh
exec uv run --quiet python scripts/privacy_guard.py
EOF
chmod +x "$hooks_dir/pre-commit"

echo "Installed pre-commit hook in $hooks_dir (repo: $root)"
