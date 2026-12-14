import type { Citation } from "@/lib/types";

/** A document, page and the exact text a number or assumption was taken from. */
export function CitationItem({
  citation,
  documents,
  label,
}: {
  citation: Citation;
  documents: Record<string, string>;
  label?: string;
}) {
  const name = documents[citation.document_id] ?? "Document";
  return (
    <li className="text-sm">
      <span className="font-medium">{name}</span>
      {citation.page !== null && <span className="text-zinc-500">, page {citation.page}</span>}
      {label && <span className="text-zinc-500"> · {label}</span>}
      <blockquote className="mt-1 border-l-2 border-zinc-300 pl-3 text-zinc-600 italic dark:border-zinc-700 dark:text-zinc-400">
        {citation.quote}
      </blockquote>
    </li>
  );
}
