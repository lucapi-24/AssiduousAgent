import { Suspense } from "react";

import { AppHeader } from "@/components/app-header";
import { CompaniesView } from "@/components/companies-view";
import { PipelineSteps } from "@/components/pipeline-steps";

export default function Home() {
  return (
    <>
      <AppHeader />
      <main className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-8 px-6 py-10">
        <header className="flex flex-col gap-2">
          <h1 className="text-3xl font-semibold tracking-tight">5-year financial plan</h1>
          <p className="text-zinc-600 dark:text-zinc-400">
            Upload the company&apos;s documents and follow the agents stage by stage. Each stage
            waits for your review before the next one runs.
          </p>
        </header>
        <PipelineSteps />
        <Suspense>
          <CompaniesView />
        </Suspense>
      </main>
    </>
  );
}
