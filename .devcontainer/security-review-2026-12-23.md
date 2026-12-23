# Devcontainer risk reassessment, 23 December 2026 UTC

This review updates the [acceptance of 17 December](security-review-2026-12-17.md). Two
groups, `ssh_client` and `parsers`, would have expired on 24 December, and the image
scan on #613 reported 22 new fingerprints. Every group was judged again. The baseline
now lists exactly the 254 HIGH/CRITICAL findings of the refreshed amd64 image, and the
secret table is empty. Any changed fingerprint or secret still fails the gate at once,
whatever the review date says.

Evidence used:

- The amd64 image scan of #613 after the apt refresh (run 51281106669, Trivy 0.77.0),
  compared with the first scan of the same PR (run 51220429646).
- The Debian security tracker for every new and every expiring advisory.
- The CISA catalogue of known exploited vulnerabilities, which lists none of them, and
  EPSS scores of 22 December: the highest is 0.0045, for CVE-2026-60002.
- The package contents of the current devcontainer: no program links NSS, only the
  `en_US.UTF-8` locale is generated, and vim-runtime (filetype scripts) is absent.

## Fixed instead of accepted

- **sudo (CVE-2026-150135 and the rest of DSA-6727-1).** Debian published
  1.9.16p2-3+deb13u8 in trixie-security, but BuildKit reused the cached apt layer from
  earlier in ISO week 52, so the image still had deb13u5. `APT_SECURITY_REFRESH` now
  starts with 2026-12-23 in the Dockerfile and `devcontainer.json`, and the rebuilt
  image has the fix. The `unused_cli_paths` row is removed.
- **CVE-2026-97047 (14 Go rows).** Trivy no longer reports the advisory for any of the
  eight Go executables, so its rows are removed as stale.

## Not reachable, next review by 17 January 2027 (unchanged)

| Group               | New rows and evidence                                                                                                                                                                                                                                                                                                                                                                                                  |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `kernel_headers`    | 13 runtime-kernel advisories (SMB client and smbdirect, MPTCP, netfilter conntrack, xfrm, UDP, inet timewait and perf). linux-libc-dev holds only headers.                                                                                                                                                                                                                                                             |
| `absent_components` | krb5 CVE-2026-144713 needs a Kerberos service that maps principals with `auth_to_local`, and CVE-2026-144715 needs kadmind; neither exists. glibc CVE-2026-146838 needs the CP1255 charset of the `yi_US` locale, which is not generated. NSS CVE-2026-149235 is in a library that no installed program links. vim CVE-2026-155333 is in the README filetype script, which vim-tiny does not ship without vim-runtime. |

`sshd_only` and `no_privilege_boundary` are unchanged. `unused_cli_paths` loses its sudo
row.

## Reachable with a critical advisory, next review by 30 or 31 December 2026

The weekly interval stays. Debian still marks CVE-2026-60002 (OpenSSH) and CVE-2026-6653
(libxml2) as minor issues without a security update; the other libxml2 rows are queued
for a trixie point release. Neither is known to be exploited. One more week is the
longest extension the evidence supports for hostile-input paths with a critical rating.
`parsers` gets one day less: the new SQLite FTS5 heap overflows can execute code, so its
risk went up and its review must fall within seven days, on 30 December.

| Group        | Change                                                                                                                                                                                                                                            |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ssh_client` | Expiry 24 → 31 December. Usage rules unchanged: connect only to trusted SSH endpoints and use fixed usernames.                                                                                                                                    |
| `parsers`    | Expiry 24 → 30 December, because the risk went up. Adds the SQLite FTS5 heap overflows CVE-2026-154739 and 154740 (no trixie fix). New usage rule: do not open untrusted SQLite databases. The XML, DTD and trusted-artifact rules are unchanged. |

## Reachable, next review by 30 December 2026 (unchanged)

`repository_network` and `local_tools` have no new rows and no trixie fix. `go_tools`
gains one row: Buildx 0.39.1 vendors `github.com/docker/docker` v28.5.2 with the
insecure-registry DNS fallback (CVE-2026-92543). There is no fixed release. It only
matters for a registry whose DNS answer mixes a loopback and a public address, so use
registries with stable DNS and never mark registries as insecure. The 30 December date
still follows Renovate's run of 28 December, when Dolt 2.8.4 and Syft 1.58.0 clear the
release-age wait.

## Python dependencies

`task security:audit` failed on Pillow 13.0.0 (CVE-2026-137940, GHSA-rr9w-vmjp-9cg9,
moderate): ImageMath integer division by -1 on `INT32_MIN` raises SIGFPE. No Pillow
release contains the fix. Pillow is only a dev-group dependency of cairosvg, which
renders the repository's own brand SVGs, and nothing calls ImageMath. The advisory is
accepted until 6 January 2027 in the new `scripts/python-audit-acceptance.tsv`, whose
unexpired rows become `pip-audit --ignore-vuln` arguments. An expired row stops
applying, so the audit fails again until it is re-evaluated. Remove the row once a fixed
Pillow is released.

## Scope

The scope of the [17 December review](security-review-2026-12-17.md) still applies: the
exception records residual risk, grants no host-kernel disposition, and is no evidence
for arm64 or the optional Claude Code install. The Docker daemon from docker-ce 29.10.2
may share CVE-2026-92543, but Trivy attributes its files to the Debian package and does
not report them.
