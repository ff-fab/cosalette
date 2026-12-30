# Devcontainer risk reassessment, 29 December 2026 UTC

This review adds to the [review of 28 December](security-review-2026-12-28.md). One day
later the image scan reports 321 HIGH/CRITICAL findings, five of them unreviewed, so the
PR validation build failed on #626. The image did not change: new advisories were
published and one was rated again. No expiry date moves.

Evidence used: the scan of the PR validation build, the Debian security tracker (all
four advisories are open in trixie, without a fixed version), the CISA catalogue of
known exploited vulnerabilities (2026.12.29), which lists none of them, EPSS scores of
29 December, and the contents of the image built on 28 December.

| Advisory                          | Group               | Decision                                                                                                                                                                                                                                                                                                                                                                  |
| --------------------------------- | ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| CVE-2026-146388 (tun)             | `kernel_headers`    | Accepted. A runtime-kernel use-after-free. linux-libc-dev holds headers only, with no executable file.                                                                                                                                                                                                                                                                    |
| CVE-2026-157642 (IPv6 reassembly) | `kernel_headers`    | Accepted for the same reason.                                                                                                                                                                                                                                                                                                                                             |
| CVE-2026-157425 (iSCSI target)    | `kernel_headers`    | Already accepted as critical. Red Hat now rates it high (7.5), so its row changes.                                                                                                                                                                                                                                                                                        |
| CVE-2026-160591 (vim key codes)   | `absent_components` | Accepted for vim-common and vim-tiny. A crafted file can run commands when it is opened, but only through a modeline or the sandbox. Modelines are off by default in `vi`, `view`, `ex` and `vim.tiny`. Tested as the interactive user: a modeline in a file has no effect, while the same file does take effect once `modeline` is set. The image has no personal vimrc. |

The effect of the three kernel advisories on the host kernel belongs to cos-dam4.

The vim acceptance depends on the default configuration. Do not set `modeline` in a
personal vimrc or a dotfiles repository. Removing vim-tiny and vim-common would clear
all six vim rows, but git starts `vi` for commit messages when no editor is configured,
so that change needs a decision about the default editor first.

The `go_tools` reason no longer names bd, whose rows went with bd 1.4.1 (#622).
