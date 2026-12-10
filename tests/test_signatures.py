"""Signature checks on real executables. Runs when PHOENIX_PE_FIXTURES points at the output of
tests/make_pe_fixtures.py (CI does this on Windows, macOS and Linux); skipped otherwise."""
import os, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import phoenix_verify as pv  # noqa: E402

FIX = Path(os.environ.get("PHOENIX_PE_FIXTURES", "/nonexistent"))


@unittest.skipUnless((FIX / "thumbprint.txt").is_file(), "set PHOENIX_PE_FIXTURES (see tests/make_pe_fixtures.py)")
class RealSignatures(unittest.TestCase):
    def status(self, name, pin=None):
        r = pv.Report()
        pv.check_signature(r, name, FIX / name, pin)
        return r.results[0]["status"], r.state["signatures"][name]

    def test_unsigned(self):
        self.assertEqual(self.status("unsigned.exe")[1]["Status"], "NotSigned")

    def test_tampered_fails(self):
        self.assertEqual(self.status("tampered.exe")[0], "FAIL")

    def test_signed_thumbprint(self):
        thumb = (FIX / "thumbprint.txt").read_text().strip()
        status, sig = self.status("signed.exe", thumb)
        self.assertEqual((sig.get("Thumbprint") or "").lower(), thumb, sig)
        if os.name == "nt":                  # the test certificate is trusted on the CI runner
            self.assertEqual((sig["Status"], status), ("Valid", "PASS"))
        else:                                # self-signed: osslsigncode cannot chain it to a trusted root
            self.assertEqual((sig["Status"], status), ("Unverified", "WARN"))
        self.assertEqual(self.status("signed.exe", "00" * 20)[0], "FAIL")

    def test_sweep_of_real_files_flags_the_tampered_one(self):
        r = pv.Report()
        pv.check_signature_sweep(r, "fixtures", FIX)
        row = r.results[0]
        self.assertEqual(row["status"], "FAIL", row)
        self.assertIn("tampered.exe", row["detail"])
        rows = r.state["signatures"]["fixtures: every program file"]
        self.assertEqual(rows["unsigned.exe"]["Status"], "NotSigned")
        self.assertEqual(rows["tampered.exe"]["Status"], "HashMismatch")


if __name__ == "__main__":
    unittest.main()
