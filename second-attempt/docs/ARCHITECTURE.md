# Second Attempt: architecture

> You miss a lift. Second Attempt finds where it broke, proposes one change to test,
> writes that test into your Hevy routine if you approve it, and later tells you honestly whether it worked.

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
        video never leaves the phone                    PostgreSQL (tokens encrypted)
```

`vision/` on the server is the same hand-off (`TrackedSet`) produced by OpenCV + ONNX Runtime with the full-size
plate detector. It is used by the evaluation harness and by an **explicitly opted-in** upload; the file is deleted
when the request ends.

## Technology decisions

| Asked for | Chosen | Why |
|---|---|---|
| React + TS | Vite SPA served by FastAPI | The app is client-side WASM/WebGL. SSR buys nothing; one origin makes cookies, CSRF and deployment simple. The Next.js app in `../frontend` is untouched. |
| PyTorch + ONNX Runtime | ONNX Runtime only | Nothing is trained here (Hevy terms 6e forbid it on their data), and every model ships as ONNX/TFLite. Removes ~2 GB from the image. |
| Pose | MediaPipe Pose Landmarker (Apache-2.0) | Only mature in-browser model that also returns metric 3D world landmarks. It runs at about 10 Hz, so analysis interpolates joints across at most 0.3 s and reports anything longer as missing. |
| Barbell | Lucas-Kanade in a TypeScript worker, started by a tap; optional RF-DETR near-plate detector (Apache-2.0) | Optical flow gives sub-pixel motion at full frame rate, which velocity needs. Tapping the plate always works. The int8 detector is a 53 MB download, so it runs on its own only once it is cached and is otherwise a button that states the size. |
| LLM | None | Hevy terms 5 require disclosure and retention guarantees for AI providers. The coach is an inspectable evidence engine; no Hevy data goes to an AI provider. |

## Modules and their interfaces

All types are in `api/second_attempt/contracts` (Pydantic) and generated into `web/src/contracts.gen.ts`.
`analysis/` and `intelligence/` are pure: no I/O, no clock except an argument, no import of storage/hevy.

| # | Module | Interface |
|---|---|---|
| 1 | Video ingestion | web `vision/ingest.ts`: `openVideo(file): Promise<VideoSource>`; server `vision.ingest.iter_frames(path, target_fps)` |
| 2 | Barbell tracking | web `vision/bar.ts` `BarTracker`; server `vision.bar.PlateTracker` |
| 3 | Pose | web `vision/pose.ts` `PoseEstimator` |
| 1-3 | Facade | web `vision/index.ts`: `trackSet(opts: TrackOptions): Promise<TrackedSet>`; server `vision.track_video(path, lift, ...) -> TrackedSet` |
| 4 | Reconstruction | `analysis.reconstruction.reconstruct(tracked, trajectory) -> Reconstruction \| None` |
| 5 | Rep segmentation | `analysis.segmentation.segment(trajectory, lift) -> list[RepWindow]` |
| 6 | Biomechanics | `analysis.biomechanics.measure_reps(tracked, trajectory, windows) -> tuple[list[Rep], SetMetrics]` |
| 7 | History retrieval | `intelligence.history.similar_sets(workouts, templates, lift, load_kg, reps, limit=5) -> list[SimilarSet]` |
| 8 | Comparison | `analysis.comparison.compare(trajectory, reps, reference=None) -> RepComparison \| None` |
| 9 | Failure analysis | `analysis.failure.explain(lift, trajectory, reps, metrics, comparison, load_kg, history) -> FailureAnalysis` |
| 4-9 | Facade | `analysis.analyse_set(req: AnalyseRequest, *, id: str, now: datetime, reference: SetAnalysis \| None = None, history: list[SimilarSet] = []) -> SetAnalysis` |
| 10 | Experiments | `intelligence.experiments.design(analysis, progress, templates, now, id) -> Experiment \| None`; `.observe(exp, workouts, analyses, templates) -> Experiment`; `.conclude(exp) -> ExperimentResult` |
| 11 | Progress | `intelligence.progress.lift_progress(workouts, templates, lift, today) -> LiftProgress` |
| 12 | Competition | `intelligence.meet.plan(req, progress: dict[Lift, LiftProgress], seed=7) -> MeetPlan` |
| 13 | Coaching | `intelligence.coach.brief(workouts, templates, progress, analyses, experiments, now) -> CoachBrief` |
| - | Lift mapping | `intelligence.lifts.classify(template: ExerciseTemplate) -> Lift \| None` |
| - | Routine edits | `intelligence.routine_edits.apply_changes(routine, changes) -> Routine` (pure) |

## HTTP API (all under `/api`)

Session cookie `sa_session` (HttpOnly, Secure, SameSite=Lax). Every non-GET needs header `X-CSRF-Token` = `Session.csrf_token`,
except `/auth/demo` and the webhook. Errors: `ApiError` body with a proper status.

| Method + path | Body → response |
|---|---|
| GET `/session` | → `Session` |
| GET `/auth/hevy/start?measurements=0\|1` | 302 to hevy.com (state cookie) |
| GET `/auth/hevy/callback` | 302 to `/?connected=1` or `/?auth_error=<code>` |
| POST `/auth/demo` | → `Session` (synthetic lifter, `is_demo`) |
| POST `/auth/logout` | → 204 (session only) |
| POST `/auth/disconnect` | → 204, deletes tokens and ALL data of the user |
| PATCH `/me` | `{units}` → `Session` |
| GET `/me/export` | → JSON download |
| POST `/sync` | → `SyncResult` |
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
| POST `/hevy/webhook` | signed `workout.created` |
| GET `/healthz` | → `{status}` |

## Data rules (from the Hevy developer terms, read 2026-12-25)

- 6(e) no training, fine-tuning or improving models on Hevy data. There is no training code in this directory.
- 6(d) no cross-user combination. Every storage call takes `user_id`; no query aggregates over users.
- 9 deletion on disconnect: `ON DELETE CASCADE` from `users`; a 401 `invalid_grant` on refresh triggers the same purge.
- 7/8 data minimisation: body measurements are fetched only after a separate explicit consent, and only weight is stored.
- 11 "for Hevy", independent companion; no Hevy logo.
- Tokens: Fernet-encrypted, never logged, never sent to the browser. Refresh tokens are single-use: row lock around refresh, persist before use.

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
