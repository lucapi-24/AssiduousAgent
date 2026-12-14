"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Load data and, while ``active(data)`` is true, reload it every ``intervalMs``. Used to follow
 * the agents while they work: polling stops when nothing is running and starts again after a
 * manual ``refresh()`` that finds work in progress (e.g. right after an upload).
 */
export function usePoll<T>(
  load: () => Promise<T>,
  {
    intervalMs = 2500,
    active = () => false,
  }: { intervalMs?: number; active?: (data: T) => boolean } = {},
) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadRef = useRef(load);
  const activeRef = useRef(active);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const mounted = useRef(false);
  const refreshRef = useRef<() => Promise<T | null>>(async () => null);
  useEffect(() => {
    loadRef.current = load;
    activeRef.current = active;
  });

  const refresh = useCallback(async (): Promise<T | null> => {
    clearTimeout(timer.current);
    timer.current = undefined;
    let next: T | null = null;
    try {
      next = await loadRef.current();
      if (!mounted.current) return null;
      setData(next);
      setError(null);
    } catch (e) {
      if (mounted.current) setError(e instanceof Error ? e.message : "Something went wrong");
    }
    if (mounted.current && next !== null && activeRef.current(next)) {
      timer.current = setTimeout(() => void refreshRef.current(), intervalMs);
    }
    return next;
  }, [intervalMs]);
  useEffect(() => {
    refreshRef.current = refresh;
  }, [refresh]);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    return () => {
      mounted.current = false;
      clearTimeout(timer.current);
    };
  }, [refresh]);

  return { data, error, refresh };
}
