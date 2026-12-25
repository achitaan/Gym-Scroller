# Evaluation

What we measured, how to repeat it, and what it does not show. The numbers come from one run of `eval.run`, unless the text says
otherwise. Its full output is in [`eval/results/report.md`](../eval/results/report.md) and `eval/results/results.json`.

## Reproduce

From this project's folder, with ffmpeg installed:

```bash
.venv/bin/pip install -e "api[vision]"
.venv/bin/python scripts/fetch_models.py                 # 240 MB, checksums pinned
.venv/bin/python -m eval.run --out eval/results          # several minutes on 4 cores
.venv/bin/python -m eval.check                           # fails when a number is worse than eval/thresholds.json allows
```

The maths only, without models or ffmpeg:

```bash
.venv/bin/python -m eval.run --skip-pixels --out /tmp/e && .venv/bin/python -m eval.check /tmp/e/results.json
```

Seeds are fixed, so a second run on the same library versions gives the same numbers. Compute times differ: this run shared its
machine with other jobs.

## What is tested

1. **Numeric level.** A simulator (`api/tests/analysis/simulate.py`) moves a bar along a velocity profile that is known
   analytically, adds noise, timing jitter, gaps and a random 2% scale error, and hands the positions to the
   analysis. 120 sets per condition, 12 conditions. No pixels are involved.
2. **Pixel level.** `eval/render.py` draws the same motion as a side-view squat: textured plates, a jointed figure, a gym
   background, motion blur, hand shake, sensor noise, H.264 compression. The server tracker sees only the video file. One
   clip with one made and one missed rep per scene, 12 scenes.
3. **Gate.** `eval/thresholds.json` holds limits looser than the measured values. They catch regressions. They are not
   accuracy claims.

## Results

Simulated positions (a selection; the baseline has 1 px noise at 30 fps):

| Condition | Rep count exact | Misses called failed | Mean velocity MAE, mm/s | Within 2 sigma | Sticking height MAE, % of ROM |
|---|---|---|---|---|---|
| baseline | 100% | 93% | 13 | 99% | 2.0 |
| noise 2 px | 100% | 98% | 15 | 96% | 2.8 |
| noise 4 px | 100% | 95% | 22 | 90% | 5.7 |
| noise 8 px | 100% | 93% | 32 | 87% | 8.9 |
| 15 fps | 100% | 98% | 15 | 100% | 1.9 |
| one 0.2 s gap | 100% | 89% | 13 | 98% | 2.1 |
| one 0.5 s gap | 68% | 54% | 13 | 97% | 1.8 |
| one 1.0 s gap | 35% | 50% | 12 | 98% | 2.0 |
| walkout and rerack | 100% | 96% | 12 | 99% | 1.6 |

The analysis was improved while looking at these results, so we repeated the numeric level with two seeds that were not used
before (7001 and 9133). Both pass every threshold. At baseline 94% and 96% of misses were called failed, with 98% and 97% of
velocities within 2 sigma. No rep was invented and no made rep was called failed. With 8 px of noise the rep count was right in 97% and
99% of sets. One missed rep in 1189 was called made.

Rendered video through the server tracker and the analysis (every scene):

| Scene | Coverage while visible | Centre RMSE, px | Scale error, % | Mean velocity MAE, mm/s |
|---|---|---|---|---|
| clean | 100% | 1.0 | -0.6 | 3 |
| 60 fps | 100% | 1.2 | -0.7 | 11 |
| black plate | 100% | 1.6 | -2.0 | 4 |
| dim and noisy | 100% | 2.4 | -2.0 | 5 |
| heavy compression | 100% | 1.6 | -1.1 | 3 |
| motion blur 1/30 s | 99% | 1.0 | -0.6 | 11 |
| shaky hands | 100% | 1.0 | -0.5 | 4 |
| plate small in shot | 100% | 1.5 | -1.8 | 3 |
| camera 25 degrees off | 100% | 1.0 | -0.5 | 4 |
| rack upright in front | 100% | 3.4 | -0.7 | 3 |
| person walks past | 98% | 1.0 | -0.6 | 3 |
| plates stored behind | 100% | 0.5 | -0.3 | 4 |

In all 12 clips both reps were found and the miss was called a miss. No frame was tracked on a wrong object. In the 13 frames where
a person covered the plate, the tracker reported nothing.

Over all simulated conditions, none of 4497 made reps was called failed, and one of 571 missed reps was called made.

The server took 2 to 5 seconds of compute per second of video on a busy CPU, so a 30 second set takes one to two and a half
minutes.

## The browser tracker

People use the tracker in the browser, not the one on the server. `python -m eval.browser.run` puts the same 12 rendered scenes
through it in Chromium, starting from one tap that misses the plate centre by about a quarter of the plate's radius. The full
tables are in [`eval/results/browser.md`](../eval/results/browser.md).

- In all 12 scenes both reps were found and the miss was called a miss. No frame was tracked on a wrong object.
- In 11 scenes the mean velocity error was 1 to 8 mm/s. The worst were 60 fps (8) and a rack upright in front of the plate (7).
- With the camera 25 degrees off, the plate looks like an ellipse. The app does not trust its size and gives no speeds until the
  lifter confirms the ring.
- Camera movement was measured from the background and removed in all 12. On the shaky clip, frame-by-frame speed error fell from 77 to
  6 mm/s. This handles movement sideways and up or down, not rotation or zoom.

## Are the tests, trends and meet odds honest?

`python -m eval.intelligence.run --out eval/results` simulates lifters whose true strength is known (160 per row, two seeds, about
15 seconds). The full tables are in [`eval/results/intelligence.md`](../eval/results/intelligence.md).

| Claim | Result |
|---|---|
| A change that does nothing is called helpful | 1 to 6% of tests |
| A real 5% gain is found, 6 sessions | 51 to 62%, and 34% when good and bad spells are large |
| A real 2.5% gain is found, 6 sessions | 11 to 24%. The usual answer is "too close to call" |
| A lifter who is not changing is called "no clear change" | 88 to 96% |
| A lifter gaining 0.5% a week is called "no clear change" | 32%, or 48% when training once a week |
| Predicted and simulated chance of making a lift | 83% and 83% |
| The same, for a log without any RPE | 45% and 71%: too cautious, and the plan says so |

A break of more than three weeks inside a test always ends without a verdict. So the app rarely credits a useless change, but it misses most small gains. How much lifters vary from day to day in this simulation is
our assumption, not a measurement.

## Is the app's own number in a call any good?

Before a heavy set the app says how likely you are to make it. `python -m eval.intelligence.calls` lets 400 simulated lifters per row plan
12 sets each, from easy to hopeless around their true strength.

| The app said about | Made, most sets logged with RPE | Made, never any RPE |
|---|---|---|
| 11 to 15% | 10% | 17% |
| 44% | 55% | 82% |
| 65% | 74% | 98% |
| 81% | 90% | 100% |
| 96% | 100% | almost never said |

- With RPE it is too careful by up to about ten points in the middle. Without RPE it is far too careful, because it cannot tell an easy set
  from a hard one. The page tells such a lifter.
- We did not tune the numbers to close this gap, because it depends on how our simulated lifters differ from real ones.
- The average error is 31 points with RPE and 38 without. Always saying the average chance gives 50. Zero is impossible, because each
  set is only made or missed.

## Does the named explanation match the cause?

After a set the app ranks explanations: a weak position, fatigue, the bar path, a load that is too heavy. `python -m eval.causes`
simulates sets with one known cause (90 per row) and counts how often that cause leads. The full tables are in
[`eval/results/causes.md`](../eval/results/causes.md).

- Made sets: the right one led in 76 to 100% of sets.
- Missed sets: a weak position always led when it was the cause. For the other causes it led far too often: the right one led in 29% of
  sets missed through fatigue, 13% missed through the bar path and 57% missed because the load was too heavy.
- A measured fact that does not fit an explanation takes 25% off its support. That raised the share over all rows from 59% to 68%. One
  row lost one set of 90, none lost more. The 25% was set by hand.

The app also says whether the leading explanation is settled. The rule: it needs at least twice the support of every other line, "this
clip cannot settle it" included, and a sticking point after a miss is never settled. The factor of two was set by hand and not tuned.

| In sets where a cause leads | Sets | The lead was right | The named runner-up was right |
|---|---|---|---|
| Settled | 124 | 100% | |
| Not settled | 456 | 60% | 19% |
| ... of these, a sticking point after a miss | 270 | 33% | 31% |
| ... of these, all others | 186 | 98% | 2% |

- **After a miss nothing was ever settled**, in 360 sets. All 124 settled sets were made sets.
- The exception for a sticking point is there because every missed rep stops somewhere, whatever stopped it. By the factor alone, 185
  of those 270 would have been settled, and the lead was right in only 49% of them. A factor of three would still give 68%.
- "Not settled" is too careful for all other leads: they were nearly always right.

How each cause looks in a video is our own idea, both in the simulator and in the rules. So this shows that the rules do what we
meant, not that they are right about real lifters. After a miss, the page says next to the finding that a sticking point comes out on top
too often. It also lists what speaks against each explanation, and says that a test
shows whether the fix helps, not whether the explanation was right.

## What goes wrong

- **Losing the bar for half a second or more costs reps.** With one 0.5 s gap inside a rep, only 68% of sets had the
  right rep count, and with a 1 s gap 35%. The analysis drops the rep instead of guessing it, and warns that a rep may be hidden,
  with the time. In a separate run of 225 sets with a gap of 0.5 s or more over a rep, all 225 were flagged.
- **Noise.** From 4 px of position noise the stated velocity uncertainty is still slightly too small: 90% of velocities fall within
  2 sigma, where about 95% should, and 87% at 8 px. The height of the sticking point is worse: 71% at 4 px. The app warns when the
  track is noisy, but at 2 px (87% for that height) it does not.
- **Misses are not always recognised.** At baseline 93% of missed reps are called failed. The others are called
  uncertain.
- **Hand shake can become velocity.** The server tracker does not remove camera movement. The browser tracker does, but only if
  it can follow the background in 95% of frames, and we tried one shaky clip. Use a tripod or lean the phone on something.
- **Velocity has a small bias**: +6 mm/s at baseline, +11 at 60 fps, +15 with 8 px of noise and -7 at 15 fps. It is not corrected.
- **The detector box runs slightly large**, by up to 2%, which makes velocities too small by the same share. The reported scale
  uncertainty includes this.
- **A post in front of the plate** pulls the centre sideways by a few pixels. Vertical velocity was not affected much.

## Limits

- All ground truth is synthetic. We have **not** compared against a linear encoder, a force plate or motion capture, so
  this is not a validation of accuracy in a gym.
- **No real footage was evaluated.** We found no real lifting clips with a licence that clearly allows this use.
- The nearest substitute was one photorealistic clip made by a video generator (Hugging Face dataset
  `linoyts/wan_doing_single_squat`, clip 1, Apache-2.0), seen about 45 degrees from the front. It has no ground truth. The tracker followed the plate in 52 of 81
  frames and stopped when the plate left the picture. We looked at six frames, and in the four with a track the circle
  sat on the plate. This shows the detector is not limited to our own drawings, and nothing more.
- The detector's authors report 1.05 px mean centre error on 12 weightlifting videos with machine-made labels. That was with a
  larger input size than we use, and they say an independent test is still to come. We did not repeat it.
- One clip per scene is a small sample. A 100% in the pixel table means one set, not a rate.
- Pose is not evaluated. The server returns none; the browser's MediaPipe pose has not been compared with a reference here.
- Bench press and deadlift are covered at the numeric level only. The renderer draws squats.

## The demo clip

`.venv/bin/python -m eval.demo` renders `web/public/demo/squat-synthetic.webm` and `.mp4` (labelled "Synthetic clip" in the picture)
and tracks it. The bar in `api/second_attempt/demo/tracked_demo.json` is what the tracker measured in the compressed video.
The body in it was not tracked: it is the rig that drew the figure, marked `synthetic-rig`.
