import type { SVGProps } from "react";

const paths = {
  close: "M5 5l14 14M19 5L5 19",
  back: "M14 5l-7 7 7 7",
  next: "M9 5l7 7-7 7",
  down: "M5 9l7 7 7-7",
  info: "M12 11v6M12 7.2v.1M12 21a9 9 0 100-18 9 9 0 000 18z",
  warn: "M12 9v5M12 17v.1M12 3.5L2.5 20h19L12 3.5z",
  check: "M4.5 12.5l5 5 10-11",
  today: "M4 6h16M4 12h10M4 18h13",
  film: "M4 6h11v12H4zM15 10l5-3v10l-5-3z",
  tests: "M5 20V9M12 20V4M19 20v-7M3 20h18",
  coach: "M2.500 9H15a6 6 0 11-6 6v-1.500H2.500zM15 15v.1M15 6V3.500M19 7l1.800-2.400",
  platform: "M2 12h20M6 6v12M18 6v12M3.5 9v6M20.5 9v6",
  account: "M12 12a4 4 0 100-8 4 4 0 000 8zM4.5 20.5c.8-4 3.800-5.500 7.500-5.500s6.700 1.500 7.500 5.500",
  sync: "M20 11a8 8 0 00-14.300-4L4 9M4 4v5h5M4 13a8 8 0 0014.300 4l1.700-2M20 20v-5h-5",
  trash: "M4 7h16M9 7V4h6v3M6.500 7l1 13h9l1-13",
} as const;
export type IconName = keyof typeof paths;

export function Icon({ name, ...rest }: { name: IconName } & SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.900" strokeLinecap="square" aria-hidden="true" {...rest}>
      <path d={paths[name]} />
    </svg>
  );
}
