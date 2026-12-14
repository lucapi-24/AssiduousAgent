import { Suspense } from "react";

import { AppHeader } from "@/components/app-header";
import { PlanView } from "@/components/plan-view";

export default function PlanPage() {
  return (
    <>
      <AppHeader />
      <main className="mx-auto w-full max-w-6xl flex-1 px-6 py-10">
        <Suspense>
          <PlanView />
        </Suspense>
      </main>
    </>
  );
}
