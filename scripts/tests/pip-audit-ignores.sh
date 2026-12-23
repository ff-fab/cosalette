#!/usr/bin/env bash
set -euo pipefail

scratch="$(mktemp -d)"
trap 'rm -rf "${scratch}"' EXIT

printf '# comment\n\nCVE-TEST-1\tpkg\t2099-01-01\tcos-test\tReviewed\nCVE-TEST-2\tpkg\t2000-01-01\tcos-test\tStale\n' \
    > "${scratch}/ok.tsv"
printf 'CVE-TEST-3\tpkg\t2099-01-01\n' > "${scratch}/short.tsv"
printf 'CVE-TEST-4\tpkg\t01/01/2099\tcos-test\tBad date\n' > "${scratch}/date.tsv"

# Unexpired rows become arguments; expired rows are reported and not ignored.
out="$(bash scripts/pip-audit-ignores.sh "${scratch}/ok.tsv" 2> "${scratch}/err")"
test "${out}" = "--ignore-vuln=CVE-TEST-1"
grep -q 'expired CVE-TEST-2' "${scratch}/err"

# The review date itself is still covered.
out="$(AUDIT_POLICY_DATE=2099-01-01 bash scripts/pip-audit-ignores.sh "${scratch}/ok.tsv" 2>/dev/null)"
test "${out}" = "--ignore-vuln=CVE-TEST-1"

# Malformed rows fail the call.
for bad in short date; do
    if bash scripts/pip-audit-ignores.sh "${scratch}/${bad}.tsv" >/dev/null 2>&1; then
        echo "expected failure for ${bad}.tsv" >&2
        exit 1
    fi
done

# The committed list itself parses.
bash scripts/pip-audit-ignores.sh >/dev/null
echo "pip-audit acceptance tests passed"
