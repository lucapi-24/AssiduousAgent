"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { postJson } from "@/lib/client";
import type { Company } from "@/lib/types";

import { Button, ErrorText } from "./ui";

const input =
  "min-h-10 rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm focus:border-brand focus:outline-2 focus:outline-brand-soft";

/** Register a company and open its overview. */
export function CompanyForm() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    try {
      const company = await postJson<Company>("/companies", {
        name: form.get("name"),
        currency: String(form.get("currency")).toUpperCase(),
        fiscal_year_end_month: Number(form.get("month")),
      });
      setError(null);
      router.push(`/companies/${company.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not create the company");
      setBusy(false);
    }
  };

  return (
    <form onSubmit={create} className="flex flex-col gap-4">
      <label className="flex flex-col gap-1.5 text-sm font-semibold">
        Company name
        <input name="name" required maxLength={200} className={input} />
      </label>
      <div className="flex flex-wrap gap-4">
        <label className="flex flex-col gap-1.5 text-sm font-semibold">
          Currency
          <input
            name="currency"
            required
            pattern="[A-Za-z]{3}"
            defaultValue="EUR"
            className={`${input} w-24`}
          />
        </label>
        <label className="flex flex-col gap-1.5 text-sm font-semibold">
          Financial year ends in month
          <input
            name="month"
            type="number"
            min={1}
            max={12}
            defaultValue={6}
            className={`${input} w-28`}
          />
        </label>
      </div>
      <ErrorText error={error} />
      <div>
        <Button type="submit" disabled={busy}>
          {busy ? "Creating…" : "Create company"}
        </Button>
      </div>
    </form>
  );
}
