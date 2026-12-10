# Changelog

Versions follow [semantic versioning](https://semver.org): releases are tagged `vX.Y.Z`.

## 1.0.0 (first public release)

- Checks the Discord Phoenix files that sunbird.tools points to, on Windows, macOS and Linux, without running them.
- Each report opens with **At a glance**:
  - the Discord version an installer contains;
  - whether Discord offers a newer one;
  - where the file came from;
  - how it was packaged;
  - what Sunbird recommends.

  Next comes one row for each verification step suggested in Sunbird issue #585.
- **Windows installer:**
  - its fingerprint is compared with the published one;
  - it is unpacked with 7-Zip and every file compared with Discord's own build;
  - every program file's signature is checked;
  - the build it contains is identified by evidence.
- **macOS and Linux:** the served install script is compared with Sunbird's Git repository, and the builds it downloads are checked, including `codesign` on macOS.
- **Nothing is hard-coded.** Links, versions and file locations are read on every run from:
  - Sunbird's install script, `web/discord.json` and their Git history (up to 6 older builds);
  - the sunbird.tools source;
  - Discord's update service.

  If a file moves, it is searched for.
- **Your own choices:** check any listed version (`--versions`), or your own file or download link (`--file`), whose system is detected from the file itself.
- **Guided mode:** an editable plan, with pause, skip and stop at each step. Also a `--doctor` health check, a structured log, and Markdown and JSON reports.
- **GitHub Actions:** a **Verify Discord files** workflow (manual and weekly) and a **Tests** workflow on Windows, macOS and Linux.
- **Guides:** getting started, understanding the results, manual verification, and recreating the installer from Discord's own files.
