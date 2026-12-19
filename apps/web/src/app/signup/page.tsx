import { BrandMark } from "@/components/icons";
import { SignupForm } from "@/components/signup-form";

export default function SignupPage() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-navy px-6 py-16">
      <div className="flex w-full max-w-sm flex-col gap-6 rounded-2xl bg-surface p-8 shadow-xl">
        <div className="flex flex-col gap-3">
          <span className="flex items-center gap-2 text-white">
            <BrandMark className="h-[18px] w-5" />
            <span className="text-[15px] font-extrabold tracking-wider text-ink">ASSIDUOUS</span>
          </span>
          <div>
            <h1 className="text-2xl font-extrabold tracking-tight">Create your account</h1>
            <p className="text-sm text-zinc-600">We will e-mail you a code to confirm it is you</p>
          </div>
        </div>
        <SignupForm />
      </div>
    </main>
  );
}
