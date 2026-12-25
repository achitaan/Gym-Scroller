import "./ghost.css";
import { useMemo } from "react";
import { setCsrfToken } from "./api";
import { Choose } from "./Choose";
import { Compare } from "./Compare";
import { Correct } from "./Correct";
import { Library } from "./Library";
import { parse, useHash } from "./route";

export default function GhostMode({ csrfToken }: { csrfToken?: string | null }) {
  setCsrfToken(csrfToken);
  const hash = useHash(), route = useMemo(() => parse(hash), [hash]);
  return (
    <div className="gm">
      {route.page === "library" && <Library />}
      {route.page === "choose" && <Choose subject={route.subject} />}
      {route.page === "compare" && <Compare request={route.request} />}
      {route.page === "correct" && <Correct key={route.id} id={route.id} />}
    </div>
  );
}
