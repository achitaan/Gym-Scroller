import { api } from "@/api/client";
import { useResource } from "@/api/resource";
import type { Lift } from "@/contracts";
import { Icon, Link, useUnits } from "@/ui";
import { LIFT_NAME } from "@/ui/words";
import { closestText, news } from "./words";

/** One line on Today: a call that waits for a number, a fresh result, or the invitation. It never asks for more calls, and
 *  it invites nobody whose log has no lift to call. */
export function CallTeaser() {
  const { weight } = useUnits();
  const board = useResource("calls", api.calls).data;
  if (!board) return null;
  const found = news(board, Date.now());
  if (found.kind === "none") return null;
  if (found.kind === "invite") return <p className="quiet your-ai">Heavy set coming up? <Link href="/calls">Call it before you lift it</Link></p>;
  const { call } = found;
  const set = `${LIFT_NAME[call.lift]} ${weight(call.weight_kg)} × ${call.reps}`;
  const text = found.kind === "waiting" ? `${set}: how likely are you to make it?` : `${set}: ${call.status}. ${closestText(call) ?? ""}`;
  return <p className="your-ai"><Link href="/calls"><span>{text}</span><Icon name="next" width={18} height={18} /></Link></p>;
}

/** One line for the page of a lift the app can call, below its summary. Opens the form with that lift chosen. */
export function CallThisLift({ lift }: { lift: Lift }) {
  const board = useResource("calls", api.calls).data;
  if (!board || board.no_number[lift]) return null;
  return <p className="quiet">Heavy {LIFT_NAME[lift].toLowerCase()} coming up? <Link href={`/calls?lift=${lift}`}>Call it before you lift it</Link></p>;
}
