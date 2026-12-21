"use client";

import { useState } from "react";

import { documentFileUrl, SourceViewer } from "./source-viewer";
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
  const [open, setOpen] = useState(false);
  const name = documents[citation.document_id] ?? "Document";
  return (
    <li className="text-sm">
      <span className="font-medium">{name}</span>
      {citation.page !== null && <span className="text-zinc-500">, page {citation.page}</span>}
      {label && <span className="text-zinc-500"> · {label}</span>}
      <button
        onClick={() => setOpen(true)}
        className="ml-2 text-xs font-semibold text-brand hover:underline"
        aria-label={`View source in ${name}${citation.page !== null ? `, page ${citation.page}` : ""}`}
      >
        View source
      </button>
      <a
        href={documentFileUrl(citation.document_id, citation.page)}
        target="_blank"
        rel="noopener noreferrer"
        className="ml-2 text-xs font-semibold text-brand hover:underline"
        aria-label={`Open ${name}`}
      >
        Open document
      </a>
      <blockquote className="mt-1 border-l-2 border-zinc-300 pl-3 text-zinc-600 italic">
        {citation.quote}
      </blockquote>
      {open && (
        <SourceViewer citation={citation} documentName={name} onClose={() => setOpen(false)} />
      )}
    </li>
  );
}
