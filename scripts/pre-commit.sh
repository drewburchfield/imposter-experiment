#!/usr/bin/env bash
set -euo pipefail

echo "🔍 Running repo security & quality checks..."

staged=$(git diff --cached --name-only --diff-filter=d)
if [ -z "$staged" ]; then
  echo "✅ Nothing staged; skipping checks."
  exit 0
fi

# 1. Block .env files outright
if printf '%s\n' "$staged" | grep -Eq '(^|/)\.env(\.local)?$'; then
  echo "❌ BLOCKED: .env file is staged for commit."
  exit 1
fi

# 2. Gitleaks secret scan (falls back to regex grep if gitleaks not installed)
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks protect --staged --no-banner --config .gitleaks.toml
else
  if printf '%s\n' "$staged" | tr '\n' '\0' | xargs -0 grep -E '(AKIA[0-9A-Z]{16}|ghp_[0-9a-zA-Z]{36}|github_pat_[0-9a-zA-Z]{82}|glpat-[0-9a-zA-Z_\-]{20}|sk-[0-9a-zA-Z]{48}|AIza[0-9A-Za-z_\-]{35}|eyJ[0-9a-zA-Z_\-]+\.eyJ[0-9a-zA-Z_\-]+\.)' 2>/dev/null; then
    echo "❌ BLOCKED: Possible secret detected in staged files."
    exit 1
  fi
fi

# 3. Ruff on staged Python files
py_files=$(printf '%s\n' "$staged" | grep -E '\.py$' || true)
if [ -n "$py_files" ] && command -v ruff >/dev/null 2>&1; then
  printf '%s\n' "$py_files" | tr '\n' '\0' | xargs -0 ruff check
fi

# 4. npm audit when frontend package files change
if printf '%s\n' "$staged" | grep -Eq 'ai_game_simulation/frontend/package(-lock)?\.json'; then
  if [ -f ai_game_simulation/frontend/package.json ]; then
    echo "📦 Auditing frontend dependencies..."
    (cd ai_game_simulation/frontend && npm audit --audit-level=high)
  fi
fi

echo "✅ All pre-commit checks passed."
