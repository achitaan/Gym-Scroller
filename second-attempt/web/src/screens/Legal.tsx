import { Page } from "@/ui";

const CONTACT = import.meta.env.VITE_CONTACT_EMAIL as string | undefined;

const Contact = () => CONTACT
  ? <>Write to <a href={`mailto:${CONTACT}`}>{CONTACT}</a>.</>
  : <><strong>The operator of this server has not set a contact address.</strong> Whoever runs it must set VITE_CONTACT_EMAIL before opening it to other people.</>;

export function PrivacyScreen() {
  return (
    <Page title="Privacy">
      <div className="prose">
        <p className="lede">Your video stays on your phone. Your Hevy data is used for you alone, and is deleted when you disconnect.</p>
        <h2>Video</h2>
        <p>Tracking runs in your browser. What leaves the phone is a list of numbers: where the plate and your joints were in each frame. No picture is sent. No screen in the app uploads a video.</p>
        <h2>What is read from Hevy</h2>
        <ul className="bullets">
          <li>Workouts, exercise templates and routines, to estimate strength, find comparable sets and check your tests.</li>
          <li>Your username and picture, to show which account is connected, and your unit setting.</li>
          <li>Body weight, only if you ticked that box when connecting. No other body measurement is stored.</li>
        </ul>
        <h2>What is written to Hevy</h2>
        <p>Routine edits, one at a time, after you have seen the exact change and pressed Apply. If the routine changed in the meantime, nothing is written.</p>
        <h2>What never happens</h2>
        <ul className="bullets">
          <li>Your data is not used to train, tune or improve any model.</li>
          <li>It is not sent to an AI provider. The coach is a set of rules, not a language model.</li>
          <li>It is not combined or compared with other lifters.</li>
          <li>It is not sold or used for advertising. There are no analytics or tracking scripts.</li>
        </ul>
        <h2>Storage and deletion</h2>
        <p>Data is kept in this server's database. The keys to your Hevy account are encrypted there and never sent to your browser. One cookie keeps you signed in, and a short-lived one protects the sign-in. Your theme choice and the clips you film stay in your browser.</p>
        <p>Disconnect in Account deletes your keys, workouts, filmed sets and tests at once, and the clips in the browser you use to do it. Signing out only ends the session and keeps your data here. The same happens if you revoke access inside Hevy, the next time we try to read it. Export gives you a copy first.</p>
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
