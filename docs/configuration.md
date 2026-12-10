# Options and configuration

Every command-line option, setting and file format. For a first run, [Getting started](getting-started.md) is enough.

phoenix-verify needs **no secrets, tokens, accounts or API keys**. If `GITHUB_TOKEN` is set (GitHub Actions sets a read-only one), it is sent only to the GitHub API, for its higher rate limit while reading Git history.

## Command-line options

Run `python phoenix_verify.py --help` for the full list.

| Option | Default | Meaning |
|---|---|---|
| *(none)* | guided mode | asks for OS, architecture, channel, builds and options, shows the plan, then runs or lets you edit it |
| `--os windows\|macos\|linux` | — | non-interactive run for that OS |
| `--arch x86_64\|aarch64` | this machine's | architecture of the Discord build to check |
| `--channel stable\|prerelease` | `stable` | which Sunbird manifest to read |
| `--builds LIST` | `pin,previous` | any of `pin`, `previous`, `history` (every older build Sunbird listed), `discord` (Discord's newest on each channel); the old `discord-<channel>` names mean `discord` |
| `--versions LIST` | none | also check these Discord versions; a version no source lists is named in the report |
| `--file PATH_OR_URL` | none | verify your own file (repeatable). OS, architecture and version come from the file; give `--os`/`--arch` only if it cannot tell |
| `--identify PATH_OR_URL` | — | print what a file is (kind, OS, architecture, versions, SHA-256) as JSON, then exit |
| `--installer-history` | off | also verify the older installers the site linked |
| `--sources FILE` | built in | where Sunbird keeps its files (see below) |
| `--no-installer` | off | skip the Windows installer, or the install script on macOS and Linux |
| `--no-download` | off | only cross-check published hashes |
| `--signer-thumbprint HEX` | none | fail unless the signer's SHA-1 thumbprint matches |
| `--confirm` | off | pause before each step: Enter continues, `s` skips, `q` stops |
| `--save-plan FILE` / `--plan FILE` | — | write the plan and stop / run a saved plan |
| `--out DIR` | `phoenix-verify-out` | output folder, holding the report, plan, log, cache and lock |
| `--keep` | off | keep downloads and unpacked files after a successful run |
| `--doctor` | — | health check, then exit |

## Environment variables (optional)

See `.env.example`. Invalid values stop the program at start-up with a message naming the variable.

| Variable | Range | Default | Effect |
|---|---|---|---|
| `PHOENIX_VERIFY_TIMEOUT` | 5–600 | 60 | seconds a connection may stay silent |
| `PHOENIX_VERIFY_RETRIES` | 1–10 | 4 | attempts per request for transient errors |
| `PHOENIX_VERIFY_TOOL_TIMEOUT` | 30–7200 | 1800 | seconds an external tool may run |

## Sources file (only if Sunbird moves things)

phoenix-verify starts from two public repositories and finds everything else itself (see [architecture.md](architecture.md#discovery)). If Sunbird moves a file and the automatic search cannot find it, the run stops with a message naming the file. Copy `sources.example.json`, change the one value that moved, and run with `--sources yourfile.json` (or set `PHOENIX_VERIFY_SOURCES`). Every key is optional and type-checked; unknown keys are refused.

| Key | Default | Meaning |
|---|---|---|
| `sunbird_repo`, `site_repo`, `branch` | `sunbird-tools/sunbird`, `sunbird-tools/site`, `main` | where to start |
| `manifest_path` | `web/discord.json` | Sunbird's Discord pins |
| `install_script_path` | `scripts/install-discord.sh` | the macOS/Linux install script, read for links and rules |
| `site_list_path`, `site_page_path` | `src/lib/discord.ts`, `src/components/Desktop.astro` | the installer list and the install command on sunbird.tools |
| `history_depth` | 6 | distinct older builds and installers to keep (1–30); also the most extra downloads a baseline search makes |
| `commit_scan_limit` | 300 | commits of history to read at most |
| `fallback.*` | today's values | used only when Sunbird's install script cannot be read; the report lists each one used |

## Plan file

The `plan.json` written by every run has these fields:

- `builds[]`: `id`, `version`, `url`, `size`, `candidate` (true: only downloaded if a baseline search needs it) and `references[]`. Each reference has a `source`, an `origin` (the independent publisher), a `sha256` and a `view` link.
- `history`: the builds found in the history of `web/discord.json`, with the commit and date each was first listed.
- `discovery`: where every source was found this run, and which fallbacks (if any) were used.
- `installers[]`: `name`, `url` and `references[]`.
- `install_script`: `served`, `repo` and `view`.
- `options`: `download`, `confirm_each_step` and `signer_thumbprint`.
- `notes[]`.

You may edit any of these. The plan is validated before use. URLs must be `https://`, or a local file path. Hashes must be 64 hex digits, ids are 1–64 characters from `A-Z a-z 0-9 . _ -`, and unknown options are rejected.

## GitHub Actions

| Workflow | Trigger | Permissions | Inputs and variables |
|---|---|---|---|
| `Tests` (`ci.yml`) | push, pull request, manual | `contents: read` | none |
| `Verify Discord files` (`verify.yml`) | manual (*Run workflow*) and weekly on Monday 06:00 UTC | `contents: read` | inputs mirror the CLI options; optional repository variable `PHOENIX_SIGNER_THUMBPRINT` |

Only `contents: read` is required. The workflows use no secrets. GitHub e-mails the repository owner when a scheduled run fails, and that is the alert for manual follow-up.
