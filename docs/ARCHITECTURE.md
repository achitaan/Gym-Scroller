# Second Attempt: architecture

> You miss a lift. Second Attempt finds where the bar slowed, proposes one change to test,
> writes that test into your Hevy routine if you approve it, and later says whether it worked, or that it cannot tell.

The product is a loop, not a dashboard: **Film → Find the break → Test one fix → Read the result → Plan the platform.**
The lifter's own Claude or ChatGPT can read every step of it, and can only suggest.

## Shape

```
phone browser (React/Vite)                       one container (FastAPI)            hevy
┌────────────────────────────────────┐          ┌──────────────────────────┐
│ <video> ─► vision worker           │ numbers  │ routes/                  │  OAuth  ┌──────────┐
│   MediaPipe pose (33 lm + world)   │ ───────► │  analysis/  (pure numpy) │ ◄─────► │ hevy.com │
│   plate detect once, LK track      │ Tracked  │  intelligence/ (pure)    │  REST   │ api.hevy │
│ three.js reconstruction, bar path  │   Set    │  hevy/  storage/         │         └──────────┘
└────────────────────────────────────┘          └───────────┬──────────────┘
      no screen uploads the video                       PostgreSQL (tokens encrypted)
                                                            ▲
the lifter's own Claude or ChatGPT ── OAuth 2.1, /mcp ──────┘  asks us; we never call an AI provider
```

`vision/` on the server makes the same hand-off (`TrackedSet`) with OpenCV, ONNX Runtime and the full-size plate detector, but
without pose. The evaluation uses it. So does `POST /api/analyses/upload`, which needs `consent=true` and deletes the file when
the request ends. No screen of the app calls that endpoint today.

## Technology decisions

| Asked for | Chosen | Why |
|---|---|---|
| React + TS | Vite app served by FastAPI | The work happens in the browser, so rendering on the server buys nothing. One origin keeps cookies, CSRF and deployment simple. |
| PyTorch + ONNX Runtime | ONNX Runtime only | Nothing is trained here, and the plate detector is published as ONNX. |
| Pose | MediaPipe Pose Landmarker (Apache-2.0) | Runs in the browser and returns 3D landmarks in metres. It is sampled about 10 times a second. The analysis interpolates joints across gaps of up to 0.3 s and reports longer ones as missing. |
| Barbell | Lucas-Kanade optical flow in a TypeScript worker, started by a tap; optional RF-DETR near-plate detector (Apache-2.0) | Velocity needs sub-pixel motion on every analysed frame (30 a second), which optical flow gives. Tapping the plate always works. The detector and its runtime are a first download of 53 MB, so the app searches unasked only once they are cached. Until then the screen offers a button and states the size. |
| LLM | The user's own, through a [Model Context Protocol](https://modelcontextprotocol.io) server built with the official Python SDK | No API key, no cost for us, and no AI provider gets anything unless the user connects it and agrees. The advice on Today still comes from rules whose steps the user can read, so the app works without any AI. |
| Letting AI apps in | Our own OAuth 2.1 authorization server (PKCE, one-time codes, rotating refresh tokens), on the SDK's protocol code | Claude and ChatGPT sign in with OAuth. Apps register themselves. The newer way, where the client id is a URL we would fetch, is left out: it would let strangers send requests from our server. |

## Modules and their interfaces

All types are in `api/second_attempt/contracts` (Pydantic) and generated into `web/src/contracts.gen.ts`.
`analysis/` and `intelligence/` are pure: no I/O, no clock except an argument, no import of `storage` or `hevy`.

| # | Module | Interface |
|---|---|---|
| 1 | Video ingestion | web `vision/ingest.ts`: `VideoFrames`, which reads a `<video>` frame by frame; server `vision.ingest.iter_frames(path, target_fps)` |
| 2 | Barbell tracking | web `vision/bar.ts` `BarTracker`; server `vision.bar.PlateTracker` |
| 3 | Pose | web `vision/pose.ts` `PoseEstimator` |
| 1-3 | Facade | web `vision/index.ts`: `trackSet(opts: TrackOptions): Promise<TrackedSet>`, `findPlate`, `refineTap`; server `vision.track_video(path, lift, ...) -> TrackedSet` |
| 4 | Reconstruction | `analysis.reconstruction.reconstruct(tracked, trajectory) -> Reconstruction \| None` |
| 5 | Rep segmentation | `analysis.segmentation.segment(trajectory, lift, noise_px=0.0) -> list[RepWindow]` |
| 6 | Biomechanics | `analysis.biomechanics.measure_reps(tracked, trajectory, windows) -> tuple[list[Rep], SetMetrics]` |
| 7 | History retrieval | `intelligence.history.similar_sets(workouts, templates, lift, load_kg, reps, limit=5) -> list[SimilarSet]` |
| 8 | Comparison | `analysis.comparison.compare(trajectory, reps, reference=None) -> RepComparison \| None` |
| 9 | Failure analysis | `analysis.failure.explain(lift, trajectory, reps, metrics, comparison, load_kg, history, issues=()) -> FailureAnalysis` |
| 4-9 | Facade | `analysis.analyse_set(req: AnalyseRequest, *, id: str, now: datetime, reference: SetAnalysis \| None = None, history: list[SimilarSet] = []) -> SetAnalysis` |
| 10 | Experiments | `intelligence.experiments.design(analysis, progress, templates, now, id) -> Experiment \| None`; `.observe(exp, workouts, analyses, templates) -> Experiment`; `.conclude(exp) -> ExperimentResult` |
| 11 | Progress | `intelligence.progress.lift_progress(workouts, templates, lift, today) -> LiftProgress` |
| 12 | Competition | `intelligence.meet.plan(req, progress: dict[Lift, LiftProgress], seed=7) -> MeetPlan` |
| 13 | Coaching | `intelligence.coach.brief(workouts, templates, progress, analyses, experiments, now) -> CoachBrief` |
| 14 | The call | `intelligence.calls`: `forecast(...)`, `settle(call, sessions, now, synced_at)`, `duels(calls)`, `replay(workouts, templates)`; the rules are in its docstring |
| 15 | Lift as sound | web `viz/sound.ts`: speed to pitch, Web Audio; `viz/HearLift.tsx` |
| - | Lift mapping | `intelligence.lifts.classify(template: ExerciseTemplate) -> Lift \| None` |
| - | Routine edits | `intelligence.routine_edits.apply_changes(routine, changes) -> Routine` (pure) |

## Your own AI

`api/second_attempt/ai/`: `oauth.py` decides who may come in, `call.py` says who asks and what they may see, `views.py` is what they
read, `suggest.py` what they may leave behind, `facts.py` names every measurement, `server.py` lists the tools.

- **Two levels, chosen by the user on the page `/connect-ai`.** `film` is what the camera measured. `training` is everything that
  rests on Hevy data: weights, strength estimates, routines, tests, meet plans, calls. It has its own box, which starts unticked, and
  is offered only to apps in `SA_AI_TRAINING_APPS`. The level is checked again at every use of a token. Every filmed set passes
  `camera_only` before it goes to an app without `training`, which also drops a weight that came from Hevy.
- **Which app it is** comes from the exact address the browser returns to, never from the name the app gives. Claude documents one on
  claude.ai and ChatGPT two on chatgpt.com. The same one on claude.com is accepted too, because others register both and the host is
  Anthropic's. Any other address on their sites is refused, because a page there could pass the code on. An app we do not know is shown
  with its address behind its name wherever it appears.
- **It reads and suggests.** There is no tool that applies, starts, deletes or writes to Hevy. A test, a routine edit or a note waits
  in the app under the name of the AI. Applying needs the user's browser session, which an AI app does not have.
- **It cannot type a figure.** In a note it writes `{1}`, `{2}` and cites measurements by reference. We look them up for this user and
  fill them in with their label. Other figures are refused. The words stay the AI's own and can still be wrong, and the app says so.
- **Disconnect** deletes the connection and its tokens. A request that is already under way stores nothing after that.
- **What a client may store is capped** in `routes/limits.py`: text lengths, filmed sets, tests, edits, notes, calls and app registrations.

At the root of the site, because clients look for them there: `/mcp`, `/authorize`, `/token`, `/register`, `/revoke`,
`/.well-known/oauth-protected-resource/mcp`, `/.well-known/oauth-authorization-server`. They need https, or localhost.

## HTTP API (all under `/api`)

**Large bodies** (filmed sets) are held in memory until they are checked, so `security.py` lets each user send one at a time and all
together no more than 50 MB; demo accounts share half of that. Without a session 64 kB is the most. Who falls behind 20 kB/s is cut off.
When the room is full, uploads that have run for over 20 s give way, and the web app asks again by itself.

Session cookie: `__Host-sa_session` (HttpOnly, Secure, SameSite=Lax) when `SA_PUBLIC_URL` is https, else `sa_session` without
Secure. Every request that is not a GET needs the header `X-CSRF-Token` = `Session.csrf_token`, except `/auth/demo` and the
webhook. Errors are an `ApiError` body with a matching status. Each user has request limits; past them the answer is 429.

| Method + path | Body → response |
|---|---|
| GET `/session` | → `Session` |
| GET `/auth/hevy/start?measurements=0\|1` | 302 to hevy.com (state cookie) |
| GET `/auth/hevy/callback` | 302 to `/?connected=1` or `/?auth_error=<code>` |
| POST `/auth/demo` | → `Session` (synthetic lifter, `is_demo`) |
| POST `/auth/logout` | → 204, ends this session. A synthetic lifter is deleted with it |
| POST `/auth/disconnect` | → 204, deletes tokens and ALL data of the user |
| PATCH `/me` | `{units}` → `Session` |
| GET `/me/export` | → JSON download |
| POST `/sync` | → `SyncResult`. A long history takes more than one call: `partial` is true and the next call continues |
| GET `/workouts?limit&before` | → `Workout[]` newest first |
| GET `/templates` | → `ExerciseTemplate[]` |
| GET `/exercise-history/{template_id}` | → `E1RMPoint[]` |
| GET `/routines` | → `Routine[]` |
| GET `/progress` | → `LiftProgress[]` (always 3) |
| GET `/coach` | → `CoachBrief` |
| GET `/similar?lift&load_kg&reps` | → `SimilarSet[]` |
| POST `/analyses` | `AnalyseRequest` → `SetAnalysis` |
| GET `/analyses` | → `SetAnalysis[]` newest first |
| GET / DELETE `/analyses/{id}` | → `SetAnalysis` / 204 |
| POST `/analyses/upload` | multipart `file, lift, load_kg, consent=true` → `SetAnalysis` (opt-in server vision; 501 if models absent) |
| POST `/analyses/{id}/experiment` | → an unsaved `Experiment` draft, or 422 when evidence is inconclusive. `POST /experiments` saves it |
| GET `/experiments` | → `Experiment[]`, observations refreshed |
| POST `/experiments` | `Experiment` draft → `Experiment` persisted (server assigns id) |
| POST `/experiments/{id}/start` \| `/abandon` \| `/conclude` | → `Experiment` |
| POST `/proposals` | `{routine_id, changes: RoutineChange[], reason, experiment_id?}` → `RoutineProposal` |
| GET `/proposals` | → `RoutineProposal[]` |
| POST `/proposals/{id}/apply` \| `/reject` | → `RoutineProposal` (apply re-reads the routine; 409 + `stale` if it changed; demo never calls Hevy) |
| POST `/meet/plan` | `MeetRequest` → `MeetPlan` |
| GET `/ai` | → `AiOverview`: the address for AI apps, connections, notes |
| GET `/ai/requests/{id}` | → `AiRequest`, what an app asks for. 404 in any browser but the one it began in |
| POST `/ai/requests/{id}/approve` \| `/deny` | `AiDecision` → `AiRedirect`, where the browser goes next |
| DELETE `/ai/connections/{id}`, `/ai/notes/{id}` | → 204 |
| GET / POST `/calls` | → `CallBoard` / `{lift, weight_kg, reps}` → `Call`. The app gives its number here and does not show it |
| POST `/calls/{id}/number` \| `/drop` | → `Call`. A number cannot be changed |
| GET `/calls/replay` | → `CallReplay`: how the app would have called the heavy sets already in the log |
| POST `/hevy/webhook` | `workout.created`, checked against the `Hevy-Signature` header → `{ok}`; the workout is fetched after answering |
| GET `/healthz` | → `{status}`; also at `/healthz` without `/api` |

## Data rules (from the Hevy developer terms, read 2026-12-25)

- Clause 6(e), no training: there is no training code in this project.
- Clause 5, AI providers: none gets anything from us by default. A user can connect their own Claude, which then may read training data if
  they tick the box; the privacy page names it. ChatGPT gets filmed sets only, because personal plans may use what they read to
  improve models and clause 5 wants a provider that does not. The server setting changes that once Hevy approves it.
- Clause 6(b), no general proxy: the AI tools return findings, trends, tests and plans. There is no tool that lists workouts. Hevy has
  its own connector for that, and we point to it.
- Clause 6(d), no combining of users: user data is read and written through a `Repo` bound to one user id. No query aggregates
  over users.
- Clause 9, deletion: disconnecting deletes the user row, and every other table follows by `ON DELETE CASCADE`. The same happens
  when Hevy refuses to refresh the token because access was revoked. An error in our own credentials deletes nothing.
- Clauses 7 and 8, least data: body measurements are fetched only after a separate consent, and only the weight is stored.
- Clause 11, branding: "independent companion", no Hevy logo.
- Tokens are encrypted with Fernet, never logged and never sent to the browser. A refresh token works once, so a row lock guards
  the refresh and the new pair is saved before it is used.
- The one call that changes anything in Hevy is `PUT /v1/routines/{id}`, and only `/proposals/{id}/apply` makes it. It needs the
  user's browser session, so no AI app can reach it.
