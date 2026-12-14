"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { api, postJson } from "@/lib/client";
import type { AgentEvent, Company, DocumentOut, PlanRun, PlanRunDetail } from "@/lib/types";

import { EventsFeed } from "./events-feed";
import { Button, Card, ErrorText, Muted, StatusBadge } from "./ui";
import { usePoll } from "./use-poll";

const BUSY = new Set(["uploaded", "processing"]);

interface CompanyData {
  company: Company;
  documents: DocumentOut[];
  runs: PlanRun[];
}

export function CompanyView() {
  const { companyId } = useParams<{ companyId: string }>();
  const router = useRouter();
  const fileInput = useRef<HTMLInputElement>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [openDocument, setOpenDocument] = useState<string | null>(null);

  const { data, error, refresh } = usePoll<CompanyData>(
    async () => {
      const [company, documents, runs] = await Promise.all([
        api<Company>(`/companies/${companyId}`),
        api<DocumentOut[]>(`/companies/${companyId}/documents`),
        api<PlanRun[]>(`/companies/${companyId}/plan-runs`),
      ]);
      return { company, documents, runs };
    },
    { active: (d) => d.documents.some((doc) => BUSY.has(doc.status)) },
  );

  // The button opens the file picker; choosing files uploads them straight away.
  const upload = async () => {
    const files = Array.from(fileInput.current?.files ?? []);
    if (files.length === 0) return;
    setBusy(true);
    setUploading(true);
    setActionError(null);
    try {
      for (const file of files) {
        const form = new FormData();
        form.append("file", file);
        await api<DocumentOut>(`/companies/${companyId}/documents`, {
          method: "POST",
          body: form,
        });
      }
      if (fileInput.current) fileInput.current.value = "";
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setBusy(false);
      setUploading(false);
      await refresh();
    }
  };

  const startPlan = async () => {
    setBusy(true);
    setActionError(null);
    try {
      const run = await postJson<PlanRunDetail>(`/companies/${companyId}/plan-runs`, {});
      router.push(`/plans/${run.id}`);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Could not start the plan");
      setBusy(false);
    }
  };

  if (error) return <ErrorText error={error} />;
  if (!data) return <Muted>Loading…</Muted>;
  const processed = data.documents.filter((d) => d.status === "processed").length;

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Link href="/" className="text-sm text-zinc-500 hover:underline">
          ← Companies
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight">{data.company.name}</h1>
      </div>
      <ErrorText error={actionError} />

      <Card
        title="Documents"
        actions={
          <>
            <input
              ref={fileInput}
              type="file"
              accept="application/pdf"
              multiple
              aria-label="PDF files"
              className="hidden"
              onChange={() => void upload()}
            />
            <Button onClick={() => fileInput.current?.click()} disabled={busy}>
              {uploading ? "Uploading…" : "Upload PDFs"}
            </Button>
          </>
        }
      >
        {data.documents.length === 0 && (
          <Muted>Upload annual reports, interim results, prospectuses or AGM statements.</Muted>
        )}
        <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
          {data.documents.map((d) => (
            <li key={d.id} className="py-2">
              <div className="flex items-center justify-between gap-4">
                <button
                  className="truncate text-left text-sm font-medium hover:underline"
                  onClick={() => setOpenDocument(openDocument === d.id ? null : d.id)}
                >
                  {d.filename}
                </button>
                <span className="flex shrink-0 items-center gap-2 text-xs text-zinc-500">
                  {d.document_type?.replace(/_/g, " ")}
                  {d.page_count !== null && ` · ${d.page_count} pages`}
                  <StatusBadge status={d.status} />
                </span>
              </div>
              {d.error && <ErrorText error={d.error} />}
              {openDocument === d.id && <DocumentActivity documentId={d.id} live={BUSY.has(d.status)} />}
            </li>
          ))}
        </ul>
      </Card>

      <Card
        title="Plans"
        actions={
          <Button onClick={startPlan} disabled={busy || processed === 0}>
            Start a plan
          </Button>
        }
      >
        {processed === 0 && <Muted>A plan starts once at least one document is processed.</Muted>}
        <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
          {data.runs.map((r) => (
            <li key={r.id} className="flex items-center justify-between py-2 text-sm">
              <Link href={`/plans/${r.id}`} className="font-medium hover:underline">
                Plan of {new Date(r.created_at).toLocaleString()}
              </Link>
              <span className="flex items-center gap-2 text-zinc-500">
                {r.current_stage} <StatusBadge status={r.status} />
              </span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

function DocumentActivity({ documentId, live }: { documentId: string; live: boolean }) {
  const { data } = usePoll(() => api<AgentEvent[]>(`/documents/${documentId}/events`), {
    active: () => live,
  });
  return (
    <div className="mt-2 rounded bg-zinc-50 p-3 dark:bg-zinc-900">
      <EventsFeed events={data ?? []} />
    </div>
  );
}
