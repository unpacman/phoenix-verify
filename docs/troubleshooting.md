# Troubleshooting

Start with the first table. Later sections are for running and maintaining the tool.

## First steps

| You see | Why | What to do |
|---|---|---|
| No **Actions** tab, or no **Run workflow** button | You are on the original repository, not your fork, or you aren't signed in | Sign in, open *your* fork (your name at the top left), then **Actions** |
| "Workflows aren't being run on this forked repository" | GitHub disables workflows in new forks | Click **I understand my workflows, go ahead and enable them** |
| The macOS boxes stay yellow for a long time | GitHub's macOS computers are busy | Wait, or start the check again with only Windows or Linux selected |
| A box has a red cross ❌ and no report | The job broke before reporting (for example, a network outage) | Open the box and read the last red lines. Run it again; if it repeats, open an issue with the link |
| `python` or `py` is "not recognized" (Windows) | Python isn't installed, or wasn't added to PATH | Reinstall from python.org and tick **Add python.exe to PATH**, then open a new PowerShell window |
| `pip` says *externally-managed-environment* (Linux, or macOS with Homebrew's Python) | Your system protects its own Python | Run `python3 -m venv .venv && . .venv/bin/activate`, then the install command again. In a new terminal, run `. .venv/bin/activate` again before using the tool |
| `No module named brotli` | Step 4 of Getting started was skipped | `py -m pip install -r requirements.txt` (Windows) or `python3 -m pip install -r requirements.txt` |
| The report is all **SKIP** for signatures or the installer | 7-Zip or osslsigncode isn't installed | See [what to install](getting-started.md#1-install-what-it-needs-once) |
| "file cannot tell which system it is for" | You checked a file without a clear system marker | Add `--os windows` (or macos/linux) and `--arch x86_64` (or aarch64) |

For what a PASS, WARN or FAIL means, see [Understanding the results](understanding-results.md).


## Health check

```sh
python phoenix_verify.py --doctor
```

This checks the Python version, brotli, 7-Zip, the signature tools, free disk space, the run lock and every external source. Each problem line has a `fix:` hint. It exits 0 when a run can work and 1 when something critical, such as brotli, is missing. The Verify workflow runs it first in every job.

## Logs

Each run appends to `OUT/run.log.jsonl`, one JSON object per line. The events are:

| Event | When |
|---|---|
| `start` | a run begins, with its version, arguments and settings |
| `step` | a stage starts |
| `result` | a check gives its outcome |
| `retry` | a request is retried, with the reason and the delay |
| `doctor` | the health check ran |
| `end` | the run finished, with its exit code |

`report.json` holds every result in machine-readable form. In GitHub, both files are in the run's *artifacts*.

## Recovery behaviour

| Situation | What happens automatically | What you do |
|---|---|---|
| Network blip, timeout, HTTP 408/425/429/5xx | retried up to `PHOENIX_VERIFY_RETRIES` times, waiting 2, 4, 8… s (max 30 s, or the server's `Retry-After` up to 60 s) | nothing; a final failure names the URL and attempt count |
| Download cut short | the next attempt resumes from the `.part` file with an HTTP Range request | nothing |
| Run interrupted (Ctrl+C, closed terminal, cancelled job) | the report says STOPPED, partial downloads stay in `OUT/cache`, and the OS frees the lock | run the same command again; it resumes |
| A downloaded file fails its hash or size | the file is deleted, never reused, and the build is not unpacked | rerun; if it fails again, the source really serves other bytes, so see FAIL below |
| A source is unreachable or answers garbage | noted as a WARN; the other sources are still used | check the link in the report; see the table below |
| An external tool hangs | killed after `PHOENIX_VERIFY_TOOL_TIMEOUT` and reported | install or update the tool |
| Another run uses the same `--out` | refused with exit code 2 | wait, or use a different `--out` |

## Common results and errors

| Message | Component | Likely cause | Check | Fix | Verify the fix |
|---|---|---|---|---|---|
| `published hashes … sources disagree` (FAIL) | discovery | a manifest changed in one place but not the other (mid-release), or a source serves altered data | open each "Check:" link in the report and compare | wait for the release to finish deploying and rerun; if it persists, report it to Sunbird with the report | rerun shows PASS |
| `SHA-256 … got X, expected Y` (FAIL) | download | corrupted or substituted file; a proxy or CDN problem | hash the file yourself (report lists commands); rerun on another network | rerun; if it is repeatable, report it | PASS on rerun |
| `size … != published` (FAIL) | download | as above, or the server sent more than published (stopped early) | as above | as above | as above |
| `Could not fetch … HTTP 404` (WARN note) | discovery | the source moved, or a build is no longer listed | open the URL | if Sunbird moved a file, see [Sources moved](#sources-moved) | `--doctor` shows OK |
| `could not read the installer list from the site source` | discovery | the site changed the format of `src/lib/discord.ts` | open the file | update `parse_site_downloads()` (and its test), or add the installer to `plan.json` by hand | `--save-plan` lists the installer |
| `…/SHA256SUMS not readable` (WARN) | discovery | the mirror has no checksum list there | open the URL | nothing; the site's hash is still used (single source) | — |
| `no source listed a 'pin' build for macos-x86_64` | discovery | Sunbird has no build for that platform | the manifest | pick another platform or build | — |
| `Not enough free disk space` | run | a full run needs about 3 GiB | `--doctor` | free space, use `--out` elsewhere, or `--no-download` | rerun |
| `Another run is using …` | lock | a second run on the same `--out` | running processes | wait, or use another `--out` | — |
| `Invalid plan: …` | plan | an edited plan has a typo or forbidden value | the message lists every problem | fix `plan.json` | rerun with `--plan` |
| `PHOENIX_VERIFY_… is invalid` | settings | bad environment variable | `.env.example` | correct or unset it | rerun |
| `Missing dependency: pip install brotli` | unpack | brotli not installed | `--doctor` | `pip install -r requirements.txt` | `--doctor` shows OK |
| `7-Zip not found` (SKIP) | installer | no 7-Zip | `--doctor` | install 7-Zip ([Getting started](getting-started.md#1-install-what-it-needs-once)) | rerun |
| `7-Zip could not unpack it` (WARN) | installer | an online or unusual installer type | the reason in the message | nothing; not evidence of tampering | — |
| signature `SKIP` | signatures | no PowerShell/osslsigncode | `--doctor` | install osslsigncode, or run on Windows | rerun |
| signature `Unverified … not trusted by this machine` | signatures | the chain isn't trusted by this OS's CA list (common with osslsigncode) | the signature details | run on Windows for the authoritative check; compare the thumbprint | — |
| `Unexpected error` (FAIL, exit 2) | any | a bug | `run.log.jsonl` | open an issue with the report and log | — |

## Sources moved

| Message | Meaning | Fix |
|---|---|---|
| `found … at its new place …` | Sunbird moved a file and phoenix-verify found it | nothing; set the new path in a sources file to skip the search |
| `Could not find … in …` | a file moved and no file holds it | find it in the repository, then put its path in a sources file (`--sources`, see configuration.md) |
| `could not read … from Sunbird's install script; using the configured fallback` | the script changed shape | check the values in the report's discovery details; update `fallback` in a sources file if they are wrong |
| `could not read the history of …` | GitHub API unavailable or rate-limited | rerun later, or set `GITHUB_TOKEN`; the current pins are still checked |
| `version X is not among the builds found` | you asked for a version no source lists | check the spelling, or raise `history_depth` |

## Exit codes

| Code | Meaning |
|---|---|
| 0 | no FAIL (there may be WARN or SKIP) |
| 1 | at least one FAIL |
| 2 | aborted: invalid settings or plan, lock held, or an unexpected error |
| 130 | stopped by you |

## Maintenance and upgrades

- **Dependencies.** Dependabot proposes updates to `brotli` (pinned in `requirements.txt`) and to the GitHub Actions (pinned to commit SHAs) every week. Merge them once CI is green.
- **Source changes.** Links, versions, hosts and channels are read from Sunbird's own files on every run, so most changes need nothing. See [Sources moved](#sources-moved) for when a file itself moves. If a file's *format* changes so much that nothing can be read, the weekly Verify run warns and names the fallback it used. Then update the parser, add a regression test using the new format, and release.
- **Scheduled checks.** GitHub pauses scheduled workflows in a public repository after 60 days without any repository activity. If the weekly check stops, open **Actions → Verify Discord files** and re-enable it.
- **Releases.** Bump `__version__`, update `CHANGELOG.md`, tag `vX.Y.Z`, and push the tag.
