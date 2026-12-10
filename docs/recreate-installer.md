# Recreating the Windows installer from Discord's own files

This page is for people who would rather not run an installer from a third-party mirror. It shows how to get the same Discord Phoenix files straight from Discord, check them, and set them up yourself. Making an installer of your own is an optional extra step.

> ⚠️ **Disclaimer.** These steps come from static analysis and were written with AI assistance. They may contain mistakes, and the result may not behave exactly like the mirror's installer. Check every result yourself, preferably in a test environment first. You follow these steps at your own risk. Neither this project nor Discord, Sunbird or their maintainers are responsible for problems that arise.

## What is known about the mirror's installer

**Verified** by phoenix-verify on 2026-12-10, for the installers linked as `desktop/gd033504/windows-{x64,arm64}-setup.exe`. Run a check to see the state today.
- The `.exe` is a small setup program with a ZIP archive attached. 7-Zip opens it as a *zip* archive.
- The archive holds exactly the files of Discord's build **0.1.0.2498**, as found in the `files/` folder of Discord's `full.distro` package. Every file is identical, byte for byte, and there are no extra files.
- Every program file inside carries a valid signature from Discord Inc. (or from Microsoft, for Windows runtime files).
- The setup program itself is **not signed**. Older installers that sunbird.tools linked on the same mirror (late November to early December 2026) were signed by Discord Inc.

**Not known (assumptions):**
- Who made the setup program, with which tool, and what it does when run. It probably extracts the files to a folder and may create shortcuts. Static checks can't confirm this, which is exactly why this page exists.
- Where it installs Discord. Sunbird's Windows launcher looks for Discord Phoenix in these places (from [Sunbird's source](https://github.com/sunbird-tools/sunbird/blob/main/crates/inject/src/discord.rs)):
  - `%LOCALAPPDATA%\DiscordPhoenix\app`, the layout of Discord's official installer;
  - any folder directly under `%LOCALAPPDATA%` or `%LOCALAPPDATA%\Programs`, such as `%LOCALAPPDATA%\Programs\Discord Phoenix`, that holds Discord's files.

A recreated installer will **not** be byte-identical to the mirror's: its setup program is different. What matters is that the Discord files inside are Discord's own, and that you can check that yourself.

## Route 1 (recommended): use Discord's files directly, no installer

The steps below use Windows PowerShell, opened in the phoenix-verify folder (see [Getting started](getting-started.md#c-run-it-on-your-computer)).

1. **Download and check the build Sunbird recommends.** This keeps the unpacked files:
   ```powershell
   py phoenix_verify.py --os windows --builds pin --no-installer --keep
   ```
   This takes Sunbird's current choice and downloads it from Discord's own server. It checks the file's fingerprint (SHA-256 hash) against every source that publishes one, unpacks it safely and checks every signature.
   - *Expected:* **PASS** for the build's SHA-256 and for "signatures of all program files", and **At a glance** naming the version.
   - To get a particular version instead, add `--versions 0.1.0.2498` (any version the report lists). To get Discord's own newest build, use `--builds discord`.
2. **Find the files.** They are in `phoenix-verify-out\work\build-pin\files`. The last part is `build-<name>` for whichever build you chose.
3. **Put them where Discord Phoenix is expected:**
   ```powershell
   $dest = "$env:LOCALAPPDATA\Programs\Discord Phoenix"
   New-Item -ItemType Directory -Force $dest | Out-Null
   Copy-Item -Recurse -Force "phoenix-verify-out\work\build-pin\files\*" $dest
   ```
   If a Discord Phoenix is already installed there, quit Discord first. Copying over the folder replaces its program files. Your login and settings are stored elsewhere.
4. **Start it.** The file `discord-packaging.json` in that folder names the program to start, under `runtime_executable`:
   ```powershell
   $exe = (Get-Content "$dest\discord-packaging.json" | ConvertFrom-Json).runtime_executable
   & "$dest\$exe"
   ```
   *Expected:* Discord's sign-in window opens. Sunbird's launcher finds this folder on its own, or you can pass the folder to it with `--discord`.
5. **Clean up.** Delete `phoenix-verify-out` when you are done. It holds about 1 GB of downloads.

<details><summary><b>Without phoenix-verify (fully manual)</b></summary>

1. In [`web/discord.json`](https://github.com/sunbird-tools/sunbird/blob/main/web/discord.json), find `distros` → `windows-x86_64`, or `windows-aarch64` on ARM. Note its `url`, `sha256` and `version`. `previous` holds the build before it.
2. Download the `url` in your browser. It is a `full.distro` file from `*.dl2.discordapp.net`, Discord's download server.
3. Check its fingerprint: `Get-FileHash -Algorithm SHA256 .\full.distro`. It must equal `sha256` (letter case doesn't matter).
4. A `.distro` is a TAR archive compressed with Brotli. Unpack it, with the `brotli` package installed (`py -m pip install brotli`):
   ```powershell
   py -c "import brotli,sys; open('full.tar','wb').write(brotli.decompress(open('full.distro','rb').read()))"
   mkdir distro; tar -xf full.tar -C distro
   ```
   The app is in `distro\files`. This is the same layout Sunbird's own [install script](https://github.com/sunbird-tools/sunbird/blob/main/scripts/install-discord.sh) unpacks on macOS and Linux (`tar -x … files`).
5. Continue with step 3 of Route 1, using `distro\files`. [Manual verification](manual-verification.md) shows how to check the signatures by hand.

</details>

## Route 2 (optional): make your own installer

Do this only if you want a single `.exe` to keep or to install on several of your own PCs. It packs the files from Route 1 into a self-extracting archive: a program that unpacks itself when run.

It works like the mirror's installer, a small program with the files attached, but it uses 7-Zip's own format instead of ZIP, and its setup program is 7-Zip's.

1. Do Route 1, steps 1 and 2.
2. Pack the files, with 7-Zip installed in its usual folder:
   ```powershell
   & "C:\Program Files\7-Zip\7z.exe" a "-sfxC:\Program Files\7-Zip\7z.sfx" "DiscordPhoenix-setup.exe" ".\phoenix-verify-out\work\build-pin\files\*"
   ```
   *Expected:* `Everything is Ok`, and a new `DiscordPhoenix-setup.exe`.
3. **Check what you made:**
   ```powershell
   py phoenix_verify.py --file .\DiscordPhoenix-setup.exe --os windows --arch x86_64
   ```
   Use `--arch aarch64` if you packed the ARM build. The architecture must be given here because 7-Zip's own setup program is 32-bit, whatever is packed inside it.
   *Expected:* **At a glance** says it contains your chosen Discord version, with every file matching byte for byte, and all program files inside are validly signed. It will also say the installer itself is **unsigned**: that is true, because you didn't sign it.
4. **Use it.** Running it asks where to extract. Enter `%LOCALAPPDATA%\Programs\Discord Phoenix` and continue from Route 1, step 4. It creates no shortcuts. To extract without the dialog:
   ```powershell
   .\DiscordPhoenix-setup.exe -y "-o$env:LOCALAPPDATA\Programs\Discord Phoenix"
   ```

## Checking that it behaves like the mirror's installer

- **Same Discord files.** Run `py phoenix_verify.py --file <installer> --os windows --arch x86_64` on both installers (`aarch64` for ARM). Both should report the same Discord version, with every file matching.
- **Same result after installing.** Run each installer in a disposable environment, such as [Windows Sandbox](https://learn.microsoft.com/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-overview) or a virtual machine. Then compare the installed folders: `Get-FileHash` on each file, or `fc.exe /b` file by file. Run the mirror's installer **only** in such an environment if you want to see what its setup program does, such as where it installs and which shortcuts it adds.
- **Discord works.** Discord opens and you can sign in. If you use Sunbird, its launcher finds the install.

## When Discord changes things

phoenix-verify reads the download links and versions from Sunbird's and Discord's files on every run, so step 1 keeps working when new versions appear. If Discord renames `full.distro`, changes its packaging, or moves the app out of `files/`, the report says what it found and the steps above need adjusting. [Troubleshooting](troubleshooting.md#sources-moved) covers what to check.
