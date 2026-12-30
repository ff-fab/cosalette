# Devcontainer risk reassessment, 28 December 2026 UTC

This review updates the [acceptance of 23 December](security-review-2026-12-23.md). Four
groups would have expired on 30 December and `ssh_client` on 31 December. The image scan
also reports 80 new fingerprints, so the PR validation build failed on #620 to #623.
Every group was judged again. With all four updates merged, the baseline lists exactly
the 317 HIGH/CRITICAL findings of the amd64 image, and the secret table is empty. Any
changed fingerprint or secret still fails the gate at once, whatever the review date
says.

Evidence used:

- A local amd64 build with Dolt 2.8.6, Syft 1.58.0, bd 1.4.1 and opencode 2.6.6 (#620 to
  #623), scanned with the pinned Trivy 0.77.0. The CI scan logs were not available for
  this review.
- The Debian security tracker for every accepted and every new Debian advisory: all are
  still open in trixie. trixie-proposed-updates holds no fix for them either.
- The CISA catalogue of known exploited vulnerabilities (2026.12.23), which lists none
  of them, and EPSS scores of 28 December.
- The contents of the built image, checked against the claim of each group.
- The latest upstream releases of every Go tool with accepted rows.

## Fixed instead of accepted

- **bd 1.4.1 (#622)** is built with Go 1.27.5 and x/net 0.64.0. All six bd rows are
  removed.
- **Syft 1.58.0 (#621)** removes the five Go standard library rows and the `ar` reader
  row (GHSA-8r27-mm5g-38ww). Its x/net moves from 0.62.0 to 0.63.0, one release short of
  the fix for CVE-2026-97044, so that row is replaced and not removed.

Dolt 2.8.6 (#620) and opencode 2.6.6 (#623) change no rows.

## Not reachable, next review by 17 January 2027 (unchanged)

| Group                   | Result                                                                                                                                                                                                                                                                                                                                       |
| ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `kernel_headers`        | 77 new advisories. Three are critical: CVE-2026-146371 (MediaTek Ethernet), CVE-2026-157425 (iSCSI target) and CVE-2026-157469 (UDP segmentation offload). The rest are in drivers, file systems, networking, bpf and other runtime-kernel code. linux-libc-dev has no executable file. Their effect on the host kernel belongs to cos-dam4. |
| `absent_components`     | vim CVE-2026-154491 joins, for vim-common and vim-tiny. The flaw is in the `ccomplete.vim` runtime script. vim-runtime is not installed and the script is not in the image.                                                                                                                                                                  |
| `sshd_only`             | No new rows. openssh-server is not installed.                                                                                                                                                                                                                                                                                                |
| `no_privilege_boundary` | No new rows. The interactive user still has passwordless sudo.                                                                                                                                                                                                                                                                               |
| `unused_cli_paths`      | No new rows. No repository script, task, hook or service runs the affected programs.                                                                                                                                                                                                                                                         |

## Reachable with a critical advisory, next review by 4 January 2027

These groups take hostile input and hold a critical advisory without a fix. They get one
week from this review, which keeps the weekly interval.

| Group        | Change                                                                                                                                                                                                                                                     |
| ------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ssh_client` | Expiry 31 December → 4 January. Highest EPSS score 0.0045 (CVE-2026-60002). Connect only to trusted SSH endpoints and use fixed usernames.                                                                                                                 |
| `parsers`    | Expiry 30 December → 4 January. The highest EPSS score rose from below 0.004 to 0.0079 (expat CVE-2026-137992). Use trusted project artifacts in privileged jobs, keep those jobs away from external XML and DTDs, and open no untrusted SQLite databases. |

## Reachable, next review by 11 January 2027

These groups hold no critical advisory. The expiry moves from 30 December by two weeks
from this review.

| Group                | Reason                                                                                                                                                                                                                                                                                                                                  |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `repository_network` | Highest EPSS score 0.0066 (CVE-2026-111760). The git rows are for Debian's git 2.47.3. The devcontainer's own git 2.56.1 comes first on `PATH`, so do not call `/usr/bin/git` on untrusted repositories.                                                                                                                                |
| `local_tools`        | Highest EPSS score 0.0033. Avoid untrusted X servers and untrusted VM networking.                                                                                                                                                                                                                                                       |
| `go_tools`           | Highest EPSS score 0.0125 (CVE-2026-97044). RootlessKit 3.4.0, Buildx 0.39.1, Task 3.55.0 and Syft 1.58.0 are the latest releases. Dolt 2.9.1, still inside the release-age wait, was scanned and keeps the same five Go 1.27.3 rows as 2.8.6. The usage rules in the acceptance file still apply. cos-vpbv tracks replacing the tools. |

## Python dependencies

CVE-2026-137940 (Pillow) stays accepted until 6 January 2027, without an extension.
Pillow 13.0.0 is still the latest release. The fix is merged for 13.1.0, which is due on
2 January 2027. Remove the row once that release can be locked.

## Scope

The scope of the [17 December review](security-review-2026-12-17.md) still applies: the
exception records residual risk, grants no host-kernel disposition, and is no evidence
for arm64 or the optional Claude Code install.
