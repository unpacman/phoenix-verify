# Verifying by hand

Everything phoenix-verify does can be repeated by hand, without trusting this tool. Each report's **Check it yourself** section fills in the real links and fingerprints for you. Words like *fingerprint* and *signature* are explained in [Understanding the results](understanding-results.md#the-words-used).

To set Discord up from its own files instead of the mirror's installer, see [Recreating the installer](recreate-installer.md).

<details><summary><b>1. Which build does Sunbird recommend?</b></summary>

Open [`web/discord.json`](https://github.com/sunbird-tools/sunbird/blob/main/web/discord.json) ([history](https://github.com/sunbird-tools/sunbird/commits/main/web/discord.json)) and find `distros` → `<os>-<arch>`, for example `windows-x86_64`. That entry is the **pin**, and its `previous` is the build before it. Each one has a `version`, `url`, `sha256` and `size`. What installs actually read is the deployed copy at `https://assets.sunbird.tools/discord.json`, which should match.

In the URL path, the folder name is not the version: build `0.1.0.2498` is served from a folder named `2.0.1`. Go by the `version` field.
</details>

<details><summary><b>2. Does Discord itself publish the same hash?</b></summary>

Open, in a browser:
`https://discord.com/api/updates/distributions/phoenix/manifests/latest?channel=development&platform=win&arch=x64`

- `platform` is `win`, `osx` or `linux`.
- `arch` is `x64` or `arm64`.
- `channel` is `stable`, `ptb`, `canary` or `development`.

Under `full`, compare `url` and `package_sha256` with Sunbird's entry. This only shows Discord's *latest* build on each channel, so an older pin may no longer be listed. When that happens the report says so, and you are relying on Sunbird's hash alone.
</details>

<details><summary><b>3. Which installer does sunbird.tools link (Windows)?</b></summary>

The Copy buttons on sunbird.tools come from [`src/lib/discord.ts`](https://github.com/sunbird-tools/site/blob/main/src/lib/discord.ts) in the site's repo ([history](https://github.com/sunbird-tools/site/commits/main/src/lib/discord.ts)):

- `MIRROR` is the host.
- `WINDOWS_BUILDS` holds the paths.
- `MIRRORED` holds each file's SHA-256, which per the code comment comes from the mirror's `SHA256SUMS`.

The site's commit messages sometimes say which Discord build an installer is meant to carry. phoenix-verify doesn't rely on them: it compares the installer with each build and reports which one actually matches.
</details>

<details><summary><b>4. Hash a file you downloaded</b></summary>

| OS | Command |
|---|---|
| Windows (PowerShell) | `Get-FileHash -Algorithm SHA256 .\file` |
| Windows (cmd) | `certutil -hashfile file SHA256` |
| macOS | `shasum -a 256 file` |
| Linux | `sha256sum file` |

Compare the result with the hash from steps 1 to 3. Case doesn't matter.
</details>

<details><summary><b>5. Check the installer's signature (Windows)</b></summary>

Run PowerShell's `Get-AuthenticodeSignature .\windows-x64-setup.exe | Format-List *` or use right-click → Properties → Digital Signatures. `Status` should be `Valid`. Note the signer and the `Thumbprint`. On macOS and Linux, use `osslsigncode verify -in file`. An unsigned installer is not proof of tampering, but it carries no publisher evidence.
</details>

<details><summary><b>6. Unpack a Discord build and compare it with the installer</b></summary>

```sh
brotli -dc full.distro > full.tar && mkdir build && tar -xf full.tar -C build    # the app is in build/files/
7z x -oinstaller windows-x64-setup.exe                                          # Windows installer contents
7z l -slt windows-x64-setup.exe | findstr "Type"                                # how it is packed (macOS/Linux: grep Type)
```

Then compare the hashes of matching files. phoenix-verify does this for every file and lists anything that is changed, missing or extra.
</details>

<details><summary><b>7. macOS and Linux: the one-line install command</b></summary>

`curl -fsSL https://assets.sunbird.tools/plugins/install-discord.sh | sh` downloads a script. Fetch it with `curl -fsSL … -o install-discord.sh`, read it, and diff it against [`scripts/install-discord.sh`](https://github.com/sunbird-tools/sunbird/blob/main/scripts/install-discord.sh). Its `allowed()` function accepts packages only from `*.dl2.discordapp.net/distro/phoenix/` and checks each package against the SHA-256 from step 1 or 2. On macOS, `codesign --verify --deep --strict --verbose=2 Discord.app` checks the app's signature after unpacking.
</details>
