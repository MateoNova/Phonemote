# Updating Phonemote

Phonemote checks the public GitHub Releases page and tells you when a newer version is available.
This page explains the whole path (tag → release → the app notices → you update), how to update each
build, and what to do when something goes wrong.

## How the check works

1. When the server starts and `check_updates` is true (the default), the update checker in
   `updates.py` sends **one** unauthenticated HTTPS request to
   `https://api.github.com/repos/MateoNova/Phonemote/releases/latest` (the repository is set by
   `update_repo` in `config.json`).
2. It compares the release tag (`v1.13.0` → `1.13.0`) with the running version using a numeric
   comparison, so `1.13` is newer than `1.12` and `1.13.0` equals `1.13`.
3. The result is cached in memory for **one hour**; a failed request is retried after **five
   minutes**. `?force=1` on the API skips the cache (the **Check for updates** button uses it).
4. The result reaches the web app through `GET /api/update` (token required). `/api/status` also
   carries an `update_available` boolean so the banner can appear without an extra request.
5. If a newer release exists at startup, the console prints
   `Update available: vX.Y (you have v1.13) -> <release url>`.

Nothing else leaves the PC. The request carries no token, no machine name, no user name and no usage
data; GitHub only sees the request from your IP, exactly like opening a GitHub page in a browser.
Nothing is written to disk: the result lives in memory and disappears when the server stops.

## What you see

- **Banner**: a slim **Update available: vX.Y** strip under the header on every tab, with a
  **Download** link and a × button. Dismissing it stores that version in `localStorage`
  (`mando_update_dismissed`); the same version will not appear again, but a newer one will.
- **Settings > Updates**: `Phonemote v1.13 on YOUR-PC`, a **Check for updates** button with a
  **Checking…** state, and the result:
  - `You're up to date (v1.13).`
  - `Update available: v1.13.0` with **Download** and "Download and replace your copy to update."
  - `Could not check for updates right now.` (the button becomes **Try again**)
  - `Update checks are turned off on the PC.` when `check_updates` is false
  - `Last checked 21:04` when the server has checked at least once.
- **Console**: the `Update available` line described above.

A 401, a 404 (older server) or being offline makes the app stay quiet and never breaks the page.

## Updating

### From source

1. Download the new version (the release source zip) or run `git pull`.
2. Stop the server (`Ctrl+C` in its console, or the scheduled task if you use autostart).
3. Start it again: `py -3.12 server.py` or `start.bat`.
4. Check `http://127.0.0.1:8765/api/health`: the `version` field shows the new number.

Your `config.json`, token and `mando.log` are not part of any update and stay as they are.

### Portable build (`phonemote.exe`)

1. Download `phonemote.exe` from the release page (the **Download** link goes there).
2. Close Phonemote (the console window that runs it).
3. Replace the old `phonemote.exe` with the new one; keep your `config.json` next to it.
4. Start it again. The console prints the new `Phonemote vX.Y` line.

If autostart points to the exe, the scheduled task keeps working as long as the file keeps the same
path. If you move it, re-run `install-task.ps1` from the new folder.

### Installer (`PhonemoteSetup-x.y.z.exe`)

1. Download the setup from the release page.
2. Close Phonemote before running it.
3. Run the setup and follow the wizard: it installs over the previous version and keeps your
   configuration and token.
4. Open Phonemote from the Start menu.

Releases are unsigned, so Windows SmartScreen may show **Windows protected your PC** the first time:
choose **More info > Run anyway**. That is expected until the project has a code-signing certificate.

### Scheduled task / autostart

`install-task.ps1` registers `start.bat` for your user. Updates do not need to be re-installed with
the task unless the install path changed: the task runs whatever is at that path, so replacing the
files is enough. After a large version jump, run the task once manually to confirm it starts.

## If the banner says an update exists but Download fails

- **No Internet or GitHub blocked**: check the browser can open
  `https://github.com/MateoNova/Phonemote/releases`; company networks and some countries block GitHub.
  Try another network or download the source zip from the same page on a phone and transfer it.
- **GitHub API rate limit**: the unauthenticated API allows 60 requests per hour per IP. A shared or
  tunneled IP can hit it; the app then shows `Could not check for updates right now.` The release page
  itself still works, so open it manually.
- **Link opens but the file 404s**: the release may be a draft or have been deleted. Go to the
  Releases page, check the tags, and prefer the newest non-draft release; the source zip is always
  available there.
- **Download starts but Windows blocks it**: SmartScreen on an unsigned build. Use **More info > Run
  anyway** only if the file comes from `github.com/MateoNova/Phonemote/releases`.
- **The banner shows a version you already have**: reload the page; the app compares the running
  version with the latest release and hides stale banners.

## Disable the check or point it elsewhere

- **Disable**: set `"check_updates": false` in `config.json` and restart. The console no longer
  checks, `/api/update` returns `enabled: false`, and Settings shows
  `Update checks are turned off on the PC.`
- **Follow a fork**: set `"update_repo": "your-name/your-repo"`. The repository must be public and
  publish GitHub Releases with numeric tags like `v1.13.0`.
- **Offline mirror or tests**: set the `MANDO_UPDATE_URL` environment variable to any URL that
  returns a GitHub-like release JSON (`tag_name`, `html_url`, `published_at`). This overrides the API
  URL for that run and is meant for testing, not for normal use.

## Security notes

- Only use builds from `github.com/MateoNova/Phonemote/releases`. The update check reads the
  repository in `update_repo`; if you changed it, make sure you trust that repository.
- The check does not download or run anything automatically: it only reports and links. You decide
  when to download and replace the files.
- The token never leaves the PC for updates: the request is to GitHub only, and the app fetches
  `/api/update` from your own server, not from GitHub directly.
- Keep `config.json` out of repositories and chats; it contains the token that controls the PC.
