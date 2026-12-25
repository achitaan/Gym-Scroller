# Second Attempt: architecture

> You miss a lift. Second Attempt finds where the bar slowed, proposes one change to test,
> writes that test into your Hevy routine if you approve it, and later says whether it worked, or that it cannot tell.

The product is a loop, not a dashboard: **Film → Find the break → Test one fix → Read the result → Plan the platform.**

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
```

`vision/` on the server makes the same hand-off (`TrackedSet`) with OpenCV, ONNX Runtime and the full-size plate detector, but
without pose. The evaluation uses it. So does `POST /api/analyses/upload`, which needs `consent=true` and deletes the file when
the request ends. No screen of the app calls that endpoint today.

## Technology decisions

| Asked for | Chosen | Why |
|---|---|---|
| React + TS | Vite app served by FastAPI | The work happens in the browser, so rendering on the server buys nothing. One origin keeps cookies, CSRF and deployment simple. The Next.js app in `../frontend` is untouched. |
| PyTorch + ONNX Runtime | ONNX Runtime only | Nothing is trained here, and the plate detector is published as ONNX. |
| Pose | MediaPipe Pose Landmarker (Apache-2.0) | Runs in the browser and returns 3D landmarks in metres. It is sampled about 10 times a second. The analysis interpolates joints across gaps of up to 0.3 s and reports longer ones as missing. |
| Barbell | Lucas-Kanade optical flow in a TypeScript worker, started by a tap; optional RF-DETR near-plate detector (Apache-2.0) | Velocity needs sub-pixel motion on every analysed frame (30 a second), which optical flow gives. Tapping the plate always works. The detector and its runtime are a first download of 53 MB, so the app searches unasked only once they are cached. Until then the screen offers a button and states the size. |
| LLM | None | The coach is a set of rules whose steps the user can read. No Hevy data goes to an AI provider, so clause 5 of the Hevy terms has nothing to disclose. |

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
| - | Lift mapping | `intelligence.lifts.classify(template: ExerciseTemplate) -> Lift \| None` |
| - | Routine edits | `intelligence.routine_edits.apply_changes(routine, changes) -> Routine` (pure) |

## HTTP API (all under `/api`)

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
| POST `/hevy/webhook` | `workout.created`, checked against the `Hevy-Signature` header → `{ok}`; the workout is fetched after answering |
| GET `/healthz` | → `{status}`; also at `/healthz` without `/api` |

## Data rules (from the Hevy developer terms, read 2026-12-25)

- Clause 6(e), no training: there is no training code in this directory.
- Clause 6(d), no combining of users: user data is read and written through a `Repo` bound to one user id. No query aggregates
  over users.
- Clause 9, deletion: disconnecting deletes the user row, and every other table follows by `ON DELETE CASCADE`. The same happens
  when Hevy refuses to refresh the token because access was revoked. An error in our own credentials deletes nothing.
- Clauses 7 and 8, least data: body measurements are fetched only after a separate consent, and only the weight is stored.
- Clause 11, branding: "independent companion", no Hevy logo.
- Tokens are encrypted with Fernet, never logged and never sent to the browser. A refresh token works once, so a row lock guards
  the refresh and the new pair is saved before it is used.
- The one call that changes anything in Hevy is `PUT /v1/routines/{id}`, and only `/proposals/{id}/apply` makes it.

## Reused from Gym-Scroller

| From `backend/src/calculation_service.py` | Fate |
|---|---|
| `_smooth`, `_linear_detrend`, `_resample_to` | ported to `analysis/signal.py`; the detrend became `linear_trend`, used to find camera drift |
| `_trapz_integrate` | not needed: the camera measures position directly, so velocity is a derivative, not an integral |
| `_dtw_distance` | ported, extended with path recovery and a Sakoe-Chiba band |
| `_curve_features`, post-sticking gain, late velocity (LPVR) | ported to `biomechanics.py` (sticking region) and `comparison.py` |
| `_align_to_peak` | replaced by DTW with path recovery, which aligns the whole curve |
| Active-island rep segmentation, `min_len`/`min_gap` | idea kept; now runs on signed measured velocity with displacement gates |
| velocity loss % | kept |
| `_ReferenceProfiles` (stylised sine curves) | **dropped**: an invented ideal. The reference is now the lifter's own best rep |
| `rom_variability = np.random.uniform(...)` | **dropped**: fabricated. Now a real coefficient of variation |
| integrating \|acceleration\| | **not ported**: magnitude loses sign, so it cannot give velocity |
