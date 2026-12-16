"use client";

import { api } from "@/lib/client";
import { humanise } from "@/lib/format";
import type { StageId } from "@/lib/pipeline";
import type { AgentEvent } from "@/lib/types";

import { usePoll } from "./use-poll";

function summary(payload: Record<string, unknown>): string {
  return Object.entries(payload)
    .filter(([, v]) => v !== null && typeof v !== "object")
    .slice(0, 6)
    .map(([k, v]) => `${k.replace(/_/g, " ")}: ${String(v)}`)
    .join(" · ");
}

/** What the agents did, newest last, as a person would read a log. */
export function EventsFeed({ events }: { events: AgentEvent[] }) {
  if (events.length === 0) return <p className="text-sm text-zinc-600">No activity yet.</p>;
  return (
    <ol aria-label="Agent activity" className="flex flex-col">
      {events.map((e) => (
        <li key={e.id} className="flex gap-2.5 border-b border-zinc-100 py-2 last:border-b-0">
          <span aria-hidden="true" className="mt-1.5 size-2 shrink-0 rounded-full bg-emerald-600" />
          <span className="flex min-w-0 flex-1 flex-col">
            <span className="flex items-baseline justify-between gap-2">
              <span className="text-sm font-bold">{humanise(e.type)}</span>
              <time className="shrink-0 text-xs text-zinc-500 tabular-nums" dateTime={e.created_at}>
                {new Date(e.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
              </time>
            </span>
            {Object.keys(e.payload).length > 0 && (
              <span className="text-xs break-words text-zinc-600">{summary(e.payload)}</span>
            )}
          </span>
        </li>
      ))}
    </ol>
  );
}

/** One stage's activity, followed live while the stage works. */
export function StageEvents({ planId, stage, live }: { planId: string; stage: StageId; live: boolean }) {
  const { data } = usePoll(
    () => api<AgentEvent[]>(`/plan-runs/${planId}/stages/${stage}/events`),
    { active: () => live, intervalMs: 1500 },
  );
  return <EventsFeed events={data ?? []} />;
}
