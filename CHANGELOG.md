# Changelog

## Unreleased

- Claude's Fable weekly limit now shows inside the Claude weekly row as a
  second, thinner bar, with its own percentage and forecast. The row stays
  the same size. When both limits are on pace to run out, both run-out times
  show. Settings → Taskbar Bar Appearance → **Show Fable inside the Claude
  weekly row** turns it off.
- The bar is about a quarter narrower: four metrics went from 1,216px to
  924px at 125% scaling. The reset time shows one value (`Su 4:29p`, no
  countdown), the run-out forecast drops its weekday (`→9:51p (2d 8h)`), and
  each column's text fields are only as wide as the text in them. The bar's
  width can now change slightly as its text changes.

## 1.1.0 (2026-09-26)

- Each release now includes `TwinRails.exe`, a single file that runs without
  Python, built by GitHub Actions with a SHA-256 checksum and a build
  provenance attestation.
- **Start automatically with Windows** works from the exe: the startup
  shortcut starts the exe itself.
- `--version` prints the version and exits.
- The bar fits taskbars thinner than 60px. At 100% scaling the second row's
  time rail, lockout tail included, used to be cut off; the rows now give up
  padding, then a little bar height, to fit. Larger scaling is unchanged.
- The logo's empty rail is hollow, like the bars, and the taskbar mark takes
  the rows' light or dark theme colours instead of fixed dark greys.
- The README's install steps come first, Risks and limits now covers
  Anthropic's policy on OAuth sign-in and session tokens, and a Maintenance
  section says what to expect from issues.
- Added SECURITY.md, a bug report form, and CI that runs the tests on Windows.

## 1.0.0 (2026-09-25)

First public release.
