# Deployment

One container serves the API and the web app. It needs PostgreSQL and HTTPS (camera access and secure cookies require it).

## 1. Create the Hevy OAuth app

At <https://developers.hevy.com/apps>:

- **Redirect URI**: `https://YOUR_HOST/api/auth/hevy/callback` (exact match)
- **Scopes**: `read-workout`, `modify-routine` (includes reading routines), `read-exercise`, `read-profile`, `read-body-measurement`
- **Webhook URL** (optional): `https://YOUR_HOST/api/hevy/webhook`

An unreviewed app works for 10 Hevy accounts. Scopes are fixed on the app, not requested per user. Body weight is therefore
only *fetched* when the user ticks the separate consent before connecting. If you do not need weight class or DOTS, leave
`read-body-measurement` off; everything else works.

## 2. Configure

```bash
cp .env.example .env
```

Fill every value. In production the server refuses to start without `SA_TOKEN_KEY`, a
`SA_SESSION_SECRET` of at least 32 characters, an https `SA_PUBLIC_URL` and a PostgreSQL `SA_DATABASE_URL`, and says which is wrong.
Without the Hevy credentials it runs, but only the synthetic lifter works.
`SA_TOKEN_KEY` encrypts stored tokens: losing it disconnects everyone, leaking it with the database exposes tokens.

## 3. Run

```bash
docker compose up --build -d
```

Migrations run on start. Put a TLS-terminating proxy in front, or deploy the `Dockerfile` to any container host
(Fly.io, Render, Railway, Cloud Run) with a managed PostgreSQL and set `SA_DATABASE_URL=postgresql+asyncpg://...`.
Run **one replica**: the Hevy limit (1,000 requests per 5 minutes) is per IP and the limiter is in-process.

`--build-arg WITH_VISION=1` adds the opt-in server tracker. Without it, `/api/analyses/upload` answers 501 and everything runs on the phone.
`--build-arg VITE_CONTACT_EMAIL=you@example.com` fills the contact on the privacy page. Required before real users.

## 4. Check

```bash
curl https://YOUR_HOST/api/healthz
```

Then connect a Hevy account you control, sync, apply one routine proposal, look at it in Hevy, and disconnect.

## Backups

Disconnecting deletes live rows at once. If you keep database backups, purge them on a fixed cycle (30 days or less) and
re-run deletions after any restore (developer terms, clause 9).
