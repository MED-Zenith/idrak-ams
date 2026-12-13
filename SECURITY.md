# Security Policy

## Reporting a vulnerability

Please **do not** open a public issue for security problems. Use GitHub's
private vulnerability reporting ("Security" tab → "Report a vulnerability") or
contact the maintainer listed on the GitHub profile of this repository.

You can expect an acknowledgement within 7 days. Please include reproduction
steps and the affected version/commit.

## Secrets

- All provider API keys are read from environment variables only.
- `.env` is gitignored; only `.env.example` (with empty values) is tracked.
- Never commit tokens, keys, or personal paths. If a secret leaks into history,
  rotate it immediately and report it privately.
