import { Suspense } from "react";

import { AppHeader } from "@/components/app-header";
import { CompanyView } from "@/components/company-view";

export default function CompanyPage() {
  return (
    <>
      <AppHeader />
      <main className="mx-auto w-full max-w-6xl flex-1 px-6 py-10">
        <Suspense>
          <CompanyView />
        </Suspense>
      </main>
    </>
  );
}
