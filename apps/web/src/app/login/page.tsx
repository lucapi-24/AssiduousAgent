import Link from "next/link";
import { Suspense } from "react";

import { BrandMark } from "@/components/icons";
import { LoginForm } from "@/components/login-form";

export default function LoginPage() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-navy px-6 py-16">
      <div className="flex w-full max-w-sm flex-col gap-6 rounded-2xl bg-surface p-8 shadow-xl">
        <div className="flex flex-col gap-3">
          <span className="flex items-center gap-2 text-white">
            <BrandMark className="h-[18px] w-5" />
            <span className="text-[15px] font-extrabold tracking-wider text-ink">ASSIDUOUS</span>
          </span>
          <div>
            <h1 className="text-2xl font-extrabold tracking-tight">Sign in</h1>
            <p className="text-sm text-zinc-600">Agentic 5-year financial plan</p>
          </div>
        </div>
        <Suspense>
          <LoginForm />
        </Suspense>
        <p className="text-center text-sm text-zinc-600">
          New to Assiduous?{" "}
          <Link href="/signup" className="font-semibold text-brand">
            Create an account
          </Link>
        </p>
      </div>
    </main>
  );
}
