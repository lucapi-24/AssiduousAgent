import { Suspense } from "react";

import { AppShell } from "@/components/app-shell";
import { HomeView } from "@/components/home-view";

export default function Home() {
  return (
    <Suspense>
      <AppShell>
        <HomeView />
      </AppShell>
    </Suspense>
  );
}
