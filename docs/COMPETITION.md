# Hevy Labs submission kit

Everything needed to enter Second Attempt in Hevy Labs. Copy the answers, check the list at the end, submit.

**What we could not read.** `www.hevyapp.com` answers automated requests with a bot challenge, and we did not try to get past it.
So nobody here has read the [rules page](https://www.hevyapp.com/labs/rules/) itself. What this page says about it comes from
search excerpts. We have not seen the questions in the intake form either. Read both before you submit.

## The facts

From Hevy itself, <https://developers.hevy.com/labs>, read 25 December 2026:

- Entries are open from 16 December 2026 to **16 January 2027**. Winners are announced on 20 January 2027.
- You build on the Hevy API with an OAuth app. It works for 10 Hevy accounts straight away, before any review.
- The judges use it with their own accounts: "test it with friends and build it for a stranger".
- To enter you need a live link or install the judges can use, a repository and three screenshots.
- You enter through the [intake form](https://form.typeform.com/to/CEbSAyiA), or by asking for review on your app's page and ticking
  "Include my app in Hevy Labs".
- €11,000 in prizes across several categories.

From search excerpts of the rules page. Check each one:

- Eight awards. Among them: Staff Favorite €2,500, Community Choice €1,500, Best AI & Agents Project €1,000.
- One project can win at most three awards and €5,000.
- Staff Favorite has no separate application. The Hevy team looks for craft, ambition and a clear fit with Hevy.
- Best AI & Agents wants "AI that goes beyond a chat with Hevy connected": useful, shows its reasoning, and the user stays in
  control of every change to their account.
- Community Choice goes to the entry with the most connected Hevy users. The 10 account limit caps this until the app is approved,
  so apply for review early.
- Existing projects may enter. You keep ownership of your code.

From two other entrants who quote the rules in their public repositories
([NextSet Insight](https://github.com/sunnccc/nextset-insight), [Plateau Detective](https://github.com/yasmeera/hevy-plateau-detective)).
Check these too:

- The deadline is 23:59 Pacific time on 16 January.
- Registering the OAuth app does not need Hevy Pro. Hevy's own page says that Pro is needed for the personal API key and its
  webhooks.
- Prizes are paid by bank transfer in euro, and winners' eligibility is verified.

## Draft answers

**Name:** Second Attempt

**One line:** Film a missed lift, see where the bar slowed, and test one fix through your Hevy routine.

**What it does**

> Second Attempt is for people who squat, bench and deadlift. You film a set. Your phone follows the bar and shows its speed, where
> it slowed, and how the missed rep differs from your best one. Then you test one change for a few weeks. The question and the pass
> mark are fixed before you start. The app puts the change in your Hevy routine after you have seen the exact edit and pressed
> Apply. As you log sessions in Hevy, it compares them with the trend you were already on and tells you whether the change helped, or
> that it is too close to call. It also plans your nine attempts for a meet and what to do if you miss your opener.

**How it uses the Hevy API**

> People sign in with Hevy OAuth. The app reads workouts, exercises, routines and the unit setting. It reads body weight only if you
> tick a separate box. After the first sync it asks only for workouts that changed, and a webhook brings in a new workout when you
> save it. Your logged sets give the strength trend, the sets similar to the one you filmed, and the sessions of each test. The app
> writes to one place: it updates a routine, after you approve the change. If the routine changed in Hevy in the meantime, it writes
> nothing and asks again. Disconnecting deletes everything it holds about you.

**What is AI in it, and why it is honest**

> Two vision models. MediaPipe Pose finds the body in each video. An RF-DETR model can find the plate, or you tap it. Both run in the
> browser, so the video is not uploaded. The bar itself is followed by optical flow, which is ordinary image processing. The advice
> comes from rules and statistics you can open and read, not from a language model. No Hevy data goes to an AI provider and nothing
> is trained on it.
>
> Speeds and strength estimates come with an uncertainty. If something cannot be measured, the app says why instead of guessing.
> Explanations are ranked with the evidence for and against, and the app says that the ranking is not a probability. We tested it
> only on simulated and drawn lifts with known answers, not against a lab device. The results, including the bad ones, are in
> docs/EVALUATION.md.

**What is original**

> It closes the loop. A video finding becomes a test with a pass mark set in advance, the test becomes an edit to your Hevy routine,
> and your own log decides. The comparison is your missed rep against your own best rep, not an ideal lifter. Progress you were
> making anyway is not credited to the change.

Do not claim that it is the first of its kind or that it is as accurate as a bar speed sensor. We have shown neither.

## The 90 second demo

Use the synthetic lifter. It needs no login and never contacts Hevy. Open the link on a phone, or in a browser window 390 pixels
wide. Every tap below was tried in the demo account, in desktop Chromium at phone size, not on a real phone. Practise once on
yours. Start at the welcome screen.

| Time | Tap | Say |
|---|---|---|
| 0:00 | **Try with a synthetic lifter** | "You missed a squat. Why, and what do you change? This lifter is generated, and marked as synthetic." |
| 0:10 | **Why this**, under the first suggestion | "Today gives one thing to do, with its evidence and its limits." |
| 0:20 | **Film**, then **Squat 160 kg** | "This is a filmed set. The phone followed the bar. The fourth rep failed at about 39% of the way up." |
| 0:30 | **Show the moment**, then **3D**, then **Bar path** | "Here is where it stopped, and the same moment in an estimated 3D view." |
| 0:45 | **Test a fix**, then **Start this test** | "One change. The question and the pass mark are fixed before it starts." |
| 0:55 | **Put it in my routine**, **Show me the change**, **Apply to demo routine** | "This is the exact edit to the Hevy routine. Nothing is written until I press Apply. In the demo nothing goes to Hevy." |
| 1:10 | **Tests** in the bottom bar, then **Do back-off bench press sets raise my estimated bench press max?** | "A finished test. The trend that was already there is taken out before it says yes." |
| 1:20 | **Platform**, **On the day**, then **I missed my opener** under Squat | "On meet day it plans nine attempts. Miss the opener and it tells you what to load next." |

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

- [ ] **Read the rules page and the intake form yourself**, in a browser. Fix this page where it is wrong.
- [ ] **Put this project in its own GitHub repository** and link to it in the form.
- [ ] **Deploy** by following [DEPLOYMENT.md](DEPLOYMENT.md). You need a host with HTTPS and PostgreSQL.
- [ ] **Register the OAuth app** at <https://developers.hevy.com/apps>. This should not need Hevy Pro. The redirect URI must be exactly
  `https://YOUR_HOST/api/auth/hevy/callback`. The scopes are in DEPLOYMENT.md.
- [ ] **Set your contact address** as `VITE_CONTACT_EMAIL` in `.env`, then open `/privacy` and check that it shows.
- [ ] **Log in with your own Hevy account.** The login has only been tested against a stand-in, never against Hevy itself. Check that
  your workouts arrive, apply one routine edit, look at it in Hevy, then disconnect and check that your data is gone.
- [ ] **Film a real lift on your own phone.** The app has not been tested on real gym footage. Film from the side, keep the phone
  still, and show the whole plate. Check that the ring sits on the plate and that the rep count is right.
- [ ] **Ask two or three friends** to connect their accounts, so that a stranger's log has been tried.
- [ ] **Check for secrets.** No keys, tokens or `.env` file in the repository or the form.
- [ ] **Take the screenshots, submit the form, and apply for the app review** before 16 January 2027.

## Where the developer terms are met

| Clause | What it asks | Where |
|---|---|---|
| 5 | Say which AI providers get the data | None do. The vision models run in the browser |
| 6(d) | Do not combine users | Every read and write is bound to one user; tested |
| 6(e) | Do not train on Hevy data | There is no training code |
| 7 | Explain access before connecting | The sheet that opens from **Connect Hevy** |
| 8 | Explicit consent for body data | A separate box, not ticked by default |
| 9 | Delete when the connection ends | **Disconnect** in Account, and when Hevy reports that access was revoked; tested |
| 11 | Independent companion, no Hevy logo | The footer of every page |

Licences of the models, fonts and packages: [THIRD_PARTY.md](../THIRD_PARTY.md).
