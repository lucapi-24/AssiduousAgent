import type { Citation } from "@/lib/types";

/** The same document, page and quote cited twice is shown once. */
export function uniqueCitations<T extends Citation>(citations: T[]): T[] {
  const seen = new Set<string>();
  return citations.filter((c) => {
    const key = `${c.document_id}|${c.page ?? ""}|${c.quote.trim()}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
