# Deployment

One container serves the API and the web app. It needs PostgreSQL and HTTPS. In production the server refuses to start with a
plain http address, because the session cookie must be secure.

## 1. Create the Hevy OAuth app

At <https://developers.hevy.com/apps>:

- **Redirect URI**: `https://YOUR_HOST/api/auth/hevy/callback`. It must match exactly: same host, https, no slash at the end
- **Scopes**: `read-workout`, `modify-routine` (includes reading routines), `read-exercise`, `read-profile`, `read-body-measurement`
- **Webhook URL** (optional): `https://YOUR_HOST/api/hevy/webhook`

Hevy says that the personal API key and its webhooks need Hevy Pro. Other developers report that creating an OAuth app does not. An
app that is not reviewed yet works for 10 Hevy accounts.

Hevy asks each user for all scopes of the app at once. Body weight is still only read when the user ticks the separate box before
connecting. If you leave `read-body-measurement` off, only the automatic DOTS score is lost; people can type their body weight.

## 2. Configure

```bash
cp .env.example .env
```

Then edit `.env`:

| Variable | Value |
|---|---|
| `SA_ENV` | `production`. The example says `development`, which skips the checks below. Compose always uses `production` |
| `SA_PUBLIC_URL` | `https://YOUR_HOST`, no slash at the end |
| `SA_HEVY_CLIENT_ID`, `SA_HEVY_CLIENT_SECRET` | from step 1. Without them the server runs, but only the synthetic lifter works |
| `SA_TRUSTED_PROXIES` | how many proxies stand in front of the server, usually `1`. The limit on new demo accounts per address depends on it |
| `SA_TOKEN_KEY` | encrypts the stored Hevy tokens. The file has the command to make one and the steps to change it later |
| `SA_SESSION_SECRET` | at least 32 characters. The file has the command. Changing it signs everyone out and ends every AI connection |
| `SA_AI_TRAINING_APPS` | which AI apps may read training data from Hevy after the user agrees. Leave it at `claude` until Hevy has approved more |
| `POSTGRES_PASSWORD` | letters and digits only, because it becomes part of a URL. Used by compose only |

With `SA_ENV=production` the server refuses to start when the token key or session secret is missing, when the address is not
https, or when the database is not PostgreSQL. It says which.

Keep `SA_TOKEN_KEY` safe. If you lose it, everyone has to connect again. If it leaks together with the database, the tokens are
exposed.

## 3. Run

```bash
docker compose up -d --build
```

Set `VITE_CONTACT_EMAIL` in `.env` first. It is the contact on the privacy page, and it is built into the web app, so rebuild after
you change it. Without it the page says that no contact is set. If you build without compose, pass it as a build argument.

Set `WITH_VISION=1` in the same way to include the server tracker (about 250 MB more). No screen of the app uses it today; it answers
`POST /api/analyses/upload`, which is 501 without it.

Database migrations run at every start. The app listens on port 8000 over plain http, so put a proxy with a certificate in front.
Compose opens that port to this machine only. If others could reach it, their traffic would not be encrypted, and they could make up
the address that the limits per address count by. A proxy on another machine needs a private network and its own line under `ports`.

Without compose, deploy the `Dockerfile` to any container host with a managed PostgreSQL. Set the variables above and
`SA_DATABASE_URL`; a `postgres://` address from the host works as it is.

Run **one replica**. Hevy allows 1,000 requests per 5 minutes per IP address, and the app counts them in memory.

Give it **1.5 GB of memory**. It idles near 200 MB. A set made to be as costly as possible (16 MB, the largest allowed) took it from
217 to 628 MB for a moment, and two sets are read at a time. All unfinished uploads together are kept under 50 MB.

## 4. Check

```bash
curl https://YOUR_HOST/api/healthz
```

It answers `{"status":"ok"}`. Then connect a Hevy account you control, sync, apply one routine edit, look at it in Hevy, and
disconnect.

## 5. Connect Claude and ChatGPT

Nothing to set up on the server: no API key, no account with an AI provider, no cost. Your users bring their own. Claude and
ChatGPT call `https://YOUR_HOST/mcp` from their own servers, so the address must be public, with https on port 443. On `localhost`
only programs on the same computer can connect, for example Claude Code. A proxy or firewall in front must let these paths
through without a login page or bot check: `/mcp`, `/authorize`, `/token`, `/register`, `/revoke` and `/.well-known/`.

Check that it answers:

```bash
curl https://YOUR_HOST/.well-known/oauth-protected-resource/mcp
```

Then open **Coach** in the app and follow the steps there, once with Claude and once with ChatGPT. **We have not done this:** the
connection was tested with the official MCP client library, never with the two apps themselves. Ask one of the questions on the
Coach page, ask your AI to leave a note, see it arrive under Coach, then press **Disconnect** and ask again. It must fail.

Claude's free plan allows one custom connector. Whether ChatGPT lets you add your own server depends on the plan, and in a
workspace on its admin.

## Backups

Disconnecting deletes the live rows at once. Backups are not touched. The Hevy developer terms (clause 9) allow isolated backups
until a documented cycle purges them. Pick a cycle, for example 30 days, write it down, and repeat the deletions after a restore.
