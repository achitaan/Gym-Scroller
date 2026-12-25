# Hevy Labs checklist

Sources: <https://developers.hevy.com/labs>, the developer terms (both read 2026-12-25), and search excerpts of the rules page.
`www.hevyapp.com/labs/rules/` blocked automated reading, so **a person should read the rules in full before submitting.**

- Open 16 December 2026 to 16 January 2027; winners 20 January 2027.
- Needed: OAuth app, live link judges can use with their own accounts, repository, three screenshots, intake form, app review application.
- No keys, secrets or tokens in the submission.
- [ ] Deploy and test the real OAuth flow (steps in DEPLOYMENT.md)
- [ ] Film one real set on a real phone
- [ ] Choose the repository to submit. This repo's older app contains commercial songs in `frontend/public/music` that should not be in a public entry.
- [ ] Fill in the contact address
- [ ] Take three screenshots, submit the form, apply for review

| Developer term | Where it is met |
|---|---|
| 5: AI features disclose providers | No AI provider receives Hevy data. Vision models run on the phone |
| 6(d): no combining users | `storage/` scopes every query by user; tested |
| 6(e): no training on Hevy data | No training code exists |
| 7: minimal scopes, explained before connect | pre-connect sheet |
| 8: explicit consent for body data | separate, unticked by default |
| 9: delete on disconnect | `/api/auth/disconnect`, revoked-token purge; tested |
| 11: independent companion, no logo use | footer and welcome screen |
