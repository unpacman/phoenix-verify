"""Discovery and identification pieces, offline: sources files, the install-script reader, file identification."""
import json, struct, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import phoenix_verify as pv  # noqa: E402
from test_phoenix_verify import SCRIPT, brotli, make_tar  # noqa: E402


def pe(machine):
    head = bytearray(b"MZ" + b"\0" * 0x3A + struct.pack("<I", 0x80) + b"\0" * (0x80 - 0x40))
    return bytes(head) + b"PE\0\0" + struct.pack("<H", machine) + b"\0" * 64


class Identify(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def file(self, name, data):
        p = self.d / name
        p.write_bytes(data)
        return pv.identify(p)

    def test_programs_say_their_platform(self):
        self.assertEqual(self.file("a", pe(0x8664))[("os")], "windows")
        self.assertEqual(self.file("b", pe(0xAA64))["arch"], "aarch64")
        elf = b"\x7fELF\x02\x01\x01" + b"\0" * 11 + struct.pack("<H", 183) + b"\0" * 40
        self.assertEqual((self.file("c", elf)["os"], self.file("c", elf)["arch"]), ("linux", "aarch64"))
        macho = b"\xcf\xfa\xed\xfe" + struct.pack("<I", 0x01000007) + b"\0" * 40
        self.assertEqual((self.file("d", macho)["os"], self.file("d", macho)["arch"]), ("macos", "x86_64"))

    def test_bytes_beat_the_file_name(self):
        i = self.file("linux-arm64-thing.exe", pe(0x8664))
        self.assertEqual((i["os"], i["arch"]), ("windows", "x86_64"))

    def test_declared_version_is_read(self):
        res = "FileVersion".encode("utf-16-le") + b"\0\0\0\0" + "1.2.3.4".encode("utf-16-le") + b"\0\0"
        self.assertEqual(self.file("v.exe", pe(0x8664) + res)["versions"], ["1.2.3.4"])

    @unittest.skipUnless(brotli, "brotli not installed")
    def test_a_distro_is_recognised_and_its_platform_read_from_inside(self):
        blob = brotli.compress(make_tar([("files/readme.txt", b"hi"), ("files/app/Discord.exe", pe(0xAA64))]))
        i = self.file("full.distro", blob)
        self.assertEqual((i["kind"], i["os"], i["arch"]), ("distro", "windows", "aarch64"))

    def test_unknown_files_are_not_guessed(self):
        i = self.file("data.bin", b"just some bytes" * 10)
        self.assertEqual((i["kind"], i["os"], i["arch"]), (None, None, None))


class Names(unittest.TestCase):
    def test_platform_from_names_seen_on_the_site(self):
        for text, want in (("Windows x64 desktop/g1/windows-x64-setup.exe", ("windows", "x86_64")),
                           ("Linux x64 desktop/g1/linux-x64.AppImage", ("linux", "x86_64")),
                           ("Linux arm64 desktop/g1/linux-arm64.AppImage", ("linux", "aarch64")),
                           ("macOS arm64 desktop/2233/macos-arm64.zip", ("macos", "aarch64")),
                           ("Discord.dmg", ("macos", None)), ("darwin-universal.zip", ("macos", None))):
            self.assertEqual(pv.installer_platform(text), want, text)


class InstallScript(unittest.TestCase):
    def test_reads_everything_from_sunbirds_script(self):
        notes = []
        spec = pv.parse_install_script(SCRIPT, notes.append)
        self.assertEqual(notes, [])
        self.assertEqual(spec["site"], "https://assets.sunbird.tools")
        self.assertEqual(spec["manifests"]["prerelease"], "https://assets.sunbird.tools/prerelease/discord.json")
        self.assertEqual(spec["manifest_extra"], ["https://update.sunbird.tools/discord.json"])
        self.assertEqual(spec["discord_channels"], ["stable", "ptb", "canary", "development"])
        self.assertEqual(spec["discord_api"].format(channel="c", platform="p", arch="a"),
                         "https://discord.com/api/updates/distributions/phoenix/manifests/latest?channel=c&platform=p&arch=a")
        self.assertEqual(spec["platforms"]["macos"], "osx")
        self.assertEqual(spec["arches"]["aarch64"], "arm64")

    def test_falls_back_loudly_when_it_cannot(self):
        notes = []
        spec = pv.parse_install_script("#!/bin/sh\necho hi\n", notes.append)
        self.assertTrue(notes and "configured fallback" in notes[0])
        self.assertIn("Discord update API", spec["fallbacks_used"])
        self.assertEqual(spec["discord_api"], pv.DEFAULT_SOURCES["fallback"]["discord_api"])

    def test_download_rule(self):
        rx = pv.glob_to_regex("https://*.dl2.discordapp.net/distro/phoenix/*")
        self.assertTrue(rx.match("https://development.dl2.discordapp.net/distro/phoenix/x/full.distro"))
        for bad in ("https://evil.com/.dl2.discordapp.net/distro/phoenix/x", "http://a.dl2.discordapp.net/distro/phoenix/x",
                    "https://a.dl2.discordapp.net.evil.com/distro/phoenix/x"):
            self.assertFalse(rx.match(bad), bad)
        with self.assertRaises(pv.Abort):
            pv.glob_to_regex("http://*")

    def test_install_command_from_the_site_page(self):
        page = "const ASSETS = 'https://x.example/plugins';\nconst CMD = `curl -fsSL ${ASSETS}/install-discord.sh | sh`;"
        self.assertEqual(pv.parse_install_command(page), "https://x.example/plugins/install-discord.sh")
        self.assertIsNone(pv.parse_install_command("curl -fsSL ${UNKNOWN}/x.sh | sh"))


class SourcesFile(unittest.TestCase):
    def load(self, obj):
        p = Path(tempfile.mkdtemp()) / "s.json"
        p.write_text(json.dumps(obj))
        return pv.load_sources(str(p))

    def test_override_and_defaults(self):
        s = self.load({"_comment": "x", "manifest_path": "data/discord.json", "history_depth": 8,
                       "fallback": {"discord_channels": ["stable"]}})
        self.assertEqual((s["manifest_path"], s["history_depth"], s["fallback"]["discord_channels"]), ("data/discord.json", 8, ["stable"]))
        self.assertEqual(s["sunbird_repo"], "sunbird-tools/sunbird")
        self.assertEqual(pv.DEFAULT_SOURCES["manifest_path"], "web/discord.json")     # defaults untouched

    def test_bad_values_are_refused(self):
        for bad in ({"nope": 1}, {"raw": "http://x"}, {"sunbird_repo": "a/b/c"}, {"manifest_path": "../x"},
                    {"history_depth": 0}, {"history_depth": "6"}, {"fallback": {"x": 1}}, [1]):
            with self.subTest(bad=bad), self.assertRaises(pv.Abort):
                self.load(bad)

    def test_example_file_is_valid(self):
        pv.load_sources(str(Path(__file__).resolve().parent.parent / "sources.example.json"))


if __name__ == "__main__":
    unittest.main()
