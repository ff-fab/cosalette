# Devcontainer risk acceptance, 13–20 December 2026 UTC

I accept all 177 exact image findings listed in the baseline for eight calendar days of
development and CI use. The last covered day is 20 December UTC. 115 rows have evidence
that the vulnerable code is not installed or cannot be reached across a privilege
boundary. The other 62 rows are plausibly reachable, and neither Debian nor upstream
offers a fixed build. I accept their residual risk under the usage rules below, as on 4
December. Rebuild and reassess under cos-nxu6 before 21 December. Any changed
fingerprint or secret fails the gate immediately. The decision covers the amd64 image
built on #603.

That rebuild refreshed the apt layer, which earlier PR builds had restored from the
weekly build cache. It removes the glibc, libunbound8 and older linux-libc-dev rows that
Debian has fixed. The image reported four critical and 173 high findings and an empty
secret table. That is 155 Debian package fingerprints across 80 advisories, plus eight
embedded Go dependencies. No Debian row lists a fixed version. The Go rows list fixed
module versions, but the newest Buildx (0.39.1) and Dolt (2.8.3) releases still embed
the affected modules. bd 1.4.0 fixes its compress row but needs a one-way store
migration first (cos-yu8y). The cosalette package no longer depends on orjson
(PYSEC-2026-4403 to 4406, no fixed release); its JSON helpers use the standard library.
[Rebuilt scan](https://github.com/ff-fab/cosalette/actions/runs/49127606051/job/151122943465)
· [Debian tracker](https://security-tracker.debian.org/tracker/)

## Not reachable

| Group                   | Evidence                                                                                                                                                                                                                                                                                                      |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `kernel_headers`        | 39 rows, including one critical, against linux-libc-dev 6.12.121-1. The package contains only C headers and two documentation files, with no executable code. The runner executes Ubuntu 7.0.0-1020-azure. Host exposure stays with cos-dam4.                                                                 |
| `sshd_only`             | Four OpenSSH advisories that cover forwarding policy and GSSAPI authentication state in sshd. The image installs openssh-client only, and no sshd binary is present.                                                                                                                                          |
| `absent_components`     | systemd-homed (CVE-2026-16742) is not installed, only libsystemd0 and libudev1 are. GnuPG's tpm2daemon (CVE-2026-24882) is missing from `/usr/lib/gnupg`, and the scan lists no tpm2daemon package. The libxml2 double free (CVE-2026-74860) needs the Python bindings, but python3-libxml2 is not installed. |
| `no_privilege_boundary` | Five util-linux and libacl local privilege-escalation advisories (53 package rows). Each needs a less privileged user to subvert a root operation. The only interactive user, vscode, already has passwordless sudo, and the image runs no setuid mount service for other users.                              |
| `unused_cli_paths`      | fzf-tmux (CVE-2026-121716) and infocmp (CVE-2025-69720). The flaws live in the wrapper script and the program, not in the fzf or ncurses libraries. No repository script, task or hook runs either program. Their arguments come from the local user.                                                         |

## Reachable, accepted with usage rules

| Group                | Exposure and usage rules                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ssh_client`         | Any SSH server the client contacts can trigger the critical rekey use-after-free (CVE-2026-60002). Command-line usernames can inject commands (CVE-2026-106583). Git over SSH reaches both. Connect only to trusted SSH endpoints and use fixed usernames.                                                                                                                                                                                                                                                                                                                |
| `parsers`            | libxml2 (including the critical CVE-2026-6653), expat, SQLite and Perl Archive::Tar parse files and archives that can come from contributors or downloads. Restrict privileged jobs to trusted project artifacts, and keep them away from external XML and DTDs.                                                                                                                                                                                                                                                                                                          |
| `repository_network` | Git processes contributor-controlled repositories. curl and wget process server responses, filenames and connection reuse. Process untrusted repositories on disposable jobs without release credentials. Use explicit HTTPS endpoints in privileged jobs, and avoid server-chosen filenames.                                                                                                                                                                                                                                                                             |
| `local_tools`        | DISPLAY is set and X11 is forwarded into the container, so libX11 and libXrender can talk to an X server. libslirp guest networking cannot be ruled out for nested container use. Avoid untrusted X servers and untrusted VM networking.                                                                                                                                                                                                                                                                                                                                  |
| `go_tools`           | Buildx embeds affected Docker modules and go-archive. Dolt embeds affected x/net, gRPC and compress. bd embeds affected compress, and Syft its ar reader. Build contexts, archives, Dolt remotes and listeners feed them. Upstream releases still carry the modules. bd 1.4.0 is deferred to cos-yu8y because of its one-way store migration. Use trusted build contexts, archives and Dolt remotes in privileged jobs, keep database listeners private, and treat a Syft failure as a failed build. [GitHub advisory](https://github.com/advisories/GHSA-8r27-mm5g-38ww) |

The exception records residual risk, including the reachable parser, client and tool
paths. A malicious input can still disrupt review CI or compromise a local session if
these boundaries fail. It grants no host-kernel disposition. The amd64 scan supplies no
independent arm64 or optional Claude Code scan evidence. Remove rows as fixes land.
Review early if the image gains a production role, public service exposure, or
privileged processing of untrusted artifacts.
