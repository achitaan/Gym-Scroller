# Ghost Mode

Compare a repetition with an earlier version of itself: synchronised video overlay, bar paths, speed curves, and
a divergence engine that finds the first sustained moment where the two reps part ways.

Module 8 (movement comparison) of `ARCHITECTURE.md`, across recordings. `analysis/comparison.py` in the host compares
reps inside one analysed set; Ghost Mode compares video against video and adds playback, bands and correction.

## Run it

From `second-attempt/`:

```
make -f Makefile.ghost install models    # python env, plate detector (Apache-2.0) and pose model
make -f Makefile.ghost api               # http://localhost:8000/api/ghost
make -f Makefile.ghost web               # http://localhost:5174
make -f Makefile.ghost test
make -f Makefile.ghost eval
```

"Load demo lifts" renders synthetic clips and sends them through the same pipeline as an upload. They are labelled Demo.
The first load takes a few minutes on a 4-core CPU: two of the five clips were ready after 92 s.

### Mounting in the host app

```python
from second_attempt.ghost.routes import router, get_owner
app.include_router(router)
app.dependency_overrides[get_owner] = signed_in_user_id     # required: scopes every row and file
```

```tsx
const GhostMode = lazy(() => import("@/ghost"));   // <GhostMode csrfToken={session.csrf_token} />
```

The host enforces CSRF. Call the service's delete for every recording of a user on account disconnect.

## Pipeline

```
upload ─ ingest ─ vision ─────────────── motion ──────────── sync ─────────── UI
         H.264    detect, track,          Kalman/RTS on      raw-time pairs,   two videos, one clock
         no audio stabilise, rectify,     RAW timestamps,    divergence,
         no GPS   calibrate               reps, phases       band, joints
```

Import direction is one way and enforced by `tests/ghost/test_contracts.py`.

## Invariants

1. **Time is never warped in place.** `t` is the container timestamp. Variable frame rate is handled, not assumed away.
2. **Velocity is never computed from aligned data.** Velocity and acceleration are states of a smoother that runs on
   raw timestamps before any comparison exists. Alignment returns pairs of raw times; speed is looked up there.
   A test compares a rep with a copy of itself at half speed: the curves must differ by a factor of two.
3. **Metres need calibration.** Shown only when the scale is known within 5 % (1 sigma). Otherwise plate diameters,
   otherwise pixels within one recording, and the UI says why.
4. **A gap is a gap.** Frames where the plate was hidden are marked predicted, drawn dashed and carry a growing sigma.
   They cannot start, confirm or lengthen a divergence.

## Computer vision: what was considered

| Technique | Used | Why |
|---|---|---|
| Pretrained detector | RF-DETR near-plate (ONNX, Apache-2.0) | Trained on exactly this object: the near plate of a working bar. Finds the plate and re-finds it after occlusion. Weights are SHA-256 checked. |
| Classical detector | Hough circles + ellipse and concentric checks | Works with no downloads. Weaker with clutter; health endpoint and `bar_model` tell which one ran. |
| Optical flow | Pyramidal Lucas-Kanade, forward-backward check, RANSAC similarity | Sub-pixel motion between detections, which speed needs. Detector boxes jitter too much to differentiate. |
| Template matching | Rotation-compensated NCC with a sub-pixel peak | Stops flow drift. |
| Kalman filter | Constant acceleration, gated | Rejects jumps, coasts through short occlusion. |
| Feature matching | Background keypoints to a keyframe, RANSAC | Camera pan and shake, with plate and people masked out. |
| Segmentation models | Not used | A mask gives a noisier plate centre than a rim fit and costs more per frame on a CPU. |
| Pose | MediaPipe Pose Landmarker | Same 33 landmarks as the host's browser pipeline. |

Perspective: the plate is a circle, so its ellipse gives the camera angle. Up to about 35 degrees the path is
corrected; beyond that the clip is flagged. Four clicked points on a real rectangle give a full homography.

When tracking is unsure it says so. Each doubtful stretch becomes a review span with the most useful frame to click,
and a click is a hard anchor that re-tracks outward in both directions. Rep boundaries can be edited by hand.

## Synchronisation

| Mode | Axis | Pairing |
|---|---|---|
| Real time | seconds from the start of the drive | Slope exactly 1. The ghost keeps its own speed and holds when it finishes. |
| Position | height, 0-100 % of the drive | First time each bar reaches that height. A missed rep is measured against the completed rep's travel, so it stops at, say, 46 %. |
| Phase | descent, pause, drive | Dynamic time warping inside each phase only: Sakoe-Chiba band of 25 %, local slope 1/4 to 4, ends pinned. |
| Reference band | height | Median and MAD of at least 3 comparable reps, widened for small samples. Outlier reps are dropped with a reason. |

## Divergence

Channels: vertical, horizontal, elapsed time, speed, acceleration. For each:

- `z = difference / hypot(sigma, floor / 2)`. Sigma combines tracking noise of both reps, timing error of the
  sync itself, and scale error, which cancels when both reps come from one recording. The floor is the smallest
  difference worth talking about (2 cm height, 1.5 cm drift, 0.06 m/s, 0.08 s, 0.8 m/s²).
- An event must keep its sign for at least 0.1 s or 5 % of the drive, and exceed a threshold corrected for how many
  independent looks the clip offers.
- Crossing a threshold is late by construction, so the start is traced back by fitting a hinge. It is
  reported with its own uncertainty.

The result describes a difference. It does not say why it happened or whether it is bad.

## Privacy

The host promises that video stays on the phone unless the lifter opts in. Ghost Mode needs both videos, so uploading
requires an explicit consent (`consent=true`, refused otherwise). Audio and metadata, including location, are stripped;
the original is deleted after conversion; files stay on this server's disk; deleting a recording deletes all of it.
No Hevy data is used here and nothing is trained.

## Evaluation

`eval/ghost/run_eval.py` writes `eval/ghost/REPORT.md`; every number quoted about this module comes from there.
Synthetic and real results are reported separately. The real set is annotated frame by frame by an AI model looking
at the images, **not by a person**; `eval/ghost/annotate.html` lets you check it or add your own clips.
Footage is not in the repository: `fetch_clips.py` downloads it from its sources.

## Known limits

`eval/ghost/REPORT.md` has the measurements. The ones that matter most in use:

- Small differences are missed. In real time a 0.10 m/s slowdown is found in about a third of synthetic pairs, and a
  2 cm drift never; 0.20 m/s and 4 cm are found in at least 93 %. "No difference" means none this footage can show.
- The start of a real deadlift was placed up to 0.27 s early, which shifts real-time comparisons. The start mark can
  be dragged in "Correct tracking".
- Pauses of about 0.25 s are often not reported as pauses.
- There is no real bench press in the evaluation set, and only one real failed rep.
- Playback was tested in Chromium only, not in Safari or on a phone.

- One camera sees one plane. Bar tilt, rotation and movement towards the camera are invisible.
- Joint angles are 2-D projections from a pose model, about 5 degrees or worse, and depend on the camera angle.
- Metres assume a 450 mm plate unless told otherwise. A smaller plate entered as 450 mm scales every length wrongly.
- Two recordings from clearly different angles are not comparable in horizontal drift.
