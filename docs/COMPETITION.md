# Hevy Labs submission kit

Everything needed to enter Second Attempt in Hevy Labs. Copy the answers, check the list at the end, submit.

**Where this comes from.** The rules below are a summary that the entrant copied from the
[rules page](https://www.hevyapp.com/labs/rules/) on 25 December 2026. The page itself answers automated requests with a bot challenge,
so its full text was not checked here. We have not seen the questions in the intake form. If something here is unclear, the page
decides.

## The rules, and where we stand

| Rule | What it asks | Where we stand |
|---|---|---|
| 1 | 18 or older, with a Hevy account. **One category per project, one app per developer account** | You check the first. Enter **Best AI & Agents**, see below. Register one app only, also for your own tests |
| 2 | OAuth app, tested, **with the approval it needs**, submitted by **16 January 2027, 23:59 PST** | Built. Registering, testing and approval are still to do |
| 3, 4 | A creative integration. AI-assisted work and existing projects are allowed | Fits |
| 5 | Working access, **testing instructions**, documentation. Judges connect their own accounts | [TESTING.md](TESTING.md). Every account can open an example set, also one without a barbell lift in its log |
| 6 | You keep your code. Permissions for what others made | [THIRD_PARTY.md](../THIRD_PARTY.md): every model, font and package has a licence that allows this use |
| 7 | At most three awards and €5,000 for one project, of €11,000 | - |
| 8 | What the judges score | Next section |
| 9 | Community Choice: most genuine connected accounts by 19 January, 23:59 PST | Possible only after approval, because of the limit of 10 accounts. Never use made-up accounts |
| 10 | No plagiarism, misrepresentation, hidden data collection, exposed keys, going around the API, training on Hevy data, selling data | See the table at the end. The synthetic lifter is labelled on every page: say so in the form too |
| 12 | Winners on 20 January. Paid in euro by bank transfer after checks of eligibility, bank and tax details | Have them ready |
| 13 | You keep the project running afterwards. Access to the API is not guaranteed | Plan for the cost of the server |
| 14 | Help in the Hevy Discord and the developer portal | Two questions to ask are below |

**Which category.** Best AI & Agents. The rules want AI that leaves the user in control and shows its reasoning, which is what this
app is built around. Search excerpts say that Staff Favorite needs no application of its own and that the Hevy team picks it, so one
category should not rule it out.

**Ask in the Hevy Discord, today:**

1. Does the app have to be approved by 16 January, or is it enough to have applied? How long does a review take?
2. Can an entry in Best AI & Agents also win Staff Favorite and Community Choice?

**Keep places free for the judges.** Until the app is approved it works for 10 Hevy accounts, and the judges use their own. You and
your friends take some of those places.

From Hevy's [competition page](https://developers.hevy.com/labs), read 25 December 2026: to enter you need a live link or install, a
repository and three screenshots. You enter through the [intake form](https://form.typeform.com/to/CEbSAyiA), or by asking for review on
your app's page and ticking "Include my app in Hevy Labs". The second way asks for review and enters at once.

## What the judges score, and where they see it

| Criterion | Show them |
|---|---|
| Visualization | A filmed set: clip, speed curve, 3D view and bar path on one clock, and the missed rep over the best one |
| Usefulness | **Today**: one thing to do, from their own log |
| Niche relevance | Three lifts, nine attempts, a missed opener. For powerlifters, and it says so |
| Entertainment | The call: you, the app and your AI each name a chance, and the next workout decides. And the sound of a missed rep |
| Actionable insights | A finding becomes one test with its pass mark fixed first, and then an exact edit to a routine |
| Meaningful AI | Your own Claude reads measurements that no training log holds, cites each one, argues against the app, and cannot apply anything |

## Draft answers

**Name:** Second Attempt

**One line:** Film a missed lift, see where the bar slowed, and let your own Claude or ChatGPT argue about it with measurements in hand.

**What it does**

> Second Attempt is for people who squat, bench and deadlift. You film a set. Your phone follows the bar and shows its speed, where
> it slowed, and how the missed rep differs from your best one. Then you connect the Claude or ChatGPT account you already have. It
> reads those measurements and tells you what they point to, and what speaks against it. It can suggest one change to
> test. You see the exact edit to your Hevy routine and press Apply, or you do not. As you log sessions in Hevy, the app compares them
> with the trend you were already on and says whether the change helped, or that it is too close to call.

**How it uses the Hevy API**

> People sign in with Hevy OAuth. The app reads workouts, exercises, routines and the unit setting. It reads body weight only if you
> tick a separate box. After the first sync it asks only for workouts that changed, and a webhook brings in a new workout when you
> save it. Your logged sets give the strength trend, the sets similar to the one you filmed, the sessions of each test, and the
> result of each call. The app writes to one place: it updates a routine, after you approve the change. If the routine changed in Hevy
> in the meantime, it writes nothing and asks again. Disconnecting deletes everything it holds about you.

**What is AI in it, and why it is more than a chat with Hevy connected**

> An AI that only sees a training log can say that you missed 160 kg. It cannot say why. Here it can: the bar stopped about 40% of the way
> up, your first rep was slowest at the same height and still went through, and the missed rep was slow from the start. That comes
> from the film, and your own AI reads it through a connection you approve. We pay for no AI and need no API key.
>
> It has to show its evidence. In a note it leaves in the app, it cannot type a measurement. It points at one, and the app fills in
> the figure and names it. Before a heavy set it can be put on the spot: you, the app and your AI each give the chance that you make
> it, nobody sees the others first, and your next Hevy workout decides who was right.
>
> You stay in control. The AI can suggest a test or a routine edit, never apply one. There is no tool for it, and the Apply button
> needs your own browser session. You choose what it sees: filmed sets, or your training as well, in a separate box.
>
> Two more models run in the browser, so the video is not uploaded: MediaPipe Pose finds the body, and an RF-DETR model can find the
> plate. The bar itself is followed by optical flow, which is ordinary image processing. Nothing is trained on anybody's data.

**How honest it is**

> Speeds and strength estimates come with an uncertainty. If something cannot be measured, the app says why instead of guessing.
> Explanations are ranked with the evidence for and against, and the app says that the ranking is not a probability. We tested it
> only on simulated and drawn lifts with known answers, not against a lab device. The results, including the bad ones, are in
> docs/EVALUATION.md.

**What is original**

> It closes the loop. A video finding becomes a test with a pass mark set in advance, the test becomes an edit to your Hevy routine,
> and your own log decides. The comparison is your missed rep against your own best rep, not an ideal lifter. Progress you were
> making anyway is not credited to the change. And you can listen to it: bar speed as a tone, your best rep, then the one that failed.

**Which data goes to which AI provider** (Hevy asks this in the app review)

> None by default. If a user connects their own Claude (Anthropic) and ticks the box for training data, Claude reads strength
> estimates, recent sessions of the three lifts, routines, tests and meet plans when the user asks it something. The user is told on
> the consent page and on the privacy page. ChatGPT (OpenAI) is offered filmed sets only, which are not Hevy data, because personal
> plans may use what they read to improve models unless the user turns that off. We ask Hevy to say whether ChatGPT may be
> offered training data as well. It is one setting on the server. Every other AI app gets filmed sets only.

Do not claim that it is the first of its kind or that it is as accurate as a bar speed sensor. We have shown neither.

## The 90 second demo

Use the synthetic lifter. It needs no login and never contacts Hevy. Open the link on a phone, or in a browser window 390 pixels
wide. The taps in the app were tried in desktop Chromium at phone size, not on a real phone, and Claude itself was never connected.
Practise once on yours. Start at the welcome screen.

| Time | Tap | Say |
|---|---|---|
| 0:00 | **Try with a synthetic lifter** | "You missed a squat. Why, and what do you change? This lifter is generated, and marked as synthetic." |
| 0:10 | **Why this**, under the first suggestion | "Today gives one thing to do, with its evidence and its limits." |
| 0:20 | **Film**, then **Squat 160 kg** | "This is a filmed set. The phone followed the bar. The fourth rep failed at about 40% of the way up." |
| 0:30 | **Show the moment**, then **Hear both** further down | "This is where it stopped. And this is how it sounds: the best rep, then the missed one." |
| 0:45 | Your own Claude: "What stopped my last squat? Argue against your app, then leave me a note." Then **Coach** | "My own Claude reads the measurements. It cannot type a figure: it points at one, and the app fills it in." |
| 1:05 | **Test a fix**, **Start this test**, **Put it in my routine**, **Show me the change** | "One change, with a pass mark fixed in advance. This is the exact edit. Nobody but me can press Apply, not even the AI." |
| 1:20 | **Today**, then the call for **Squat 170 kg × 1**, **Give 50%** | "Before a heavy set we each say how likely it is. Nobody sees the others first. My next Hevy workout decides." |

Connect Claude before you start, and ask it once beforehand so that you know what it says. If Claude cannot be shown live, record that
step and say that it is recorded. Not in the 90 seconds, for questions: a finished test under **Tests**, and **Platform**, **On the day**,
for a missed opener on meet day.

If a judge asks about the clip: it was drawn by a program. The bar in it was tracked from the video, but the body in it came from the
drawing, not from the pose model. To show live tracking, film a real set, or choose a clip under **Film** and tap the plate.

## The three screenshots

With the app running, from the project folder:

```bash
node web/e2e/smoke.cjs http://localhost:8000 shots
```

It walks the whole app and saves these in `shots/`, each 780 by 1688 pixels:

1. `1-today.png`: the suggestion for today
2. `2-finding.png`: the clip at the moment the bar stopped, with its speed
3. `3-platform.png`: the meet plan, starting with the three squat attempts

It needs Playwright (see the [README](../README.md#test-it)). It stops at the first problem. On a busy computer that can be the
filming step, which has two minutes to finish; close other programs and run it again. The pictures show the synthetic lifter. Say
so in the form.

## Only you can do these

In this order. Approval takes time that you do not control, so the first seven come before everything else.

- [ ] **Read the intake form**, and ask the two questions above in the Hevy Discord.
- [ ] **Put this project in its own GitHub repository** and link to it in the form.
- [ ] **Deploy** by following [DEPLOYMENT.md](DEPLOYMENT.md). You need a host with HTTPS and PostgreSQL.
- [ ] **Register the OAuth app** at <https://developers.hevy.com/apps>. This should not need Hevy Pro. The redirect URI must be exactly
  `https://YOUR_HOST/api/auth/hevy/callback`. The scopes are in DEPLOYMENT.md.
- [ ] **Set your contact address** as `VITE_CONTACT_EMAIL` in `.env`, then open `/privacy` and check that it shows.
- [ ] **Log in with your own Hevy account.** The login has only been tested against a stand-in, never against Hevy itself. Check that
  your workouts arrive, apply one routine edit, look at it in Hevy, then disconnect and check that your data is gone.
- [ ] **Ask Hevy to review the app**, as soon as your own login works.
- [ ] **Film a real lift on your own phone.** The app has not been tested on real gym footage. Film from the side, keep the phone
  still, and show the whole plate. Check that the ring sits on the plate and that the rep count is right.
- [ ] **Connect your own Claude, and ChatGPT if your plan allows it.** Follow step 5 in DEPLOYMENT.md. The connection has only been tested
  with the official client library, never with the two apps. Read their answers as a sceptic, and check one note.
- [ ] **Ask two friends** to connect their accounts, so that a stranger's log has been tried. Not more before the app is approved:
  the judges need places too.
- [ ] **Fill in YOUR_LINK and YOUR_CONTACT** in [TESTING.md](TESTING.md), follow it once from start to end, and put its link in the form.
- [ ] **Check for secrets.** No keys, tokens or `.env` file in the repository or the form.
- [ ] **Take the screenshots and submit** before 16 January 2027, 23:59 PST. Do not wait for the last day.
- [ ] **Keep the server running** until the winners are announced on 20 January, and after that.

## Where the developer terms are met

| Clause | What it asks | Where |
|---|---|---|
| 5 | Say which AI providers get the data, and none that reuses it | None by default. Claude, if the user connects it and ticks the box. ChatGPT gets no Hevy data until Hevy approves it. Named on `/connect-ai` and `/privacy`; tested |
| 6(b) | No general proxy to Hevy | The AI tools give findings, trends, tests and plans. None lists workouts |
| 6(d) | Do not combine users | Every read and write is bound to one user; tested |
| 6(e) | Do not train on Hevy data | There is no training code |
| 7 | Explain access before connecting | The sheet that opens from **Connect Hevy** |
| 8 | Explicit consent for body data | A separate box, not ticked by default |
| 9 | Delete when the connection ends | **Disconnect** in Account, and when Hevy reports that access was revoked; tested |
| 11 | Independent companion, no Hevy logo | The footer of every page |

Licences of the models, fonts and packages: [THIRD_PARTY.md](../THIRD_PARTY.md).
