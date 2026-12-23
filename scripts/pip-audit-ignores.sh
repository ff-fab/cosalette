#!/usr/bin/env bash
# Print one --ignore-vuln=ID argument per unexpired row of the reviewed pip-audit
# exception list. Expired rows are reported on stderr and NOT ignored, so the
# audit fails until someone re-evaluates them. Malformed rows fail the call.
set -euo pipefail

acceptance="${1:-scripts/python-audit-acceptance.tsv}"
today="${AUDIT_POLICY_DATE:-$(date -u +%F)}"

awk -F '\t' -v today="${today}" '
    /^#/ || NF == 0 { next }
    NF != 5 { print "pip-audit acceptance: expected five TSV fields: " $0 > "/dev/stderr"; bad = 1; next }
    $1 !~ /^[A-Za-z0-9-]+$/ { print "pip-audit acceptance: invalid id " $1 > "/dev/stderr"; bad = 1; next }
    $3 !~ /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/ { print "pip-audit acceptance: invalid date " $3 > "/dev/stderr"; bad = 1; next }
    $5 == "" { print "pip-audit acceptance: missing reason for " $1 > "/dev/stderr"; bad = 1; next }
    $3 < today { print "pip-audit acceptance: expired " $1 " (" $2 ", " $3 ") — re-evaluate it" > "/dev/stderr"; next }
    { print "--ignore-vuln=" $1 }
    END { if (bad) exit 1 }
' "${acceptance}"
