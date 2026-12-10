"""Make real Windows executables for the signature tests: unsigned.exe, signed.exe (self-signed test
certificate), tampered.exe (signed, then changed) and thumbprint.txt. Used by CI; needs network once.

  python tests/make_pe_fixtures.py OUTDIR

The executable is pip's small, public launcher stub (distlib t64.exe), taken from pip's wheel on PyPI.
Windows: signs with PowerShell and trusts the test certificate machine-wide (CI runners only!).
Linux/macOS: signs with openssl + osslsigncode.
"""
import glob, hashlib, os, re, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path

out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as d:
    subprocess.run([sys.executable, "-m", "pip", "download", "-q", "pip", "--no-deps", "-d", d], check=True)
    with zipfile.ZipFile(glob.glob(f"{d}/*.whl")[0]) as z:
        (out / "unsigned.exe").write_bytes(z.read("pip/_vendor/distlib/t64.exe"))
shutil.copy(out / "unsigned.exe", out / "signed.exe")

if os.name == "nt":
    ps = r"""
$c = New-SelfSignedCertificate -Type CodeSigningCert -Subject 'CN=phoenix-verify test' -CertStoreLocation Cert:\CurrentUser\My
$f = Join-Path $env:TEMP 'pv-test.cer'; Export-Certificate -Cert $c -FilePath $f | Out-Null
Import-Certificate -FilePath $f -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
Import-Certificate -FilePath $f -CertStoreLocation Cert:\LocalMachine\TrustedPublisher | Out-Null
Set-AuthenticodeSignature -FilePath $env:PE -Certificate $c -HashAlgorithm SHA256 | Out-Null
$c.Thumbprint
"""
    import base64
    encoded = base64.b64encode(ps.encode("utf-16-le")).decode()      # -EncodedCommand keeps the script's line breaks
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                       env={**{k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}, "PE": str(out / "signed.exe")},
                       capture_output=True, text=True)
    lines = r.stdout.strip().splitlines()
    if r.returncode or not lines or not re.fullmatch(r"[0-9A-Fa-f]{40}", lines[-1].strip()):
        sys.exit(f"signing failed (exit {r.returncode}):\n{r.stdout}\n{r.stderr}")
    thumb = lines[-1].strip()
else:
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(out / "k.pem"),
                    "-out", str(out / "c.pem"), "-days", "2", "-subj", "/CN=phoenix-verify test"], check=True, capture_output=True)
    subprocess.run(["osslsigncode", "sign", "-certs", str(out / "c.pem"), "-key", str(out / "k.pem"),
                    "-in", str(out / "unsigned.exe"), "-out", str(out / "signed.exe.tmp")], check=True, capture_output=True)
    os.replace(out / "signed.exe.tmp", out / "signed.exe")
    fp = subprocess.run(["openssl", "x509", "-in", str(out / "c.pem"), "-noout", "-fingerprint", "-sha1"],
                        capture_output=True, text=True, check=True).stdout
    thumb = fp.split("=", 1)[1].strip().replace(":", "")
    der = subprocess.run(["openssl", "x509", "-in", str(out / "c.pem"), "-outform", "DER"], capture_output=True, check=True).stdout
    print(f"openssl fingerprint {thumb}; SHA-1 of DER {hashlib.sha1(der).hexdigest()}")
data = bytearray((out / "signed.exe").read_bytes())
data[3000:3003] = b"XYZ"        # inside the signed code region
(out / "tampered.exe").write_bytes(bytes(data))
(out / "thumbprint.txt").write_text(thumb.lower())
print(f"fixtures in {out}; test signer thumbprint {thumb}")
