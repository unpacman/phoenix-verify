# phoenix-verify

Checks whether the Discord Phoenix files that [sunbird.tools](https://sunbird.tools) points to are really Discord's own, without running them.

- **Windows:** it opens the installer from the third-party download mirror, compares every file inside with the copy Discord publishes, and checks the digital signatures.
- **macOS and Linux:** it checks the one-line install command and the Discord files it downloads.

> Independent and unofficial. Not affiliated with Discord or Sunbird.

## The quickest way: read the latest results

This repository checks the current downloads automatically every Monday.

1. Open **[the latest checks](https://github.com/unpacman/phoenix-verify/actions/workflows/verify.yml)**.
2. Click the newest run with a green tick ✅.
3. Scroll down to the report and read **At a glance** first.

## Run a check yourself

This needs a free GitHub account and about 10 minutes. You don't need to install anything.

1. **Copy this repository to your account.** Click **Fork** at the top of this page, then **Create fork**.
2. **Turn on checks in your copy.** Open the **Actions** tab. If GitHub asks, click **I understand my workflows, go ahead and enable them**.
3. **Start a check.** Click **Verify Discord files** on the left, then **Run workflow**. Keep the defaults and press the green **Run workflow** button.
4. **Open the run.** It appears in the list after a few seconds. Windows usually finishes in 5 to 10 minutes.
5. **Read the report.** When the run shows a green tick, scroll down its page to the report.

[docs/getting-started.md](docs/getting-started.md) walks through every click and shows what you should see. It also covers running the check on your own computer, and checking a file you have already downloaded.

## Reading the result

Each report starts with **At a glance**:
- which Discord version the installer contains;
- whether that is Discord's newest version;
- where the file came from.

Then comes one line per check:

| Result | Meaning |
|---|---|
| **PASS** | The evidence matches. |
| **WARN** | Something is missing or weaker than ideal, such as a file with no signature. It is not proof that anything is wrong. Read the line. |
| **FAIL** | Something does not match. Don't use the file, and read the line. |
| **SKIP** | A check could not run here, for example because a tool is missing. |

[docs/understanding-results.md](docs/understanding-results.md) explains every result and term in plain words.

> **What no check can tell you.**
> - Matching files prove the bytes are Discord's. They don't prove what a program does when it runs.
> - They don't tell you who runs a download server.
> - An installer's own setup program can't be fully verified when nobody has signed it.

## Documentation

| If you want to… | Read |
|---|---|
| Follow every step, with what you should see | [Getting started](docs/getting-started.md) |
| Understand a result or a term | [Understanding the results](docs/understanding-results.md) |
| Fix a problem | [Troubleshooting](docs/troubleshooting.md) and the [FAQ](docs/FAQ.md) |
| Check everything by hand, without this tool | [Manual verification](docs/manual-verification.md) |
| Build an equivalent installer from Discord's own files | [Recreating the installer](docs/recreate-installer.md) |
| See every option, setting and file format | [Options and configuration](docs/configuration.md) |
| Learn how it works, its security model, or how it is tested | [Architecture](docs/architecture.md), [Security](docs/security.md), [Testing](docs/testing.md), [Contributing](CONTRIBUTING.md) |

## Background

A [comment in Sunbird's issue #585](https://github.com/sunbird-tools/sunbird/issues/585#issuecomment-7578956533) described how to confirm that the mirrored installer is genuine:
- unpack Discord's package and compare the files;
- check the certificate;
- compare against the version Sunbird lists;
- compare the installer's hash with the published one.

This project carries out those steps and reports on each of them. The links, versions and file locations are found fresh on every run, so the checks keep working when new versions are released.

## Licence

[0BSD](LICENSE): use, change and share it freely.

---

<sub>This repository was created with the help of AI tools. If you prefer not to rely on it, every check can be done by hand with the [manual verification guide](docs/manual-verification.md).</sub>
