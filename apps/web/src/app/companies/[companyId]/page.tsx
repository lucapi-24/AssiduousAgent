import { Suspense } from "react";

import { AppShell } from "@/components/app-shell";
import { CompanyView } from "@/components/company-view";

export default function CompanyPage() {
  return (
    <Suspense>
      <AppShell>
        <CompanyView />
      </AppShell>
    </Suspense>
  );
}
