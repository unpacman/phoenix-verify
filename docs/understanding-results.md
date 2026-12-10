# Understanding the results

## The words used

| Word | Plain meaning |
|---|---|
| **Discord Phoenix** | Discord's newer desktop app, the one Sunbird works with. |
| **Build** | One version of Discord Phoenix as Discord publishes it, for example `0.1.0.2498`. It comes as a single package file, usually called `full.distro`. |
| **`.distro` package** | Discord's download format: an archive (Brotli-compressed TAR) with the app in a folder called `files`. |
| **Installer** | The `.exe` you double-click on Windows. The one sunbird.tools links is hosted by a **third-party mirror**: a download server run by someone other than Discord or Sunbird. |
| **Fingerprint (SHA-256 hash)** | A 64-character code calculated from a file's exact contents. Change one byte and the fingerprint changes completely. If your file's fingerprint equals the published one, you have exactly the published file. |
| **Digital signature** | A seal a publisher puts on a program with its certificate. *Valid* means the program is unchanged since that publisher sealed it. *Unsigned* means there is no seal: that is not proof of tampering, but it is no proof of origin either. |
| **Thumbprint** | The fingerprint of a signing certificate. It identifies exactly which certificate made a signature. |
| **Pin** | The build Sunbird currently recommends, listed in its file [`web/discord.json`](https://github.com/sunbird-tools/sunbird/blob/main/web/discord.json). **previous** is the one before it. |
| **Baseline** | The Discord build an installer turns out to contain. It is found by comparing every file, not assumed. |
| **Independent sources** | Different publishers, such as Sunbird's Git repository, Sunbird's website and Discord, stating the same fingerprint. The more agree, the stronger the evidence. |

## How a report is laid out

1. **Overall result and counts.** One word for the whole run: the worst result of any check.
2. **At a glance.** The answers most people want:
   - which Discord version the installer contains;
   - whether Discord has a newer one;
   - where the file came from;
   - how it was packaged;
   - what Sunbird recommends.
3. **What issue #585 asked, and what this run found.** One row per step suggested in [this comment](https://github.com/sunbird-tools/sunbird/issues/585#issuecomment-7578956533) (see below).
4. **All results.** Every individual check.
5. **Check it yourself.** Every link and fingerprint used, so you can repeat any check by hand ([how](manual-verification.md)).
6. **Expandable details.** File-by-file comparisons, signatures, and where each source was found.

## Result words

| Result | Meaning | What to do |
|---|---|---|
| **PASS** | The evidence matches. | Nothing. |
| **WARN** | Something is weaker than ideal: a missing signature, a fingerprint from only one source, or a source that didn't answer. Not proof of a problem. | Read the line. Most warnings are explained below. |
| **FAIL** | Something does not match what was published, or a signature is broken. | Don't use the file. Run the check again; if it fails again, see [Troubleshooting](troubleshooting.md). |
| **SKIP** | The check couldn't run here, for example because a tool is missing. Never counted as a pass. | Install the tool, or use the GitHub route. |
| **INFO** | Background detail, such as a comparison with a build that wasn't the match. | Nothing. |
| **N/A** | The step doesn't apply to this system: installer checks are for Windows. | Nothing. |

## The steps from issue #585

A comment in Sunbird's issue #585 suggested how to check that the mirrored Windows installer is genuine. Each report answers those steps in order:

| Step | How phoenix-verify does it | A PASS means |
|---|---|---|
| Get Phoenix from Discord | Downloads each build from Discord's own server, as Sunbird's install script allows, and compares its fingerprint with Sunbird's list and with Discord's update service. | The build is Discord's, byte for byte. |
| Unpack the package and compare the hashes | Unpacks Discord's `.distro` and the installer (with 7-Zip; nothing is run), then compares the fingerprint of every file. | Every file of Discord's build is in the installer unchanged, with nothing added. |
| Check the digital certificate | Checks the signature of the installer and of every program file inside it. | All are validly signed, by Discord Inc. or, for Windows runtime files, Microsoft. An unsigned installer shows as WARN. |
| Compare against "px2498" | "px2498" refers to build `0.1.0.2498` in Sunbird's `web/discord.json`. The tool reads every build Sunbird lists, now and in the file's history, and finds which one the installer contains. | The installer contains a build that Sunbird lists. |
| Compare the hash with the mirror's | Compares the installer's fingerprint with the ones sunbird.tools and the mirror publish. | You received exactly the published file. |
| Don't download the `.exe` if unsure | Nothing downloaded is ever run, and the GitHub route checks without anything touching your computer. | — |

## What each result proves, and what it doesn't

| Result | Proves | Does not prove |
|---|---|---|
| Fingerprints agree across 2 or more sources | Those publishers name the same file. | That any of them is honest; they could all be wrong. |
| Fingerprint from one source only (WARN) | Only what that one source says. | Independence. Discord's update service lists only its newest build on each channel, so older builds often have Sunbird as the only source. |
| Your file's fingerprint matches | You got exactly the published bytes. | What those bytes do. |
| Build is on Discord's download server | The link points to a Discord-named server. | Who operates it. The connection's certificate is shown in the details. |
| Signature valid | The file is unchanged since that certificate signed it. | That the signer is trustworthy. |
| Installer contains build X, 100% | The installer carries that build's files byte for byte. | What the installer's own setup program does. It is the one part no file comparison covers. |
| Installer unsigned (WARN) | Nobody vouches for the setup program. | Tampering. Many legitimate installers are unsigned. |
| Installer can't be opened (WARN) | Nothing. | Anything bad; online installers and unusual formats are normal. |
| Served install script = Git (macOS/Linux) | The one-line command runs the reviewed script, which downloads only from Discord's server. | That a later update won't differ; run the check again. |

These are static checks: they read files, but never run them. A PASS is strong evidence, not a guarantee.

## Common warnings explained

- **"Installer … signature: unsigned".** See the table above. The program files inside are checked separately, and their signatures are the stronger evidence.
- **"mirror checksum list not readable" / "from one source only".** The mirror publishes no checksum file, so the installer's fingerprint comes only from sunbird.tools.
- **"Discord's update service gave no answer for this platform".** Discord didn't answer for that system and processor type, for example Linux ARM. The other sources are still checked.
- **"none of the builds checked is fully inside it".** The installer contains a build that is not among the ones checked, often an older one. Run again with `--versions <version>`, or raise `history_depth` (see [configuration](configuration.md)).

**Next:** [Troubleshooting](troubleshooting.md) · [FAQ](FAQ.md) · [Check it by hand](manual-verification.md)
