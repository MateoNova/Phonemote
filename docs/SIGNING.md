# Code signing Phonemote

Windows only trusts an executable that is signed with a certificate issued by a certification
authority (CA) it knows. The release binaries in this repository are currently **unsigned**, so the
first run may show *Windows protected your PC* (SmartScreen) or *Unknown publisher*. This page
explains the options and how to plug a certificate into the build.

There are two separate problems, and it helps to keep them apart:

1. **Authenticode signature**: an OV or EV certificate proves who published the file. It removes the
   *Unknown publisher* prompt and lets Windows show your name in the UAC dialog.
2. **SmartScreen reputation**: even with a valid signature, SmartScreen can warn until the specific
   file has been downloaded by enough people. EV certificates get reputation immediately; OV
   certificates build it over time. A new version always starts with a fresh reputation score.

## Options

| Option | Cost | SmartScreen | Effort |
|---|---|---|---|
| OV code-signing certificate | ~€100–250 per year | Warnings fade as downloads accumulate (different per version) | Identity verification, then a `.pfx` or hardware token |
| EV code-signing certificate | ~€300–500 per year | Instant reputation; no SmartScreen prompt | Identity verification plus a hardware token or cloud HSM |
| Azure Trusted Signing | $9.99 per month | Recognised publisher; reputation builds like OV | Must meet Microsoft's eligibility rules; Azure account needed |
| Self-signed certificate | Free | No benefit for other people (only your own machines can trust it) | 5 minutes; useful for testing the signing step |
| SignPath.io | Free for eligible OSS projects | Same as the certificate they issue | Application and review; the project license must be accepted by them |

Proven vendors include Certum, Sectigo, SSL.com, DigiCert and GlobalSign. Resellers often sell
Certum certificates cheaper. Plan for identity checks (ID document, sometimes a video call) that can
take a few days.

## Signing locally

1. Get a `.pfx` file (export the certificate and its private key, password-protected).
2. Run the build with the two environment variables set:

   ```powershell
   $env:SIGNING_PFX = "C:\path\to\phonemote.pfx"
   $env:SIGNING_PFX_PASSWORD = "the-pfx-password"
   .\build_windows.ps1
   ```

   The script signs `dist\phonemote.exe` and the setup program with SHA-256 and a DigiCert timestamp,
   then checks that the signature is valid. Signing needs `signtool.exe` (Windows SDK); if it is not
   in `PATH`, the script stops with an explanation.

## Signing in CI

The release workflow signs automatically when two repository secrets exist:

- `WINDOWS_CERTIFICATE_BASE64`: the `.pfx` file, base64-encoded in one line.
- `WINDOWS_CERTIFICATE_PASSWORD`: the password of the `.pfx`.

To produce the base64 string:

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("C:\path\to\phonemote.pfx")) | Set-Clipboard
```

Add both secrets under *Settings > Secrets and variables > Actions*, then push a `vX.Y.Z` tag. The
workflow signs the portable exe and the installer before publishing them, and fails if
`Get-AuthenticodeSignature` does not report `Valid`.

**Never** paste the certificate or its password into an issue, a commit or a chat: only into the
secrets store.

## Checking a signature

```powershell
Get-AuthenticodeSignature .\dist\phonemote.exe | Format-List Status, SignerCertificate
```

`Status` should be `Valid`; the smart-card-based EV token also appears as the signer.

## What signing does not fix

- SmartScreen warnings can still appear for a brand-new build even when it is signed.
- A signed installer can still be flagged by some antivirus products that use heuristics; if that
  becomes a problem, contact the vendor's false-positive form.
- Signing is not a substitute for the security model of Phonemote: the token, the local network or
  tunnel, and the `--dry-run` switch are what protect the PC.

## Recommendation

For personal use and small distributions, unsigned builds plus a clear README note are acceptable.
If you start sharing the app publicly, begin with an OV certificate (cheapest, removes *Unknown
publisher*); move to EV or Azure Trusted Signing only if SmartScreen warnings remain a real support
burden.
