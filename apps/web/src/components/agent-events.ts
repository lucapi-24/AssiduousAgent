import { api } from "@/lib/client";
import type { AgentEvent } from "@/lib/types";

/** The events shown so far plus the new ones: each poll asks only for what came after. */
export async function loadEvents(
  path: string,
  previous: AgentEvent[] | null,
): Promise<AgentEvent[]> {
  const last = previous?.at(-1);
  const fresh = await api<AgentEvent[]>(last ? `${path}?after=${last.id}` : path);
  return previous && fresh.length === 0 ? previous : [...(previous ?? []), ...fresh];
}
