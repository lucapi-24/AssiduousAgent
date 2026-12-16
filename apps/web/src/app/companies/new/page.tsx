import { Suspense } from "react";

import { AppShell } from "@/components/app-shell";
import { CompanyForm } from "@/components/company-form";
import { Card } from "@/components/ui";

export default function NewCompanyPage() {
  return (
    <Suspense>
      <AppShell>
        <div className="flex max-w-xl flex-col gap-5">
          <h1 className="text-3xl font-extrabold tracking-tight">Add a company</h1>
          <Card>
            <CompanyForm />
          </Card>
        </div>
      </AppShell>
    </Suspense>
  );
}
