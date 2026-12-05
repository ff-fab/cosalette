# Devcontainer risk acceptance, 4–10 December 2026 UTC

I accept the 293 exact image findings listed in the baseline for seven calendar days of
development and CI use. The last covered day is 10 December UTC. Rebuild and reassess
under cos-nxu6 before 11 December. Any changed fingerprint or secret fails the gate
immediately. The decision covers the amd64 image tested on #588 after its tool upgrades.
The exact package matching policy also applies when that image is rebuilt for
publication. Operational restrictions below depend on how the image is used.

The rebuilt image reported six critical and 287 high findings and an empty secret table.
It contains 287 Debian package fingerprints across 198 advisories. All 198 have an open
Trixie record, and the scanner lists no Debian fixed version. Multiple binary packages
can refer to the same source advisory. The other six findings are embedded Go
dependencies. Task and RootlessKit no longer appear after upgrading them. Older branches
with fixable findings must pick up the upgrades before applying this decision.
[Rebuilt scan](https://github.com/ff-fab/cosalette/actions/runs/47415953852/job/145331584226)
· [Debian tracker](https://security-tracker.debian.org/tracker/)

## Review decisions

| Component                     | Exposure and decision                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Linux headers                 | 157 findings, including three critical, target linux-libc-dev 6.12.118-1. The runner executed Ubuntu 7.0.0-1020-azure. Accept the image attribution. Track host patch and configuration exposure separately under cos-dam4.                                                                                                                                                                                                                                                                                                           |
| OpenSSH and libxml2           | The other three critical rows cover two client-side risks. A remote SSH server can trigger a memory error during rekeying. XML input can trigger a memory error in the parser. Two libxml2 packages carry the latter advisory. Accept residual risk for trusted SSH endpoints and project-controlled XML. Use fixed SSH usernames. Keep privileged jobs away from external XML and DTDs. [OpenSSH](https://security-tracker.debian.org/tracker/CVE-2026-60002) · [libxml2](https://security-tracker.debian.org/tracker/CVE-2026-6653) |
| Git, curl and wget            | Git processes contributor-controlled repository content, including merges. The Git advisories cover merge, repository and import/export paths. Keep untrusted repository processing on disposable jobs without release credentials. Use explicit HTTPS endpoints in privileged jobs and avoid processing server-chosen filenames. A malicious input can still disrupt review CI.                                                                                                                                                      |
| Other parsers and local tools | SQLite databases and changesets, XML, terminal descriptions and Perl archive input can trigger memory errors or resource exhaustion. Privileged mount, namespace and ACL operations on writable paths present local escalation risks. GnuPG TPM operations, malicious X servers and guest networking are separate exposure paths. Limit these operations to trusted inputs and endpoints. The exception accepts residual build interruption and local compromise if those boundaries fail.                                            |
| Buildx and Dolt               | Buildx 0.39.1 embeds affected Docker modules and go-archive. Dolt 2.7.9 still embeds affected x/net and gRPC. Fixed module versions exist for three findings. Current distributed binaries retain them. Restrict privileged build contexts and archive sources and keep development database listeners private. Recheck actual binaries when upstream releases change.                                                                                                                                                                |
| Syft                          | Its ar archive reader can panic on malformed input. Treat failure to produce an SBOM as a failed build. The advisory lists no patched release. [GitHub advisory](https://github.com/advisories/GHSA-8r27-mm5g-38ww)                                                                                                                                                                                                                                                                                                                   |

The exception records residual risk, including the reachable parser and client paths. It
grants no host-kernel disposition, and the amd64 scan supplies no independent arm64 or
optional Claude Code scan evidence. Remove rows as fixes land. Review early if the image
gains a production role, public service exposure, or privileged processing of untrusted
artifacts.
