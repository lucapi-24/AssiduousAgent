import { Suspense } from "react";

import { AppShell } from "@/components/app-shell";
import { PlanView } from "@/components/plan-view";

export default function PlanPage() {
  return (
    <Suspense>
      <AppShell>
        <PlanView />
      </AppShell>
    </Suspense>
  );
}
