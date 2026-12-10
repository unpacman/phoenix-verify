# Getting started

There are three ways to use phoenix-verify. Pick the first one that suits you.

| Way | You need | Good for |
|---|---|---|
| [A. Read the latest results](#a-read-the-latest-results) | a web browser | a quick answer about the current downloads |
| [B. Run a check on GitHub](#b-run-a-check-on-github) | a free GitHub account | checking now, choosing options, or checking a download link |
| [C. Run it on your computer](#c-run-it-on-your-computer) | Python, 15 minutes to set up | checking a file you already downloaded, or working offline from GitHub |

Nothing you do here installs Discord or runs the files being checked.

---

## A. Read the latest results

1. Open [the list of checks](https://github.com/unpacman/phoenix-verify/actions/workflows/verify.yml). GitHub may ask you to sign in.
2. Click the top run with a green tick ✅. A run is one complete check, and the newest is at the top.
3. Scroll down past the boxes to the report. Each system has its own report, so start with the one for your system, for example *windows x86_64*.
4. Read **At a glance**, then the table under it. [Understanding the results](understanding-results.md) explains each line.

**Which report is mine?** *x86_64* is most Windows PCs and Intel Macs. *aarch64* is ARM: Apple silicon Macs (M1 and later) and Snapdragon Windows laptops. On Windows, **Settings → System → About → System type** tells you which you have.

---

## B. Run a check on GitHub

GitHub runs the check on its own clean computers, so nothing touches yours.

1. **Fork the repository.** On the [repository page](https://github.com/unpacman/phoenix-verify), click **Fork** (top right), then **Create fork**. A fork is your own copy, and checks you start there use your account.
   - *You should see* the same files, under your own name.
2. **Enable Actions.** Open the **Actions** tab of your fork. If you see *"Workflows aren't being run on this forked repository"*, click **I understand my workflows, go ahead and enable them**.
3. **Start the check.** Click **Verify Discord files** in the left list, then the **Run workflow** button on the right.
   - A small form opens. The defaults check everything, starting with Windows.
   - To check only your system, change *Which system's download to check*.
   - To check a file from a download link, paste the link into *Check your own file instead*. It must be a direct `https://` link to the file itself.
4. **Press the green Run workflow button.** Refresh the page after a few seconds and a new run appears at the top. Click it.
   - *You should see* one box per system, such as **Check windows x86_64**. A yellow dot means it is running. Click a box to watch its progress live.
5. **Wait.** Windows usually takes 5 to 10 minutes. macOS jobs sometimes wait a while for a free GitHub computer.
6. **Read the report.** Go back to the run's main page (the **Summary** link at the top left) and scroll down. Each system's report is there, starting with **At a glance**.
   - *A green tick* means no check failed, although there may still be warnings to read.
   - *A red cross* means at least one check failed, or the job broke. The report, or the box's log, says which.
7. **Optional: download the report.** At the bottom of the run's page, under **Artifacts**, each `report-…` file holds the report, the full data and a log.

To stop a run, open it and press **Cancel workflow**. Nothing is left half-done: you can simply run it again.

---

## C. Run it on your computer

### 1. Install what it needs (once)

| | Windows | macOS | Linux |
|---|---|---|---|
| **Python 3.11 or newer** | From [python.org](https://www.python.org/downloads/). In the installer, tick **Add python.exe to PATH** | `brew install python` ([Homebrew](https://brew.sh)) or python.org | usually already installed; otherwise `sudo apt install python3 python3-pip` |
| **7-Zip** (opens the Windows installer) | From [7-zip.org](https://www.7-zip.org/) | `brew install sevenzip` | `sudo apt install p7zip-full` |
| **osslsigncode** (signatures; optional) | not needed: Windows checks signatures itself | `brew install osslsigncode` | `sudo apt install osslsigncode` |

Without 7-Zip or osslsigncode, those checks show **SKIP**. Nothing passes by mistake.

### 2. Download phoenix-verify

On the [repository page](https://github.com/unpacman/phoenix-verify), click the green **Code** button, then **Download ZIP**. Unzip it somewhere easy, such as your Desktop.

Alternatively, with Git: `git clone https://github.com/unpacman/phoenix-verify.git`.

### 3. Open a terminal in that folder

A terminal is a window where you type commands.

- **Windows:** open the unzipped folder in File Explorer. Click the address bar, type `powershell`, and press Enter.
- **macOS:** right-click the folder in Finder, then choose **New Terminal at Folder**.
- **Linux:** right-click inside the folder, then choose **Open in Terminal**.

### 4. Install the one Python package (once)

| Windows | macOS and Linux |
|---|---|
| `py -m pip install -r requirements.txt` | `python3 -m pip install -r requirements.txt` |

*You should see* `Successfully installed brotli-…`, or *Requirement already satisfied*.

If `pip` refuses with *externally-managed-environment* (common on Linux and with Homebrew's Python on macOS), see [Troubleshooting](troubleshooting.md#first-steps).

### 5. Run it

| What | Windows | macOS and Linux |
|---|---|---|
| Guided: answers a few questions | `py phoenix_verify.py` | `python3 phoenix_verify.py` |
| Check a file you downloaded | `py phoenix_verify.py --file "C:\Users\you\Downloads\windows-x64-setup.exe"` | `python3 phoenix_verify.py --file ~/Downloads/the-file` |

In guided mode, press **Enter** to accept the suggestion in [brackets]. Before anything large is downloaded, it shows the plan: every link and fingerprint it will use. Type **r** to run it, **e** to edit it, or **q** to quit. **Ctrl+C** stops at any time.

**Tip:** to type a file's path, drag the file from File Explorer or Finder into the terminal window.

It works out the file's system, processor type and version from the file itself, and asks only if it can't tell.

*You should see* steps scrolling past, then **At a glance** and a line such as:
```
Overall: WARN. Report: phoenix-verify-out/report.md
```

### 6. Read the report

Open `phoenix-verify-out/report.md` in any text editor, or in a Markdown viewer for nicer tables. [Understanding the results](understanding-results.md) explains every line.

The tool's exit code says the same in one number: 0 means nothing failed, 1 means something failed, 2 means it couldn't run, and 130 means you stopped it.

---

**Next:** [Understanding the results](understanding-results.md) · [Troubleshooting](troubleshooting.md) · [All options](configuration.md)
