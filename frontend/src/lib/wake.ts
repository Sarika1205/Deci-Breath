/**
 * The API runs on a free host that sleeps when idle and takes about a minute to start again.
 * While it wakes, requests fail at the proxy (network error, 502, 504) or simply hang. Rather than
 * show "Not available yet", pages say the server is waking, poll /api/health and reload when it answers.
 */
import { useCallback, useEffect, useRef, useState } from "react";

/** A failure that looks like a sleeping host rather than an answer from the app (which uses 4xx, 500 and 503). */
export function looksCold(status: number | undefined | null): boolean {
  return status === undefined || status === null || status === 0 || status === 502 || status === 504 || (status >= 520 && status <= 530);
}

interface WaitOptions {
  every?: number;
  within?: number;
  check?: () => Promise<boolean>;
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
}

const health = async (): Promise<boolean> => {
  const timeout = typeof AbortSignal !== "undefined" && "timeout" in AbortSignal ? AbortSignal.timeout(20_000) : undefined;
  try {
    const r = await fetch("/api/health", { cache: "no-store", signal: timeout });
    return r.ok;
  } catch {
    return false;
  }
};

/** Poll the health check every `every` ms until it answers or `within` ms have passed. */
export async function waitForServer({ every = 5000, within = 90_000, check = health, sleep = (ms) => new Promise((r) => setTimeout(r, ms)), now = Date.now }: WaitOptions = {}): Promise<boolean> {
  const deadline = now() + within;
  for (;;) {
    if (await check()) return true;
    if (now() + every > deadline) return false;
    await sleep(every);
  }
}

export type WakePhase = "idle" | "waking" | "failed";

/** `start()` begins (once) waiting for the server; `onAwake` runs when it answers, to reload the page's data. */
export function useServerWake(onAwake: () => void, wait: () => Promise<boolean> = waitForServer): { phase: WakePhase; start: () => void } {
  const [phase, setPhase] = useState<WakePhase>("idle");
  const running = useRef(false);
  const mounted = useRef(true);
  const awake = useRef(onAwake);
  useEffect(() => { awake.current = onAwake; }, [onAwake]);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const start = useCallback(() => {
    if (running.current) return;
    running.current = true;
    setPhase("waking");
    void wait().then((ok) => {
      running.current = false;
      if (!mounted.current) return;
      setPhase(ok ? "idle" : "failed");
      if (ok) awake.current();
    });
  }, [wait]);
  return { phase, start };
}
