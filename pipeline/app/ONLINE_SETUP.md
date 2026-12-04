# Putting TrailTensions online

The page is published on GitHub Pages. Everything else (server, databases, Ollama, GPU) stays on this PC, reached
through Tailscale Funnel. Only the page files in `github_site` (next to `app`) go to GitHub: no journal text,
database or embedding.

```
browser -> https://<you>.github.io/<repo>/           the page only (github_site)
        -> https://<this-pc>.<tailnet>.ts.net/api   Tailscale Funnel -> server.py on 127.0.0.1:8765
```

Everyone signs in with a username and password. Without signing in, the server answers nothing but `/api/health`.

## 1. Accounts (once per person)
Double-click `app\make_account.bat`. Yours first, as admin. Passwords: at least 10 characters, stored only as hashes.
Later: `auth.py passwd <name>`, `disable <name>`, `signout <name>` (also lifts a lockout after 5 wrong passwords).

## 2. Tailscale Funnel (once)
1. Install Tailscale on this PC (tailscale.com/download) and sign in.
2. In the Tailscale admin console, DNS page: MagicDNS on, HTTPS certificates on, Funnel on.
3. Double-click `app\setup_online.bat` (if it says access denied: right-click, Run as administrator).
   It prints your address, like `https://<pc-name>.<tailnet>.ts.net`. Only port 8765 (this app) is shared.

## 3. GitHub (once)
1. github.com > New repository: name `trailtensions`, **Public**, no README. Create.
2. On the empty repository page: "uploading an existing file". Drag in everything from `github_site`
   (index.html, app.js, app.css, config.js, README.md, .nojekyll), then Commit changes.
3. Settings > Pages > Source: Deploy from a branch; Branch: main, / (root). Save.
   After a minute the page is at `https://<you>.github.io/trailtensions/`.

## 4. Connect the two
- `github_site\config.js`: the Tailscale address from step 2.
- `app\deploy.json`: `"allowed_origins": ["https://<you>.github.io"]`. Restart the app.

## Every day
`app\start_app.bat` starts the queue worker and the server. The PC must be on and awake for the website to work.

## Publishing results (readable without sign-in, even with the PC off)
With the app running, double-click `app\publish.bat` and sign in when asked. It writes the published copy to
`github_site` and puts only the files that changed since the last run in `github_upload` (next to `app`)
(that folder opens at the end). On the repository page: Add file > Upload files, select everything inside
`github_upload`, drag it in together, Commit. Keep `config.js` on GitHub as it is.
- Each problem is a folder `data\p<number>` of small files: one per page and time choice, plus the journal texts in
  files of about 4 MB. A file that would pass 12 MB is written in parts, so nothing nears GitHub's 25 MB limit.
- More than 100 changed files (GitHub's limit for one upload): use GitHub Desktop, or open the `data` folder on
  GitHub and upload one `p<number>` folder from `github_upload\data` at a time.
- Files listed under "No longer used" were deleted here; delete them on GitHub too (open the file, Delete file).
Anyone with the link can read the published problems: hikers' explanations and raw journal entries. New problems,
testing a manager's explanation and the summary still need sign-in and this PC.
Publish again after a problem finishes or after a page change.

To stop sharing: `tailscale funnel reset`. (The GitHub Actions workflow files in app are not needed with this setup.)
