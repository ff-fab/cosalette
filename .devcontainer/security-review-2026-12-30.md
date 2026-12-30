# Devcontainer risk reassessment, 30 December 2026 UTC

This review adds to the [review of 29 December](security-review-2026-12-29.md). The
image scan now reports 317 HIGH/CRITICAL findings, 31 of them unreviewed, so the image
gate failed on `main` (`bfa9c71d`) and on #629 with the same 31 findings. It was green
on `main` the evening before. No expiry date moves.

All 31 are for linux-libc-dev 6.12.122-1. Evidence used: the scan of the PR validation
build, the Debian security tracker (all 31 are open in trixie, without a fixed version),
the CISA catalogue of known exploited vulnerabilities (2026.12.29), which lists none of
them, and EPSS, which has scores for 19 of them, none above 0.003.

| Advisories                | Group            | Decision                                                                                                                        |
| ------------------------- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| 30 new advisories         | `kernel_headers` | Accepted. Their descriptions are all of bugs in the running kernel. linux-libc-dev holds headers only, with no executable file. |
| CVE-2026-157469 (UDP GSO) | `kernel_headers` | Already accepted as critical. The scan now rates it high, so its row changes.                                                   |

The 30 new advisories are CVE-2026-146329, 146346, 146369, 146383, 146384, 146391,
156756, 157373, 157377, 157378, 157384, 157385, 157427, 157432, 157492, 157572, 157601,
157650, 157765, 157770, 157771, 157776, 157799, 157805, 157831, 157840, 157841, 161615,
161618 and 161656.

Another 34 rows, all for linux-libc-dev, are removed because the scan no longer reports
them at HIGH or CRITICAL. If one returns, the gate asks for a new review.

The effect of these advisories on the host kernel belongs to cos-dam4.
