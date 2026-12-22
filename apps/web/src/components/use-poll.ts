"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/** After failures in a row, wait longer each time: a busy server must not get more calls. */
const MAX_BACKOFF_MS = 30_000;

/**
 * Load data and keep it fresh. While ``active(data)`` is true (the agents are working) it is
 * reloaded every ``intervalMs``; otherwise every ``idleMs``, if given, to notice what colleagues
 * do. Nothing is asked while the tab is hidden: it catches up when the person comes back.
 *
 * ``load`` receives the data on screen, so it can fetch only what changed (and return the same
 * object when nothing did). A failed reload keeps that data and tries again more slowly;
 * ``error`` is set only when there is nothing to show.
 */
export function usePoll<T>(
  load: (previous: T | null) => Promise<T>,
  {
    intervalMs = 2500,
    idleMs,
    active = () => false,
  }: { intervalMs?: number; idleMs?: number; active?: (data: T) => boolean } = {},
) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadRef = useRef(load);
  const activeRef = useRef(active);
  const latest = useRef<T | null>(null);
  const failures = useRef(0);
  const calls = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const due = useRef(false); // a reload came due while the tab was hidden
  const mounted = useRef(false);
  const refreshRef = useRef<() => Promise<T | null>>(async () => null);
  useEffect(() => {
    loadRef.current = load;
    activeRef.current = active;
  });

  const refresh = useCallback(async (): Promise<T | null> => {
    clearTimeout(timer.current);
    timer.current = undefined;
    const call = ++calls.current;
    let next: T | null = null;
    try {
      next = await loadRef.current(latest.current);
      // A newer refresh has started (e.g. after an action): its answer is the one to show.
      if (!mounted.current || call !== calls.current) return next;
      failures.current = 0;
      latest.current = next;
      setData(next);
      setError(null);
    } catch (e) {
      if (!mounted.current || call !== calls.current) return null;
      failures.current += 1;
      if (latest.current === null) {
        setError(e instanceof Error ? e.message : "Something went wrong");
      }
    }
    const shown = latest.current;
    if (shown === null) return next;
    const every = activeRef.current(shown) ? intervalMs : idleMs;
    if (every !== undefined) {
      const wait = Math.max(every, Math.min(every * 2 ** failures.current, MAX_BACKOFF_MS));
      timer.current = setTimeout(() => {
        timer.current = undefined;
        if (!document.hidden) void refreshRef.current();
        else due.current = true;
      }, wait);
    }
    return next;
  }, [intervalMs, idleMs]);
  useEffect(() => {
    refreshRef.current = refresh;
  }, [refresh]);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    const onVisible = () => {
      if (document.hidden || !due.current) return;
      due.current = false;
      void refreshRef.current();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      mounted.current = false;
      clearTimeout(timer.current);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refresh]);

  return { data, error, refresh };
}

/** How often to look for other people's changes while nothing is running. */
export const IDLE_MS = 15_000;
