# Frequently asked questions

**Is the Windows installer from the mirror safe?**
phoenix-verify can show whether the Discord files inside it are Discord's own, unchanged. It can't show what the installer's own setup program does, which is unsigned. If that matters to you, set Discord up from Discord's own files instead: see [Recreating the installer](recreate-installer.md).

**Which Discord version is in the installer?**
The report's **At a glance** says so. It works this out by comparing every file with the builds Sunbird lists and with Discord's newest. It does not trust the file name or a commit message.

**Why does a download link say `2.0.1` when the version is `0.1.0.2498`?**
That is just the folder name on Discord's server. The `version` field in Sunbird's `web/discord.json`, and the files themselves, give the real version.

**Is it Discord's newest version?**
**At a glance** compares it with what Discord's update service offers today. Sunbird sometimes recommends an older build on purpose: Sunbird has to be tested against each Discord version first.

**Who runs the mirror?**
sunbird.tools describes it as a third-party mirror that Sunbird does not run. phoenix-verify can't say who operates it. The details show the certificate of the mirror's secure (HTTPS) connection.

**The installer is unsigned. Is it malicious?**
Not necessarily. Many legitimate installers are unsigned. The stronger evidence is that every program file inside is identical to Discord's and carries Discord's valid signature. See [what each result proves](understanding-results.md#what-each-result-proves-and-what-it-doesnt).

**Only one source gave a fingerprint. Is that bad?**
It's weaker evidence, not bad evidence. Discord's update service only lists its newest build on each channel, so older builds can often be cross-checked only against Sunbird.

**It says SKIP.**
A tool is missing (7-Zip, osslsigncode or brotli), or the check needs another system. Install the tool ([Getting started](getting-started.md#1-install-what-it-needs-once)), or use the GitHub route, which has everything installed.

**Does it work for future Discord versions?**
Yes, as long as Discord and Sunbird keep publishing their files in a readable way. Links, versions and file locations are read fresh on every run. [Troubleshooting](troubleshooting.md#sources-moved) covers what to do if something moves.

**Where do I share a result or report a problem?**
Open an issue in this repository: *Verification result* to share findings, *Problem with phoenix-verify* for bugs. Questions about Sunbird itself belong to the [Sunbird project](https://github.com/sunbird-tools/sunbird).
