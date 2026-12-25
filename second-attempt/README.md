# Second Attempt

You missed the lift. Find out where, then fix one thing.

In a powerlifting meet you get three attempts. The second one is where you respond to what just happened. This app does the
same for training: film a squat, bench or deadlift, see where the bar slowed, test one change through your Hevy routine, and
find out whether it worked.

An independent companion for [Hevy](https://www.hevyapp.com). Not made or endorsed by Hevy.

## What it does

1. **Film.** The bar and your pose are tracked in the browser. The video stays on the phone; only coordinates are sent.
2. **Find the break.** Rep by rep bar speed with uncertainty, the sticking point, the bar path, an estimated 3D view, and your
   missed rep against your own best rep. Explanations are ranked with evidence for and against.
3. **Test one fix.** A personal experiment with its question, metric and pass mark fixed before it starts. You see the exact
   edit to your Hevy routine and nothing is written until you press Apply.
4. **Read the result.** Later sessions are compared with the trend you were already on, so ordinary progress is not credited to
   the change. "Too close to call" is a normal answer.
5. **Plan the platform.** Nine attempts with make chances from a simulated meet, and what to do after a missed opener.

Whatever cannot be measured is shown as missing, with the reason.

## Run it

Needs Python 3.12+, Node 22+.

```bash
python3 -m venv .venv && .venv/bin/pip install -e "api[dev]"
```

```bash
node scripts/fetch_web_models.mjs && (cd web && npm ci && npm run build)
```

```bash
cd api && ../.venv/bin/uvicorn second_attempt.main:app
```

Open <http://localhost:8000> and choose **Try with a synthetic lifter**. Everything there is generated and marked as synthetic;
it runs through the same code as real data. To connect Hevy, follow [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

Tapping the plate always works. To add the optional **Find plate** button, build the detector's browser copy (the Docker
image does this for you):

```bash
.venv/bin/pip install onnx onnxruntime && .venv/bin/python scripts/fetch_models.py && .venv/bin/python scripts/quantise_plate.py
```

Then build the web app again.

## Test it

```bash
cd api && ../.venv/bin/pip install -e ".[vision,dev]" && ../.venv/bin/pytest
```

```bash
cd web && npm test
```

With the server running, walk the whole loop in a browser (needs Playwright):

```bash
node web/e2e/smoke.cjs http://localhost:8000
```

## Read more

- [Architecture, interfaces and data rules](docs/ARCHITECTURE.md)
- [Evaluation: method, numbers and what goes wrong](docs/EVALUATION.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Competition checklist](docs/COMPETITION.md)

## Third-party models

| Model | Licence | Used for |
|---|---|---|
| MediaPipe Pose Landmarker (Google) | Apache-2.0 | body landmarks, in the browser |
| [RF-DETR near-plate detector](https://huggingface.co/ds-hub-sochi/barbell-near-plate-rfdetr) | Apache-2.0 | finding the plate |

No model is trained or tuned here, on Hevy data or any other user data. The pose model is used as published. The browser copy of
the plate detector has its weights rounded to 8 bits, which needs no data; `scripts/quantise_plate.py` makes it.
