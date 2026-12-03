import { BanyanMark } from "./logo";

/** The logo on the full-page background: the exported HTML, and any wait for the session. */
export function Splash() {
  return (
    <div className="flex h-dvh items-center justify-center bg-background-full">
      <BanyanMark className="size-10 animate-pulse" />
    </div>
  );
}
