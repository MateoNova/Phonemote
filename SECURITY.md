# Security policy

Phonemote is a remote control for a whole PC, so security reports are very
welcome.

## Supported versions

Only the latest release is supported; please update before reporting.

## Reporting a vulnerability

Do **not** open a public issue. Use GitHub's private channel:

1. Go to <https://github.com/MateoNova/Phonemote/security/advisories/new>.
2. Describe the problem, the version and how to reproduce it.

You can also use the repository's **Security → Report a vulnerability** button.
We aim to answer within a few days. Reporters are credited unless they prefer
otherwise.

## Scope

In scope: the HTTP API, the WebSocket mirror, the phone UI, the Windows app and
installer, the update checker, and the `focus_helper.ps1` keyboard helper.

Out of scope: a program already running as the same Windows user as Phonemote
(it can read the token anyway), and plain-HTTP eavesdropping on a network the
user chose to use without a tunnel.

## More

The full threat model, the protections shipped in v1.26 and the remaining
risks are documented in [docs/SECURITY.md](docs/SECURITY.md).
