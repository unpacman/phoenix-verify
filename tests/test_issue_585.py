"""The steps of the #585 comment (https://github.com/sunbird-tools/sunbird/issues/585#issuecomment-7578956533),
each checked end to end against an in-memory copy of Sunbird, the mirror and Discord."""
import json, sys, unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import phoenix_verify as pv  # noqa: E402
from test_phoenix_verify import (NEW, OLD, OLDEST, RAWGH, GHAPI, RELEASE, SCRIPT, SEVENZ, Base, FakeWorld,  # noqa: E402
                                 brotli)

needs_tools = unittest.skipUnless(brotli and SEVENZ, "needs brotli and 7-Zip")

VALID = {"Status": "Valid", "Subject": "CN=Discord Inc., O=Discord Inc.", "Thumbprint": "AB" * 20}


def verdicts(rep):
    return {c["point"]: c["verdict"] for c in rep["issue_585"]}


def by_key(rep):
    return dict(zip((k for k, *_ in pv.CLAIMS), (c["verdict"] for c in rep["issue_585"])))


@needs_tools
class Issue585(Base):
    def cli(self, *args):
        out = self.tmp / "out"
        code = pv.main([*args, "--out", str(out)])
        return code, json.loads((out / "report.json").read_text("utf-8")), (out / "report.md").read_text("utf-8")

    @staticmethod
    def statuses(report, check):
        return [r["status"] for r in report["results"] if check in r["check"]]

    def run_windows(self, installer=OLD, sig=VALID, world=None):
        w = world or FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=installer)
        w.patch(self)
        with mock.patch.object(pv, "signature", return_value=sig), self.one_by_one():
            return self.cli("--os", "windows", "--arch", "x86_64")

    @staticmethod
    def one_by_one():
        """Route the Windows one-call batch through the mocked signature() too, so tests behave alike on every OS."""
        return mock.patch.object(pv, "signatures_of", side_effect=lambda paths: {p: pv.signature(p) for p in paths})

    def test_genuine_installer_answers_every_point(self):
        code, rep, md = self.run_windows()
        v = by_key(rep)
        self.assertEqual(v["origin"], "PASS")       # downloaded from Discord's host, hashes agree
        self.assertEqual(v["unpack"], "PASS")       # every file of build 0.1.0.2498 found identical
        self.assertEqual(v["mirror"], "PASS")       # installer hash == sunbird.tools == mirror SHA256SUMS
        self.assertEqual(v["cert"], "PASS")         # every program file validly signed
        self.assertEqual(v["px2498"], "PASS")       # Sunbird lists the build, Discord serves it, installer carries it
        self.assertEqual(v["no-exe"], "DONE")
        self.assertIn("## What issue #585 asked, and what this run found", md)
        self.assertLess(md.index("What issue #585 asked"), md.index("## All results"))
        self.assertIn(pv.COMMENT_585, md)
        self.assertEqual(self.statuses(rep, "Installer Windows x64 carries build"), ["PASS"])

    def test_tampered_installer_fails_the_unpack_point(self):
        evil = {**OLD, "Discord.exe": b"MZ modified", "extra/payload.dll": b"MZ??"}
        _, rep, _ = self.run_windows(installer=evil)
        self.assertEqual(by_key(rep)["unpack"], "WARN")
        self.assertEqual(by_key(rep)["origin"], "PASS")       # Discord's own build is still fine

    def test_wrong_mirror_hash_fails_the_mirror_point(self):
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=OLD)
        w.data["https://dl.redeem.saarland/desktop/gd033504/SHA256SUMS"] = f"{'0' * 64}  windows-x64-setup.exe\n".encode()
        code, rep, _ = self.run_windows(world=w)
        self.assertEqual(code, 1)
        self.assertEqual(by_key(rep)["mirror"], "FAIL")

    def test_broken_signature_inside_fails_the_cert_point(self):
        def sig(path):
            return {"Status": "HashMismatch"} if Path(path).name == "Discord.exe" else VALID
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=OLD)
        w.patch(self)
        with mock.patch.object(pv, "signature", side_effect=sig), self.one_by_one():
            code, rep, _ = self.cli("--os", "windows", "--arch", "x86_64")
        self.assertEqual(code, 1)
        self.assertEqual(by_key(rep)["cert"], "FAIL")
        self.assertTrue(any("Problem files: Discord.exe" in r["detail"] for r in rep["results"]))

    def test_unsigned_installer_is_reported_not_hidden(self):
        def sig(path):
            return {"Status": "NotSigned"} if Path(path).parent.name == "cache" else VALID
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=OLD)
        w.patch(self)
        with mock.patch.object(pv, "signature", side_effect=sig), self.one_by_one():
            _, rep, md = self.cli("--os", "windows", "--arch", "x86_64")
        self.assertEqual(by_key(rep)["cert"], "WARN")
        self.assertIn("unsigned", md)

    def test_baseline_is_found_in_sunbird_history(self):
        _, rep, _ = self.run_windows(installer=OLDEST)          # an installer built from a build only history lists
        name = "Installer Windows x64"
        self.assertEqual(self.statuses(rep, f"{name} carries build"), ["PASS"])
        row = next(r for r in rep["results"] if r["check"] == f"{name} carries build")
        self.assertIn("0.1.0.2383", row["detail"])
        self.assertIn("Sunbird lists it", row["detail"])
        self.assertEqual([t["build"] for t in rep["baseline"][name]["searched"]], ["h3"])
        self.assertEqual(by_key(rep)["px2498"], "PASS")

    def test_declared_version_decides_which_candidate_is_tried_first(self):
        exe = b"MZ" + b"\0" * 64 + "FileVersion".encode("utf-16-le") + b"\0\0\0\0" + "0.1.0.2383".encode("utf-16-le") + b"\0\0"
        oldest = {**OLDEST, "Discord.exe": exe}
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=oldest, oldest_files=oldest)
        w.patch(self)
        with mock.patch.object(pv, "signature", return_value=VALID), self.one_by_one():
            _, rep, _ = self.cli("--os", "windows", "--arch", "x86_64", "--builds", "pin")
        tried = rep["baseline"]["Installer Windows x64"]["searched"]
        self.assertEqual((tried[0]["build"], tried[0]["evidence_score"]), ("h3", 2))   # before 'previous' (score 0)
        self.assertEqual(len(tried), 1)

    def test_no_build_matches_is_a_warning_after_a_bounded_search(self):
        _, rep, _ = self.run_windows(installer={"Discord.exe": b"MZ unknown", "x.bin": b"?"})
        self.assertEqual(self.statuses(rep, "Installer Windows x64 baseline"), ["WARN"])
        self.assertLessEqual(len(rep["baseline"]["Installer Windows x64"]["searched"]), pv.SRC["history_depth"])

    def test_sunbird_and_discord_disagreeing_fails(self):
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=OLD)
        url = f"{RAWGH}/sunbird-tools/sunbird/{RELEASE}/web/discord.json"
        m = json.loads(w.data[url])
        m["distros"]["windows-x86_64"]["previous"]["sha256"] = "1" * 64
        w.data[url] = json.dumps(m).encode()
        code, rep, _ = self.run_windows(world=w)
        self.assertEqual(code, 1)
        self.assertEqual(self.statuses(rep, "Build previous 0.1.0.2498 published hashes"), ["FAIL"])

    def test_every_os_checks_the_builds_sunbird_lists(self):
        for osn in ("linux", "macos"):
            with self.subTest(os=osn):
                self.fresh_tmp()
                FakeWorld(self.tmp, osn, "aarch64", OLD, NEW).patch(self)
                _, rep, _ = self.cli("--os", osn, "--arch", "aarch64")
                self.assertEqual(self.statuses(rep, "Build previous 0.1.0.2498 == Sunbird's listing"), ["PASS"])
                self.assertEqual(self.statuses(rep, "Builds Sunbird lists"), ["PASS"])
                self.assertEqual(by_key(rep)["px2498"], "PASS")

    def test_chosen_versions_are_checked_and_unknown_ones_named(self):
        FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        _, rep, _ = self.cli("--os", "linux", "--arch", "x86_64", "--builds", "pin", "--versions", "0.1.0.2383,9.9.9")
        self.assertEqual(self.statuses(rep, "Build h3 0.1.0.2383 == Sunbird's listing"), ["PASS"])
        self.assertTrue(any("version 9.9.9 is not among" in n for n in rep["plan"]["notes"]))

    def test_your_own_installer_is_identified_and_verified(self):
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=OLD)
        mine = self.tmp / "windows-x64-setup.exe"
        mine.write_bytes(w.data[w.installer_url])
        w.patch(self)
        with mock.patch.object(pv, "signature", return_value=VALID), self.one_by_one():
            code, rep, md = self.cli("--file", str(mine))
        self.assertEqual(rep["plan"]["selection"]["os"], "windows")
        name = next(i["name"] for i in rep["plan"]["installers"])
        self.assertTrue(name.startswith("Your file 1"))
        self.assertEqual(self.statuses(rep, f"{name} SHA-256"), ["PASS"])       # the site publishes this hash
        self.assertEqual(self.statuses(rep, f"{name} carries build"), ["PASS"])
        self.assertNotIn(w.installer_url, [u for u, _ in w.requests])          # your copy was used, not the mirror's

    def test_a_recreated_installer_is_verified_as_docs_recreate_installer_says(self):
        """docs/recreate-installer.md, Route 2: Discord's files packed as a 7-Zip archive, then checked with --file."""
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW)
        src = self.tmp / "files"
        for n, b in OLD.items():
            (src / n).parent.mkdir(parents=True, exist_ok=True)
            (src / n).write_bytes(b)
        mine = self.tmp / "DiscordPhoenix-setup.exe"
        import subprocess
        subprocess.run([SEVENZ, "a", "-t7z", str(mine), str(src / "*")], check=True, capture_output=True)
        w.patch(self)
        with mock.patch.object(pv, "signature", return_value={"Status": "NotSigned"}), self.one_by_one():
            _, rep, md = self.cli("--file", str(mine), "--os", "windows", "--arch", "x86_64")
        name = next(i["name"] for i in rep["plan"]["installers"])
        self.assertEqual(self.statuses(rep, f"{name} carries build"), ["PASS"])
        self.assertIn("contains:** Discord **0.1.0.2498**", md)
        self.assertIn("as a 7z archive", md)
        self.assertEqual(self.statuses(rep, f"Installer {name} signature"), ["WARN"])     # you did not sign it

    def test_identify_a_link_prints_only_json(self):
        """The Verify workflow pipes --identify into a JSON file: download progress must not mix into it."""
        import contextlib, io
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=OLD)
        w.patch(self)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            code = pv.main(["--identify", w.installer_url, "--out", str(self.tmp / "id")])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["os"], "windows")

    def test_your_own_distro_is_recognised_by_its_hash(self):
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW)
        mine = self.tmp / "full.distro"
        mine.write_bytes(w.data[w.prev["url"]])
        w.patch(self)
        code, rep, _ = self.cli("--file", str(mine), "--arch", "x86_64")
        self.assertEqual(rep["plan"]["selection"]["os"], "windows")             # from the programs inside it
        self.assertTrue(any(r["check"].endswith("is build previous") and r["status"] == "PASS" for r in rep["results"]))

    def test_your_file_from_a_link(self):
        w = FakeWorld(self.tmp, "windows", "x86_64", OLD, NEW, installer_files=OLD)
        link = "https://example.org/downloads/windows-x64-setup.exe"
        w.data[link] = w.data[w.installer_url]
        w.patch(self)
        with mock.patch.object(pv, "signature", return_value=VALID), self.one_by_one():
            _, rep, md = self.cli("--file", link)
        self.assertTrue(any(r["check"].endswith("carries build") and r["status"] == "PASS" for r in rep["results"]))
        self.assertIn(f"came from:** `{link}` (you supplied it)", md)                  # the link, not the cache path
        self.assertNotIn("lists no mirrored Windows installer", md)                  # only your file was asked for

    def test_a_moved_manifest_is_found_and_reported(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW)
        body = w.data.pop(f"{RAWGH}/sunbird-tools/sunbird/main/web/discord.json")
        w.data[f"{RAWGH}/sunbird-tools/sunbird/main/data/discord.json"] = body
        w.data[f"{GHAPI}/sunbird-tools/sunbird/git/trees/main?recursive=1"] = json.dumps({"tree": [
            {"path": "README.md", "type": "blob"}, {"path": "data/other.json", "type": "blob"},
            {"path": "data/discord.json", "type": "blob"}]}).encode()
        w.patch(self)
        _, rep, _ = self.cli("--os", "linux", "--arch", "x86_64", "--no-download")
        self.assertEqual(rep["plan"]["discovery"]["manifest_path"], "data/discord.json")
        self.assertTrue(any("new place sunbird-tools/sunbird/data/discord.json" in n for n in rep["plan"]["notes"]))

    def test_the_install_script_drives_discovery(self):
        changed = SCRIPT.replace("https://assets.sunbird.tools}", "https://cdn.example}").replace(
            "dl2.discordapp.net/distro/phoenix/*", "dl3.discordapp.net/distro/phoenix/*")
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW)
        w.data[f"{RAWGH}/sunbird-tools/sunbird/{RELEASE}/scripts/install-discord.sh"] = changed.encode()
        w.data["https://cdn.example/discord.json"] = w.manifest.encode()
        w.patch(self)
        _, rep, _ = self.cli("--os", "linux", "--arch", "x86_64", "--no-download")
        found = rep["plan"]["discovery"]["from_install_script"]
        self.assertEqual(found["site"], "https://cdn.example")
        self.assertEqual(found["allowed_url"], "https://*.dl3.discordapp.net/distro/phoenix/*")
        self.assertIn("https://cdn.example/discord.json", [u for u, _ in w.requests])
        self.assertEqual(self.statuses(rep, "Build pin source"), ["WARN"])      # dl2 no longer matches the script's rule

    def test_non_windows_runs_say_the_installer_points_do_not_apply(self):
        FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW).patch(self)
        _, rep, md = self.cli("--os", "linux", "--arch", "x86_64")
        v = by_key(rep)
        self.assertEqual(v["origin"], "PASS")
        self.assertEqual((v["unpack"], v["mirror"], v["cert"]), ("N/A", "N/A", "N/A"))
        self.assertIn("--os windows", md)

    def test_at_a_glance_says_what_the_installer_is_and_whether_it_is_the_newest(self):
        _, rep, md = self.run_windows()
        glance = md[md.index("## At a glance"):md.index("## What issue #585 asked")]
        self.assertIn("contains:** Discord **0.1.0.2498**", glance)
        self.assertIn("No. Discord's newest development build is **2.0.100825**", glance)   # Discord's answer, not Sunbird's
        self.assertIn("third-party mirror", glance)
        self.assertIn("newer than the build in the installer", glance)
        self.assertIn("docs/understanding-results.md", glance)
        self.assertLess(md.index("## At a glance"), md.index("## What issue #585 asked"))

    def test_at_a_glance_without_an_installer_or_an_answer_from_discord(self):
        w = FakeWorld(self.tmp, "linux", "x86_64", OLD, NEW)
        w.patch(self)
        _, _, md = self.cli("--os", "linux", "--arch", "x86_64")
        self.assertIn("Yes. It is the newest build Discord offers on its development channel.", md)
        for url in [u for u in w.data if "discord.com/api" in u]:
            del w.data[url]
        _, _, md = self.cli("--os", "linux", "--arch", "x86_64")
        self.assertIn("gave no answer for this platform", md)


class Sweep(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.d = Path(tempfile.mkdtemp())
        (self.d / "a.exe").write_bytes(b"MZ a")
        (self.d / "sub").mkdir()
        (self.d / "sub" / "b.dll").write_bytes(b"MZ b")
        (self.d / "notes.txt").write_bytes(b"not a program")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.d, ignore_errors=True)

    def sweep(self, sigs, pin=None):
        rep = pv.Report()
        with mock.patch.object(pv, "signatures_of", return_value={self.d / k: v for k, v in sigs.items()}):
            pv.check_signature_sweep(rep, "X", self.d, pin)
        return rep.results[0]

    def test_only_program_files_are_checked(self):
        self.assertEqual([p.relative_to(self.d).as_posix() for p in pv.pe_files(self.d)], ["a.exe", "sub/b.dll"])

    def test_outcomes(self):
        self.assertEqual(self.sweep({"a.exe": VALID, "sub/b.dll": VALID})["status"], "PASS")
        self.assertEqual(self.sweep({"a.exe": VALID, "sub/b.dll": {"Status": "NotSigned"}})["status"], "WARN")
        self.assertEqual(self.sweep({"a.exe": VALID, "sub/b.dll": {"Status": "HashMismatch"}})["status"], "FAIL")
        self.assertEqual(self.sweep({"a.exe": VALID, "sub/b.dll": VALID}, pin="cd" * 20)["status"], "FAIL")
        self.assertEqual(self.sweep({"a.exe": VALID, "sub/b.dll": VALID}, pin="ab" * 20)["status"], "PASS")
        other = {"Status": "Valid", "Subject": "CN=Someone, O=Someone Else", "Thumbprint": "CD" * 20}
        row = self.sweep({"a.exe": VALID, "sub/b.dll": other})       # e.g. Microsoft's runtime DLLs in Discord's build
        self.assertEqual(row["status"], "PASS")
        self.assertIn("CN=Someone (1)", row["detail"])

    def test_windows_batch_and_its_fallback(self):
        files = pv.pe_files(self.d)
        answer = json.dumps([{"File": str(files[0]), "Status": "Valid", "Subject": "CN=Discord Inc., O=Discord Inc.",
                              "Thumbprint": "AB" * 20}])
        import subprocess
        with mock.patch.object(pv.os, "name", "nt"), mock.patch.object(pv.shutil, "which", return_value="powershell"), \
                mock.patch.object(pv, "run_tool", return_value=subprocess.CompletedProcess([], 0, answer, "")), \
                mock.patch.object(pv, "signature", return_value={"Status": "NotSigned"}) as one:
            sigs = pv.signatures_of(files)
        self.assertEqual(sigs[files[0]]["Status"], "Valid")          # from the one batch call
        self.assertEqual(sigs[files[1]]["Status"], "NotSigned")      # not in the batch answer: checked on its own
        one.assert_called_once_with(files[1])

    def test_no_tool_is_a_skip(self):
        rep = pv.Report()
        with mock.patch.object(pv, "signatures_of", return_value=None):
            pv.check_signature_sweep(rep, "X", self.d)
        self.assertEqual(rep.results[0]["status"], "SKIP")


if __name__ == "__main__":
    unittest.main()
