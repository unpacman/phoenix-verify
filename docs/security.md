# Security model

## What is protected, and from whom

phoenix-verify reads public data and untrusted files (installers, archives, manifests, and plans people edit). Its job is to report honestly without being tricked or harming the computer it runs on. It has no server, accounts, credentials, write access to anything remote, or ability to publish.

| Threat | Mitigation | Tested by |
|---|---|---|
| Running malicious code from a download | nothing downloaded is ever executed; only static tools read the files | design; review |
| Path traversal or overwrite while unpacking (`../`, absolute, drive letters, links, devices) | own TAR extractor accepting regular files and folders only, with every path resolved inside the target; 7-Zip run with `-snl-`, and any link or escaping path removed afterwards | `Unpacking.*`, `test_rejects_*` |
| Zip/decompression bombs, oversized downloads | 2 GiB download cap and no more than the published size; 4 GiB and 100,000 entries per unpacked archive; free-disk check before each step | `test_limits`, `test_size_limit_*`, `test_low_disk_space_*` |
| Downgrade to plain HTTP, hostile redirects | HTTPS only, redirects to HTTP refused, at most 5 redirects; TLS certificates verified by Python | `test_http_and_redirect_refused` |
| A forged or tampered file passing as genuine | SHA-256 compared with every published source; disagreement is a FAIL; signature HashMismatch is a FAIL; optional thumbprint pin | `test_wrong_published_hash_fails`, `test_tampered_*`, `RealSignatures` |
| Reusing bytes that failed verification | failed files are deleted; the cache is keyed by expected hash and reused only after re-hashing | `test_bad_bytes_are_never_kept_or_reused` |
| Malicious content in names or server answers injected into reports, logs or terminals (HTML, Markdown links, terminal escape codes) | control characters replaced; Markdown/HTML escaped outside code spans; backticks neutralised; JSON blocks fence-safe | `test_file_names_cannot_inject_*`, `test_malformed_server_answers_*` |
| A hand-edited or shared plan used as an attack vector | strict schema validation before any network use (types, HTTPS, hash/thumbprint format, ids, unknown options refused) | `test_invalid_plans_*` |
| Shell or workflow injection via inputs | workflow inputs passed only through environment variables; build names checked against a fixed list; no `shell=True` anywhere | `test_build_selection`, review |
| Two runs corrupting each other | OS-level exclusive lock per output folder, released by the OS on exit or crash | `Locking.*` (8-thread race, killed process) |
| Hung tools or servers | timeouts on every network read and external tool | `test_external_tool_hang_*` |
| Retry storms against sources | bounded attempts, exponential backoff with jitter, `Retry-After` honoured but capped, permanent errors not retried | `NetworkRecovery.*` |
| Supply chain (dependencies, Actions) | one pinned dependency; Actions pinned to commit SHAs; Dependabot; `contents: read` only; no secrets | review |

## Not covered (limitations)

- **Trust in the sources.** If Sunbird, the site and Discord all published the same wrong hash, every hash check would pass. The tool shows how many independent sources agree. It cannot judge their honesty.
- **What a program does.** A file can match Discord's bytes, or the installer can contain extra files (listed as `installer_only`), and static checks cannot tell what those files do at runtime.
- **Who runs a host.** TLS shows only the certificate holder of the domain.
- **Signatures off Windows.** `osslsigncode` often cannot build a trust chain, so the result is "Unverified" with the signer and thumbprint. Windows' own check is authoritative.
- **Historical builds.** Discord's update service lists only each channel's latest build, so an older pin may have a single hash source.
- **The computer running the tool.** If it is already compromised, no report from it can be trusted. GitHub-hosted runners give a clean environment.

Please report vulnerabilities privately as described in [SECURITY.md](../SECURITY.md).
