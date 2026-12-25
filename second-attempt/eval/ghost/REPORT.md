# Ghost Mode evaluation

Generated 2026-12-25 07:07 UTC on x86_64, 4 cores, Python 3.13.18 (quick). Written by `run_eval.py`.

Brackets are 95 % bootstrap intervals (whole clips or trials are resampled, not frames). With few clips they are rough. Synthetic results show what the code does under known conditions. They do not show how it does in a gym: that is the real section, which is small.

## What is not good enough

- Synthetic video, yaw 30: p95 centre error 5.2 % of the plate diameter.
- Real, ojas_deadlift_275: p95 centre error 10.16 % of the diameter.
- Real, ojas_deadlift_handheld: outcome (annotated, found) = [['completed', 'uncertain']].
- Divergence, real_time, velocity -0.05: misses 92 %.
- Divergence, real_time, velocity -0.10: misses 69 %.
- Divergence, real_time, velocity -0.10: 21 % report an onset more than 0.1 s before the change exists.
- Divergence, real_time, horizontal +0.01: misses 100 %.
- Divergence, real_time, horizontal +0.02: misses 100 %.
- Divergence, position, velocity -0.05: misses 77 %.
- Divergence, position, horizontal +0.01: misses 100 %.
- Divergence, position, horizontal +0.02: misses 100 %.

## Real footage

Started 2026-12-25 07:04 UTC, took 93 s, quick run. Load average on 4 cores: 2.6 at the start, 2.7 at the end. Above 4, other jobs were competing and the runtimes are too high.

Reference positions and rep boundaries were made by an AI looking at enlarged frames one by one, without seeing tracker output. **No human has checked them.** On repeated frames the annotation differs from itself by 1.5 to 2.2 px (median, about 1 to 1.5 % of the diameter), so errors below that cannot be told apart. Boundaries are good to about 2 frames (67 ms). There is no real bench press: no public side-view clip with a visible plate was found.

| clip | lift | frames | median error, % diameter | p95 | constant offset x, y % | median without it | on wrong object | coverage | reps found / annotated | start error ms | end error ms | outcome annotated > found |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| amadeu_squat_a | squat | 19 | 2.33 | 4.85 | [0.34, 1.54] | 1.36 | 0 | 1.0 | 2 / 2 | [-22.6, -16.2] | [37.9, 23.9] | completed > completed, completed > completed |
| amadeu_squat_b | squat | 20 | 2.07 | 5.53 | [-0.48, -0.95] | 1.65 | 0 | 1.0 | 2 / 2 | [-20.6, -0.8] | [44.7, 1.4] | completed > completed, completed > completed |
| amadeu_squat_fail | squat | 16 | 2.09 | 3.41 | [-0.26, 0.47] | 2.27 | 0 | 1.0 | 1 / 1 | [21.4] | [-13.3] | failed > failed |
| marticles_squat | squat | 18 | 1.01 | 1.62 | [-0.77, -0.23] | 0.71 | 0 | 1.0 | 3 / 3 | [1.7, 18.6, 30.7] | [47.5, 44.0, 70.1] | completed > completed, completed > completed, completed > completed |
| neython_squat | squat | 16 | 1.7 | 8.11 | [-0.96, 0.08] | 1.32 | 0 | 1.0 | 2 / 2 | [6.8, 6.3] | [39.7, 19.3] | completed > completed, completed > completed |
| ojas_deadlift_275 | deadlift | 11 | 7.61 | 10.16 | [3.91, -6.74] | 1.43 | 0 | 1.0 | 1 / 1 | [-266.7] | [5.0] | completed > completed |
| ojas_deadlift_285 | deadlift | 14 | 1.06 | 2.45 | [-0.61, -0.23] | 0.86 | 0 | 1.0 | 1 / 1 | [-145.9] | [144.4] | completed > completed |
| ojas_deadlift_handheld | deadlift | 9 | 1.1 | 2.73 | [-0.88, -0.5] | 0.63 | 0 | 1.0 | 1 / 1 | [-76.9] | [43.8] | completed > uncertain |
| persheshow_deadlift | deadlift | 18 | 1.63 | 2.38 | [-1.17, 0.31] | 1.03 | 0 | 1.0 | 2 / 2 | [-11.0, -82.3] | [233.9, 40.3] | completed > completed, completed > completed |

All clips: median error 1.67 [1.30, 2.30] % of the diameter, p95 7.58 [3.22, 9.05] %, 89 % [67, 99] of frames within 5 %. Exact rep count 100 % [100, 100]. Concentric start MAE 49 [18, 89] ms, end MAE 54 [30, 90] ms. Outcome accuracy 93 % [80, 100] (n = 15).

## Synthetic video: tracking

Started 2026-12-25 07:05 UTC, took 88 s, quick run. Load average on 4 cores: 2.7 at the start, 2.3 at the end. Above 4, other jobs were competing and the runtimes are too high.

Rendered clips with exact truth, one rep each. Clean graphics are easier than a gym.

| condition | clips | median px | median % diameter | p95 % | median % without constant offset | coverage | wrong object | recovery s | seen while hidden | velocity RMSE m/s | bias m/s | start error ms | ms/frame |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 3 | 0.32 [0.18, 0.75] | 0.29 [0.16, 0.71] | 0.83 [0.29, 1.06] | 0.16 [0.11, 0.31] | 100 % [100, 100] | 0 | - | n/a | 0.0094 (m) | 0.0001 | [-1.3, -1.5, 9.8] | 45 [44, 47] |
| yaw 30 | 1 | 5.92 | 5.13 | 5.23 | 0.24 | 100 % | 0 | - | n/a | 0.0141 (m) | -0.0 | [-6.8] | 50 |
| yaw 45 | 1 | 2.40 | 2.07 | 2.16 | 0.16 | 100 % | 0 | - | n/a | 0.0145 (plate) | 0.0001 | [-15.4] | 54 |
| occlusion 0.5 s | 1 | 0.21 | 0.19 | 0.32 | 0.11 | 96 % | 0 | [0.033] | 12 % | 0.01 (m) | 0.0001 | [-15.7] | 63 |
| shake 20 px + pan 60 px | 1 | 0.19 | 0.17 | 0.29 | 0.09 | 100 % | 0 | - | n/a | 0.0077 (m) | -0.0001 | [21.2] | 54 |
| dark + noise | 1 | 0.48 | 0.42 | 1.00 | 0.30 | 100 % | 0 | - | n/a | 0.0212 (m) | -0.0015 | [-113.2] | 71 |
| black plate | 1 | 0.26 | 0.23 | 0.39 | 0.12 | 100 % | 0 | - | n/a | 0.0132 (m) | -0.0002 | [0.2] | 56 |

Bar model used: rfdetr-near-plate.

## Synthetic trajectories: velocity

Started 2026-12-25 06:57 UTC, took 42 s, full run. Load average on 4 cores: 9.1 at the start, 7.3 at the end. Above 4, other jobs were competing and the runtimes are too high.

| condition | RMSE m/s | bias m/s | peak velocity bias % | inside 1 sigma (ideal 68 %) | inside 2 sigma (ideal 95 %) |
|---|---|---|---|---|---|
| noise 0.3 px | 0.0071 [0.0067, 0.0075] | 0.0000 [-0.0000, 0.0001] | 0.2 [0.0, 0.5] | 75 % [74, 76] | 96 % [96, 97] |
| noise 1 px | 0.0135 [0.0127, 0.0143] | 0.0001 [-0.0001, 0.0002] | 0.2 [-0.3, 0.7] | 73 % [72, 74] | 95 % [95, 96] |
| noise 2 px | 0.0194 [0.0184, 0.0205] | 0.0001 [-0.0001, 0.0003] | 0.2 [-0.5, 0.9] | 70 % [69, 72] | 95 % [94, 95] |
| 1 px, 60 fps | 0.0112 [0.0107, 0.0118] | 0.0000 [-0.0001, 0.0001] | 0.2 [-0.2, 0.5] | 74 % [73, 75] | 96 % [95, 96] |
| 1 px, vfr | 0.0130 [0.0123, 0.0136] | -0.0000 [-0.0002, 0.0001] | -0.0 [-0.4, 0.4] | 74 % [74, 75] | 96 % [95, 96] |
| 1 px, 0.4 s occlusion | 0.0139 [0.0132, 0.0147] | -0.0001 [-0.0003, 0.0001] | -0.5 [-1.1, -0.0] | 72 % [71, 74] | 95 % [95, 96] |

## Synthetic trajectories: reps

Started 2026-12-25 06:55 UTC, took 107 s, full run. Load average on 4 cores: 10.5 at the start, 9.7 at the end. Above 4, other jobs were competing and the runtimes are too high.

Sets of 1 to 3 reps, 35 % end in a failure. No walk-outs or re-racks are simulated.

| lift | sets | exact count | precision | recall | F1 | start MAE ms | start bias ms | end MAE ms | failed found | failed called completed | completed found |
|---|---|---|---|---|---|---|---|---|---|---|---|
| squat | 120 | 100 % [100, 100] | 1.0 | 1.0 | 1.0 | 35 [31, 39] | -31 [-35, -27] | 35 [30, 40] | 100 % [100, 100] | 0 % [0, 0] | 100 % [100, 100] |
| bench | 120 | 100 % [100, 100] | 0.9956 | 0.9956 | 0.9956 | 46 [40, 52] | -43 [-49, -37] | 52 [46, 58] | 100 % [100, 100] | 0 % [0, 0] | 100 % [100, 100] |
| deadlift | 120 | 100 % [100, 100] | 1.0 | 1.0 | 1.0 | 38 [33, 44] | -29 [-36, -23] | 32 [27, 37] | 98 % [93, 100] | 0 % [0, 0] | 100 % [100, 100] |

## Synthetic trajectories: synchronisation

Started 2026-12-25 06:56 UTC, took 41 s, full run. Load average on 4 cores: 9.7 at the start, 9.1 at the end. Above 4, other jobs were competing and the runtimes are too high.

Two reps with the same velocity profile, stretched by 0.7 to 1.4 in time, so the match for every moment is known.

| lift | pairs | start mismatch ms (mean) | p95 | position mode ms (median) | p95 | phase mode ms (median) | p95 | compare ms real / position / phase | errors |
|---|---|---|---|---|---|---|---|---|---|
| squat | 40 | 49 [33, 71] | 153 [81, 337] | 3 [3, 4] | 17 [13, 29] | 5 [4, 5] | 18 [14, 24] | 13 / 24 / 58 | 0 |
| bench | 40 | 57 [39, 79] | 188 [90, 307] | 5 [4, 6] | 23 [19, 34] | 6 [5, 7] | 24 [18, 33] | 14 / 20 / 47 | 0 |
| deadlift | 40 | 45 [34, 58] | 126 [85, 155] | 3 [2, 4] | 18 [12, 21] | 4 [3, 5] | 16 [12, 19] | 12 / 21 / 36 | 0 |

## Synthetic trajectories: where two reps start to differ

Started 2026-12-25 06:59 UTC, took 211 s, full run. Load average on 4 cores: 3.7 at the start, 6.2 at the end. Above 4, other jobs were competing and the runtimes are too high.

The change starts at zero size and needs 0.12 to 0.24 s to grow, so some delay is certain. An onset reported more than 0.1 s before the change exists counts as an early alarm, not as a detection.

### real_time

Alarm on two recordings of the same rep: 0 % [0, 0]. Alarm on a rep that differs by at most 3 % in duration and 4 mm in drift: 0 % [0, 0].

| injected change (m/s or m) | detected | early alarm | delay ms (median) | p95 ms | right channel |
|---|---|---|---|---|---|
| velocity -0.05 | 8 % [3, 15] | 1 % | 346 [31, 1459] | 1478 [455, 1497] | 100 % [100, 100] |
| velocity -0.10 | 31 % [21, 41] | 21 % | -40 [-67, 24] | 699 [78, 977] | 100 % [100, 100] |
| velocity -0.20 | 93 % [88, 99] | 5 % | 8 [-5, 22] | 83 [72, 87] | 100 % [100, 100] |
| velocity -0.30 | 95 % [89, 99] | 5 % | 28 [20, 37] | 82 [71, 84] | 100 % [100, 100] |
| horizontal +0.01 | 0 % [0, 0] | 0 % | n/a | n/a | n/a |
| horizontal +0.02 | 0 % [0, 0] | 0 % | n/a | n/a | n/a |
| horizontal +0.04 | 100 % [100, 100] | 0 % | 47 [41, 49] | 71 [61, 76] | 100 % [100, 100] |
| horizontal +0.08 | 100 % [100, 100] | 0 % | 68 [64, 71] | 91 [80, 97] | 100 % [100, 100] |

### position

Alarm on two recordings of the same rep: 0 % [0, 0]. Alarm on a rep that differs by at most 3 % in duration and 4 mm in drift: 0 % [0, 0].

| injected change (m/s or m) | detected | early alarm | delay ms (median) | p95 ms | right channel |
|---|---|---|---|---|---|
| velocity -0.05 | 23 % [13, 32] | 1 % | 25 [14, 51] | 110 [53, 228] | 100 % [100, 100] |
| velocity -0.10 | 64 % [52, 73] | 7 % | 18 [2, 44] | 94 [76, 224] | 100 % [100, 100] |
| velocity -0.20 | 96 % [91, 99] | 4 % | 7 [-5, 20] | 76 [58, 100] | 100 % [100, 100] |
| velocity -0.30 | 95 % [89, 99] | 5 % | 7 [1, 15] | 56 [46, 61] | 100 % [100, 100] |
| horizontal +0.01 | 0 % [0, 0] | 0 % | n/a | n/a | n/a |
| horizontal +0.02 | 0 % [0, 0] | 0 % | n/a | n/a | n/a |
| horizontal +0.04 | 99 % [96, 100] | 1 % | 31 [29, 35] | 60 [52, 66] | 100 % [100, 100] |
| horizontal +0.08 | 100 % [100, 100] | 0 % | 60 [57, 63] | 85 [77, 88] | 100 % [100, 100] |

## Known limits

- Reported by the author of the motion module, not measured by this script: a 0.25 s pause is often not reported (found in 12 of 15 cases at 0.5 px noise, 5 of 15 at 1 px); peak speed reads up to 8 % low at 3 px noise; a lone deadlift that fails near the top is called uncertain.
- The tracker follows the outline of the whole plate stack. From an angle, that is a constant offset from the centre of the front face. It does not change velocity or path shape, so both errors are listed.
- The synthetic drive starts abruptly (speed grows like time to the power 0.6 to 0.85). Real starts are softer, so the boundary errors of the two sections are not interchangeable.
- Real clips: 9, from 5 sources, mostly squats and deadlifts by a few lifters. One failed rep.
- Joint angles and pose are not evaluated: there is no pose truth for the real clips.

## Rules

- No threshold is tuned by this script. If one is changed because of the real clips, those clips are no longer a test set and this report has to say so.
- Real footage is not in the repository. `fetch_clips.py` rebuilds it from pinned commits.
- `annotate.html` lets a person check or replace the annotations. It writes the same format.
