import type { AgentEvent } from "@/lib/types";

import { humanise } from "@/lib/format";

function summary(payload: Record<string, unknown>): string {
  return Object.entries(payload)
    .filter(([, v]) => v !== null && typeof v !== "object")
    .slice(0, 6)
    .map(([k, v]) => `${k.replace(/_/g, " ")}: ${String(v)}`)
    .join(" · ");
}

/** What the agents did, newest last, as a person would read a log. */
export function EventsFeed({ events }: { events: AgentEvent[] }) {
  if (events.length === 0) return <p className="text-sm text-zinc-500">No activity yet.</p>;
  return (
    <ol aria-label="Agent activity" className="flex flex-col gap-1 font-mono text-xs">
      {events.map((e) => (
        <li key={e.id} className="flex gap-3">
          <time className="shrink-0 text-zinc-400" dateTime={e.created_at}>
            {new Date(e.created_at).toLocaleTimeString()}
          </time>
          <span className="shrink-0 font-semibold">{humanise(e.type)}</span>
          <span className="truncate text-zinc-500">{summary(e.payload)}</span>
        </li>
      ))}
    </ol>
  );
}
