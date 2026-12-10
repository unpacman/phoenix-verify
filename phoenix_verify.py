#!/usr/bin/env python3
"""phoenix-verify: find the Discord Phoenix files Sunbird points users to, and check them. Nothing downloaded is ever run.

  python phoenix_verify.py                      guided mode: pick OS, versions etc., see the plan, run, stop any time
  python phoenix_verify.py --os windows --arch x86_64 --builds pin,previous
  python phoenix_verify.py --file Downloads/windows-x64-setup.exe     verify a file you downloaded yourself
  python phoenix_verify.py --os linux --versions 0.1.0.2498           check a particular Discord version
  python phoenix_verify.py --plan plan.json     run a saved (and possibly hand-edited) plan

Every link, version and hash is discovered at run time from Sunbird's own files (its install script, web/discord.json
and its history, the sunbird.tools source) and from Discord's update service; nothing about them is built in.

Needs Python 3.11+ (tested on 3.11 and 3.14), and brotli (`pip install brotli`, or the `brotli` command line tool) to unpack builds.
Optional: 7-Zip (7z/7zz/7za) to open a Windows installer; PowerShell (Windows) or osslsigncode for
Authenticode; codesign (macOS). Exit codes: 0 no FAIL, 1 a FAIL, 2 aborted, 130 stopped by you.
"""
import argparse, hashlib, http.client, json, os, platform, random, re, shutil, subprocess, sys, tarfile, time
import urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

__version__ = "1.0.0"

# ---------------------------------------------------------------- where everything comes from
# Only the starting points are configured: the two public Git repositories and where in them Sunbird keeps
# its Discord pins, installer list and install script. Every URL, version, hash, host rule and command is then
# read from those files at run time (see discover()). If a file moves, it is searched for in the repository;
# the fallbacks below are used only when Sunbird's own files cannot be read, and the report says so.
# Override any of this with --sources FILE or PHOENIX_VERIFY_SOURCES (see sources.example.json).
DEFAULT_SOURCES = {
    "github": "https://github.com",
    "github_api": "https://api.github.com",
    "raw": "https://raw.githubusercontent.com",
    "sunbird_repo": "sunbird-tools/sunbird",
    "site_repo": "sunbird-tools/site",
    "branch": "main",
    "manifest_path": "web/discord.json",                 # Sunbird's Discord pins ("distros")
    "install_script_path": "scripts/install-discord.sh",  # the macOS/Linux one-liner's script
    "site_list_path": "src/lib/discord.ts",              # the installer list behind sunbird.tools' Copy buttons
    "site_page_path": "src/components/Desktop.astro",    # where sunbird.tools shows the install command
    "history_depth": 6,                                  # distinct older builds/installers to keep per platform
    "commit_scan_limit": 300,                            # commits of history to read at most
    "fallback": {
        "install_script_url": "https://assets.sunbird.tools/plugins/install-discord.sh",
        "site": "https://assets.sunbird.tools",
        "manifest_extra": ["https://update.sunbird.tools/discord.json"],
        "discord_api": "https://discord.com/api/updates/distributions/phoenix/manifests/latest"
                       "?channel={channel}&platform={platform}&arch={arch}",
        "discord_channels": ["stable", "ptb", "canary", "development"],
        "allowed_url": "https://*.dl2.discordapp.net/distro/phoenix/*",
        "platforms": {"windows": "win", "macos": "osx", "linux": "linux"},
        "arches": {"x86_64": "x64", "aarch64": "arm64"},
    },
}
SRC = DEFAULT_SOURCES                 # the sources in use (main() may load a file)
OSES, ARCHES = ("windows", "macos", "linux"), ("x86_64", "aarch64")
BUILD_CHOICES = ("pin", "previous", "history", "discord")    # "discord" = Discord's newest on each channel
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
PATH_RE = re.compile(r"^[A-Za-z0-9_.@-][A-Za-z0-9_./@-]{0,250}$")
ISSUE_585 = "https://github.com/sunbird-tools/sunbird/issues/585"
COMMENT_585 = f"{ISSUE_585}#issuecomment-7578956533"


def load_sources(path=None):
    """DEFAULT_SOURCES, overridden by a JSON file. Every value is type-checked; unknown keys are refused."""
    path = path or os.environ.get("PHOENIX_VERIFY_SOURCES", "").strip() or None
    if not path:
        return DEFAULT_SOURCES
    try:
        given = json.loads(Path(path).read_text("utf-8"))
    except (OSError, ValueError) as e:
        raise Abort(f"Could not read the sources file {path}: {e}")
    if not isinstance(given, dict):
        raise Abort(f"The sources file {path} must hold a JSON object")
    out, errs = json.loads(json.dumps(DEFAULT_SOURCES)), []
    for k, v in given.items():
        if k.startswith("_"):
            continue                                    # comments
        if k not in DEFAULT_SOURCES:
            errs.append(f"unknown key {k!r}")
        elif k == "fallback":
            if not isinstance(v, dict):
                errs.append("fallback must be an object")
                continue
            for fk, fv in v.items():
                if fk not in DEFAULT_SOURCES["fallback"]:
                    errs.append(f"unknown key fallback.{fk}")
                elif type(fv) is not type(DEFAULT_SOURCES["fallback"][fk]):
                    errs.append(f"fallback.{fk} has the wrong type")
                else:
                    out["fallback"][fk] = fv
        elif type(v) is not type(DEFAULT_SOURCES[k]) or isinstance(v, bool):
            errs.append(f"{k} has the wrong type")
        else:
            out[k] = v
    for k in ("github", "github_api", "raw"):
        if not out[k].startswith("https://"):
            errs.append(f"{k} must be an https:// URL")
    for k in ("sunbird_repo", "site_repo"):
        if not REPO_RE.match(out[k]):
            errs.append(f"{k} must look like owner/name")
    for k in ("branch", "manifest_path", "install_script_path", "site_list_path", "site_page_path"):
        if not PATH_RE.match(out[k]) or ".." in out[k]:
            errs.append(f"{k} is not a safe path")
    if not 1 <= out["history_depth"] <= 30 or not 10 <= out["commit_scan_limit"] <= 2000:
        errs.append("history_depth must be 1-30 and commit_scan_limit 10-2000")
    if errs:
        raise Abort(f"Invalid sources file {path}: " + "; ".join(errs))
    return out


def raw_url(repo, ref, path):
    return f"{SRC['raw']}/{repo}/{ref}/{path}"


def view_url(repo, path, ref=None):
    ref = ref or SRC["branch"]
    return f"{SRC['github']}/{repo}/blob/{ref}/{path} (history: {SRC['github']}/{repo}/commits/{SRC['branch']}/{path})"


def glob_to_regex(glob):
    """'https://*.dl2.discordapp.net/distro/phoenix/*' -> a regex for HTTPS URLs of that shape only.
    A '*' before the first '/' of the path matches host characters; later ones match anything."""
    if not glob.startswith("https://"):
        raise Abort(f"refusing a non-HTTPS download rule: {glob}")
    parts, rx, pos = glob.split("*"), "", 0
    for n, part in enumerate(parts):
        rx += re.escape(part)
        pos += len(part)
        if n < len(parts) - 1:
            in_host = "/" not in glob[len("https://"):pos]
            rx += "[A-Za-z0-9.-]+" if in_host else ".*"
            pos += 1
    return re.compile("^" + rx + "$")


def api_platform(osn, disc):
    return disc["platforms"].get(osn, osn)


def api_arch(arch, disc):
    return disc["arches"].get(arch, arch)


# What the #585 comment asks for, in its own words, and which checks answer each point (in this order).
CLAIMS = (
    ("origin", "\"where does the Phoenix installer originate?\" -> \"discord\"",
     "The build was downloaded from Discord's own package host and its SHA-256 matches what Sunbird and Discord publish"),
    ("unpack", "\"unpack the distro & compare the hashs\"",
     "Discord's distro and the mirror's installer were both unpacked and every file's SHA-256 was compared"),
    ("cert", "\"check the digital cert\"",
     "Authenticode signatures of the installer and of every Windows program file inside it and inside Discord's build"),
    ("px2498", "\"... and sha 256 hash against the branch called px2498\"",
     "\"px2498\" is the build Sunbird lists in web/discord.json. The builds it lists (now and in its history) were downloaded "
     "from Discord and checked against their entries, and the build an installer or file carries was found by evidence "
     "and looked up in Sunbird's listing"),
    ("mirror", "\"compare the hash against the one on the mirror\"",
     "The downloaded installer's SHA-256 was compared with the hashes sunbird.tools and the mirror publish"),
    ("no-exe", "\"if you don't know how to unpack a distro ... don't download the exe\"",
     "Nothing downloaded is ever run; the checks are static and the results can be read without downloading anything"),
)
NESTED = {".nupkg", ".zip", ".7z", ".cab"}          # archives opened inside an installer (2 levels)
MAX_DOWNLOAD, MAX_META = 1 << 31, 16 << 20          # 2 GiB per artifact, 16 MiB per metadata file
MAX_UNPACKED, MAX_FILES = 4 << 30, 100_000          # per unpacked archive
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HASH_CMDS = {"Windows (PowerShell)": 'Get-FileHash -Algorithm SHA256 "<file>"',
             "Windows (cmd)": 'certutil -hashfile "<file>" SHA256',
             "macOS": 'shasum -a 256 "<file>"', "Linux": 'sha256sum "<file>"'}


class Abort(Exception):
    """A failure that ends the run with a clear message (exit code 2)."""


class Stop(Exception):
    """The person chose to stop (exit code 130)."""


# ---------------------------------------------------------------- settings (environment, validated)
def env_int(name, default, lo, hi):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    if not raw.isdigit() or not lo <= int(raw) <= hi:
        raise Abort(f"{name}={raw!r} is invalid: use a whole number from {lo} to {hi} (see .env.example)")
    return int(raw)


def load_settings():
    return {"timeout": env_int("PHOENIX_VERIFY_TIMEOUT", 60, 5, 600),        # seconds without data before giving up
            "retries": env_int("PHOENIX_VERIFY_RETRIES", 4, 1, 10),          # attempts per request
            "tool_timeout": env_int("PHOENIX_VERIFY_TOOL_TIMEOUT", 1800, 30, 7200)}  # seconds per external tool


SETTINGS = {"timeout": 60, "retries": 4, "tool_timeout": 1800}
SLEEP = time.sleep          # replaced in tests
LOG = None                  # open run.log.jsonl while a run is active
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean(text):
    """Text from archives, servers or plan files, made safe for a terminal and a log line."""
    return CONTROL.sub("?", str(text))


def log_event(kind, **fields):
    if LOG:
        LOG.write(json.dumps({"ts": now(), "event": kind, **fields}, default=str) + "\n")
        LOG.flush()


class Report:
    STATUSES = ("PASS", "WARN", "FAIL", "SKIP", "INFO", "STOPPED")

    def __init__(self):
        self.results, self.state = [], {"artifacts": {}, "comparisons": {}, "signatures": {}, "baseline": {}}
        self.claim = None     # which point of the #585 comment the next results answer (see CLAIMS)

    def add(self, status, check, detail="", claim=None):
        assert status in self.STATUSES, status
        r = {"status": status, "check": clean(check), "detail": clean(detail)}
        if claim or self.claim:
            r["claim"] = claim or self.claim
        self.results.append(r)
        log_event("result", **r)
        print(f"  [{status}] {r['check']}: {r['detail']}", flush=True)

    def overall(self):
        s = {r["status"] for r in self.results}
        return next((x for x in ("FAIL", "STOPPED", "WARN") if x in s), "PASS")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def say(msg):
    log_event("step", message=msg)
    print(f"\n==> {clean(msg)}", flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_tool(cmd, timeout=None, **kw):
    """Run an external tool with a time limit; never raises for a missing, failing or hung tool."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout or SETTINGS["tool_timeout"], **kw)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, -1, "", f"timed out after {timeout or SETTINGS['tool_timeout']}s")
    except OSError as e:
        return subprocess.CompletedProcess(cmd, -1, "", f"could not start: {e}")


# ---------------------------------------------------------------- network
RETRYABLE_HTTP = {408, 425, 429, 500, 502, 503, 504}


class HttpsOnly(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlparse(newurl).scheme != "https":
            raise Abort(f"Redirect to non-HTTPS URL refused: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def is_url(s):
    return str(s).lower().startswith(("https://", "http://"))


def _urlopen(req, timeout):  # replaced in tests
    return urllib.request.build_opener(HttpsOnly).open(req, timeout=timeout)


def _open(url, headers=None):
    if not url.lower().startswith("https://"):
        raise Abort(f"Only HTTPS URLs are accepted: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": f"phoenix-verify/{__version__}", **(headers or {})})
    return _urlopen(req, SETTINGS["timeout"])


def with_retries(what, fn):
    """Run fn(); retry transient network failures with capped exponential backoff, never forever."""
    attempts = SETTINGS["retries"]
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Abort:
            raise
        except urllib.error.HTTPError as e:
            if e.code not in RETRYABLE_HTTP or attempt == attempts:
                raise Abort(f"{what}: HTTP {e.code} {e.reason}" + (f" after {attempt} attempts" if attempt > 1 else ""))
            ra = (e.headers.get("Retry-After") or "").strip() if e.headers else ""
            delay = min(int(ra), 60) if ra.isdigit() else min(2 ** attempt, 30)
            reason = f"HTTP {e.code}"
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            if attempt == attempts:
                raise Abort(f"{what}: {e} (after {attempt} attempts)")
            delay, reason = min(2 ** attempt, 30) * random.uniform(0.5, 1.0), str(e)
        log_event("retry", what=what, attempt=attempt, reason=reason, delay=round(delay, 1))
        print(f"      retrying in {delay:.0f}s ({reason}; attempt {attempt + 1} of {attempts})", flush=True)
        SLEEP(delay)


def fetch_text(src, headers=None):
    """Small metadata file (manifest, list, script) from an HTTPS URL or a local path."""
    if not is_url(src):
        try:
            return Path(src).read_text("utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise Abort(f"Could not read {src}: {e}")

    def once():
        with _open(src, headers) as r:
            return r.read(MAX_META + 1)
    data = with_retries(f"Could not fetch {src}", once)
    if len(data) > MAX_META:
        raise Abort(f"Metadata file too large: {src}")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise Abort(f"{src} is not UTF-8 text")


def fetch_json(src, what):
    try:
        data = json.loads(fetch_text(src))
    except ValueError as e:
        raise Abort(f"{what} at {src} is not valid JSON ({e})")
    if not isinstance(data, dict):
        raise Abort(f"{what} at {src} is not a JSON object")
    return data


def get(src, dest, limit=None, expected=None):
    """Return (local_path, provenance) for an HTTPS URL or a local file.

    Downloads go to DEST.part and are renamed only when complete, so an interrupted download resumes
    (HTTP Range) on the next run. A finished file whose SHA-256 equals `expected` is reused, not fetched again."""
    if not is_url(src):
        p = Path(src).resolve()
        if not p.is_file():
            raise Abort(f"File not found: {src}")
        return p, {"source": str(p), "retrieved_utc": now()}
    dest, limit = Path(dest), min(limit or MAX_DOWNLOAD, MAX_DOWNLOAD)
    if expected and dest.is_file() and sha256(dest) == expected:
        return dest, {"source": src, "retrieved_utc": now(), "reused_from_cache": str(dest), "bytes": dest.stat().st_size}
    part = dest.with_name(dest.name + ".part")
    prov = {"source": src}

    def once():
        have = part.stat().st_size if part.is_file() else 0
        with _open(src, {"Range": f"bytes={have}-"} if have else None) as r:
            resumed = have and getattr(r, "status", 200) == 206
            done = have if resumed else 0
            total = r.headers.get("Content-Length")
            total = done + int(total) if total and total.isdigit() else None
            tty = sys.stdout.isatty()
            with open(part, "ab" if resumed else "wb") as f:
                for chunk in iter(lambda: r.read(1 << 20), b""):
                    done += len(chunk)
                    if done > limit:
                        raise Abort(f"Download exceeds {limit} bytes: {src}")
                    f.write(chunk)
                    if total and tty:
                        print(f"\r      {done >> 20} / {total >> 20} MiB", end="", flush=True)
            if total and tty:
                print()
            if total and done != total:
                raise http.client.IncompleteRead(b"", total - done)   # retried, resuming from what we have
            prov.update({"final_url": r.geturl(), "bytes": done, "resumed_at_byte": have if resumed else 0,
                         "headers": {k: r.headers.get(k) for k in ("Server", "Last-Modified", "ETag", "Content-Length")}})
    with_retries(f"Download failed for {src}", once)
    os.replace(part, dest)
    prov["retrieved_utc"] = now()
    return dest, prov


def tls_info(host):
    """Certificate a host presents: a separate connection, so informational only."""
    import socket, ssl
    try:
        with socket.create_connection((host, 443), timeout=15) as s, \
                ssl.create_default_context().wrap_socket(s, server_hostname=host) as t:
            c = t.getpeercert()
        flat = lambda rdns: ", ".join(f"{k}={v}" for rdn in rdns for k, v in rdn)
        return {"host": host, "subject": flat(c["subject"]), "issuer": flat(c["issuer"]), "not_after": c["notAfter"]}
    except Exception as e:
        return {"host": host, "error": str(e)}


# ---------------------------------------------------------------- run lock (one run per output folder)
LOCK_BYTE = 1 << 20    # Windows: the locked byte, beyond the holder text


class RunLock:
    """An OS-level exclusive lock on OUT/.lock, held for the whole run.

    The operating system releases it when the process ends, even if it is killed, so there are no stale locks
    to clean up and no race between two runs deciding a lock is stale."""

    def __init__(self, out):
        self.path, self.f = out / ".lock", None

    def acquire(self):
        f = open(self.path, "a+", encoding="utf-8")
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(LOCK_BYTE)            # lock a byte past the text, so others can still read who holds it
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.seek(0)
            holder = f.read(200).strip() or "unknown"
            f.close()
            raise Abort(f"Another run is using {self.path.parent} ({clean(holder)}). Wait for it to finish, "
                        f"or use a different --out")
        f.seek(0)
        f.truncate()
        f.write(json.dumps({"pid": os.getpid(), "host": platform.node(), "started": now()}))
        f.flush()
        self.f = f
        return self

    def release(self):
        if self.f:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.f.seek(LOCK_BYTE)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.f.close()          # closing also releases flock
            self.f = None


# ---------------------------------------------------------------- discovery: build the plan
def is_404(e):
    return "HTTP 404" in str(e)


def gh_json(path, what):
    """GitHub REST API (read-only). GITHUB_TOKEN, when set, is sent only to the GitHub API host, for its higher rate limit."""
    url = f"{SRC['github_api']}/{path}"
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    data = json.loads(fetch_text(url, headers={"Authorization": f"Bearer {token}"} if token else None) or "null")
    if data is None:
        raise Abort(f"{what}: empty answer from {url}")
    return data


def latest_release(note=print):
    """Tag of Sunbird's latest release (what stable serves); the configured branch if GitHub cannot tell us."""
    try:
        tag = gh_json(f"repos/{SRC['sunbird_repo']}/releases/latest", "Sunbird latest release").get("tag_name")
        if isinstance(tag, str) and re.match(r"^[A-Za-z0-9._-]{1,64}$", tag):
            return tag
        note(f"Sunbird's latest release has no usable tag; comparing with {SRC['branch']} instead")
    except (Abort, ValueError, AttributeError) as e:
        note(f"could not look up Sunbird's latest release ({e}); comparing with {SRC['branch']} instead")
    return SRC["branch"]


def locate(repo, ref, path, marker, what, note):
    """(path, text) of a file in a public repo at ref. If the file moved, search the repository for it by name,
    then by content (marker), and say where it was found. Never guesses: raises Abort if it is not found."""
    try:
        return path, fetch_text(raw_url(repo, ref, path))
    except Abort as e:
        if not is_404(e):
            raise
    note(f"{what} is no longer at {repo}/{path} ({ref}); searching {repo} for it")
    try:
        tree = gh_json(f"repos/{repo}/git/trees/{ref}?recursive=1", f"{repo} file list").get("tree") or []
    except (Abort, ValueError, AttributeError) as e:
        raise Abort(f"{what} moved from {repo}/{path} and the repository could not be searched ({e}). "
                    f"Set its new path in a sources file (see sources.example.json)")
    name, ext = path.rsplit("/", 1)[-1], os.path.splitext(path)[1]
    files = [t.get("path") for t in tree if isinstance(t, dict) and t.get("type") == "blob"
             and isinstance(t.get("path"), str) and PATH_RE.match(t["path"])]
    ranked = sorted((f for f in files if f.endswith(ext)), key=lambda f: (f.rsplit("/", 1)[-1] != name, len(f)))[:40]
    for cand in ranked:
        try:
            text = fetch_text(raw_url(repo, ref, cand))
        except Abort:
            continue
        if re.search(marker, text):
            note(f"found {what} at its new place {repo}/{cand}; set this path in a sources file to skip the search")
            return cand, text
    raise Abort(f"Could not find {what} in {repo}: it is no longer at {path} and no {ext or 'similar'} file holds it. "
                f"Sunbird has reorganised it; set the new path in a sources file (see sources.example.json)")


def parse_install_script(text, note):
    """Read from Sunbird's install script how it finds Discord builds: its manifest URLs, the only download
    URLs it accepts, Discord's update API, its channels and platform names. Anything missing falls back
    to the configured value, and the report lists which ones did."""
    fb, spec, used = SRC["fallback"], {}, []

    def take(key, value, desc):
        if value:
            spec[key] = value
        else:
            spec[key] = fb[key] if key in fb else None
            used.append(desc)

    m = re.search(r"site=\$\{SUNBIRD_SITE:-(https://[^}\s]+)\}", text) or re.search(r"\bsite=[\"']?(https://[^\s\"'};]+)", text)
    take("site", m and m.group(1).rstrip("/"), "site address")
    site = spec["site"]
    m = re.search(r"builds=\$\{?site\}?/([\w./-]+\.json)", text)
    stable = f"{site}/{m.group(1)}" if m else None
    m = re.search(r"builds=\$\{?site\}?/\$\{?channel\}?/([\w./-]+\.json)", text)
    spec["manifests"] = {"stable": stable or f"{site}/discord.json",
                         "prerelease": f"{site}/prerelease/{m.group(1)}" if m else f"{site}/prerelease/discord.json"}
    if not stable:
        used.append("manifest location")
    take("manifest_extra", sorted(set(re.findall(r"builds=(https://[^\s\"';&|)]+\.json)", text))), "fallback manifest")
    m = re.search(r"allowed\(\)\s*\{\s*case\s+\"?\$1\"?\s+in\s+([^)\s|]+)\)", text)
    take("allowed_url", m and m.group(1).startswith("https://") and m.group(1), "allowed download URLs")
    api = re.search(r"\"(https://[^\"\s]*/manifests/[^\"\s]*)\"", text)
    var = None
    if api:
        url, subs = api.group(1), {}
        for name, value in re.findall(r"[?&](\w+)=\$\{?(\w+)\}?", url):
            subs[value] = name
        if {"channel", "platform", "arch"} <= set(subs.values()):
            for value, name in subs.items():
                url = re.sub(r"\$\{?" + value + r"\}?", "{" + name + "}", url)
                if name == "channel":
                    var = value
            api = url
        else:
            api = None
    take("discord_api", api, "Discord update API")
    loop = var and re.search(r"for\s+" + var + r"\s+in\s+([\w ]+?)\s*;\s*do", text)
    take("discord_channels", loop and loop.group(1).split(), "Discord channels")
    plats = dict(re.findall(r"\bos=(\w+)\s+platform=(\w+)", text))
    take("platforms", plats if set(plats) >= {"windows", "macos", "linux"} else None, "platform names")
    arches = dict(re.findall(r"\barch=(\w+)\s+cdn_arch=(\w+)", text))
    take("arches", arches if set(arches) >= {"x86_64", "aarch64"} else None, "architecture names")
    if used:
        note("could not read " + ", ".join(used) + " from Sunbird's install script; using the configured fallback "
             "(see the discovery details in the report)")
    spec["fallbacks_used"] = used
    spec["allowed_re"] = glob_to_regex(spec["allowed_url"]).pattern
    return spec


def parse_install_command(text):
    """The `curl -fsSL URL | sh` line a page or script shows, with ${NAME} filled in from NAME = '...'."""
    consts = dict(re.findall(r"\b([A-Z_]+)\s*=\s*['\"](https://[^'\"]+)['\"]", text))
    for m in re.finditer(r"curl\s+-[a-zA-Z]+\s+(\S+?)\s*\|\s*sh", text):
        url = re.sub(r"\$\{(\w+)\}", lambda v: consts.get(v.group(1), v.group(0)), m.group(1)).strip("`'\"")
        if url.startswith("https://") and "$" not in url:
            return url
    return None


def parse_site_downloads(text):
    """Every mirrored desktop download in the site's installer list: name, path, url, sha256, os, arch.
    Reads MIRROR, the path -> SHA-256 map and every {name, path} entry, whatever the lists are called."""
    mirror = re.search(r"MIRROR\s*=\s*['\"](https://[^'\"]+)['\"]", text)
    hashes = {k: v.lower() for k, v in re.findall(r"['\"]([^'\"]+)['\"]\s*:\s*['\"]([0-9a-fA-F]{64})['\"]", text)}
    entries = re.findall(r"name:\s*['\"]([^'\"]+)['\"]\s*,\s*path:\s*['\"]([^'\"]+)['\"]", text)
    if not (mirror and entries):
        raise Abort("could not read the installer list from the site source (its format may have changed); "
                    "add the installer to the plan by hand")
    out = []
    for name, path in entries:
        if not path.startswith("desktop/"):
            continue
        o, a = installer_platform(f"{name} {path}")
        out.append({"name": name, "path": path, "url": f"{mirror.group(1).rstrip('/')}/{path}", "sha256": hashes.get(path),
                    "os": o, "arch": a})
    return out


def installer_platform(text):
    t = text.lower()
    o = "windows" if re.search(r"windows|\bwin|\.exe\b", t) else "linux" if re.search(r"linux|appimage|\.deb\b|\.rpm\b", t) \
        else "macos" if re.search(r"mac|osx|darwin|\.dmg\b|\.app\b", t) else None
    a = "aarch64" if re.search(r"arm64|aarch64", t) else "x86_64" if re.search(r"x64|x86_64|amd64", t) else None
    return o, a


def parse_sha256sums(text):
    out = {}
    for line in text.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line.strip())
        if m:
            out[m.group(2).strip()] = m.group(1).lower()
    return out


def file_history(repo, path, note):
    """[(sha, date), ...] of commits that changed repo/path on the configured branch, newest first."""
    out, page = [], 1
    while len(out) < SRC["commit_scan_limit"]:
        try:
            rows = gh_json(f"repos/{repo}/commits?sha={SRC['branch']}&path={urllib.parse.quote(path)}&per_page=100&page={page}",
                           f"history of {repo}/{path}")
        except (Abort, ValueError) as e:
            note(f"could not read the history of {repo}/{path} ({e}); older versions are not available this run")
            break
        if not isinstance(rows, list) or not rows:
            break
        for r in rows:
            sha = r.get("sha") if isinstance(r, dict) else None
            if isinstance(sha, str) and re.match(r"^[0-9a-f]{40}$", sha):
                date = ((r.get("commit") or {}).get("committer") or {}).get("date") or ""
                out.append((sha, str(date)[:10]))
        if len(rows) < 100:
            break
        page += 1
    return out[:SRC["commit_scan_limit"]]


def manifest_entries(data, key):
    """[(listed_as, entry), ...] for one platform in a discord.json: the pin, then its 'previous' chain."""
    distros = data.get("distros") if isinstance(data, dict) else None
    e, out, seen = distros.get(key) if isinstance(distros, dict) else None, [], 0
    listed = "pin"
    while isinstance(e, dict) and seen < 10:
        out.append((listed, e))
        e, listed, seen = e.get("previous"), "previous" if listed == "pin" else f"{listed}.previous", seen + 1
    return out


def manifest_history(key, path, note, log=say):
    """Distinct Discord builds Sunbird has listed for one platform, newest first, from the history of its
    manifest: up to history_depth builds, each with the commit and date it was first listed."""
    repo, found, versions = SRC["sunbird_repo"], {}, []
    commits = file_history(repo, path, note)
    log(f"Reading {len(commits)} past versions of {repo}/{path} for the builds Sunbird listed for {key}")
    for sha, date in commits:
        if len(found) >= SRC["history_depth"]:
            break
        try:
            data = json.loads(fetch_text(raw_url(repo, sha, path)))
        except (Abort, ValueError):
            continue
        desktop = (data.get("desktop") or {}) if isinstance(data, dict) else {}
        v = desktop.get(key.split("-")[0]) if isinstance(desktop, dict) else None
        if isinstance(v, str) and v not in versions:
            versions.append(v)
        for listed, e in manifest_entries(data, key):
            url, h = e.get("url"), str(e.get("sha256") or "").lower()
            if not (isinstance(url, str) and url.startswith("https://") and HEX64.match(h)):
                continue
            item = found.setdefault(h, {"version": str(e.get("version")) if e.get("version") is not None else None,
                                        "url": url, "sha256": h, "size": e.get("size"), "listed": []})
            item["listed"].append({"commit": sha, "date": date, "as": listed})
            if len(found) >= SRC["history_depth"]:
                break
    return list(found.values()), versions


def site_history(path, note, log=say):
    """Distinct mirrored installers the site has listed (newest first), up to history_depth per name."""
    repo, out = SRC["site_repo"], {}
    commits = file_history(repo, path, note)
    log(f"Reading {len(commits)} past versions of {repo}/{path} for the installers sunbird.tools linked")
    for sha, date in commits:
        try:
            items = parse_site_downloads(fetch_text(raw_url(repo, sha, path)))
        except Abort:
            continue
        for i in items:
            seen = out.setdefault(f"{i['os']}-{i['arch']}", {})
            k = (i["path"], i["sha256"])
            if k not in seen and len(seen) < SRC["history_depth"]:
                seen[k] = {**i, "commit": sha, "date": date}
    return {k: list(v.values()) for k, v in out.items()}


def discover(sel, note, log=say):
    """Find, for this run, every source the plan needs. Nothing here is assumed: each value says where it came from."""
    d = {"release": latest_release(note), "sources_file": SRC is not DEFAULT_SOURCES}
    sb, site = SRC["sunbird_repo"], SRC["site_repo"]
    # 1. The install script: as the site shows it, or as Sunbird's own script documents it.
    page_path = SRC["site_page_path"]
    try:
        page_path, page = locate(site, SRC["branch"], page_path, r"curl\s+-\w+\s+\S+\s*\|\s*sh", "the sunbird.tools install command", note)
        d["install_command_from"] = view_url(site, page_path)
        served = parse_install_command(page)
    except Abort as e:
        note(str(e))
        served = None
    log(f"Reading Sunbird's install script ({sb}/{SRC['install_script_path']} at {d['release']})")
    try:
        script_path, script = locate(sb, d["release"], SRC["install_script_path"], r"distro/phoenix|discord\.json",
                                     "Sunbird's install script", note)
    except Abort as e:
        note(str(e))
        script_path, script = SRC["install_script_path"], ""
    served = served or parse_install_command(script)
    if not served:
        note("could not find the install command on the site or in the script; using the configured script URL")
        served = SRC["fallback"]["install_script_url"]
    d["install_script"] = {"served": served, "repo": raw_url(sb, d["release"], script_path), "view": view_url(sb, script_path, d["release"])}
    d["script"] = parse_install_script(script, note)
    # 2. Sunbird's pins in Git.
    try:
        d["manifest_path"], _ = locate(sb, SRC["branch"], SRC["manifest_path"], r"\"distros\"", "Sunbird's Discord pins", note)
    except Abort as e:
        note(str(e))
        d["manifest_path"] = SRC["manifest_path"]
    # 3. The installer list behind the site's Copy buttons.
    try:
        d["site_list_path"], d["site_list"] = locate(site, SRC["branch"], SRC["site_list_path"], r"MIRROR", "the sunbird.tools installer list", note)
    except Abort as e:
        note(str(e))
        d["site_list_path"], d["site_list"] = SRC["site_list_path"], None
    return d


def resolve(sel, log=say):
    """Turn simple choices into an explicit, editable plan: every URL, expected hash and where it came from.
    Every source is discovered at run time (discover()); nothing about versions, file names or links is assumed."""
    osn, arch, key = sel["os"], sel["arch"], f"{sel['os']}-{sel['arch']}"
    plan = {"tool": f"phoenix-verify {__version__}", "created_utc": now(), "selection": sel,
            "builds": [], "installers": [], "install_script": None, "notes": [],
            "options": {"download": sel.get("download", True), "confirm_each_step": sel.get("confirm_each_step", False),
                        "signer_thumbprint": sel.get("signer_thumbprint")}}

    def note(m):
        plan["notes"].append(m)
        print(f"  note: {m}")

    d = discover(sel, note, log)
    spec, release, sb = d["script"], d["release"], SRC["sunbird_repo"]
    allowed = re.compile(spec["allowed_re"])
    builds, wanted = {}, sel["builds"]

    def ref(build_id, version, url, sha, size, source, view, candidate, origin):
        # Everything here came from a server: keep only well-typed values. Builds are matched by URL.
        if not isinstance(url, str) or not url.startswith("https://"):
            return note(f"{source} gave no usable HTTPS URL for build {build_id}")
        sha = sha.strip().lower() if isinstance(sha, str) else ""
        size = size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else None
        version = str(version) if isinstance(version, (str, int, float)) else None
        b = next((x for x in builds.values() if x["url"] == url), None)
        if b is not None and b["id"] != build_id and re.match(r"^(pin|previous\d*)$", build_id) and build_id not in builds \
                and not b.get("_same_noted"):
            b["_same_noted"] = True
            note(f"build {build_id} is the same file as build {b['id']} ({version}); checked once")
        if b is None:
            if build_id in builds:
                note(f"{source} lists a different {build_id} build ({version}) than {builds[build_id]['references'][0]['source']} "
                     f"({builds[build_id]['version']}); both are kept, as {build_id} and {build_id}-alt")
                build_id = f"{build_id}-alt"
            b = builds.setdefault(build_id, {"id": build_id, "version": version, "url": url, "size": size,
                                             "candidate": candidate, "references": []})
        b["size"] = b["size"] or size
        b["version"] = b["version"] or version
        b["candidate"] = b["candidate"] and candidate
        r = {"source": source, "origin": origin, "url": url, "sha256": sha, "size": size, "version": version, "view": view}
        if r not in b["references"]:
            b["references"].append(r)
        return b

    # 1. What Sunbird serves to users today, and the reviewed copy in Git at the latest release.
    channel = sel.get("channel", "stable")
    git_ref = release if channel == "stable" else channel
    manifests = [(f"{spec['site']} (served to users)", spec["manifests"][channel])]
    manifests += [(f"{u.split('/')[2]} (served fallback)", u) for u in (spec["manifest_extra"] if channel == "stable" else [])]
    manifests += [(f"sunbird repo, {git_ref}", raw_url(sb, git_ref, d["manifest_path"]))]
    for label, url in manifests:
        log(f"Reading Sunbird's pinned Discord builds from {label}: {url}")
        try:
            entries = manifest_entries(fetch_json(url, "Sunbird manifest"), key)
        except Abort as e:
            note(str(e))
            continue
        if not entries:
            note(f"{label} lists no {key} build")
        for n, (listed, e) in enumerate(entries):
            bid = "pin" if n == 0 else "previous" if n == 1 else f"previous{n}"
            ref(bid, e.get("version"), e.get("url"), e.get("sha256"), e.get("size"), f"Sunbird manifest: {label}",
                view_url(sb, d["manifest_path"]), candidate=bid not in wanted,
                origin="Sunbird Git" if url.startswith(SRC["raw"]) else f"Sunbird served ({url.split('/')[2]})")

    # 2. Every distinct build Sunbird has listed in the past: candidates for an installer's baseline.
    hist, desktop_versions = manifest_history(key, d["manifest_path"], note, log)
    for n, h in enumerate(hist, 1):
        first = h["listed"][-1]
        ref(f"h{n}", h["version"], h["url"], h["sha256"], h["size"],
            f"Sunbird {d['manifest_path']} at {first['commit'][:7]} ({first['date']}, as {first['as']})",
            f"{SRC['github']}/{sb}/blob/{first['commit']}/{d['manifest_path']}", candidate="history" not in wanted,
            origin="Sunbird Git")
    plan["history"] = {"builds": [{"version": h["version"], "sha256": h["sha256"], "first_listed": h["listed"][-1],
                                   "times_listed": len(h["listed"])} for h in hist],
                       "versions_named": desktop_versions, "depth": SRC["history_depth"]}

    # 3. Discord's own update service: its newest build on each channel (also a second source for the above).
    for ch in spec["discord_channels"]:
        url = spec["discord_api"].format(channel=ch, platform=api_platform(osn, spec), arch=api_arch(arch, spec))
        log(f"Asking Discord's own update service for its latest {ch} build: {url}")
        try:
            full = fetch_json(url, f"Discord {ch} manifest").get("full")
            if not isinstance(full, dict):
                raise Abort("answer has no 'full' package")
        except Abort as e:
            note(f"Discord {ch}: no usable answer ({e})")
            continue
        hv = full.get("host_version")
        version = ".".join(str(x) for x in hv) if isinstance(hv, list) else None
        ref(f"discord-{ch}", version, full.get("url"), full.get("package_sha256"), None,
            f"Discord update service ({ch} channel)", url, candidate="discord" not in wanted, origin="Discord")
    for w in wanted:
        if w in ("pin", "previous") and w not in builds:
            note(f"no source listed a '{w}' build for {key}")
    for v in sel.get("versions") or []:
        hits = [b for b in builds.values() if b.get("version") == v]
        for b in hits:
            b["candidate"] = False
        if not hits:
            known = ", ".join(sorted({str(b.get("version")) for b in builds.values()}))
            note(f"version {v} is not among the builds found for {key} ({known}); it may be older than the "
                 f"{SRC['history_depth']} kept (raise history_depth in a sources file) or not a Phoenix build for this platform")
    for b in builds.values():
        b.pop("_same_noted", None)
        if not allowed.match(b["url"] or ""):
            note(f"build {b['id']}: {b['url']} is not where Sunbird's install script accepts downloads from ({spec['allowed_url']})")
        plan["builds"].append(b)

    # 4. What users download: mirrored installers the site links for this platform, else the install script.
    plan["installer_history"], plan["published_installers"] = [], []
    for n, f in enumerate(sel.get("files") or [], 1):
        idt = f.get("identity") or {}
        plan["installers"].append({"name": f"Your file {n} ({idt.get('file') or Path(f['src']).name})"[:64], "url": f["src"],
                                   "kind": "distro" if idt.get("kind") == "distro" else "installer", "user_file": True,
                                   "identity": idt, "references": [], **({"link": f["link"]} if f.get("link") else {})})
    if sel.get("installer", True) or sel.get("files"):
        site_items = []
        if d["site_list"]:
            try:
                site_items = [i for i in parse_site_downloads(d["site_list"]) if i["os"] == osn and i["arch"] in (arch, None)]
            except Abort as e:
                note(f"installer list: {e}")
        past = site_history(d["site_list_path"], note, log).get(f"{osn}-{arch}", []) if site_items or osn == "windows" else []
        plan["published_installers"] = [{"name": i["name"], "sha256": i["sha256"], "source": f"sunbird.tools site source ({d['site_list_path']})"}
                                        for i in site_items] + \
            [{"name": p["name"], "sha256": p["sha256"], "source": f"sunbird.tools site source at {p['commit'][:7]} ({p['date']})"} for p in past]
        if not sel.get("installer", True):
            site_items = []
        for i in site_items:
            refs = [{"source": f"sunbird.tools site source ({d['site_list_path']})", "sha256": i["sha256"],
                     "view": view_url(SRC["site_repo"], d["site_list_path"])}]
            sums = i["url"].rsplit("/", 1)[0] + "/SHA256SUMS"
            log(f"Looking for the mirror's own checksum list: {sums}")
            try:
                listed = parse_sha256sums(fetch_text(sums))
                refs.append({"source": "mirror SHA256SUMS", "sha256": listed.get(i["path"].rsplit("/", 1)[-1]) or listed.get(i["path"]),
                             "view": sums})
            except Abort as e:
                note(f"mirror checksum list not readable ({e})")
            plan["installers"].append({"name": i["name"], "url": i["url"], "references": refs})
        current = {(i["path"], i["sha256"]) for i in site_items}
        for p in past:
            if (p["path"], p["sha256"]) not in current:
                plan["installer_history"].append({"name": f"{p['name']} ({p['date']})", "url": p["url"], "sha256": p["sha256"],
                                                  "listed": f"{SRC['github']}/{SRC['site_repo']}/blob/{p['commit']}/{d['site_list_path']}"})
        if sel.get("installer_history"):
            for p in plan["installer_history"]:
                plan["installers"].append({"name": p["name"][:64], "url": p["url"],
                                           "references": [{"source": "sunbird.tools site source, as it was", "sha256": p["sha256"],
                                                           "view": p["listed"]}]})
        if osn != "windows" or not site_items:
            plan["install_script"] = d["install_script"]
        if osn == "windows" and not site_items and sel.get("installer", True):
            note("sunbird.tools lists no mirrored Windows installer for this architecture")
    plan["discovery"] = {"latest_release": release, "manifest_path": d["manifest_path"], "site_list_path": d["site_list_path"],
                         "install_command_from": d.get("install_command_from"), "install_script": d["install_script"],
                         "from_install_script": {k: spec[k] for k in ("site", "manifests", "manifest_extra", "allowed_url",
                                                                      "discord_api", "discord_channels")},
                         "allowed_re": spec["allowed_re"], "fallbacks_used": spec["fallbacks_used"],
                         "sources_file_used": d["sources_file"]}
    return plan


def is_sunbird_ref(r):
    return str(r.get("source", "")).startswith("Sunbird")


def check_sunbird_listing(rep, plan):
    """#585's 'px2498': the builds Sunbird lists in web/discord.json for this platform, now and before."""
    sel = plan.get("selection") or {}
    key = f"{sel.get('os')}-{sel.get('arch')}"
    listed = [b for b in plan.get("builds", []) if any(is_sunbird_ref(r) for r in b.get("references", []))]
    hist = (plan.get("history") or {}).get("builds", [])
    if not listed:
        return rep.add("FAIL", "Builds Sunbird lists", f"no Sunbird manifest lists a {key} build (see the notes)", claim="px2498")
    names = ", ".join(f"{b.get('version')} ({b['id']})" for b in listed)
    rep.add("PASS", "Builds Sunbird lists", f"{len(listed)} for {key}: {names}; {len(hist)} distinct in the history of "
            f"{(plan.get('discovery') or {}).get('manifest_path', 'web/discord.json')}", claim="px2498")


def check_sunbird_entry(rep, b, sha, size):
    """After a download: the bytes Discord served are exactly what Sunbird lists for that build."""
    refs = [r for r in b.get("references", []) if is_sunbird_ref(r) and r.get("sha256")]
    if not refs:
        return
    bad = [r["source"] for r in refs if r["sha256"] != sha or (r.get("size") and r["size"] != size)]
    rep.add("FAIL" if bad else "PASS", f"Build {b['id']} {b.get('version') or ''} == Sunbird's listing".replace("  ", " "),
            f"downloaded from Discord: sha256 {sha}, {size} bytes; " + (f"differs from {'; '.join(bad)}" if bad else
            f"matches {len(refs)} Sunbird listing(s)"), claim="px2498")


def check_refs(rep, name, refs):
    """Do all sources agree on the expected hash? Returns the agreed hash or None."""
    hashes = {r["sha256"] for r in refs if r.get("sha256")}
    bad = [h for h in hashes if not HEX64.match(h)]
    if bad:
        rep.add("FAIL", f"{name} published hashes", f"not a SHA-256: {bad}")
        return None
    if not hashes:
        rep.add("WARN", f"{name} published hashes", "no source publishes a hash")
        return None
    if len(hashes) > 1:
        srcs = "; ".join(f"{r['source']}={r.get('sha256') or 'none'}" for r in refs)
        rep.add("FAIL", f"{name} published hashes", f"sources disagree: {srcs}")
        return None
    h = next(iter(hashes))
    # Copies of one file (Sunbird's manifest at several Git commits) count once: only separate publishers add weight.
    origins = sorted({r.get("origin") or r["source"] for r in refs if r.get("sha256")})
    n, listings = len(origins), sum(1 for r in refs if r.get("sha256"))
    rep.add("PASS" if n > 1 else "WARN", f"{name} published hashes",
            f"{n} independent sources agree on {h} ({', '.join(origins)}; {listings} listings)" if n > 1
            else f"{h} from one source only (weak independence)")
    return h


def check_hash(rep, name, got, expected, label="published hash"):
    expected = (expected or "").strip().lower()
    if not expected:
        rep.add("WARN", f"{name} SHA-256", f"{got} (no reference; cannot confirm)")
    elif not HEX64.match(expected):
        rep.add("FAIL", f"{name} SHA-256", f"reference is not a SHA-256: {expected!r}")
    elif got == expected:
        rep.add("PASS", f"{name} SHA-256", f"{got} matches the {label}")
    else:
        rep.add("FAIL", f"{name} SHA-256", f"got {got}, expected {expected} ({label})")


PS = ("$s=Get-AuthenticodeSignature -LiteralPath $env:SIGFILE;$c=$s.SignerCertificate;$t=$s.TimeStamperCertificate;"
      "[pscustomobject]@{Status=[string]$s.Status;Message=$s.StatusMessage;Subject=$c.Subject;Issuer=$c.Issuer;"
      "Thumbprint=$c.Thumbprint;NotAfter=[string]$c.NotAfter;Timestamp=if($t){$t.Subject}else{$null}}|ConvertTo-Json")


PS_MANY = ("$o=foreach($f in Get-Content -LiteralPath $env:SIGLIST -Encoding UTF8){$s=Get-AuthenticodeSignature -LiteralPath $f;"
           "$c=$s.SignerCertificate;[pscustomobject]@{File=$f;Status=[string]$s.Status;Subject=$c.Subject;"
           "Thumbprint=$c.Thumbprint}};ConvertTo-Json -InputObject @($o) -Compress")
MAX_SIGNED_FILES = 400


def pe_files(root):
    """Windows programs and libraries (files that start with 'MZ') under root, by relative path."""
    found = []
    for f in sorted(Path(root).rglob("*")):
        if f.is_file() and not f.is_symlink():
            with open(f, "rb") as h:
                if h.read(2) == b"MZ":
                    found.append(f)
        if len(found) >= MAX_SIGNED_FILES:
            break
    return found


def signatures_of(paths):
    """{path: signature dict} for many files; one PowerShell call on Windows. None when no tool exists."""
    if not paths:
        return {}
    if os.name == "nt":
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if not ps:
            return None
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            lst = os.path.join(d, "files.txt")
            with open(lst, "w", encoding="utf-8") as f:
                f.write("\n".join(str(x) for x in paths))
            r = run_tool([ps, "-NoProfile", "-NonInteractive", "-Command", PS_MANY], timeout=600, env=powershell_env(SIGLIST=lst))
        try:
            rows = json.loads(r.stdout)
            got = {os.path.normcase(str(x.get("File"))): x for x in (rows if isinstance(rows, list) else [rows])
                   if isinstance(x, dict) and x.get("Status")}
        except ValueError:
            got = {}
        if len(got) < len(paths):
            log_event("signature_batch_fallback", got=len(got), wanted=len(paths), output=(r.stdout + r.stderr)[-2000:])
        # anything the one-call batch did not answer is checked on its own, so a batch problem never changes a result
        sigs = {p: got.get(os.path.normcase(str(p))) or signature(p) for p in paths}
        return None if any(v is None for v in sigs.values()) else sigs
    sigs = {p: signature(p) for p in paths}
    return None if any(v is None for v in sigs.values()) else sigs


def check_signature_sweep(rep, label, root, thumbprint=None):
    """Signature of every Windows program file in an unpacked build or installer (the #585 'digital cert' check)."""
    files = pe_files(root)
    if not files:
        return None
    sigs = signatures_of(files)
    if sigs is None:
        return rep.add("SKIP", f"{label}: signatures of all program files", "needs PowerShell (Windows) or osslsigncode (Linux/macOS)")
    rows = {f.relative_to(root).as_posix(): {**{k: sig.get(k) for k in ("Status", "Subject", "Thumbprint")},
                                              **({"Message": str(sig["Message"])[-300:]} if sig.get("Message") else {})}
            for f, sig in sigs.items()}
    rep.state["signatures"][f"{label}: every program file"] = rows
    by = {}
    for rel, r in rows.items():
        by.setdefault(r["Status"], []).append(rel)
    signers = sorted({f"{(r['Subject'] or '?').split(',')[0]} ({(r['Thumbprint'] or 'n/a').lower()})"
                      for r in rows.values() if r["Status"] in ("Valid", "Unverified") and (r["Subject"] or r["Thumbprint"])})
    summary = (f"{len(rows)} files: " + ", ".join(f"{len(v)} {k}" for k, v in sorted(by.items()))
               + (f"; signed by {', '.join(signers)}" if signers else ""))
    pin = (thumbprint or "").replace(":", "").replace(" ", "").lower()
    wrong = [rel for rel, r in rows.items() if pin and r["Thumbprint"] and r["Thumbprint"].lower() != pin]
    if by.get("HashMismatch") or wrong:
        bad = by.get("HashMismatch", []) + wrong
        return rep.add("FAIL", f"{label}: signatures of all program files", f"{summary}. Problem files: {', '.join(bad[:20])}")
    if len(by.get("Valid", [])) == len(rows):
        # Discord's builds also carry Microsoft-signed runtime libraries: every signer is listed with its file count.
        counts = {}
        for r in rows.values():
            cn = (r["Subject"] or "?").split(",")[0]
            counts[cn] = counts.get(cn, 0) + 1
        return rep.add("PASS", f"{label}: signatures of all program files", f"{len(rows)} files, every one validly signed: "
                       + ", ".join(f"{k} ({v})" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))
                       + ("; all match the pinned thumbprint" if pin else ""))
    unsigned = by.get("NotSigned", [])
    return rep.add("WARN", f"{label}: signatures of all program files", summary
                   + (f". Unsigned: {', '.join(unsigned[:20])}" if unsigned else "")
                   + ". 'Unverified' off Windows usually means this machine lacks the issuer's root, not a bad file")


def powershell_env(**extra):
    """Environment for Windows PowerShell. PSModulePath inherited from PowerShell 7 (pwsh) makes Windows
    PowerShell 5.1 load the wrong modules ("Cannot find drive 'Cert'", security cmdlets missing), so drop it."""
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    return {**env, **extra}


def signature(path):
    """Authenticode via PowerShell on Windows, osslsigncode elsewhere; None when no tool exists."""
    if os.name == "nt":
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if not ps:
            return None
        r = run_tool([ps, "-NoProfile", "-NonInteractive", "-Command", PS], timeout=180, env=powershell_env(SIGFILE=str(path)))
        try:
            return json.loads(r.stdout)
        except ValueError:
            return {"Status": "Unverified", "Message": (r.stdout + r.stderr).strip()[-500:]}
    ossl = shutil.which("osslsigncode")
    if not ossl:
        return None
    cmd = [ossl, "verify", "-in", str(path)]
    ca = next((c for c in CA_BUNDLES if os.path.isfile(c)), None)
    if ca:
        cmd[2:2] = ["-CAfile", ca]
    r = run_tool(cmd, timeout=180)
    out = r.stdout + r.stderr
    if "No signature found" in out:
        return {"Status": "NotSigned", "Message": out.strip()[-500:]}
    m = re.search(r"Subject: (.+)", out)
    subject = m.group(1).strip() if m else ""
    status = "HashMismatch" if "MISMATCH" in out else "Valid" if r.returncode == 0 and "succeeded" in out.lower() else "Unverified"
    return {"Status": status, "Subject": subject, "Thumbprint": ossl_thumbprint(ossl, path, subject),
            "CAfile": ca, "Message": out.strip()[-1500:]}


CA_BUNDLES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem",
              "/opt/homebrew/etc/ca-certificates/cert.pem", "/usr/local/etc/ca-certificates/cert.pem")


def is_discord(subject):
    """True when a certificate subject names Discord Inc. as its organisation (O=)."""
    return ("o", "discord inc.") in name_pairs(subject)


def name_pairs(subject):
    """'/CN=X/O=Y', 'CN = X, O = Y' and 'CN=X,O=Y' all become {('cn','x'), ('o','y')}."""
    return {(k.lower(), v.strip().lower()) for k, v in re.findall(r"([A-Za-z]+)\s*=\s*([^,/\n]+)", subject or "")}


def pem_thumbprint(pem):
    """SHA-1 of a certificate's DER bytes: the thumbprint Windows shows. Computed here, not parsed from a tool."""
    import base64
    import binascii
    body = re.sub(r"-----[A-Z ]+-----|\s", "", pem)
    try:
        return hashlib.sha1(base64.b64decode(body, validate=True)).hexdigest()
    except (binascii.Error, ValueError):
        return None


def ossl_thumbprint(ossl, path, subject):
    """SHA-1 thumbprint of the signing certificate (as Windows shows it), via osslsigncode + openssl.

    The signer is the certificate whose subject matches osslsigncode's; failing that, the only certificate
    marked for code signing. Returns None when it cannot be determined."""
    openssl = shutil.which("openssl")
    if not openssl:
        return None
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        sig = os.path.join(d, "sig.pem")
        run_tool([ossl, "extract-signature", "-pem", "-in", str(path), "-out", sig], timeout=180)
        if not os.path.isfile(sig):
            return None
        certs = run_tool([openssl, "pkcs7", "-in", str(sig), "-print_certs"], timeout=60).stdout
        found, code_signing = [], []
        for pem in re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", certs, re.S):
            thumb = pem_thumbprint(pem)
            if not thumb:
                continue
            info = run_tool([openssl, "x509", "-noout", "-subject", "-ext", "extendedKeyUsage"], timeout=60, input=pem).stdout
            subj = re.search(r"subject=\s*(.+)", info)
            if subject and subj and name_pairs(subj.group(1)) == name_pairs(subject):
                found.append(thumb)
            if "Code Signing" in info:
                code_signing.append(thumb)
        if len(found) == 1:
            return found[0]
        if len(code_signing) == 1:
            return code_signing[0]
    return None


def check_signature(rep, name, path, thumbprint=None):
    sig = signature(path)
    rep.state["signatures"][name] = sig
    label = f"{name} signature"
    if sig is None:
        return rep.add("SKIP", label, "needs PowerShell (Windows) or osslsigncode (Linux/macOS)")
    status, subject, tp = sig.get("Status"), sig.get("Subject") or "", (sig.get("Thumbprint") or "").lower()
    if status == "Valid":
        if thumbprint:
            ok = tp == thumbprint.replace(":", "").replace(" ", "").lower()
            return rep.add("PASS" if ok else "FAIL", label, f"valid; thumbprint {tp or 'n/a'} {'==' if ok else '!='} pinned")
        if is_discord(subject):
            return rep.add("PASS", label, f"valid, trusted by this machine and signed by Discord Inc. ({subject!r}, thumbprint "
                           f"{tp or 'n/a'})")
        return rep.add("WARN", label, f"valid; signer {subject!r}, thumbprint {tp or 'n/a'} (pin it to assert it)")
    if thumbprint and tp and tp != thumbprint.replace(":", "").replace(" ", "").lower():
        return rep.add("FAIL", label, f"{status}; thumbprint {tp} != pinned {thumbprint}")
    if status == "NotSigned":
        return rep.add("WARN", label, "unsigned (not proof of tampering, but no publisher evidence)")
    if status == "HashMismatch":
        return rep.add("FAIL", label, "file does not match its signature")
    first = next((ln.strip() for ln in (sig.get("Message") or "").splitlines() if ln.strip()), "")
    rep.add("WARN", label, f"{status}: signer {subject!r}, thumbprint {tp or 'n/a'}; the certificate chain is not trusted "
            f"by this machine ({first[:120]}). Full output in the signature details")


# ---------------------------------------------------------------- unpacking
def brotli_decompress(src, dst):
    try:
        import brotli
    except ImportError:
        brotli = None
    try:
        if brotli:
            dec = brotli.Decompressor()
            with open(src, "rb") as i, open(dst, "wb") as o:
                for chunk in iter(lambda: i.read(1 << 20), b""):
                    o.write(dec.process(chunk))
                    if o.tell() > MAX_UNPACKED:
                        raise Abort("Decompressed data exceeds the size limit")
            return
        exe = shutil.which("brotli")
        if not exe:
            raise Abort("Missing dependency: pip install brotli (or install the brotli command line tool)")
        with open(dst, "wb") as o:
            try:
                rc = subprocess.run([exe, "-dc", str(src)], stdout=o, stderr=subprocess.DEVNULL,
                                    timeout=SETTINGS["tool_timeout"]).returncode
            except subprocess.TimeoutExpired:
                raise Abort(f"brotli did not finish within {SETTINGS['tool_timeout']}s")
            if rc:
                raise Abort("brotli could not decompress the package (not Brotli data?)")
    except Abort:
        raise
    except Exception as e:
        raise Abort(f"Not valid Brotli data ({e}); the .distro format may differ from Brotli+TAR")


def safe_extract(tar_path, out):
    """Extract regular files and directories only; refuse anything that could escape or exhaust resources."""
    out = out.resolve()
    total = count = 0
    with tarfile.open(tar_path) as t:
        for m in t:
            parts = Path(m.name.replace("\\", "/")).parts
            if m.name.startswith(("/", "\\")) or ".." in parts or (parts and re.match(r"^[A-Za-z]:", parts[0])):
                raise Abort(f"Unsafe path in archive: {m.name!r}")
            if not (m.isfile() or m.isdir()):
                raise Abort(f"Unsupported entry (link/device) in archive: {m.name!r}")
            total, count = total + m.size, count + 1
            if total > MAX_UNPACKED or count > MAX_FILES:
                raise Abort("Archive exceeds size/file-count limits")
            target = (out / Path(*parts)).resolve() if parts else out
            if out != target and out not in target.parents:
                raise Abort(f"Path escapes destination: {m.name!r}")
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with t.extractfile(m) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    return count


def unpack_distro(rep, distro, work, name="distro"):
    tar_path, out = work / f"{name}.tar", work / name
    brotli_decompress(distro, tar_path)
    try:
        n = safe_extract(tar_path, out)
    except tarfile.TarError as e:
        raise Abort(f"Invalid TAR: {e}")
    finally:
        tar_path.unlink(missing_ok=True)
    root = out / "files" if (out / "files").is_dir() else out     # Discord's layout: the app lives in files/
    rep.add("PASS", f"{name} unpacked safely", f"{n} entries")
    return root


def find_7z():
    for n in ("7z", "7zz", "7za"):
        if shutil.which(n):
            return shutil.which(n)
    for p in (r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"):
        if os.path.exists(p):
            return p


def extract_7z(sz, src, out, depth=2):
    """Unpack with 7-Zip (links not created), then nested archives two levels deep. Returns (ok, reason)."""
    r = run_tool([sz, "x", "-y", "-snl-", f"-o{out}", str(src)])
    if r.returncode and "Command Line Error" in r.stdout + r.stderr:   # older 7-Zip/p7zip without -snl-
        r = run_tool([sz, "x", "-y", f"-o{out}", str(src)])
    if r.returncode != 0 or not out.exists():
        tail = (r.stderr or r.stdout).strip().splitlines()
        return False, clean(tail[-1] if tail else f"exit code {r.returncode}")[:200]
    root = out.resolve()
    for p in out.rglob("*"):
        if p.is_symlink() or (root not in p.resolve().parents and p.resolve() != root):
            p.unlink(missing_ok=True)       # belt and braces: nothing may point outside the folder
    if depth:
        for p in [p for p in out.rglob("*") if p.is_file() and not p.is_symlink() and p.suffix.lower() in NESTED]:
            extract_7z(sz, p, p.with_name(p.name + ".x"), depth - 1)
    return True, ""


def archive_type(sz, src):
    """The container format 7-Zip reports for a file (e.g. Nsis, 7z, Cab), or None."""
    r = run_tool([sz, "l", "-slt", str(src)], timeout=120)
    types = re.findall(r"^Type = (.+)$", r.stdout or "", re.M)
    return clean(types[0].strip())[:40] if types else None


def tree(root):
    """relative posix path -> (sha256, size) for regular files; symlinks are never followed."""
    return {p.relative_to(root).as_posix(): (sha256(p), p.stat().st_size)
            for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink()}


def compare(dist, inst):
    """Each distro file is: same_path (path and bytes), moved (bytes found under another path),
    differs (same file name, other bytes) or missing. Installer files absent from the distro are listed too."""
    inst_hashes = {h for h, _ in inst.values()}
    names = {}
    for rel in inst:
        names.setdefault(rel.rsplit("/", 1)[-1].lower(), []).append(rel)
    c = {"files": len(dist), "same_path": 0, "moved": [], "differs": [], "missing": [], "bytes": 0, "matched_bytes": 0}
    for rel, (h, size) in dist.items():
        base = rel.rsplit("/", 1)[-1].lower()
        c["bytes"] += size
        if rel in inst and inst[rel][0] == h:
            c["same_path"] += 1; c["matched_bytes"] += size
        elif h in inst_hashes and (size > 0 or any(inst[r][1] == 0 for r in names.get(base, []))):
            c["moved"].append(rel); c["matched_bytes"] += size
        elif base in names:
            c["differs"].append(rel)
        else:
            c["missing"].append(rel)
    dist_hashes = {h for h, _ in dist.values()}
    c["installer_only"] = sorted(r for r, (h, _) in inst.items() if h not in dist_hashes and r not in dist)
    return c


def check_mac_app(rep, root, name):
    apps = sorted(root.glob("*.app"))
    if not apps:
        return
    if platform.system() != "Darwin" or not shutil.which("codesign"):
        return rep.add("SKIP", f"{name} macOS app signature", "codesign runs on macOS only")
    for app in apps:
        r = run_tool(["codesign", "--verify", "--deep", "--strict", str(app)], timeout=600)
        d = run_tool(["codesign", "-dvv", str(app)], timeout=120).stderr
        auth = "; ".join(re.findall(r"Authority=(.+)", d)[:3])
        rep.state["signatures"][f"{name} {app.name}"] = {"verify": r.stderr.strip(), "details": d.strip()}
        rep.add("PASS" if r.returncode == 0 else "FAIL", f"{name} codesign {app.name}", auth or r.stderr.strip()[:300])


# ---------------------------------------------------------------- running a plan
def step(plan, what):
    """Announce a step; in confirm mode let the person continue, skip it or stop."""
    say(what)
    if not plan["options"].get("confirm_each_step") or not sys.stdin.isatty():
        return True
    a = input("    [Enter] continue, [s] skip this step, [q] stop: ").strip().lower()
    if a == "q":
        raise Stop()
    return a != "s"


def check_install_script(rep, s, plan=None):
    try:
        served, repo = fetch_text(s["served"]), fetch_text(s["repo"])
    except Abort as e:
        return rep.add("WARN", "install-discord.sh", str(e))
    hs, hr = (hashlib.sha256(x.encode()).hexdigest() for x in (served, repo))
    rep.state["artifacts"]["install-discord.sh"] = {"served": s["served"], "served_sha256": hs, "repo": s["repo"], "repo_sha256": hr}
    ref = s["repo"].split("/sunbird/", 1)[-1].split("/", 1)[0]
    rep.add("PASS" if hs == hr else "WARN", f"install-discord.sh served == Git {ref}",
            hs if hs == hr else f"served {hs} != {ref} {hr}. Diff them (command in the report); a deploy may be in progress")
    hosts = sorted({h.lstrip("*.") for h in re.findall(r"https://([A-Za-z0-9.*-]+)", served) if "." in h})
    rule = (((plan or {}).get("discovery") or {}).get("from_install_script") or {}).get("allowed_url")
    rep.add("INFO", "install-discord.sh downloads from", ", ".join(hosts)
            + (f"; it installs Discord packages only from {rule} (its allowed() check)" if rule and rule in served else ""))


PLAN_OPTIONS = {"download": bool, "confirm_each_step": bool, "signer_thumbprint": (str, type(None))}
ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def validate_plan(plan):
    """A plan may be hand-edited: check every field before anything is fetched. Returns it, or raises Abort."""
    errs = []
    if not isinstance(plan, dict):
        raise Abort("The plan must be a JSON object")
    for key in ("builds", "installers"):
        if not isinstance(plan.get(key, []), list):
            errs.append(f"'{key}' must be a list")
    if errs:
        raise Abort("Invalid plan: " + "; ".join(errs))

    def src_ok(where, v):
        if not isinstance(v, str) or not v.strip():
            errs.append(f"{where}: needs a URL or a file path")
        elif is_url(v) and not v.lower().startswith("https://"):
            errs.append(f"{where}: only https:// URLs are allowed ({v})")

    def refs_ok(where, refs):
        if not isinstance(refs, list):
            return errs.append(f"{where}.references must be a list")
        for n, r in enumerate(refs):
            h = r.get("sha256") if isinstance(r, dict) else None
            if not isinstance(r, dict) or not isinstance(r.get("source"), str):
                errs.append(f"{where}.references[{n}] needs a 'source' text")
            elif h not in (None, "") and not (isinstance(h, str) and HEX64.match(h.lower())):
                errs.append(f"{where}.references[{n}].sha256 is not a SHA-256: {h!r}")

    seen = set()
    for n, b in enumerate(plan.get("builds", [])):
        where = f"builds[{n}]"
        if not isinstance(b, dict):
            errs.append(f"{where} must be an object")
            continue
        if not isinstance(b.get("id"), str) or not ID_RE.match(b["id"]):
            errs.append(f"{where}.id must be 1-64 letters, digits, '.', '_' or '-'")
        elif b["id"] in seen:
            errs.append(f"{where}.id {b['id']!r} is used twice")
        seen.add(b.get("id"))
        src_ok(f"{where}.url", b.get("url"))
        size = b.get("size")
        if size is not None and (not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= MAX_DOWNLOAD):
            errs.append(f"{where}.size must be a positive whole number up to {MAX_DOWNLOAD} or null")
        refs_ok(where, b.get("references", []))
    names = set()
    for n, i in enumerate(plan.get("installers", [])):
        where = f"installers[{n}]"
        if not isinstance(i, dict):
            errs.append(f"{where} must be an object")
            continue
        if not isinstance(i.get("name"), str) or not 0 < len(i["name"]) <= 64 or CONTROL.search(i["name"]):
            errs.append(f"{where}.name must be 1-64 printable characters")
        elif i["name"] in names:
            errs.append(f"{where}.name {i['name']!r} is used twice")
        names.add(i.get("name"))
        src_ok(f"{where}.url", i.get("url"))
        refs_ok(where, i.get("references", []))
    s = plan.get("install_script")
    if s is not None:
        if not isinstance(s, dict):
            errs.append("install_script must be an object or null")
        else:
            for k in ("served", "repo"):
                src_ok(f"install_script.{k}", s.get(k))
    opts = plan.get("options", {})
    if not isinstance(opts, dict):
        errs.append("options must be an object")
    else:
        for k, v in opts.items():
            if k not in PLAN_OPTIONS:
                errs.append(f"options.{k} is not a known option ({', '.join(PLAN_OPTIONS)})")
            elif not isinstance(v, PLAN_OPTIONS[k]):
                errs.append(f"options.{k} has the wrong type")
        tp = opts.get("signer_thumbprint")
        if tp and not re.match(r"^[0-9a-f]{40}$", tp.replace(":", "").replace(" ", "").lower()):
            errs.append("options.signer_thumbprint must be a 40-hex-digit SHA-1 thumbprint")
    if not isinstance(plan.get("notes", []), list):
        errs.append("notes must be a list")
    if errs:
        raise Abort("Invalid plan: " + "; ".join(errs))
    return plan


def check_disk(where, need, what):
    """Refuse to start a step that cannot fit, instead of failing halfway with a full disk."""
    free = shutil.disk_usage(where).free
    if need and free < need:
        raise Abort(f"Not enough free disk space for {what}: need about {need >> 20} MiB in {where}, "
                    f"{free >> 20} MiB free. Free some space or use --out on a bigger disk")


def cache_name(label, expected):
    return f"{expected}.bin" if expected else f"{re.sub(r'[^A-Za-z0-9._-]', '_', label)}.download"


PE_MACHINES = {0x8664: "x86_64", 0xAA64: "aarch64", 0x14C: "x86"}
ELF_MACHINES = {62: "x86_64", 183: "aarch64", 3: "x86"}
MACHO_CPUS = {0x01000007: "x86_64", 0x0100000C: "aarch64"}
VERSION_RE = re.compile(rb"(?:F\x00i\x00l\x00e\x00|P\x00r\x00o\x00d\x00u\x00c\x00t\x00)V\x00e\x00r\x00s\x00i\x00o\x00n\x00"
                        rb"(?:\x00\x00)+((?:[0-9]\x00|\.\x00){3,40})")
PLIST_VERSION_RE = re.compile(rb"<key>CFBundle(?:Short)?Version(?:String)?</key>\s*<string>([0-9][0-9.]{0,39})</string>")
PATH_VERSION_RE = re.compile(r"(?<![0-9.])(\d+\.\d+\.\d+(?:\.\d+)?)(?![0-9.])")


def binary_platform(head):
    """(os, arch, kind) from the first bytes of an executable; (None, None, None) if it is not one."""
    if head[:2] == b"MZ":
        off = int.from_bytes(head[0x3C:0x40], "little") if len(head) >= 0x40 else -1
        if off >= 0 and head[off:off + 4] == b"PE\0\0":
            return "windows", PE_MACHINES.get(int.from_bytes(head[off + 4:off + 6], "little")), "windows-program"
        return "windows", None, "windows-program"
    if head[:4] == b"\x7fELF" and len(head) >= 20:
        kind = "appimage" if head[8:11] == b"AI\x02" else "linux-program"
        return "linux", ELF_MACHINES.get(int.from_bytes(head[18:20], "little" if head[5] == 1 else "big")), kind
    if head[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        return "macos", MACHO_CPUS.get(int.from_bytes(head[4:8], "little")), "macos-program"
    if head[:4] == b"\xca\xfe\xba\xbe" and int.from_bytes(head[4:8], "big") < 30:   # universal binary
        return "macos", None, "macos-program"
    return None, None, None


def file_versions(path, limit=256 << 20):
    """Version strings a program declares: Windows version resources, macOS Info.plist values."""
    found, tail = set(), b""
    with open(path, "rb") as f:
        read = 0
        while read < limit:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            read += len(chunk)
            buf = tail + chunk
            found.update(m.group(1).decode("utf-16-le", "ignore") for m in VERSION_RE.finditer(buf))
            found.update(m.group(1).decode() for m in PLIST_VERSION_RE.finditer(buf))
            tail = buf[-256:]
    return {v.strip(".") for v in found if v.strip(".")}


def dmg_trailer(path):
    with open(path, "rb") as f:
        f.seek(-512, 2)
        return f.read(4) == b"koly"


def identify(path, name=None):
    """What a file is, from its own bytes: kind, OS, architecture, declared versions and SHA-256.
    name: the file's original name (for a download), used only as a hint after the bytes."""
    path = Path(path)
    name = name or path.name
    with open(path, "rb") as f:
        head = f.read(1 << 16)
    info = {"file": name, "sha256": sha256(path), "size": path.stat().st_size, "kind": None, "os": None, "arch": None,
            "versions": [], "how": []}
    o, a, kind = binary_platform(head)
    if kind:
        info.update(os=o, arch=a, kind="installer" if kind == "windows-program" else kind)
        info["how"].append(f"{kind} header" + (f" for {a}" if a else ""))
        info["versions"] = sorted(file_versions(path))
    elif head[:2] == b"PK":
        info.update(kind="zip")
    elif head[:8] == b"!<arch>\n":
        info.update(kind="deb", os="linux")
    elif head[:4] == b"\xed\xab\xee\xdb":
        info.update(kind="rpm", os="linux")
    elif path.stat().st_size > 512 and dmg_trailer(path):
        info.update(kind="dmg", os="macos")
    else:
        try:
            import brotli
            part = brotli.Decompressor().process(head)
            if part[257:262] == b"ustar":
                info.update(kind="distro")
                info["how"].append("Brotli-compressed TAR: a Discord Phoenix .distro")
                inner = identify_distro(path)
                info.update(os=inner["os"], arch=inner["arch"])
                info["versions"] = sorted(inner["versions"])
                if inner["os"]:
                    info["how"].append("OS and architecture from the programs inside it")
        except Exception:
            pass
    if info["kind"] in ("zip", "deb", "rpm", "dmg"):
        info["how"].append(f"{info['kind']} archive")
    o2, a2 = installer_platform(name)
    if not info["os"] and o2:
        info["os"], _ = o2, info["how"].append("OS from the file name")
    if not info["arch"] and a2:
        info["arch"], _ = a2, info["how"].append("architecture from the file name")
    info["versions"] = sorted(set(info["versions"]) | set(PATH_VERSION_RE.findall(name)))
    return info


class _BrotliStream:
    """Read-only file object that decompresses a Brotli file as it is read (for a streaming TAR peek)."""

    def __init__(self, path):
        import brotli
        self.f, self.d, self.buf = open(path, "rb"), brotli.Decompressor(), b""

    def read(self, n=-1):
        while (n < 0 or len(self.buf) < n) and not self.d.is_finished():
            chunk = self.f.read(1 << 16)
            if not chunk:
                break
            self.buf += self.d.process(chunk)
        out, self.buf = (self.buf, b"") if n < 0 else (self.buf[:n], self.buf[n:])
        return out

    def close(self):
        self.f.close()


def identify_distro(path, max_members=5000):
    """OS and architecture of a .distro from the first programs inside it, read as a stream (nothing written)."""
    found = {"os": None, "arch": None, "versions": set()}
    stream = _BrotliStream(path)
    try:
        with tarfile.open(fileobj=stream, mode="r|") as t:
            for n, m in enumerate(t):
                if n >= max_members or (found["os"] and found["arch"]):
                    break
                if not m.isreg():
                    continue
                f = t.extractfile(m)
                o, a, kind = binary_platform(f.read(4096) if f else b"")
                if kind and kind != "appimage":
                    found["os"], found["arch"] = found["os"] or o, found["arch"] or a
                found["versions"] |= set(PATH_VERSION_RE.findall(m.name))
    except (tarfile.TarError, OSError, EOFError, Exception) as e:
        log_event("identify_distro", error=str(e))
    finally:
        stream.close()
    return found


def identify_tree(root):
    """OS, architecture and declared versions of an unpacked build or installer, from the programs in it."""
    os_, arch, versions = None, None, set()
    for f in sorted(Path(root).rglob("*"))[:20000]:
        if not f.is_file() or f.is_symlink():
            continue
        with open(f, "rb") as h:
            head = h.read(4096)
        o, a, kind = binary_platform(head)
        if kind and kind != "appimage":
            os_ = os_ or o
            arch = arch or a
            if f.suffix.lower() == ".exe" or kind == "macos-program":
                versions |= file_versions(f, limit=64 << 20)
        if f.name == "Info.plist":
            versions |= {m.group(1).decode() for m in PLIST_VERSION_RE.finditer(f.read_bytes()[:1 << 20])}
        versions |= set(PATH_VERSION_RE.findall(f.relative_to(root).as_posix()))
    return {"os": os_, "arch": arch, "versions": sorted(versions)}


def rank_candidates(builds, evidence, done):
    """Builds not yet unpacked, most likely baseline first: a version the file declares beats a version in the
    download path, which beats nothing; ties keep discovery order (Sunbird's pins, then history, then Discord)."""
    ev = set(evidence.get("versions") or [])

    def score(b):
        segs = set(urllib.parse.urlparse(str(b.get("url"))).path.split("/"))
        return 2 if b.get("version") in ev else 1 if segs & ev else 0
    rest = [b for b in builds if b["id"] not in done]
    return sorted(rest, key=lambda b: -score(b)), {b["id"]: score(b) for b in rest}


def is_complete(c):
    return c["files"] > 0 and c["same_path"] + len(c["moved"]) == c["files"]


def run_plan(plan, out, rep, keep=False):
    validate_plan(plan)
    work, cache = out / "work", out / "cache"
    shutil.rmtree(work, ignore_errors=True)          # unpacked files are always rebuilt; downloads live in cache/
    work.mkdir(parents=True)
    cache.mkdir(exist_ok=True)
    opts, trees, failed = plan.setdefault("options", {}), {}, set()
    windows = (plan.get("selection") or {}).get("os") == "windows"
    allowed = re.compile((plan.get("discovery") or {}).get("allowed_re") or glob_to_regex(SRC["fallback"]["allowed_url"]).pattern)
    for n in plan.get("notes", []):
        rep.add("WARN", "Discovery", n)

    rep.claim = "px2498"
    check_sunbird_listing(rep, plan)
    rep.claim = "origin"
    chosen = [b for b in plan.get("builds", []) if not b.get("candidate")]
    for b in chosen:
        ok = bool(allowed.match(str(b.get("url") or "")))
        rep.add("PASS" if ok else "WARN", f"Build {b['id']} source",
                f"{b.get('url')} is {'' if ok else 'NOT '}on Discord's package host (as Sunbird's install script requires)")

    say("Cross-checking the published hashes (no large downloads)")
    expected = {}
    for b in plan.get("builds", []):
        if b.get("candidate"):       # checked, and reported, only if the baseline search downloads it
            hashes = {r["sha256"] for r in b.get("references", []) if r.get("sha256")}
            expected[b["id"]] = next(iter(hashes)) if len(hashes) == 1 and HEX64.match(next(iter(hashes))) else None
        else:
            expected[b["id"]] = check_refs(rep, f"Build {b['id']} {b.get('version') or ''}".strip(), b.get("references", []))
    rep.claim = "mirror"
    inst_expected = {i["name"]: check_refs(rep, f"Installer {i['name']}", i.get("references", []))
                     for i in plan.get("installers", []) if not i.get("user_file")}

    rep.claim = "origin"
    s = plan.get("install_script")
    if s and step(plan, f"Comparing the served install script with the reviewed copy in Git ({s.get('view', s['repo'])})"):
        check_install_script(rep, s, plan)

    if not opts.get("download", True):
        return rep.add("SKIP", "Downloads", "metadata-only run (download is off in the plan)")

    def fetch_build(b, why="", optional=False):
        """Download, verify and unpack one Discord build; record its file tree. Returns True when it is usable."""
        rep.claim = "unpack" if optional else "origin"     # a baseline candidate serves the comparison
        bid, size = b["id"], b.get("size")
        if optional:
            expected[bid] = check_refs(rep, f"Build {bid} {b.get('version') or ''}".strip(), b.get("references", []))
        if not step(plan, f"Downloading build {bid} {b.get('version')}{f' ({size >> 20} MiB)' if size else ''}{why} from {b['url']}"):
            rep.add("SKIP", f"Build {bid}", "skipped by you")
            failed.add(bid)
            return False
        try:
            check_disk(cache, size, f"build {bid}")
            path, art = get(b["url"], cache / cache_name(f"build-{bid}", expected.get(bid)), limit=size,
                            expected=expected.get(bid))     # never accept more bytes than the published size
            art["sha256"] = h = sha256(path)
            rep.state["artifacts"][f"build {bid}"] = art
            if art.get("reused_from_cache"):
                rep.add("INFO", f"Build {bid} download", "reused a verified copy from an earlier run")
            got = Path(path).stat().st_size
            bad_size = size and got != size
            if bad_size:
                rep.add("FAIL", f"Build {bid} size", f"{got} != published {size}")
            check_hash(rep, f"Build {bid}", h, expected.get(bid))
            check_sunbird_entry(rep, b, h, got)
            if bad_size or (expected.get(bid) and h != expected[bid]):
                if is_url(b["url"]):
                    Path(path).unlink(missing_ok=True)     # never keep or reuse bytes that failed verification
                rep.add("SKIP", f"Build {bid} unpack", "not unpacked: it is not the published file")
                failed.add(bid)
                return False
            if not step(plan, f"Unpacking build {bid} (Brotli + TAR, safe mode)"):
                failed.add(bid)
                return False
            check_disk(work, 3 * got, f"unpacking build {bid}")
            root = unpack_distro(rep, path, work, f"build-{bid}")
            rep.claim = "cert"
            check_mac_app(rep, root, f"Build {bid}")
            if windows:
                check_signature_sweep(rep, f"Discord build {bid} ({b.get('version')})", root)
            trees[bid] = tree(root)
            if not keep:
                shutil.rmtree(root.parent if root.name == "files" else root, ignore_errors=True)
            return True
        except Abort as e:
            # A baseline candidate that cannot be fetched only narrows the search; a chosen build failing is a FAIL.
            rep.add("WARN" if optional else "FAIL", f"Build {bid}", str(e) + (" (a baseline candidate; the search went on)" if optional else ""))
            failed.add(bid)
            return False

    for b in chosen:
        fetch_build(b)

    for i in plan.get("installers", []):
        name, mine = i["name"], bool(i.get("user_file"))
        label = name if mine else f"Installer {name}"
        rep.claim = "mirror"
        what = "your file" if mine else "installer"
        if not step(plan, f"Reading {what} {name} from {i['url']}"):
            rep.add("SKIP", f"Installer {name}", "skipped by you")
            continue
        try:
            exp = inst_expected.get(name)
            check_disk(cache, 1 << 28, f"installer {name}")
            path, art = get(i["url"], cache / cache_name(f"installer-{name}", exp), expected=exp)
            host = urllib.parse.urlparse(art.get("final_url", "")).hostname
            if host:
                art["tls"] = tls_info(host)
            art["sha256"] = h = sha256(path)
            rep.state["artifacts"][f"installer {name}"] = art
            if mine:
                check_user_file(rep, plan, i, h)
            else:
                check_hash(rep, f"Installer {name}", h, exp)
            same = [b for b in plan.get("builds", []) if expected.get(b["id"]) == h]
            if same:                                     # a .distro that is byte for byte a known build
                rep.claim = "unpack"
                b = same[0]
                rep.add("PASS", f"{label} is build {b['id']}", f"its SHA-256 equals Discord build {b.get('version')} "
                        f"({b['id']}), published by {', '.join(r['source'] for r in b['references'])}")
                rep.state["baseline"][label] = {"build": b["id"], "version": b.get("version"), "how": "identical SHA-256"}
                rep.claim = "px2498"
                check_baseline_listed(rep, label, b)
                continue
            rep.claim = "cert"
            if i.get("kind") != "distro":
                check_signature(rep, f"Installer {name}", path, opts.get("signer_thumbprint"))
            rep.claim = "unpack"
            idir = work / f"installer-{re.sub(r'[^A-Za-z0-9._-]', '_', name)}"
            shutil.rmtree(idir, ignore_errors=True)
            check_disk(work, 4 * Path(path).stat().st_size, f"opening {name}")
            if i.get("kind") == "distro":
                root = unpack_distro(rep, path, work, idir.name)
            else:
                sz = find_7z()
                if not sz:
                    rep.add("SKIP", "Installer contents", "7-Zip not found (install 7z/7zz/7za)")
                    continue
                if not step(plan, f"Opening {name} with 7-Zip"):
                    continue
                fmt = archive_type(sz, path)
                if fmt:
                    art["format"] = fmt
                    rep.add("INFO", f"{label} format", f"7-Zip opens it as a {fmt} archive: the way the files are packed "
                            "inside the installer (see docs/recreate-installer.md)")
                ok, why = extract_7z(sz, path, idir)
                if not ok:
                    rep.add("WARN", "Installer contents", f"7-Zip could not unpack it ({why}); other packaging or an online "
                            "payload is normal and not evidence of tampering")
                    continue
                root = idir
            itree = tree(root)
            evidence = identify_tree(root)
            evidence["installer_versions"] = sorted(file_versions(path)) if i.get("kind") != "distro" else []
            evidence["versions"] = sorted(set(evidence["versions"]) | set(evidence["installer_versions"]))
            # Find the baseline: compare with what is unpacked; while nothing matches completely, fetch the next most
            # likely candidate (Sunbird's history, Discord's channels), up to history_depth extra downloads.
            tried, extra = [], 0
            while True:
                comps = {bid: compare(t, itree) for bid, t in trees.items()}
                if any(is_complete(c) for c in comps.values()):
                    break
                ranked, scores = rank_candidates(plan.get("builds", []), evidence, set(trees) | failed)
                if not ranked or extra >= SRC["history_depth"]:
                    break
                nxt = ranked[0]
                extra += 1
                tried.append({"build": nxt["id"], "version": nxt.get("version"), "evidence_score": scores[nxt["id"]]})
                fetch_build(nxt, f" (baseline search {extra}/{SRC['history_depth']}: no complete match yet)", optional=True)
                rep.claim = "unpack"
            rep.state["baseline"][label] = {"evidence": evidence, "searched": tried}
            if not trees:
                rep.add("SKIP", f"{name} vs builds", "no build could be unpacked to compare with")
                continue
            bid = compare_installer(rep, name, trees, itree)
            b = next(x for x in plan["builds"] if x["id"] == bid)
            c = rep.state["comparisons"][f"{name} vs build {bid}"]
            rep.state["baseline"][label].update(build=bid, version=b.get("version"), complete=is_complete(c))
            rep.claim = "px2498"
            if is_complete(c):
                check_baseline_listed(rep, label, b, evidence)
            else:
                rep.add("WARN", f"{label} baseline", f"none of the {len(trees)} builds checked is fully inside it; the closest is "
                        f"{b.get('version')} ({bid}). Pick more versions (--version) or raise history_depth")
            if windows:
                rep.claim = "cert"
                check_signature_sweep(rep, f"{label} contents", root)
            if not keep:
                shutil.rmtree(idir, ignore_errors=True)
        except Abort as e:
            rep.add("FAIL", f"Installer {name}", str(e))
    rep.claim = None


def check_baseline_listed(rep, name, b, evidence=None):
    """The build an installer carries, and whether Sunbird lists it (the #585 'px2498' check)."""
    listed = [r["source"] for r in b.get("references", []) if is_sunbird_ref(r)]
    ev = ""
    if evidence:
        hits = [v for v in evidence.get("versions", []) if v == b.get("version")]
        ev = f"; the files declare version {hits[0]}" if hits else "; found by comparing file hashes (no declared version matched)"
    rep.add("PASS" if listed else "WARN", f"{name} carries build",
            f"Discord {b.get('version')} ({b['id']}){ev}. " + (f"Sunbird lists it: {listed[0]}" + (f" (+{len(listed) - 1} more)" if len(listed) > 1 else "")
                                                             if listed else "Sunbird does not list this build in its manifest"))


def check_user_file(rep, plan, i, h):
    """A file the person supplied: is it a file Sunbird, the site or Discord published?"""
    pubs = [(b, r) for b in plan.get("builds", []) for r in b.get("references", []) if r.get("sha256") == h]
    pubs += [(None, x) for x in plan.get("published_installers", []) if x.get("sha256") == h]
    if pubs:
        rep.add("PASS", f"{i['name']} SHA-256", f"{h} is published by " + "; ".join(sorted({r['source'] for _, r in pubs})))
    else:
        rep.add("INFO", f"{i['name']} SHA-256", f"{h} is not a hash any source publishes; its contents are compared instead")


def compare_installer(rep, name, trees, itree):
    """Compare an installer with every unpacked build and say which build it carries."""
    best = None
    for bid, t in trees.items():
        c = rep.state["comparisons"][f"{name} vs build {bid}"] = compare(t, itree)
        score = c["matched_bytes"] / max(c["bytes"], 1)
        rep.add("INFO", f"{name} vs build {bid}", f"{c['same_path']}/{c['files']} same path, {len(c['moved'])} moved, "
                f"{len(c['differs'])} differ, {len(c['missing'])} missing, {len(c['installer_only'])} installer-only; "
                f"{score:.1%} of the build's bytes found identical")
        if not best or score > best[1]:
            best = (bid, score, c)
    bid, score, c = best
    complete = c["same_path"] + len(c["moved"]) == c["files"]
    rep.add("PASS" if complete and not c["installer_only"] else "WARN", f"{name} best match",
            f"build {bid}: {score:.1%} of its bytes are in the installer"
            + ("" if complete and not c["installer_only"] else "; open the comparison details below"))
    return bid


# ---------------------------------------------------------------- report
def code(text):
    """Text for a Markdown code span: no backticks or line breaks can escape it."""
    return "`" + clean(text).replace("`", "'").replace("\n", " ") + "`"


def text_md(text):
    """Plain Markdown text from untrusted sources: no HTML, tables or links can be injected."""
    t = clean(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|")
    return re.sub(r"([\[\]*_`])", r"\\\1", t)


def json_block(obj):
    # ` keeps a stray backtick from closing the fence; it is still valid JSON
    return ["```json", json.dumps(obj, indent=2, default=str, ensure_ascii=True).replace("`", "\\u0060"), "```"]


def write_atomic(path, text):
    """Write via a temporary file and rename, so a crash never leaves a half-written report or plan."""
    tmp = Path(f"{path}.tmp")
    tmp.write_text(text, "utf-8")
    os.replace(tmp, path)


def details(summary, body):
    return ["", f"<details><summary>{text_md(summary)}</summary>", "", *body, "", "</details>"]


def claim_verdicts(rep, plan):
    """For each point of the #585 comment: (key, quote, method, verdict, results). Verdict is the worst result."""
    windows = (plan.get("selection") or {}).get("os") == "windows" if isinstance(plan, dict) else False
    rows = []
    for key, quote, method in CLAIMS:
        rs = [r for r in rep.results if r.get("claim") == key]
        if key == "no-exe":
            verdict = "DONE"
        elif any(r["status"] == "FAIL" for r in rs):
            verdict = "FAIL"
        elif any(r["status"] in ("WARN", "STOPPED") for r in rs):
            verdict = "WARN"
        elif any(r["status"] == "PASS" for r in rs):
            verdict = "PASS"
        elif rs:
            verdict = "INFO" if any(r["status"] == "INFO" for r in rs) else "SKIP"
        elif key in ("unpack", "mirror", "cert") and not windows:
            verdict = "N/A"
        else:
            verdict = "NOT CHECKED"
        rows.append((key, quote, method, verdict, rs))
    return rows


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "")))


def doc_link(name):
    """A link to one of this project's docs: absolute on GitHub Actions (the run summary), relative elsewhere."""
    server, repo, sha = (os.environ.get(k, "") for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_SHA"))
    if server.startswith("https://") and re.fullmatch(r"[\w.-]+/[\w.-]+", repo) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        return f"{server}/{repo}/blob/{sha}/docs/{name}"
    return f"docs/{name}"


def glance(rep, plan):
    """The few facts most people want first, in plain words: (label, text) pairs, Markdown allowed in text."""
    if not isinstance(plan, dict):
        return []
    builds = {b.get("id"): b for b in plan.get("builds", []) if isinstance(b, dict)}
    out = []

    def channel_of(b):
        m = re.search(r"/phoenix/([a-z]+)/", str((b or {}).get("url", "")))
        return m.group(1) if m else None

    def newest_note(version, ch):
        # Discord's answer may have been merged into a Sunbird build with the same URL: look for Discord's reference.
        d = next((r for b in builds.values() for r in b.get("references", []) if ch and isinstance(r, dict)
                  and r.get("origin") == "Discord" and f"({ch} channel)" in str(r.get("source"))), None)
        if not d or not d.get("version"):
            return f"Discord's update service gave no answer for this platform{f' on its {ch} channel' if ch else ''}, so this could not be checked."
        if vtuple(d["version"]) > vtuple(version):
            return f"No. Discord's newest {ch} build is **{text_md(d['version'])}**, so a newer official build exists."
        if vtuple(d["version"]) == vtuple(version):
            return f"Yes. It is the newest build Discord offers on its {ch} channel."
        return f"Discord's {ch} channel currently offers **{text_md(d['version'])}** (older by number than {text_md(version)})."

    for i in plan.get("installers", []) if isinstance(plan.get("installers"), list) else []:
        if not isinstance(i, dict):
            continue
        name = i.get("name")
        label = name if i.get("user_file") else f"Installer {name}"
        bl = rep.state.get("baseline", {}).get(label) or {}
        b = builds.get(bl.get("build"))
        art = rep.state.get("artifacts", {}).get(f"installer {name}", {})
        if b and (bl.get("complete") or bl.get("how")):
            out.append((f"What {text_md(name)} contains", f"Discord **{text_md(b.get('version'))}**. Every file of Discord's own "
                        f"build is inside, byte for byte (compared file by file)."))
            out.append(("Is that Discord's newest?", newest_note(b.get("version"), channel_of(b))))
            out.append(("Discord's original", f"{code(b.get('url'))}, on Discord's own download server"))
        elif b:
            out.append((f"What {text_md(name)} contains", f"Not fully identified: closest is Discord {text_md(b.get('version'))}, "
                        "but not every file matched. See the results below."))
        else:
            out.append((f"What {text_md(name)} contains", "Not identified in this run (see the results below)."))
        src = "you supplied it" if i.get("user_file") else "linked by sunbird.tools, hosted on a third-party mirror"
        views = [r.get("view") for r in i.get("references", []) if isinstance(r, dict) and r.get("view")]
        fp = views[0].split(" (history")[0] if views else None
        shown = i.get("link") if i.get("user_file") and isinstance(i.get("link"), str) else i.get("url")
        out.append(("Where it came from", f"{code(shown)} ({src})"
                    + (f". Its fingerprint (SHA-256 hash) is published in [this file]({fp})" if fp and fp.startswith("https://") else "")))
        if art.get("format"):
            out.append(("How it was packaged", f"a setup program with the files packed inside as a {text_md(art['format'])} "
                        f"archive (as 7-Zip reads it). To make an equivalent from Discord's own files, see "
                        f"[Recreating the installer]({doc_link('recreate-installer.md')})."))
    pin = builds.get("pin")
    if pin:
        prev = builds.get("previous")
        carried = [builds.get((rep.state.get("baseline", {}).get(lb) or {}).get("build")) for lb in rep.state.get("baseline", {})]
        older = any(c and vtuple(c.get("version")) < vtuple(pin.get("version")) for c in carried)
        out.append(("Sunbird recommends", f"Discord **{text_md(pin.get('version'))}** for this platform"
                    + (f" (the one before: {text_md(prev.get('version'))})" if prev else "") + ", in `web/discord.json`"
                    + (". That is newer than the build in the installer above." if older else ".")))
        if not plan.get("installers"):
            out.append(("Is that Discord's newest?", newest_note(pin.get("version"), channel_of(pin))))
    return out


def glance_section(rep, plan):
    rows = glance(rep, plan)
    if not rows:
        return []
    md = ["## At a glance", ""] + [f"- **{k}:** {v}" for k, v in rows]
    md += ["", f"New to this? [What the results mean]({doc_link('understanding-results.md')}) explains every term in plain words.", ""]
    return md


def claims_section(rep, plan):
    windows = isinstance(plan, dict) and (plan.get("selection") or {}).get("os") == "windows"
    md = ["## What issue #585 asked, and what this run found", "",
          f"The checks below follow the steps in [this comment on issue #585]({COMMENT_585}). "
          "Each line says what was asked, how it was checked and the result; the evidence is in the table under it "
          "and in the expandable details further down.", ""]
    if not windows:
        md += ["_This run is not for Windows. The mirror's .exe that #585 is about is a Windows installer: run with "
               "`--os windows` (or the Verify workflow with os = windows) for the installer checks. On macOS and Linux, "
               "Sunbird's install script downloads straight from Discord, which this run checks._", ""]
    md += ["| # | The comment says | How it was checked | Result |", "|---|---|---|---|"]
    for n, (key, quote, method, verdict, rs) in enumerate(claim_verdicts(rep, plan), 1):
        md.append(f"| {n} | {text_md(quote)} | {text_md(method)} | **{verdict}** |")
    for n, (key, quote, method, verdict, rs) in enumerate(claim_verdicts(rep, plan), 1):
        if rs:
            md += details(f"{n}. {quote}: {verdict} ({len(rs)} checks)",
                          ["| Status | Check | Detail |", "|---|---|---|"]
                          + [f"| {r['status']} | {text_md(r['check'])} | {text_md(r['detail'])} |" for r in rs])
    md += ["", "_PASS means the evidence agrees. It shows the mirror's installer holds Discord's own files; it does not "
           "make the installer itself signed, and it cannot speak for files that were not compared._"]
    return md


def write_reports(out, rep, plan):
    overall = rep.overall()
    env = {"os": platform.platform(), "python": platform.python_version(), "tool": __version__, "settings": SETTINGS}
    data = {"generated_utc": now(), "overall": overall, "plan": plan, "results": rep.results, **rep.state, "environment": env,
            "issue_585": [{"point": q, "checked_by": m, "verdict": v, "checks": [r["check"] for r in rs]}
                          for _, q, m, v, rs in claim_verdicts(rep, plan)]}
    write_atomic(out / "report.json", json.dumps(data, indent=2, default=str))
    counts = {s: sum(1 for r in rep.results if r["status"] == s) for s in ("PASS", "WARN", "FAIL", "SKIP")}
    sel = plan.get("selection") if isinstance(plan, dict) and isinstance(plan.get("selection"), dict) else {}
    where = " ".join(text_md(sel.get(k)) for k in ("os", "arch") if isinstance(sel.get(k), str))
    md = [f"# Discord files check{f' ({where})' if where else ''}: {overall}", "",
          f"{counts['PASS']} passed, {counts['WARN']} warnings, {counts['FAIL']} failed, {counts['SKIP']} skipped. "
          f"Generated {data['generated_utc']} on {text_md(env['os'])}, phoenix-verify {__version__}.",
          ""]
    md += glance_section(rep, plan)
    md += claims_section(rep, plan)
    md += ["", "## All results", "", "| Status | Check | Detail |", "|---|---|---|"]
    md += [f"| {r['status']} | {text_md(r['check'])} | {text_md(r['detail'])} |" for r in rep.results]

    md += ["", "## Check it yourself", "",
           "Every expected hash came from a public source. Open each link, compare the value with the one here, and hash "
           "any downloaded file yourself:", ""]
    md += [f"- {k}: {code(v)}" for k, v in HASH_CMDS.items()]
    md.append("")
    for b in plan.get("builds", []) if isinstance(plan.get("builds"), list) else []:
        if not isinstance(b, dict):
            continue
        got = rep.state["artifacts"].get(f"build {b.get('id')}", {}).get("sha256")
        md.append(f"- **Build {text_md(b.get('id'))}** (version {text_md(b.get('version'))}), from {code(b.get('url'))}"
                  + (f", hashed here as {code(got)}" if got else ", not downloaded (a candidate the run did not need)" if b.get("candidate") else ""))
        md += [f"  - {text_md(r.get('source'))} says {code(r.get('sha256') or 'no hash')}. Check: {code(r.get('view', ''))}"
               for r in b.get("references", []) if isinstance(r, dict)]
    for i in plan.get("installers", []) if isinstance(plan.get("installers"), list) else []:
        if not isinstance(i, dict):
            continue
        got = rep.state["artifacts"].get(f"installer {i.get('name')}", {}).get("sha256")
        src = i.get("link") if isinstance(i.get("link"), str) else i.get("url")
        md.append(f"- **Installer {text_md(i.get('name'))}**, from {code(src)}" + (f", hashed here as {code(got)}" if got else ""))
        md += [f"  - {text_md(r.get('source'))} says {code(r.get('sha256') or 'no hash')}. Check: {code(r.get('view', ''))}"
               for r in i.get("references", []) if isinstance(r, dict)]
    s = plan.get("install_script")
    if isinstance(s, dict):
        diff_cmd = "curl -fsSL " + str(s.get("served")) + " | diff - install-discord.sh"
        md.append(f"- **Install script** {code(s.get('served'))}: compare with {code(s.get('view'))} ({code(diff_cmd)})")
    md.append(f"- What each result does and does not prove: {doc_link('understanding-results.md')}. "
              f"Fixing problems: {doc_link('troubleshooting.md')}")

    for name, c in rep.state["comparisons"].items():
        body = [f"{c['same_path']}/{c['files']} files identical at the same path; {c['matched_bytes']}/{c['bytes']} bytes identical."]
        for label in ("moved", "differs", "missing", "installer_only"):
            if c[label]:
                body += ["", f"**{label}** ({len(c[label])}, first 500):", ""] + [f"- {code(p)}" for p in c[label][:500]]
        md += details(f"File comparison: {name}", body)
    for name, bl in rep.state["baseline"].items():
        md += details(f"How the baseline was chosen: {name}", [
            "The versions the files declare, and the candidates downloaded in order (score 2: a declared version matches; "
            "1: the download path holds one; 0: neither). The search stops at the first build that is fully inside.", ""]
            + json_block(bl))
    if isinstance(plan.get("discovery"), dict):
        md += details("Where each source was found this run", json_block(plan["discovery"]))
    if isinstance(plan.get("history"), dict):
        md += details("Builds Sunbird has listed for this platform (history of its manifest)", json_block(plan["history"]))
    if plan.get("installer_history"):
        md += details("Installers sunbird.tools linked before", json_block(plan["installer_history"]))
    for name, sig in rep.state["signatures"].items():
        md += details(f"Signature details: {name}", json_block(sig))
    for name, art in rep.state["artifacts"].items():
        md += details(f"Download details (headers, TLS): {name}", json_block(art))
    md += details("The plan that was run (edit it and rerun with --plan)", json_block(plan))
    md += details("Environment and settings", json_block(env))
    md += ["", "_Static checks only: nothing downloaded was run. A PASS is evidence, not a guarantee of safety._"]
    write_atomic(out / "report.md", "\n".join(md))
    return overall


# ---------------------------------------------------------------- health check
def doctor(out):
    """Check tools, disk and every external source; say what to fix. Exit 0 if a full run can work."""
    rows, critical = [], False

    def row(status, what, detail, fix=""):
        rows.append((status, what, detail, fix))

    v = sys.version_info
    row("OK" if v >= (3, 11) else "WARN" if v >= (3, 9) else "FAIL", "Python", platform.python_version(),
        "" if v >= (3, 11) else "install Python 3.11 or newer (older versions are end-of-life and untested)")
    critical |= v < (3, 9)
    try:
        import brotli  # noqa: F401
        row("OK", "brotli", "Python module")
    except ImportError:
        ok = bool(shutil.which("brotli"))
        row("OK" if ok else "FAIL", "brotli", "command line tool" if ok else "missing", "" if ok else "pip install -r requirements.txt")
        critical |= not ok
    sz = find_7z()
    row("OK" if sz else "WARN", "7-Zip", sz or "missing (needed only to open a Windows installer)",
        "" if sz else "winget install 7zip.7zip / brew install sevenzip / apt install p7zip-full")
    if os.name == "nt":
        ps = shutil.which("powershell") or shutil.which("pwsh")
        row("OK" if ps else "WARN", "Authenticode (PowerShell)", ps or "missing")
    else:
        ossl = shutil.which("osslsigncode")
        row("OK" if ossl else "WARN", "Authenticode (osslsigncode)", ossl or "missing (signatures will be SKIP)",
            "" if ossl else "brew install osslsigncode / apt install osslsigncode")
        row("OK" if shutil.which("openssl") else "WARN", "openssl (thumbprints)", shutil.which("openssl") or "missing")
    if platform.system() == "Darwin":
        row("OK" if shutil.which("codesign") else "WARN", "codesign", shutil.which("codesign") or "missing")
    free = shutil.disk_usage(out).free
    row("OK" if free > 3 << 30 else "WARN", "Free disk", f"{free >> 20} MiB in {out}", "" if free > 3 << 30 else
        "a full run needs about 3 GiB; use --out on a bigger disk or --no-download")
    try:
        RunLock(out).acquire().release()
        row("OK", "Run lock", "free")
    except Abort as e:
        row("WARN", "Run lock", str(e), "wait for the other run, or use another --out")
    parts = list((out / "cache").glob("*.part")) if (out / "cache").is_dir() else []
    row("INFO", "Resumable downloads", f"{len(parts)} partial download(s) in {out / 'cache'}" if parts else "none")
    old = SETTINGS["retries"]
    SETTINGS["retries"] = 2
    notes = []
    try:
        d = discover({}, notes.append, log=lambda m: None)
        spec = d["script"]
        row("OK", "Discovery", f"latest Sunbird release {d['release']}; pins in {d['manifest_path']}; installer list in "
            f"{d['site_list_path']}; install script {d['install_script']['served']}")
        checks = [("Sunbird's served manifest", spec["manifests"]["stable"]), ("served install script", d["install_script"]["served"]),
                  ("Discord update service", spec["discord_api"].format(channel=spec["discord_channels"][0],
                                                                        platform=api_platform("windows", spec), arch=api_arch("x86_64", spec)))]
        for label, url in checks:
            try:
                fetch_text(url)
                row("OK", f"Source: {label}", url)
            except Abort as e:
                row("WARN", f"Source: {label}", clean(e)[:160], "check your network/proxy; if it persists, the source may "
                    "have moved: see docs/troubleshooting.md")
        for n in notes:
            row("WARN", "Discovery", clean(n)[:200], "see 'Sources moved' in docs/troubleshooting.md")
    except Abort as e:
        row("WARN", "Discovery", clean(e)[:200], "check your network/proxy, or set the sources in a file (sources.example.json)")
    finally:
        SETTINGS["retries"] = old
    for status, what, detail, fix in rows:
        print(f"  [{status:4}] {what}: {detail}" + (f"\n         fix: {fix}" if fix else ""))
    log_event("doctor", rows=rows)
    print("\nDoctor: " + ("cannot run, fix the FAIL lines" if critical else "ready (WARN lines limit some checks)"))
    return 1 if critical else 0


# ---------------------------------------------------------------- guided mode
def ask(q, choices, default):
    shown = "/".join(f"[{c}]" if c == default else c for c in choices)
    while True:
        a = input(f"  {q} ({shown}): ").strip().lower() or default
        if a in choices:
            return a
        print(f"    please answer one of: {', '.join(choices)}")


def detect():
    m = platform.machine().lower()
    osn = {"Windows": "windows", "Darwin": "macos"}.get(platform.system(), "linux")
    return osn, "aarch64" if m in ("arm64", "aarch64") else "x86_64"


def parse_versions(raw):
    vs = list(dict.fromkeys(v.strip() for v in (raw or "").split(",") if v.strip()))
    bad = [v for v in vs if not re.match(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,39}$", v)]
    if bad:
        raise Abort(f"not a version: {bad}")
    return vs


def fetch_input(src, out, n):
    """A file the person gave: a local path, or an https link downloaded into the cache."""
    if not is_url(src):
        if not Path(src).is_file():
            raise Abort(f"No such file: {src}")
        return Path(src)
    cache = out / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    say(f"Downloading your file {n or ''} from {src}".replace("  ", " "))
    return Path(get(src, cache / f"input-{n}-{hashlib.sha256(src.encode()).hexdigest()[:12]}.download")[0])


def identify_inputs(sel, out, interactive=False):
    """Work out the OS and architecture from the person's files; ask only when the files cannot tell."""
    for n, f in enumerate(sel.get("files") or [], 1):
        local = fetch_input(f["src"], out, n)
        original = urllib.parse.urlparse(f["src"]).path.rsplit("/", 1)[-1] if is_url(f["src"]) else None
        if is_url(f["src"]):
            f["link"] = f["src"]                 # shown in the report; the run reads the downloaded copy
        f["src"], f["identity"] = str(local), identify(local, original)
        idt = f["identity"]
        say(f"Your file {n}: {idt['file']} looks like a {idt['kind'] or 'file of unknown type'}"
            f" for {idt['os'] or '?'} {idt['arch'] or '?'}" + (f", version {', '.join(idt['versions'])}" if idt["versions"] else "")
            + (f" ({'; '.join(idt['how'])})" if idt["how"] else ""))
        sel["versions"] = list(dict.fromkeys((sel.get("versions") or []) + idt["versions"]))
    for field, choices, label in (("os", OSES, "Operating system"), ("arch", ARCHES, "Architecture")):
        seen = sorted({f["identity"][field] for f in sel.get("files") or [] if f["identity"].get(field) in choices})
        if sel.get(field):
            if seen and seen != [sel[field]]:
                print(f"  note: you chose {sel[field]}, but your file(s) look like {', '.join(seen)}; using your choice")
            continue
        if len(seen) == 1:
            sel[field] = seen[0]
        elif len(seen) > 1:
            raise Abort(f"Your files are for different {label.lower()}s ({', '.join(seen)}): check one {label.lower()} per run")
        elif interactive and sel.get("files"):
            sel[field] = ask(f"{label} of your file (it could not be told from the file)", list(choices),
                             detect()[0 if field == "os" else 1])
        elif sel.get("files"):
            raise Abort(f"Could not tell the {label.lower()} of your file; give --{field}")
        else:
            sel[field] = detect()[0 if field == "os" else 1]
    return sel


def parse_builds(raw):
    builds = [b.strip().lower() for b in raw.split(",") if b.strip()]
    builds = list(dict.fromkeys("discord" if b.startswith("discord-") else b for b in builds))   # de-duplicated, in order
    bad = [b for b in builds if b not in BUILD_CHOICES]
    if bad:
        raise Abort(f"unknown build(s) {bad}; choose from {', '.join(BUILD_CHOICES)}")
    if not builds:
        raise Abort("choose at least one build")
    return builds


def wizard():
    osn, arch = detect()
    print("phoenix-verify guided mode. Press Enter to accept the [default]. Ctrl+C stops at any time.\n")
    own = input("  Verify a file you downloaded yourself? Its path or link (Enter to skip): ").strip()
    sel = {"files": [{"src": own}] if own else []}
    if not own:      # with a file, its OS and architecture are read from the file itself
        sel.update(os=ask("Operating system", list(OSES), osn), arch=ask("Architecture", list(ARCHES), arch))
    sel["channel"] = ask("Sunbird channel", ["stable", "prerelease"], "stable")
    print("  Builds: pin = what Sunbird recommends now, previous = the one before it, history = every older build\n"
          "          Sunbird listed, discord = the newest build Discord itself offers on each channel.")
    while True:
        try:
            sel["builds"] = parse_builds(input(f"  Builds, comma separated ({', '.join(BUILD_CHOICES)}) [pin,previous]: ")
                                         or "pin,previous")
            break
        except Abort as e:
            print(f"    {e}")
    while True:
        try:
            sel["versions"] = parse_versions(input("  Particular Discord versions too? comma separated (Enter for none): "))
            break
        except Abort as e:
            print(f"    {e}")
    sel["installer"] = ask("Also check the installer sunbird.tools links (Windows) or its install script (macOS/Linux)",
                           ["y", "n"], "n" if own else "y") == "y"
    sel["download"] = ask("Download and unpack builds (hundreds of MB each)? n = only cross-check published hashes",
                          ["y", "n"], "y") == "y"
    sel["confirm_each_step"] = ask("Pause before each step so you can skip or stop", ["y", "n"], "n") == "y"
    return sel


def show_plan(plan):
    say("Plan (every file, where it comes from, and the hash each source publishes)")
    for b in plan.get("builds", []):
        print(clean(f"  build {b['id']} {b.get('version')}: {b['url']}"))
        for r in b.get("references", []):
            print(clean(f"      {r.get('sha256') or '-':64}  {r['source']}"))
    for i in plan.get("installers", []):
        print(clean(f"  installer {i['name']}: {i['url']}"))
        for r in i.get("references", []):
            print(clean(f"      {r.get('sha256') or '-':64}  {r['source']}"))
    if plan.get("install_script"):
        print(clean(f"  install script: {plan['install_script']['served']}"))
    print(clean(f"  options: {json.dumps(plan.get('options', {}))}"))


def load_plan(path):
    try:
        plan = json.loads(Path(path).read_text("utf-8"))
    except OSError as e:
        raise Abort(f"Could not read the plan {path}: {e}")
    except ValueError as e:
        raise Abort(f"The plan {path} is not valid JSON: {e}")
    return validate_plan(plan)


def edit_loop(path):
    while True:
        a = ask(f"Plan saved to {path}. [r]un it, [e]dit it first, or [q]uit", ["r", "e", "q"], "r")
        if a == "q":
            raise Stop()
        if a == "e":
            editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or ("notepad" if os.name == "nt" else None)
            if editor:
                subprocess.run([*editor.split(), str(path)])   # interactive: no timeout, the person closes it
            else:
                input(f"  Edit {path} in any text editor, save it, then press Enter: ")
        try:
            plan = load_plan(path)
        except Abort as e:
            print(f"    {e}\n    Edit it again or quit.")
            continue
        if a == "r":
            return plan
        show_plan(plan)


def main(argv=None):
    global LOG
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--os", choices=OSES, help="skip guided mode and check this OS")
    p.add_argument("--arch", choices=ARCHES, help="default: this machine's")
    p.add_argument("--channel", choices=("stable", "prerelease"), default="stable", help="Sunbird channel (default: stable)")
    p.add_argument("--builds", default="pin,previous", help="comma list of: pin (Sunbird's current), previous, history "
                   "(every older build Sunbird listed), discord (Discord's newest per channel). Default: pin,previous")
    p.add_argument("--versions", help="also check these Discord versions, comma separated (e.g. 0.1.0.2498); "
                   "any version Sunbird or Discord lists can be named")
    p.add_argument("--file", action="append", default=[], metavar="PATH_OR_URL",
                   help="verify a file you downloaded yourself (installer, .distro, AppImage, zip...), or an https link to "
                        "one; repeatable. Its OS, architecture and version are worked out from the file")
    p.add_argument("--identify", metavar="PATH_OR_URL", help="only say what a file is (JSON), then exit")
    p.add_argument("--installer-history", action="store_true", help="also verify older installers the site has linked")
    p.add_argument("--sources", help="JSON file overriding where Sunbird's files are (see sources.example.json)")
    p.add_argument("--no-installer", action="store_true", help="skip the Windows installer / install script")
    p.add_argument("--no-download", action="store_true", help="only cross-check published hashes")
    p.add_argument("--signer-thumbprint", help="pin the expected Authenticode signer (SHA-1 thumbprint)")
    p.add_argument("--plan", help="run this plan file instead of discovering one")
    p.add_argument("--save-plan", help="write the discovered plan here and stop (edit it, then use --plan)")
    p.add_argument("--confirm", action="store_true", help="pause before each step")
    p.add_argument("--out", default="phoenix-verify-out", help="output directory (default: %(default)s)")
    p.add_argument("--keep", action="store_true", help="keep downloads and unpacked files after a successful run")
    p.add_argument("--doctor", action="store_true", help="check tools, disk and sources, then exit")
    p.add_argument("--version", action="version", version=__version__)
    a = p.parse_args(argv)
    out = Path(a.out).resolve()
    global SRC
    try:
        out.mkdir(parents=True, exist_ok=True)
        SETTINGS.update(load_settings())
        SRC = load_sources(a.sources)
    except (OSError, Abort) as e:
        print(f"phoenix-verify: {e}", file=sys.stderr)
        return 2
    if a.doctor:
        return doctor(out)
    if a.identify:
        try:
            import contextlib
            with contextlib.redirect_stdout(sys.stderr):      # progress to stderr: stdout is only the JSON answer
                info = identify(fetch_input(a.identify, out, 0),
                                urllib.parse.urlparse(a.identify).path.rsplit("/", 1)[-1] if is_url(a.identify) else None)
            print(json.dumps(info, indent=2))
            return 0
        except (Abort, OSError) as e:
            print(f"phoenix-verify: {e}", file=sys.stderr)
            return 2
    if not (a.plan or a.os or a.file) and not sys.stdin.isatty():
        p.error("give --os, --file or --plan, or run in a terminal for guided mode")
    try:
        lock = RunLock(out).acquire()
    except Abort as e:
        print(f"phoenix-verify: {e}", file=sys.stderr)
        return 2
    rep, code, plan = Report(), 0, {"builds": [], "installers": [], "options": {}}
    LOG = open(out / "run.log.jsonl", "a", encoding="utf-8")
    log_event("start", version=__version__, argv=sys.argv[1:] if argv is None else argv, settings=SETTINGS)
    try:
        if a.plan:
            plan = load_plan(a.plan)
            if a.confirm:
                plan.setdefault("options", {})["confirm_each_step"] = True
            show_plan(plan)
        else:
            guided = not (a.os or a.file)
            sel = wizard() if guided else {
                "os": a.os, "arch": a.arch, "channel": a.channel, "builds": parse_builds(a.builds),
                "versions": parse_versions(a.versions), "files": [{"src": f} for f in a.file],
                "installer": not a.no_installer and not a.file, "installer_history": a.installer_history,
                "download": not a.no_download, "confirm_each_step": a.confirm}
            sel["signer_thumbprint"] = a.signer_thumbprint
            identify_inputs(sel, out, interactive=sys.stdin.isatty())
            say("Finding the current files and the hashes their publishers list")
            plan = validate_plan(resolve(sel))
            path = Path(a.save_plan or out / "plan.json")
            write_atomic(path, json.dumps(plan, indent=2))
            show_plan(plan)
            if a.save_plan:
                print(f"\nPlan written to {path}. Edit it if you like, then run: python phoenix_verify.py --plan {path}")
                return 0
            if guided:
                plan = edit_loop(path)
        run_plan(plan, out, rep, keep=a.keep)
    except (Stop, KeyboardInterrupt):
        rep.add("STOPPED", "Run", f"stopped by you. Partial downloads stay in {out / 'cache'} and resume next time; "
                f"edit {out / 'plan.json'} if needed and rerun with --plan")
        code = 130
    except Abort as e:
        rep.add("FAIL", "Aborted", str(e))
        code = 2
    except Exception as e:  # keep a report even on unexpected errors
        rep.add("FAIL", "Unexpected error", f"{e!r} (please report it with run.log.jsonl)")
        code = 2
    finally:
        overall = None if a.save_plan and not code else write_reports(out, rep, plan)
        if not a.keep:
            shutil.rmtree(out / "work", ignore_errors=True)
            if code == 0 and overall in ("PASS", "WARN"):
                shutil.rmtree(out / "cache", ignore_errors=True)   # finished cleanly: nothing to resume
        log_event("end", code=code)
        LOG.close()
        LOG = None
        lock.release()
    rows = glance(rep, plan) if overall else []
    if rows:
        print("\nAt a glance:")
        for k, v in rows:
            print(f"  {k}: " + re.sub(r"\[([^]]+)\]\(([^)]+)\)", r"\1: \2", v).replace("**", "").replace("`", ""))
    print(f"\nOverall: {overall}. Report: {out / 'report.md'} (log: {out / 'run.log.jsonl'})")
    return code or (1 if overall == "FAIL" else 0)


if __name__ == "__main__":
    sys.exit(main())
