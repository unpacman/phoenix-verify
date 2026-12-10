# Contributing

Thank you for helping. Small, focused changes are easiest to review.

- **Keep it small.** Use the Python standard library plus `brotli`, and add no new dependencies without a strong reason.
- **Before opening a pull request**, run `ruff check .` and `python -m unittest discover -s tests`. The **Tests** workflow runs both on Windows, macOS and Linux.
- **Tests.** New checks need a test that uses synthetic fixtures. Never commit real Discord files or installers. [docs/testing.md](docs/testing.md) describes the test suite.
- **Docs.** Keep each explanation in one place and link to it.
  - Beginner steps go in `docs/getting-started.md`.
  - Result meanings go in `docs/understanding-results.md`.
  - Options go in `docs/configuration.md`.
- **Tone.** Keep it neutral and factual: the tool reports evidence, not accusations.

How the code fits together: [docs/architecture.md](docs/architecture.md).
