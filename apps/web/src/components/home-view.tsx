"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { api } from "@/lib/client";
import type { Company } from "@/lib/types";

import { LAST_COMPANY_KEY } from "./app-shell";
import { CompanyForm } from "./company-form";
import { Card, ErrorText, Muted } from "./ui";
import { usePoll } from "./use-poll";

/**
 * The app opens on a company, not on a list: the last one used, else the first. With no
 * company yet, it asks for the first one.
 */
export function HomeView() {
  const router = useRouter();
  const { data: companies, error } = usePoll(() => api<Company[]>("/companies"));

  useEffect(() => {
    if (!companies?.length) return;
    const last = localStorage.getItem(LAST_COMPANY_KEY);
    const target = companies.find((c) => c.id === last) ?? companies[0];
    router.replace(`/companies/${target.id}`);
  }, [companies, router]);

  if (error) return <ErrorText error={error} />;
  if (companies === null || companies.length > 0) return <Muted>Loading…</Muted>;
  return (
    <div className="flex max-w-xl flex-col gap-5">
      <header>
        <h1 className="text-3xl font-extrabold tracking-tight">Set up your company</h1>
        <p className="mt-1 text-zinc-600">
          Add the company, upload its documents, and the agents build a 5-year plan stage by
          stage. Each stage waits for your review before the next one runs.
        </p>
      </header>
      <Card>
        <CompanyForm />
      </Card>
    </div>
  );
}
