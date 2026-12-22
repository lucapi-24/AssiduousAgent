"use client";

import { useEffect, useRef, useState } from "react";

import type { StageId } from "@/lib/pipeline";
import type { AgentEvent } from "@/lib/types";

import { loadEvents } from "./agent-events";
import { EventsFeed } from "./events-feed";
import { ChevronIcon } from "./icons";
import { Badge } from "./ui";
import { usePoll } from "./use-poll";

/**
 * What the agents did in one stage attempt. It opens by itself while they work, so they can be
 * followed live, and folds to one line when they finish, leaving the width to the results.
 * Opening or closing it by hand wins over that. Give it a `key` per stage attempt, so that a
 * new attempt starts from the default again.
 */
export function AgentActivity({
  planId,
  stage,
  live,
  waiting = false,
  detail,
}: {
  planId: string;
  stage: StageId;
  live: boolean;
  waiting?: boolean; // live, but still in the queue
  detail?: string;
}) {
  const [chosen, setChosen] = useState<boolean | null>(null);
  const open = chosen ?? live;
  return (
    <section aria-label="Agent" className="rounded-xl border border-line bg-surface">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setChosen(!open)}
        className="flex min-h-10 w-full items-center gap-2 rounded-xl px-5 py-2 text-left text-sm font-semibold hover:bg-zinc-50 focus-visible:outline-2 focus-visible:outline-brand"
      >
        <ChevronIcon className={`size-4 text-zinc-500 transition ${open ? "" : "-rotate-90"}`} />
        Agent activity
        {detail && <span className="font-normal text-zinc-600">{detail}</span>}
        {live && (waiting ? <Badge>queued</Badge> : <Badge tone="warn">working</Badge>)}
      </button>
      {open && <StageEvents planId={planId} stage={stage} live={live} />}
    </section>
  );
}

/** The events themselves, loaded only while shown and followed while the stage works. */
function StageEvents({ planId, stage, live }: { planId: string; stage: StageId; live: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const { data } = usePoll<AgentEvent[]>(
    (previous) => loadEvents(`/plan-runs/${planId}/stages/${stage}/events`, previous),
    { active: () => live, intervalMs: 1500 },
  );
  // The newest event is the last one: keep it in view while the agents work.
  const count = data?.length ?? 0;
  useEffect(() => {
    if (live && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [live, count]);
  return (
    <div
      ref={box}
      tabIndex={0}
      role="region"
      aria-label="Agent activity log"
      className="max-h-80 overflow-y-auto border-t border-line px-5 py-2"
    >
      <EventsFeed events={data ?? []} />
    </div>
  );
}
