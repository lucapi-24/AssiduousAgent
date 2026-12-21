"use client";

import { useEffect, useRef, useState } from "react";

import type { Citation } from "@/lib/types";

/** Address of the original PDF, opened by the browser's viewer at ``page``. */
export function documentFileUrl(documentId: string, page?: number | null): string {
  const url = `/api/backend/documents/${documentId}/file`;
  return page ? `${url}#page=${page}` : url;
}

export function pagePreviewUrl(documentId: string, page: number, quote: string): string {
  const query = new URLSearchParams({ quote }).toString();
  return `/api/backend/documents/${documentId}/pages/${page}/preview?${query}`;
}

/** The cited page with the quoted row marked, next to the quote and a link to the PDF. */
export function SourceViewer({
  citation,
  documentName,
  onClose,
}: {
  citation: Citation;
  documentName: string;
  onClose: () => void;
}) {
  const [state, setState] = useState<"loading" | "loaded" | "failed">("loading");
  const close = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    close.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const page = citation.page;
  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-zinc-900/50 p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`Source: ${documentName}${page ? `, page ${page}` : ""}`}
        className="flex w-full max-w-3xl flex-col gap-3 rounded-xl bg-white p-4 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2 className="font-semibold">{documentName}</h2>
            {page !== null && <p className="text-sm text-zinc-500">Page {page}</p>}
          </div>
          <button
            ref={close}
            onClick={onClose}
            className="rounded-md px-2 py-1 text-sm text-zinc-600 hover:bg-zinc-100"
            aria-label="Close source"
          >
            Close
          </button>
        </div>
        <blockquote className="border-l-2 border-amber-400 pl-3 text-sm text-zinc-700 italic">
          {citation.quote}
        </blockquote>
        {page !== null && (
          <div className="relative min-h-40 overflow-hidden rounded-lg border border-zinc-200">
            {state === "loading" && (
              <p className="absolute inset-0 flex items-center justify-center text-sm text-zinc-500">
                Loading page… (scanned pages take a few seconds)
              </p>
            )}
            {state === "failed" && (
              <p className="p-4 text-sm text-red-700">The page could not be shown.</p>
            )}
            {/* eslint-disable-next-line @next/next/no-img-element -- authenticated, generated per request */}
            <img
              src={pagePreviewUrl(citation.document_id, page, citation.quote)}
              alt={`Page ${page} of ${documentName}, with the quoted row marked`}
              className={`w-full ${state === "loaded" ? "" : "invisible"}`}
              onLoad={() => setState("loaded")}
              onError={() => setState("failed")}
            />
          </div>
        )}
        <a
          href={documentFileUrl(citation.document_id, page)}
          target="_blank"
          rel="noopener noreferrer"
          className="self-start text-sm font-semibold text-brand hover:underline"
        >
          Open the PDF{page !== null ? ` at page ${page}` : ""}
        </a>
      </div>
    </div>
  );
}
