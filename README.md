# Second Attempt

You missed the lift. Find out where, then fix one thing. Bring your own Claude or ChatGPT to argue about it.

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
5. **Plan the platform.** Nine attempts with a make chance each, the total they are likely to add up to, and what to do after a
   missed opener.

6. **Bring your own AI.** Connect your Claude or ChatGPT account, with no API key. It reads what the camera measured and answers in
   its own app. It can leave a note, suggest a test or suggest a routine edit. It cannot apply anything: that button is yours.
   In a note it cannot type a measurement either. It points at one, and the app fills in the number.
7. **Call it first.** Before a heavy set you, the app and your AI each say how likely you are to make it, and nobody sees the
   others first. Your next Hevy workout decides who knows you best.
8. **Hear the lift.** Bar speed as a tone. Play your best rep, then the one you missed.

Whatever cannot be measured is shown as missing, with the reason.

## Run it

Needs Python 3.12+ and Node 22+. Run every block from this folder.

```bash
python3 -m venv .venv && .venv/bin/pip install -e "api[dev]"
```

```bash
(cd web && npm ci) && node scripts/fetch_web_models.mjs && (cd web && npm run build)
```

```bash
cd api && ../.venv/bin/uvicorn second_attempt.main:app
```

Open <http://localhost:8000> and choose **Try with a synthetic lifter**. Everything in that account is generated and marked as
synthetic. It runs through the same analysis code as real data. To connect Hevy, Claude or ChatGPT, follow
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). Claude and ChatGPT need a public https address; `localhost` is not enough.

Tapping the plate always works. **Find plate** looks for it. Without the plate detector it searches for a round rim near your
wrists. With it, a detection model searches the whole picture. Build the detector once (the Docker image does this for you):

```bash
.venv/bin/pip install onnx onnxruntime && .venv/bin/python scripts/fetch_models.py && .venv/bin/python scripts/quantise_plate.py
```

Then build the web app again. The download is 240 MB; the result is one 38 MB file.

## Test it

```bash
cd api && ../.venv/bin/pip install -e ".[vision,dev]" && ../.venv/bin/pytest
```

```bash
cd web && npm test
```

With the server running, walk the whole loop in a browser. It needs Playwright, which is not a dependency of the app:

```bash
(cd web && npm install --no-save playwright && npx playwright install chromium) && node web/e2e/smoke.cjs http://localhost:8000
```

`web/e2e/` also holds checks for awkward clips (`clips.cjs`), accessibility (`a11y.cjs`), download size (`budget.cjs`), connecting an
AI app and deciding on what it suggests (`coach.cjs`), and the whole Hevy round trip against a stand-in server (`hevy.cjs`).

Add a folder name at the end to save three screenshots.

## Read more

- [Architecture, interfaces and data rules](docs/ARCHITECTURE.md)
- [Evaluation: method, numbers and what goes wrong](docs/EVALUATION.md)
- [Deployment](docs/DEPLOYMENT.md)
- [How to test it, for judges](docs/TESTING.md)
- [Hevy Labs submission kit](docs/COMPETITION.md)

## Models and licences

Two published models are used: the MediaPipe Pose Landmarker (Google) for body landmarks, and an
[RF-DETR near-plate detector](https://huggingface.co/ds-hub-sochi/barbell-near-plate-rfdetr) for finding the plate. Both are
Apache-2.0. Nothing is trained or tuned here, on Hevy data or any other user data. The browser copy of the detector is modified:
its weights are rounded to 8 bits, which needs no data.

All licences and notices: [THIRD_PARTY.md](THIRD_PARTY.md).
