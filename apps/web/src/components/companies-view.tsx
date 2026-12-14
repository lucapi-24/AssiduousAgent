"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { api, postJson } from "@/lib/client";
import type { Company } from "@/lib/types";

import { Button, Card, ErrorText, Muted } from "./ui";
import { usePoll } from "./use-poll";

const input =
  "rounded-md border border-zinc-300 px-2 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900";

export function CompaniesView() {
  const { data: companies, error, refresh } = usePoll(() => api<Company[]>("/companies"));
  const [formError, setFormError] = useState<string | null>(null);

  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    try {
      await postJson<Company>("/companies", {
        name: form.get("name"),
        currency: String(form.get("currency")).toUpperCase(),
        fiscal_year_end_month: Number(form.get("month")),
      });
      formElement.reset();
      setFormError(null);
      await refresh();
    } catch (e) {
      setFormError(e instanceof Error ? e.message : "Could not create the company");
    }
  };

  return (
    <div className="flex flex-col gap-6">
      <Card title="Companies">
        <ErrorText error={error} />
        {companies === null && !error && <Muted>Loading…</Muted>}
        {companies?.length === 0 && <Muted>No companies yet. Add the first one below.</Muted>}
        <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
          {companies?.map((c) => (
            <li key={c.id} className="flex items-center justify-between py-2">
              <Link href={`/companies/${c.id}`} className="font-medium hover:underline">
                {c.name}
              </Link>
              <span className="text-sm text-zinc-500">
                {c.currency} · year ends month {c.fiscal_year_end_month}
              </span>
            </li>
          ))}
        </ul>
      </Card>
      <Card title="Add a company">
        <form onSubmit={create} className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-sm">
            Name
            <input name="name" required maxLength={200} className={input} />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            Currency
            <input
              name="currency"
              required
              pattern="[A-Za-z]{3}"
              defaultValue="EUR"
              className={`${input} w-20`}
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            Year-end month
            <input
              name="month"
              type="number"
              min={1}
              max={12}
              defaultValue={6}
              className={`${input} w-24`}
            />
          </label>
          <Button type="submit">Add</Button>
        </form>
        <div className="mt-2">
          <ErrorText error={formError} />
        </div>
      </Card>
    </div>
  );
}
