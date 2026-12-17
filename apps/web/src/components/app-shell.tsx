"use client";

import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { api } from "@/lib/client";
import { PLAN_SECTIONS } from "@/lib/pipeline";
import type { Company, PlanRun } from "@/lib/types";

import { BrandMark, ChevronIcon, PlusIcon } from "./icons";
import { usePoll } from "./use-poll";

export const LAST_COMPANY_KEY = "assiduous.companyId";

interface ShellData {
  companies: Company[];
  company: Company | null;
  plan: PlanRun | null;
}

/** The newest plan first: the one the company is working on. */
/** The most recent plan that is not archived: the one the company's pages show. */
export function latestPlan(runs: PlanRun[]): PlanRun | null {
  return (
    [...runs]
      .filter((r) => !r.archived_at)
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null
  );
}

/**
 * The app frame: a navy sidebar with the company switcher and the sections of the company's
 * plan. Everything is about one company at a time; the switcher moves between them.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const params = useParams<{ companyId?: string; planId?: string }>();
  const search = useSearchParams();

  const { data } = usePoll<ShellData>(async () => {
    const companies = await api<Company[]>("/companies");
    let plan: PlanRun | null = null;
    let companyId = params.companyId ?? null;
    if (params.planId) {
      plan = await api<PlanRun>(`/plan-runs/${params.planId}`);
      companyId = plan.company_id;
    } else if (companyId) {
      plan = latestPlan(await api<PlanRun[]>(`/companies/${companyId}/plan-runs`));
    }
    return { companies, company: companies.find((c) => c.id === companyId) ?? null, plan };
  });

  const company = data?.company ?? null;
  useEffect(() => {
    if (company) localStorage.setItem(LAST_COMPANY_KEY, company.id);
  }, [company]);

  const plan = data?.plan ?? null;
  const activeStage = params.planId ? (search.get("stage") ?? plan?.current_stage) : null;

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col gap-5 bg-navy px-3.5 py-4 text-white md:sticky md:top-0 md:h-screen md:w-60 md:py-5">
        <Link href="/" className="flex items-center gap-2 px-1.5 text-navy">
          <BrandMark className="h-[18px] w-5" />
          <span className="text-[15px] font-extrabold tracking-wider text-white">ASSIDUOUS</span>
        </Link>

        <CompanySwitcher companies={data?.companies ?? []} current={company} />

        {company && (
          <nav aria-label="This plan" className="flex flex-col gap-0.5">
            <p className="px-2.5 pb-1.5 text-[11px] font-extrabold tracking-[0.08em] text-zinc-400 uppercase">
              This plan
            </p>
            <NavLink
              href={`/companies/${company.id}`}
              active={!!params.companyId}
              label="Overview"
            />
            {PLAN_SECTIONS.map((section) => (
              <NavLink
                key={section.id}
                href={plan ? `/plans/${plan.id}?stage=${section.id}` : undefined}
                active={activeStage === section.id}
                label={section.label}
                badge={
                  plan?.status === "awaiting_review" && plan.current_stage === section.id
                    ? "Review"
                    : undefined
                }
              />
            ))}
          </nav>
        )}

        <div className="mt-auto flex flex-col gap-1">
          <Link
            href="/companies/new"
            className="flex min-h-10 items-center gap-2 rounded-lg px-2.5 text-sm font-semibold text-zinc-300 hover:bg-navy-raised hover:text-white"
          >
            <PlusIcon className="size-3.5" />
            Add company
          </Link>
          <LogoutButton />
        </div>
      </aside>

      <main className="min-w-0 flex-1 px-5 py-6 md:px-8 md:py-7">
        <div className="mx-auto flex w-full max-w-[90rem] flex-col gap-5">{children}</div>
      </main>
    </div>
  );
}

function NavLink({
  href,
  active,
  label,
  badge,
}: {
  href?: string;
  active: boolean;
  label: string;
  badge?: string;
}) {
  const base = "flex min-h-10 items-center gap-2 rounded-lg px-2.5 text-sm font-semibold";
  if (!href) {
    return (
      <span aria-disabled="true" className={`${base} text-zinc-500`}>
        {label}
      </span>
    );
  }
  return (
    <Link
      href={href}
      aria-current={active ? "page" : undefined}
      className={`${base} ${
        active ? "bg-navy-raised text-teal" : "text-zinc-300 hover:bg-navy-raised hover:text-white"
      }`}
    >
      {label}
      {badge && (
        <span className="ml-auto rounded-full bg-teal px-2 py-px text-[11px] font-extrabold text-navy">
          {badge}
        </span>
      )}
    </Link>
  );
}

function CompanySwitcher({ companies, current }: { companies: Company[]; current: Company | null }) {
  return (
    <details className="group relative">
      <summary
        aria-label="Switch company"
        className="flex min-h-11 cursor-pointer list-none items-center gap-2.5 rounded-lg border border-zinc-700 bg-navy-raised px-2.5 py-2 [&::-webkit-details-marker]:hidden"
      >
        <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-teal text-[13px] font-extrabold text-navy">
          {(current?.name ?? "?").charAt(0).toUpperCase()}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-bold">{current?.name ?? "Choose a company"}</span>
          {current && (
            <span className="block text-[11px] text-zinc-400">
              {current.currency} · year ends month {current.fiscal_year_end_month}
            </span>
          )}
        </span>
        <ChevronIcon className="size-4 text-zinc-400 transition group-open:rotate-180" />
      </summary>
      <ul className="absolute inset-x-0 top-full z-20 mt-1 flex flex-col gap-0.5 rounded-lg border border-zinc-700 bg-navy-raised p-1 shadow-lg">
        {companies.map((c) => (
          <li key={c.id}>
            <Link
              href={`/companies/${c.id}`}
              aria-current={c.id === current?.id ? "true" : undefined}
              className="flex min-h-9 items-center rounded-md px-2.5 text-sm font-semibold text-zinc-200 hover:bg-zinc-700 aria-[current]:text-teal"
            >
              {c.name}
            </Link>
          </li>
        ))}
        <li>
          <Link
            href="/companies/new"
            className="flex min-h-9 items-center gap-2 rounded-md px-2.5 text-sm font-semibold text-zinc-300 hover:bg-zinc-700"
          >
            <PlusIcon className="size-3.5" /> Add company
          </Link>
        </li>
      </ul>
    </details>
  );
}

function LogoutButton() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const logout = async () => {
    setBusy(true);
    await fetch("/api/session", { method: "DELETE" });
    localStorage.removeItem(LAST_COMPANY_KEY);
    router.replace("/login");
  };
  return (
    <button
      onClick={logout}
      disabled={busy}
      className="flex min-h-10 items-center rounded-lg border-t border-navy-raised px-2.5 text-left text-sm font-semibold text-zinc-400 hover:text-white"
    >
      Log out
    </button>
  );
}
