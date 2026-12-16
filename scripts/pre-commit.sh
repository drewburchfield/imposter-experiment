#!/usr/bin/env bash
set -euo pipefail

echo "🔍 Running repo security & quality checks..."

staged_paths=()
while IFS= read -r -d '' path; do
  staged_paths+=("$path")
done < <(git diff --cached --name-only --diff-filter=d -z)

if [ "${#staged_paths[@]}" -eq 0 ]; then
  echo "✅ Nothing staged; skipping checks."
  exit 0
fi

# 1. Block .env files outright
for path in "${staged_paths[@]}"; do
  if [[ "$path" =~ (^|/)\.env(\.local)?$ ]]; then
    echo "❌ BLOCKED: .env file is staged for commit ($path)."
    exit 1
  fi
done

# 2. Gitleaks secret scan (falls back to staged-index regex scan if gitleaks not installed)
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks protect --staged --no-banner --config .gitleaks.toml
else
  secret_pattern='(AKIA[0-9A-Z]{16}|ghp_[0-9a-zA-Z]{36}|github_pat_[0-9a-zA-Z]{82}|glpat-[0-9a-zA-Z_\-]{20}|sk-[0-9a-zA-Z]{48}|AIza[0-9A-Za-z_\-]{35}|eyJ[0-9a-zA-Z_\-]+\.eyJ[0-9a-zA-Z_\-]+\.)'
  for path in "${staged_paths[@]}"; do
    set +e
    git show ":$path" | grep -Eq "$secret_pattern"
    rc=$?
    set -e
    if [ "$rc" -eq 0 ]; then
      echo "❌ BLOCKED: Possible secret detected in staged file: $path"
      exit 1
    elif [ "$rc" -ne 1 ]; then
      echo "❌ BLOCKED: Secret scanner failed on staged file: $path (exit $rc)"
      exit 1
    fi
  done
fi

# 3. Ruff on staged Python files
py_files=()
for path in "${staged_paths[@]}"; do
  if [[ "$path" == *.py ]]; then
    py_files+=("$path")
  fi
done
if [ "${#py_files[@]}" -gt 0 ] && command -v ruff >/dev/null 2>&1; then
  ruff check -- "${py_files[@]}"
fi

# 4. npm audit when frontend package files change
for path in "${staged_paths[@]}"; do
  if [[ "$path" =~ ai_game_simulation/frontend/package(-lock)?\.json$ ]]; then
    if [ -f ai_game_simulation/frontend/package.json ]; then
      echo "📦 Auditing frontend dependencies..."
      (cd ai_game_simulation/frontend && npm audit --audit-level=high)
    fi
    break
  fi
done

echo "✅ All pre-commit checks passed."
