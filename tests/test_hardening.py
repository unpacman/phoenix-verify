"""Failure injection, recovery, idempotency, concurrency, configuration and abuse tests (offline)."""
import builtins, json, os, re, subprocess, sys, threading, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_phoenix_verify import DISCORD_API, GHAPI, NEW, OLD, RAWGH, SEVENZ, Base, FakeWorld, brotli, pv  # noqa: E402

needs_tools = unittest.skipUnless(brotli and SEVENZ, "needs brotli and 7-Zip")


class Harness(Base):
    def cli(self, *args, out="out"):
        out = self.tmp / out
        code = pv.main([*args, "--out", str(out)])
        rep = json.loads((out / "report.json").read_text("utf-8")) if (out / "report.json").exists() else None
        return code, rep, out

    @staticmethod
    def statuses(rep, check):
        return [r["status"] for r in rep["results"] if check in r["check"]]


# ------------------------------------------------------------------ network failures and recovery
@needs_tools
class NetworkRecovery(Harness):
    def test_transient_errors_are_retried_with_backoff(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        pin = w.url_for("2.0.100825/full")
        w.faults[pin] = [503, "timeout"]
        code, rep, out = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer")
        self.assertEqual(code, 0)
        self.assertEqual(self.statuses(rep, "Build pin SHA-256"), ["PASS"])
        self.assertEqual(len(self.sleeps), 2)
        self.assertTrue(all(0 < s <= 30 for s in self.sleeps))
        log = [json.loads(x) for x in (out / "run.log.jsonl").read_text().splitlines()]
        self.assertEqual(sum(1 for e in log if e["event"] == "retry"), 2)

    def test_retry_after_is_honoured_and_capped(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        w.faults[w.url_for("2.0.100825/full")] = [429]
        self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer")
        self.assertEqual(self.sleeps, [7])

    def test_permanent_errors_are_not_retried(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        pin = w.url_for("2.0.100825/full")
        w.faults[pin] = [404]
        code, rep, _ = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer")
        self.assertEqual(code, 1)
        self.assertEqual(self.sleeps, [])
        self.assertIn("HTTP 404", [r for r in rep["results"] if r["check"] == "Build pin"][0]["detail"])

    def test_retries_are_bounded(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        w.faults[w.url_for("2.0.100825/full")] = [503] * 20
        with mock.patch.dict(os.environ, {"PHOENIX_VERIFY_RETRIES": "3"}):
            code, rep, _ = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer")
        self.assertEqual(code, 1)
        self.assertEqual(len(self.sleeps), 2)                       # 3 attempts, 2 waits, then a clear failure
        self.assertIn("after 3 attempts", [r for r in rep["results"] if r["check"] == "Build pin"][0]["detail"])

    def test_truncated_download_resumes_with_range(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        pin = w.url_for("2.0.100825/full")
        w.faults[pin] = ["truncate"]
        code, rep, _ = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer")
        self.assertEqual(code, 0)
        ranges = [r for u, r in w.requests if u == pin]
        self.assertIsNone(ranges[0])
        self.assertTrue(ranges[1].startswith("bytes="))
        self.assertEqual(self.statuses(rep, "Build pin SHA-256"), ["PASS"])

    def test_interrupted_run_resumes_and_then_cleans_up(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        pin = w.url_for("2.0.100825/full")
        w.faults[pin] = ["truncate", "interrupt"]          # half the file arrives, then Ctrl+C
        code, rep, out = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer")
        self.assertEqual((code, rep["overall"]), (130, "STOPPED"))
        parts = list((out / "cache").glob("*.part"))
        self.assertEqual(len(parts), 1)
        pv.RunLock(out).acquire().release()                # the lock is released even when stopped
        code, rep, out = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer")
        self.assertEqual(code, 0)
        last_pin = [rng for u, rng in w.requests if u == pin][-1]
        self.assertTrue(last_pin.startswith("bytes="))     # resumed, not restarted
        self.assertFalse((out / "cache").exists())         # finished cleanly: cache removed

    def test_verified_download_is_reused_not_refetched(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer", "--keep")
        before = len(w.requests)
        code, rep, _ = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer", "--keep")
        self.assertEqual(code, 0)
        self.assertNotIn(w.url_for("2.0.100825/full"), [u for u, _ in w.requests[before:]])
        self.assertEqual(self.statuses(rep, "Build pin download"), ["INFO"])

    def test_bad_bytes_are_never_kept_or_reused(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        good = w.data[w.url_for("2.0.100825/full")]
        w.data[w.url_for("2.0.100825/full")] = b"tampered"
        code, rep, out = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer", "--keep")
        self.assertEqual(code, 1)
        self.assertEqual(self.statuses(rep, "Build pin unpack"), ["SKIP"])
        pin_sha = rep["plan"]["builds"][0]["references"][0]["sha256"]
        self.assertEqual([p for p in (out / "cache").iterdir() if pin_sha in p.name or p.suffix == ".part"], [])
        w.data[w.url_for("2.0.100825/full")] = good
        self.assertEqual(self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer")[0], 0)

    def test_idempotent_reruns_give_the_same_results(self):
        FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=OLD).patch(self)
        with mock.patch.object(pv, "signature", return_value=None):
            runs = [self.cli("--os", "windows", "--arch", "x86_64")[1] for _ in range(2)]
        strip = lambda rep: [(r["status"], r["check"]) for r in rep["results"]]
        self.assertEqual(strip(runs[0]), strip(runs[1]))

    def test_malformed_server_answers_do_not_crash(self):
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=OLD).patch(self)
        w.data["https://assets.sunbird.tools/discord.json"] = b"<html>not json</html>"
        w.data[f"{RAWGH}/sunbird-tools/sunbird/main/web/discord.json"] = json.dumps({"distros": ["not", "a", "dict"]}).encode()
        w.data[f"{GHAPI}/sunbird-tools/sunbird/releases/latest"] = b'{"tag_name": "../../evil"}'
        w.data[f"{GHAPI}/sunbird-tools/sunbird/commits?sha=main&path=web/discord.json&per_page=100&page=1"] = b'{"not": "a list"}'
        w.data[f"{RAWGH}/sunbird-tools/sunbird/main/scripts/install-discord.sh"] = b"#!/bin/sh\necho nothing useful\n"
        for ch in ("stable", "ptb", "canary", "development"):
            w.data[DISCORD_API.format(c=ch, p="win", a="x64")] = json.dumps(
                {"full": {"url": 5, "package_sha256": ["x"], "host_version": "bad"}}).encode()
        w.data[f"{RAWGH}/sunbird-tools/site/main/src/lib/discord.ts"] = b"\xff\xfe binary"
        code, rep, _ = self.cli("--os", "windows", "--arch", "x86_64", "--builds", "pin,discord", "--no-download")
        self.assertEqual(code, 0)
        notes = " ".join(rep["plan"]["notes"])
        for words in ("not valid JSON", "no usable HTTPS URL", "not UTF-8", "no usable tag", "configured fallback"):
            self.assertIn(words, notes)
        self.assertIn("discord_api", json.dumps(rep["plan"]["discovery"]))

    def test_same_build_under_two_names_is_checked_once(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        for url in [u for u in w.data if u.endswith("discord.json") and json.loads(w.data[u]).get("distros", {}).get(
                "linux-x86_64", {}).get("previous")]:
            m = json.loads(w.data[url])
            m["distros"]["linux-x86_64"]["previous"] = {k: v for k, v in m["distros"]["linux-x86_64"].items() if k != "previous"}
            w.data[url] = json.dumps(m).encode()
        code, rep, _ = self.cli("--os", "linux", "--arch", "x86_64", "--no-installer")
        self.assertEqual(code, 0)
        self.assertEqual([b["id"] for b in rep["plan"]["builds"] if not b["candidate"]], ["pin"])
        self.assertTrue(any("same file as build pin" in n for n in rep["plan"]["notes"]))
        self.assertEqual(sum(1 for u, _ in w.requests if u == w.url_for("2.0.100825/full")), 1)

    def test_size_limit_stops_runaway_downloads(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        w.data[w.url_for("2.0.100825/full")] = b"x" * 5000     # far more than the published size
        code, rep, _ = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer")
        self.assertEqual(code, 1)
        self.assertIn("exceeds", [r for r in rep["results"] if r["check"] == "Build pin"][0]["detail"])

    def test_low_disk_space_refuses_before_downloading(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        Usage = type("Usage", (), {"free": 1})
        with mock.patch.object(pv.shutil, "disk_usage", return_value=Usage()):
            code, rep, _ = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--no-installer")
        self.assertEqual(code, 1)
        self.assertIn("Not enough free disk space", [r for r in rep["results"] if r["check"] == "Build pin"][0]["detail"])
        self.assertNotIn(w.url_for("2.0.100825/full"), [u for u, _ in w.requests])


# ------------------------------------------------------------------ concurrency and locking
class Locking(Harness):
    def test_only_one_of_many_concurrent_runs_gets_the_lock(self):
        out, results = self.tmp / "o", []
        out.mkdir()
        barrier = threading.Barrier(8)

        def worker():
            barrier.wait()
            try:
                results.append(pv.RunLock(out).acquire())
            except pv.Abort:
                results.append(None)
        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        held = [r for r in results if r]
        self.assertEqual(len(held), 1)
        held[0].release()

    def test_held_lock_blocks_a_second_run_and_is_freed_after(self):
        out = self.tmp / "o"
        out.mkdir()
        lock = pv.RunLock(out).acquire()
        self.assertEqual(pv.main(["--os", "linux", "--out", str(out)]), 2)       # refused while held
        lock.release()
        pv.RunLock(out).acquire().release()                                      # free again

    def test_lock_of_a_killed_process_is_released_by_the_os(self):
        out = self.tmp / "o"
        out.mkdir()
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import phoenix_verify as pv; from pathlib import Path; "
                "lock = pv.RunLock(Path(sys.argv[2])).acquire(); print('held', flush=True); time.sleep(60)")
        child = subprocess.Popen([sys.executable, "-c", code, str(Path(pv.__file__).parent), str(out)],
                                 stdout=subprocess.PIPE, text=True)
        self.assertEqual(child.stdout.readline().strip(), "held")
        with self.assertRaises(pv.Abort):
            pv.RunLock(out).acquire()
        child.kill()
        child.wait()
        child.stdout.close()
        pv.RunLock(out).acquire().release()


# ------------------------------------------------------------------ configuration and plan validation
class Configuration(Harness):
    def test_bad_environment_settings_are_rejected(self):
        for name, value in (("PHOENIX_VERIFY_TIMEOUT", "0"), ("PHOENIX_VERIFY_RETRIES", "abc"), ("PHOENIX_VERIFY_TOOL_TIMEOUT", "-5")):
            with mock.patch.dict(os.environ, {name: value}):
                self.assertEqual(pv.main(["--os", "linux", "--out", str(self.tmp / "o")]), 2, name)
        with mock.patch.dict(os.environ, {"PHOENIX_VERIFY_TIMEOUT": "30", "PHOENIX_VERIFY_RETRIES": "2"}):
            self.assertEqual(pv.load_settings()["timeout"], 30)

    def test_invalid_plans_are_refused_before_any_network_use(self):
        good = {"builds": [{"id": "pin", "url": "https://h/x", "size": 5, "references": [{"source": "s", "sha256": "a" * 64}]}],
                "installers": [], "options": {"download": True}}
        bad = {
            "http URL": {**good, "builds": [{**good["builds"][0], "url": "http://h/x"}]},
            "bad hash": {**good, "builds": [{**good["builds"][0], "references": [{"source": "s", "sha256": "zz"}]}]},
            "duplicate id": {**good, "builds": good["builds"] * 2},
            "bad id": {**good, "builds": [{**good["builds"][0], "id": "../x"}]},
            "negative size": {**good, "builds": [{**good["builds"][0], "size": -1}]},
            "unknown option": {**good, "options": {"run_installer": True}},
            "wrong type": {**good, "options": {"download": "yes"}},
            "bad thumbprint": {**good, "options": {"signer_thumbprint": "xyz"}},
            "not a list": {**good, "builds": {}},
            "control chars": {**good, "installers": [{"name": "a\x1b[31m", "url": "https://h/i", "references": []}]},
        }
        pv.validate_plan(json.loads(json.dumps(good)))
        for why, plan in bad.items():
            with self.subTest(why), self.assertRaises(pv.Abort):
                pv.validate_plan(plan)
        p = self.tmp / "plan.json"
        p.write_text(json.dumps(bad["http URL"]))
        with mock.patch.object(pv, "_urlopen", side_effect=AssertionError("network used")):
            code, rep, _ = self.cli("--plan", str(p))
        self.assertEqual((code, rep["overall"]), (2, "FAIL"))
        p.write_text("{ not json")
        self.assertEqual(self.cli("--plan", str(p))[0], 2)

    def test_build_selection(self):
        self.assertEqual(pv.parse_builds("pin,PIN, previous,pin"), ["pin", "previous"])
        for raw in ("", " , ", "pin;rm -rf /", "latest"):
            with self.assertRaises(pv.Abort):
                pv.parse_builds(raw)

    def test_doctor_reports_and_never_crashes(self):
        with mock.patch.object(pv, "_urlopen", side_effect=pv.urllib.error.URLError("offline")), \
                mock.patch.object(pv, "SLEEP", lambda s: None):
            code = pv.doctor(self.tmp)
        self.assertEqual(code, 0 if brotli else 1)

    def test_windows_powershell_does_not_inherit_pwsh_module_path(self):
        with mock.patch.dict(os.environ, {"PSModulePath": r"C:\pwsh\Modules", "KEEP": "1"}):
            env = pv.powershell_env(SIGFILE="x")
        self.assertNotIn("PSModulePath", env)
        self.assertEqual((env["KEEP"], env["SIGFILE"]), ("1", "x"))

    def test_external_tool_hang_and_absence_are_contained(self):
        r = pv.run_tool([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1)
        self.assertEqual(r.returncode, -1)
        self.assertIn("timed out", r.stderr)
        r = pv.run_tool([str(self.tmp / "no-such-tool")])
        self.assertEqual(r.returncode, -1)

    @unittest.skipUnless(SEVENZ, "needs 7-Zip")
    def test_unopenable_installer_reports_why(self):
        junk = self.tmp / "junk.exe"
        junk.write_bytes(os.urandom(4096))
        ok, why = pv.extract_7z(SEVENZ, junk, self.tmp / "x")
        self.assertFalse(ok)
        self.assertTrue(why)


# ------------------------------------------------------------------ abuse: hostile content in reports
@needs_tools
class HostileContent(Harness):
    def test_file_names_cannot_inject_into_reports_or_terminal(self):
        evil = {"Discord.exe": b"MZ old build", "`</details><img src=https://x.example/t.png>|[x](javascript:alert(1)).dll": b"?",
                "esc\x1b[2Jname.txt": b"!"}
        if os.name == "nt":     # Windows cannot store < > | : or control characters in file names; keep what it can
            evil = {"Discord.exe": b"MZ old build", "`[x](https x.example) ![i](https x.example) & #.dll": b"?"}
        FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files={**OLD, **evil}).patch(self)
        with mock.patch.object(pv, "signature", return_value=None):
            _, _, out = self.cli("--os", "windows", "--arch", "x86_64")
        md = (out / "report.md").read_text("utf-8")
        outside_code = re.sub(r"`[^`\n]*`", "", md)          # inside a code span GitHub shows text literally
        self.assertNotIn("<img", outside_code)
        self.assertNotIn("](javascript", outside_code)
        self.assertNotIn("\x1b", md)
        self.assertNotIn("![i](", outside_code)
        self.assertEqual(outside_code.count("<details>"), outside_code.count("</details>"))
        self.assertNotIn("\x1b", (out / "run.log.jsonl").read_text("utf-8"))

    def test_guided_mode_rejects_bad_answers_then_continues(self):
        FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        answers = iter(["", "solaris", "linux", "x86_64", "stable", "pin,latest", "pin", "1.0/../x", "", "n", "n", "n", "r"])
        with mock.patch.object(builtins, "input", lambda *_: next(answers)), \
                mock.patch.object(pv.sys.stdin, "isatty", return_value=True):
            code, rep, _ = self.cli()
        self.assertEqual(code, 0)
        self.assertEqual(self.statuses(rep, "Downloads"), ["SKIP"])


if __name__ == "__main__":
    unittest.main()
