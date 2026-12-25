# Ghost Mode evaluation

Generated 2026-12-25 06:58 UTC on x86_64, 4 cores, Python 3.13.18 (full). Written by `run_eval.py`.

Brackets are 95 % bootstrap intervals (whole clips or trials are resampled, not frames). With few clips they are rough. Synthetic results show what the code does under known conditions. They do not show how it does in a gym: that is the real section, which is small.

## What is not good enough

- Nothing crossed the reporting limits in the suites that ran.

## Real footage

Not run.

## Synthetic video: tracking

Not run.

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

Not run.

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
