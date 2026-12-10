# Architecture and design decisions

## Overview

phoenix-verify is one Python file, `phoenix_verify.py`, that runs as a command-line program on a computer or in GitHub Actions. It has no server, database, accounts or secrets, and it never runs what it downloads.

```
 choices (OS, arch, builds)            plan.json (editable)                      report.md / report.json / run.log.jsonl
        │                                     │                                                ▲
        ▼                                     ▼                                                │
  ┌───────────┐  public sources   ┌───────────────────┐  downloads (cache/)  ┌──────────────┐  │
  │ resolve() │ ────────────────▶ │ validate_plan()   │ ───────────────────▶ │ run_plan()   │──┘
  │ discovery │  (read only)      │ every field checked│  HTTPS, retries,     │ hash, unpack,│
  └───────────┘                   └───────────────────┘  resume, size caps    │ sign, compare│
                                                                              └──────────────┘
```

| Stage | Code | What it does |
|---|---|---|
| Settings | `load_settings()` | reads and validates the optional `PHOENIX_VERIFY_*` variables (see `.env.example`) |
| Lock | `RunLock` | takes an OS-level exclusive lock on `OUT/.lock` for the whole run |
| Discovery | `discover()`, `resolve()` | finds every source at run time (below), and writes every URL, expected hash and source into a plan |
| Identify | `identify()`, `identify_distro()`, `identify_tree()` | kind, OS, architecture and declared versions of any file, from its bytes (PE, ELF, Mach-O headers, version resources, Info.plist) |
| Baseline | `rank_candidates()`, `run_plan()` | orders candidate builds by evidence and downloads them one at a time until one is fully inside the installer |
| Validation | `validate_plan()` | checks types, HTTPS-only URLs, hash format, unique ids, known options and thumbprint format before any network use. Plans can be hand-edited, so they are treated as untrusted input |
| Network | `_open()`, `with_retries()`, `fetch_text()`, `get()` | HTTPS only, HTTP redirects refused, timeouts, bounded retries with backoff, `.part` files resumed with HTTP Range, verified files reused from `cache/` |
| Checks | `check_refs()`, `check_hash()`, `check_signature()`, `check_mac_app()`, `check_install_script()` | do the sources agree; do the bytes match; who signed them |
| Unpacking | `brotli_decompress()`, `safe_extract()`, `archive_type()`, `extract_7z()` | regular files only, path and size limits, links never created or followed |
| Comparison | `tree()`, `compare()`, `compare_installer()` | per-file SHA-256 by path; picks the build the installer matches best |
| Reporting | `glance()`, `claims_section()`, `write_reports()` | "At a glance" summary, the #585 steps, all results, "Check it yourself" and expandable details; escapes untrusted text and writes atomically. On GitHub Actions, doc links point at the exact commit that ran |
| Health | `doctor()` | checks tools, disk, lock and every source, with a fix hint for each problem |

## Discovery

Only the starting points are configured (`DEFAULT_SOURCES`): the two repositories and the paths of four files in them. Everything else is read on each run:

1. The latest Sunbird release, from the GitHub API (fallback: `main`).
2. The install command shown on sunbird.tools, from the site source (`curl -fsSL … | sh`, with its constants filled in).
3. Sunbird's install script at that release. From it come the site address, the manifest URLs for each channel and the fallback manifest. It also gives the `allowed()` download rule, the Discord update API URL (with its variables turned into placeholders), the channels it loops over, and the platform and architecture names. Anything it no longer contains falls back to the configured value, and the report names it.
4. `web/discord.json`: served (both URLs from the script), at the release tag, and every past version from its Git history (commits API, then the raw file at each commit). Up to `history_depth` distinct builds per platform are kept, with the commit and date each was first listed.
5. The site's installer list (`MIRROR`, the path → SHA-256 map, every `{name, path}` entry, whatever the list is called), now and in its history. The mirror's `SHA256SUMS` is read when present.
6. Discord's update service, for each channel from the script.

If a file is not at its configured path, `locate()` lists the repository and looks for it by name, then by its content. If it finds the file, the report says where; if not, the run stops with a message. It never guesses.

## Choosing the baseline

The build an installer (or your own file) carries is decided by evidence, not by position:

1. Is the file byte for byte a known build? Its SHA-256 is compared with every candidate's published hash.
2. If not, it is unpacked. The versions its programs declare, and the versions in its paths, are collected.
3. It is compared file by file with every build already unpacked.
4. Until one build is fully inside it, the next candidate is downloaded. Candidates whose version the file declares come first, then those whose download path holds a declared version, then the rest in discovery order (Sunbird's pins, then its history, then Discord's channels). At most `history_depth` extra downloads are made.
5. The report shows the evidence, the order of the search and every comparison. It also says whether Sunbird lists the matching build.

## Design decisions

| Decision | Why |
|---|---|
| A single file using only the standard library plus `brotli` | easy to audit and copy, and runs on Windows, macOS and Linux with no install step. The same file can live in Sunbird's `scripts/` |
| Discovery produces an explicit plan | people can see, keep and edit exactly what is checked, and rerun it later |
| Two or more independent hash sources where possible | one source can be wrong or compromised; disagreement is a FAIL |
| Static analysis only | running an untrusted installer to inspect it would defeat the purpose |
| An OS file lock instead of a PID file | released automatically when a process dies, so there are no stale-lock races (a PID-file version failed the 8-thread race test and was replaced) |
| The download cache is keyed by expected SHA-256 | a rerun after an interruption resumes, a verified file is never fetched twice, and a file that failed verification is deleted, never reused |
| The cache is removed after a clean run | no large files left behind; partial or failed runs keep them so the next run can resume |
| Bounded retries for transient errors only (timeouts, 408/425/429/5xx) | recovers from blips without retry storms; 4xx and verification failures are never retried |
| WARN instead of FAIL for "unsigned" or "can't unpack" | those are common and not evidence of tampering; FAIL is kept for real contradictions |
| No telemetry, uploads or automatic issue creation | least privilege: the workflows only need `contents: read` |
