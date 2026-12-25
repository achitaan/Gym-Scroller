import { Page } from "@/ui";

const CONTACT = import.meta.env.VITE_CONTACT_EMAIL as string | undefined;

const Contact = () => CONTACT
  ? <>Write to <a href={`mailto:${CONTACT}`}>{CONTACT}</a>.</>
  : <><strong>The operator of this server has not set a contact address.</strong> Whoever runs it must set VITE_CONTACT_EMAIL before opening it to other people.</>;

export function PrivacyScreen() {
  return (
    <Page title="Privacy">
      <div className="prose">
        <p className="lede">Your video stays on your phone. Your Hevy data is used for you alone, and is deleted when you disconnect. No AI provider gets anything unless you connect your own Claude or ChatGPT.</p>
        <h2>Video</h2>
        <p>Tracking runs in your browser. What leaves the phone is a list of numbers: where the plate and your joints were in each frame. No picture is sent. No screen in the app uploads a video.</p>
        <h2>What is read from Hevy</h2>
        <ul className="bullets">
          <li>Workouts, exercise templates and routines, to estimate strength, find comparable sets and check your tests.</li>
          <li>Your username and picture, to show which account is connected, and your unit setting.</li>
          <li>Body weight, only if you allow it, when connecting or later in Account. You can stop that there. No other body measurement is stored.</li>
        </ul>
        <h2>What is written to Hevy</h2>
        <p>Routine edits, one at a time, after you have seen the exact change and pressed Apply. If the routine changed in the meantime, nothing is written.</p>
        <h2>What never happens</h2>
        <ul className="bullets">
          <li>We do not use your data to train, tune or improve any model.</li>
          <li>We do not send it to an AI provider. The advice on Today comes from rules, not from a language model. Only an AI app that you connect yourself can read it, as described below.</li>
          <li>It is not combined or compared with other lifters.</li>
          <li>It is not sold or used for advertising. There are no analytics or tracking scripts.</li>
        </ul>
        <h2>If you connect Claude or ChatGPT</h2>
        <p>You can let your own AI app read your data here. It is off until you connect an app and agree on a page that lists what it gets. After that it reads only when you ask your AI something that needs it.</p>
        <ul className="bullets">
          <li><strong>Every app you connect</strong> can read your filmed sets: the lift, the date, the measurements of each rep, joint angles estimated from your pose, the explanations with their evidence, and the weight if you typed it in here. Of a set you linked to Hevy it learns that the set is in your log, not the weight. It never gets the video.</li>
          <li><strong>Claude</strong> can also read your training if you tick a separate box: the weights you lifted, your exercise list, strength estimates, routines, tests, meet plan, and the sets you call before you lift. It also learns whether you use kg or lb, when Hevy was last read, and the names of your other AI apps, what they suggested and the titles of their notes. Most of this comes from Hevy. We offer it only to an app whose provider says that it does not train on what a connector reads.</li>
          <li><strong>ChatGPT</strong> is not offered anything that comes from Hevy, until Hevy approves it. On a personal plan OpenAI may use your chats, and the filmed sets read in them, to improve its models. You can switch that off in ChatGPT's settings.</li>
          <li><strong>The synthetic lifter</strong> is not a person, so any app may read all of it.</li>
        </ul>
        <p>The provider keeps what its app read together with your chat. Its terms and your settings there decide for how long. We cannot delete it for you.</p>
        <p>An app can leave notes here and suggest tests. If it may read your training, it can also suggest routine edits and say how likely you are to make a set you called. It cannot write to Hevy. We keep the connection until you disconnect the app in Coach, which stops its access at once, or until the app has not used it for 60 days. We keep a note until you delete it. Disconnecting Hevy in Account deletes both.</p>
        <h2>Storage and deletion</h2>
        <p>Data is kept in this server's database. The keys to your Hevy account are encrypted there and never sent to your browser. One cookie keeps you signed in, and a short-lived one protects the sign-in. Your theme choice and the clips you film stay in your browser.</p>
        <p>Disconnect in Account deletes your keys, workouts, filmed sets, tests, notes and AI connections at once, and the clips in the browser you use to do it. Signing out only ends the session and keeps your data here. The same happens if you revoke access inside Hevy, the next time we try to read it. Export gives you a copy first.</p>
        <p>The server log records your IP address and the pages requested. Your profile picture loads from Hevy's image server.</p>
        <h2>Contact</h2>
        <p><Contact /></p>
      </div>
    </Page>
  );
}

export function TermsScreen() {
  return (
    <Page title="Terms">
      <div className="prose">
        <p className="lede">Second Attempt is an independent companion for Hevy. It is not made or endorsed by Hevy.</p>
        <h2>What it is</h2>
        <p>A tool that measures bar movement from video, estimates strength from your log, and helps you plan and check training changes. Estimates come with their uncertainty. They can be wrong.</p>
        <h2>What it is not</h2>
        <p>It is not medical advice, and it cannot tell whether a lift is safe for you. Stop if something hurts and see a professional. Use safeties or spotters for heavy sets, whatever the make chance says.</p>
        <h2>Your own AI app</h2>
        <p>If you connect Claude or ChatGPT, its answers and notes are its own. They can be wrong even when the figures under them are right. Your agreement with its provider applies to what you do there.</p>
        <h2>Your account</h2>
        <p>You need a Hevy account to connect your own data, and Hevy's own terms still apply to it. You decide what is written to your routines. You can disconnect at any time.</p>
        <h2>Filming</h2>
        <p>Film only yourself or people who agreed to it, and follow the rules of your gym.</p>
        <h2>Software by others</h2>
        <p>The models, fonts and libraries in this app keep their own licences. <a href="/licences/THIRD_PARTY.txt">Read the notices</a>.</p>
        <h2>No warranty</h2>
        <p>The service is provided as it is. It may be unavailable or change.</p>
        <h2>Contact</h2>
        <p><Contact /></p>
      </div>
    </Page>
  );
}
