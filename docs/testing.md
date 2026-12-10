# Test record

How phoenix-verify is tested, and what was confirmed on real systems before release. Nothing here is marked as passed unless it ran and passed.

## How to run the tests

```sh
pip install -r requirements.txt
python -m unittest discover -s tests -v            # offline; about 3 seconds
python tests/make_pe_fixtures.py /tmp/pe           # optional: real signed/unsigned/tampered .exe files (needs network once)
PHOENIX_PE_FIXTURES=/tmp/pe python -m unittest discover -s tests
ruff check .
```

The **Tests** workflow (`.github/workflows/ci.yml`) runs all of this on Windows, macOS and Linux with Python 3.11 and 3.14, plus `--doctor` and a fresh-install smoke test, on every push and pull request. The **Verify Discord files** workflow (`verify.yml`) checks the real files weekly and on demand.

## What the offline tests cover

The 95 offline tests run in an in-memory copy of Sunbird, the site, the mirror and Discord, including their Git history. No network is used.

| Area | File | What is checked |
|---|---|---|
| The #585 steps | `test_issue_585.py` | each step of the comment answered with the right result: a genuine installer passes every step; a tampered one fails "unpack"; a wrong mirror hash fails "mirror"; a broken signature inside fails "cert"; an unsigned installer is shown as WARN; the builds Sunbird lists are checked on every OS |
| Baselines | `test_issue_585.py` | an installer built from an older build is found in Sunbird's history; a declared version decides which candidate is tried first; a search with no match stops after `history_depth` downloads and warns |
| Your own files | `test_issue_585.py` | an installer, a `.distro` and a link are identified from their bytes and verified; the published copy is not downloaded again; an installer recreated as in `recreate-installer.md` is verified |
| Report summary | `test_issue_585.py` | "At a glance" names the installer's Discord version, says whether Discord has a newer one (using Discord's own answer), and copes with no answer |
| Forward compatibility | `test_issue_585.py`, `test_discovery.py` | a moved `web/discord.json` is found by searching the repository; a changed install script (new site, new download rule) changes what is checked; the real install script's format is read completely; unreadable parts fall back loudly; sources files are validated |
| Identification | `test_discovery.py` | PE, ELF and Mach-O headers give the OS and architecture; the file's bytes beat its name; version resources are read; a `.distro`'s platform is read from the programs inside it; unknown files are not guessed |
| Network failures | `test_hardening.py` | retries with backoff and Retry-After; no retry on 404; bounded attempts; truncated and interrupted downloads resume; verified downloads are reused; bad bytes are never kept; reruns give the same results; malformed answers do not crash; size limits; low disk |
| Concurrency | `test_hardening.py` | 8 threads race for one output folder and exactly one wins; a killed process frees its lock |
| Configuration | `test_hardening.py`, `test_discovery.py` | bad environment values, invalid plans (10 cases), bad sources files (8 cases), bad build and version names |
| Abuse | `test_hardening.py` | file names cannot inject HTML, links or terminal escapes into reports; the guided mode re-asks after bad answers |
| Unpacking safety | `test_phoenix_verify.py` | path traversal, absolute and drive paths, links, devices and size bombs are refused |
| Signatures | `test_signatures.py` | real `.exe` files: unsigned, signed (thumbprint checked) and tampered (FAIL); a sweep over them flags the tampered one |

## Real-world validation before release (2026-12-10)

Each live check downloaded the real files on GitHub's Windows, macOS and Linux machines. Run **Verify Discord files** to see today's state.

| Platform | Result |
|---|---|
| Windows x64 | The installer `windows-x64-setup.exe` (SHA-256 `99ad256d…28f8`) matches the fingerprint sunbird.tools publishes. Its 24 files are byte-identical to Discord's own build 0.1.0.2498, which was downloaded from Discord and matches Sunbird's listing (`b059a27c…b67a`). All 18 program files are validly signed (Discord Inc. 13, Microsoft 5). 7-Zip opens the installer as a zip archive. The installer itself is unsigned (WARN). Discord's newest builds were then 2.0.101081 (development) and 2.0.101321 (stable). |
| Windows arm64 | Same, with 23 files (`5d3b99fc…71c4`, build `2978eda4…57ac`) and 17 program files validly signed. The installer is unsigned (WARN). |
| Windows, older installers | The three installers sunbird.tools linked between 2026-11-27 and 2026-12-03 match their published fingerprints and are signed by Discord Inc. The build they carry is not among the six builds checked, so this is a WARN that names the closest one. |
| Linux x64, arm64 | The builds Sunbird lists were downloaded from Discord and match their entries. The served install script equals the one in Git at Sunbird's latest release. Discord's API answers HTTP 400 for Linux arm64 (WARN, on Discord's side). |
| macOS x64, arm64 | The builds match their entries, and three independent Sunbird sources agree on each fingerprint. `codesign` verifies the apps as "Developer ID Application: Discord, Inc. (53Q6R32WPB)". |

Problems found on real systems during this testing, and fixed, each with a regression test where one could be written:
- PowerShell's module path leaking from PowerShell 7 into Windows PowerShell;
- the Windows run lock being unreadable by other processes;
- Windows-illegal characters in test file names;
- signer thumbprints differing between tools (now computed from the certificate bytes);
- a one-call Windows signature batch missing files (now checked one by one as a fallback);
- Microsoft-signed runtime files shown as warnings;
- an AppImage classified as macOS;
- the same build being downloaded twice;
- the install script compared with the wrong Git reference.

## Known gaps (not tested, or tested only in part)

- **Sunbird's history** currently holds only 2 distinct builds per platform, so the six-build walk-back is tested offline with fixtures, not against six real builds.
- **Recreated installers** (`recreate-installer.md`) were built and run on a GitHub-hosted Windows x64 machine on 2026-12-10: Route 1 started Discord from the copied files, and Route 2's self-extractor unpacked all files and was verified as carrying Discord's build. They were not tried on arm64 Windows or on a desktop PC with a signed-in Discord account.
- **Gerrit** (review.sunbird.tools) is not read; GitHub mirrors the same repository.
- **Real-world identification** of DMG, deb and rpm files is limited to telling the type and OS. Their contents are opened with 7-Zip where it can.
- **osslsigncode** cannot confirm trust chains the way Windows does: off Windows, valid signatures may show "Unverified". Windows runs are authoritative for signatures.
- No test claims the tool is immune to every attack; see [security.md](security.md).
