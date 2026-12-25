# Evaluation

What we measured, how to repeat it, and what it does not show. Every number comes from one run of `eval.run`, whose full output is
in [`eval/results/report.md`](../eval/results/report.md) and `eval/results/results.json`.

## Reproduce

```
python scripts/fetch_models.py                 # 240 MB, checksums pinned
python -m eval.run --out eval/results          # from second-attempt/, needs ffmpeg; several minutes on 4 cores
python -m eval.check                           # fails when a number is worse than eval/thresholds.json
python -m eval.run --skip-pixels --out /tmp/e  # the maths only, no models or ffmpeg
```

Seeds are fixed. Compute times are not reproducible: this run shared its machine with other jobs.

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
| noise 8 px | 100% | 93% | 32 | 87% | 9.2 |
| 15 fps | 100% | 98% | 15 | 100% | 1.9 |
| one 0.2 s gap | 100% | 89% | 13 | 98% | 2.6 |
| one 0.5 s gap | 68% | 54% | 13 | 97% | 1.9 |
| one 1.0 s gap | 35% | 50% | 12 | 98% | 2.0 |
| walkout and rerack | 100% | 96% | 12 | 99% | 1.6 |

The analysis was improved while looking at these results, so we repeated the numeric level with two seeds that were not used
before (7001 and 9133). Both pass every threshold. At baseline 94% and 96% of misses were called failed, with 98% and 97% of
velocities within 2 sigma. No rep was invented and no made rep was called failed. With 8 px of noise the rep count was right in 97% and
99% of sets.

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

In all 12 clips both reps were found and the miss was called a miss. No frame was tracked on a wrong object. While a person covered the plate (13 frames) the tracker reported nothing in 13 of them. A made rep was called failed 0 times in 4497 simulated makes, and a
missed rep was called made once in 571 misses.

The server took 2 to 6 seconds of compute per second of video on a busy CPU, so a 30 second set takes minutes.

## What goes wrong

- **Losing the bar for half a second or more costs reps.** With one 0.5 s gap inside a rep, only 68% of sets had the
  right rep count, and with a 1 s gap 35%. The analysis drops the rep instead of guessing it, and warns that a rep may be hidden,
  with the time. In a separate run of 225 sets with a gap of 0.5 s or more over a rep, all 225 were flagged.
- **Noise.** From 4 px of position noise the stated velocity uncertainty is still slightly too small: 90% of velocities fall within
  2 sigma, where about 95% should, and 87% at 8 px. The height of the sticking point is worse: 71% at 4 px. The app warns when the
  track is noisy, but at 2 px (87% for that height) it does not.
- **Misses are not always recognised.** At baseline 93% of missed reps are called failed. The others are called
  uncertain.
- **Hand shake can become velocity.** The tracker does not remove camera movement. In our one shaky clip the velocity error was
  4 mm/s, but an earlier version of the analysis got 24 mm/s on the same clip, so one clip does not settle it. Use a tripod or lean the
  phone on something.
- **Velocity has a small bias**, +6 mm/s at baseline and in the other direction at 15 fps. It is not corrected.
- **The detector box runs slightly large**, by up to 2%, which makes velocities too small by the same share. The reported scale
  uncertainty includes this.
- **A post in front of the plate** pulls the centre sideways by a few pixels. Vertical velocity was not affected much.

## Limits

- All ground truth is synthetic. We have **not** compared against a linear encoder, a force plate or motion capture, so
  this is not a validation of accuracy in a gym.
- **No real footage was evaluated.** On Hugging Face we found one set of real lifting clips with a stated licence that
  matched, and it is non-commercial only (CC BY-NC 3.0), which may not fit a prize competition. Others had no usable
  licence. A CC0 project on GitHub looked promising but could not be opened from the build environment.
- The nearest substitute was one photorealistic clip made by a video generator (`linoyts/wan_doing_single_squat`, clip 1,
  Apache-2.0), seen about 45 degrees from the front. It has no ground truth. The tracker followed the plate in 52 of 81
  frames and stopped when the plate left the picture. We looked at six frames, and in the four with a track the circle
  sat on the plate. This shows the detector is not limited to our own drawings, and nothing more.
- The detector's authors report 1.05 px mean centre error on 12 of their own weightlifting videos. We did not repeat it.
- One clip per scene is a small sample. A 100% in the pixel table means one set, not a rate.
- Pose is not evaluated. The server returns none; the browser's MediaPipe pose has not been compared with a reference here.
- Bench press and deadlift are covered at the numeric level only. The renderer draws squats.
- The browser tracker is a separate implementation. These pixel numbers apply to the server tracker only.

## The demo clip

`python -m eval.demo` renders `web/public/demo/squat-synthetic.webm` and `.mp4` (labelled "Synthetic clip" in the picture)
and tracks it. The bar in `api/second_attempt/demo/tracked_demo.json` is what the tracker measured in the compressed video.
The pose in it was not tracked: it is the rig that drew the figure, marked `synthetic-rig`.
