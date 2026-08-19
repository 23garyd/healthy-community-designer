#!/usr/bin/env bash
# Fails if anything key-shaped is committed to the tree.
# SOW Appendix C item 3: secrets management from commit one.
set -uo pipefail

FAIL=0
scan() {
  local label="$1" pattern="$2"
  # Exclude this script, the env template, and the lockfile-ish noise.
  if git grep -nIE "$pattern" -- \
       ':!scripts/check_secrets.sh' ':!.env.example' ':!*.lock' 2>/dev/null | grep .; then
    echo "::error::possible committed secret — $label"
    FAIL=1
  fi
}

scan "Census API key (40 hex chars)"      '\b[0-9a-f]{40}\b'
scan "Google/Gemini API key"              'AIza[0-9A-Za-z_-]{35}'
scan "Anthropic API key"                  'sk-ant-[0-9A-Za-z_-]{20,}'
scan "OpenAI API key"                     '\bsk-[A-Za-z0-9]{32,}\b'
scan "AWS access key id"                  '\b(AKIA|ASIA)[0-9A-Z]{16}\b'
scan "generic assigned secret"            '(api[_-]?key|secret|token|password)[[:space:]]*[=:][[:space:]]*["'"'"'][^"'"'"']{16,}'
scan "private key block"                  'BEGIN [A-Z ]*PRIVATE KEY'

if [ "$FAIL" -eq 0 ]; then
  echo "no committed secrets found"
fi
exit "$FAIL"
