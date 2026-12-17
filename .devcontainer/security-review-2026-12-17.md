# Devcontainer risk reassessment, 17 December 2026 UTC

This review replaces the acceptance of 13 December, which would have expired on 20
December. Each group was judged again and has its own review date. The baseline now
lists 233 exact findings: 169 Debian package fingerprints across 74 advisories, all
without a fixed trixie version, and 64 embedded Go dependencies. Four are critical, 229
are high, and the secret table is empty. Any changed fingerprint or secret fails the
gate immediately, whatever the review date says.

Evidence used:

- The amd64 image scans of 17 December on #609 and #610, plus a second scan of the
  pinned Go executables with the same Trivy version and a newer database.
- The Debian security tracker: every accepted Debian advisory is still open for trixie.
- The CISA catalogue of known exploited vulnerabilities, which lists none of them. The
  highest EPSS score is 0.033, for a kernel filesystem advisory from 2019.

What changed since 13 December:

- linux-libc-dev moved to 6.12.122-1, which removes 16 kernel rows. The remaining 23
  have new fingerprints.
- Later the same day Trivy listed six more kernel advisories (CVE-2026-146023, 146025,
  146151, 146163, 146212 and 146214). They affect IPv6 routing, the iSCSI and NVMe
  targets, IPsec and MPTCP in a running kernel. The package contains no executable, so
  they join `kernel_headers`. Debian has no trixie fix, and CISA lists none as
  exploited.
- bd 1.4.0 is in the image, so its compress row (CVE-2026-116591) is gone.
- Debian lists four new advisories (sqlite3, krb5, sudo and dpkg). The vulnerable
  programs are either not installed or never run here.
- The Go release of 10 December (1.26.12 and 1.27.5) disclosed six new advisories, which
  add 57 rows to the eight Go executables.

## Not reachable, next review by 17 January 2027

The evidence is a property of the image contents. It changes only when a package
changes, and that fails the gate without waiting for the review date.

| Group                   | Evidence                                                                                                                                                                                                                                                                                                                           |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `kernel_headers`        | 29 rows, including one critical, against linux-libc-dev 6.12.122-1. The package contains only C headers and documentation. Host exposure stays with cos-dam4.                                                                                                                                                                      |
| `sshd_only`             | Four OpenSSH advisories that cover sshd. Only openssh-client is installed.                                                                                                                                                                                                                                                         |
| `absent_components`     | systemd-homed (CVE-2026-16742), tpm2daemon (CVE-2026-24882) and the libxml2 Python bindings (CVE-2026-74860) are not installed. New: the `.recover` command injection needs the sqlite3 shell (CVE-2026-119586), and the stack exhaustion needs a Kerberos KDC (CVE-2026-137717). The image has only the shared libraries of both. |
| `no_privilege_boundary` | Five util-linux and libacl local privilege-escalation advisories (53 rows). The only interactive user, vscode, already has passwordless sudo.                                                                                                                                                                                      |
| `unused_cli_paths`      | fzf-tmux (CVE-2026-121716) and infocmp (CVE-2025-69720), as before. New: sudo_logsrvd (CVE-2026-150135) is installed with sudo but no service starts it, and dpkg-source (CVE-2026-91094) is only dangerous when it unpacks a hostile quilt source package. No repository script, task or hook runs either.                        |

## Reachable with a critical advisory, next review by 24 December 2026

Debian marks both critical advisories as minor issues without a security update. The
weekly interval stays because hostile input can reach the code.

| Group        | Exposure and usage rules                                                                                                                                                                                                                            |
| ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ssh_client` | Any SSH server the client contacts can trigger the rekey use-after-free (CVE-2026-60002). Command-line usernames can inject commands (CVE-2026-106583). Connect only to trusted SSH endpoints and use fixed usernames.                              |
| `parsers`    | libxml2 (including the critical CVE-2026-6653), expat, SQLite and Perl Archive::Tar parse files that can come from contributors or downloads. Restrict privileged jobs to trusted project artifacts, and keep them away from external XML and DTDs. |

## Reachable, next review by 30 December 2026

| Group                | Exposure and usage rules                                                                                                                                                                                                                                      |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `repository_network` | Git processes contributor-controlled repositories. curl and wget process server responses. Process untrusted repositories on disposable jobs without release credentials, use explicit HTTPS endpoints in privileged jobs, and avoid server-chosen filenames. |
| `local_tools`        | libX11 and libXrender can talk to a forwarded X server, and libslirp to nested guests. Avoid untrusted X servers and untrusted VM networking.                                                                                                                 |
| `go_tools`           | 64 rows in RootlessKit, Buildx, Dolt, bd, Syft and Task, described below. Use trusted build contexts, archives, registries and Dolt remotes in privileged jobs, keep listeners private, and treat a Syft failure as a failed build.                           |

### Go advisories of 10 December

| Advisory                       | Effect here                                                                                                                                                                        |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| CVE-2026-97047                 | None of the eight executables contains the affected `httputil.ReverseProxy` handler.                                                                                               |
| CVE-2026-97053                 | An `https://` proxy could read requests meant for another host. The repository configures no such proxy. Do not set one until the tools are rebuilt.                               |
| CVE-2026-97044, 97048 to 97050 | A hostile hostname, MIME header or JSON document can waste CPU or memory. Registries, remotes and local API clients supply that input, so the effect is a failed or slow tool run. |

Fixed builds exist only for two tools:

- Dolt 2.8.4 (15 December) removes the compress, x/net and gRPC rows but still uses Go
  1.27.3. The 2.8.2 update in #609 embeds the same versions as 2.7.9.
- Syft 1.58.0 (16 December) is built with Go 1.27.5 and drops the ar reader row. Two
  x/net rows remain.

Both are younger than the seven-day release-age wait, which guards against compromised
releases. Skipping it would trade a denial-of-service risk for a supply-chain risk. The
waits end on 22 and 23 December, Renovate runs on Mondays, and the review date of 30
December follows its run of 28 December. RootlessKit 3.4.0, Buildx 0.39.1, bd 1.4.0 and
Task 3.55.0 are the newest releases and have no fixed build. Their replacement is
tracked under cos-vpbv.

## Scope

The exception records residual risk. A malicious input can still disrupt review CI or
compromise a local session if the usage rules are ignored. It grants no host-kernel
disposition, and the amd64 scan is no evidence for arm64 or for the optional Claude Code
install. Trivy does not report Go dependencies of the containerd.io package, because it
attributes those files to the Debian package. A direct scan of the 2.4.3-1 binaries
shows x/net rows that the gate does not see. Remove rows as fixes land. Review early if
the image gains a production role, public service exposure, or privileged processing of
untrusted artifacts.
