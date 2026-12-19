"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";

import { Button, ErrorText } from "./ui";

export const MIN_PASSWORD_LENGTH = 12;

/** Client-side hint only; the API enforces the full policy. */
export function passwordProblem(password: string, confirm: string): string | null {
  if (password.length < MIN_PASSWORD_LENGTH) {
    return `Use at least ${MIN_PASSWORD_LENGTH} characters (a short phrase works well).`;
  }
  if (password !== confirm) return "The passwords do not match.";
  return null;
}

/** "45 s" or "2 min" for a wait in seconds. */
export function formatWait(seconds: number): string {
  return seconds < 90 ? `${Math.max(1, Math.ceil(seconds))} s` : `${Math.ceil(seconds / 60)} min`;
}

type Step = "email" | "code" | "password";

type Result = { ok: true; body: Record<string, unknown> } | { ok: false; error: string; retryAfter: number };

async function post(step: string, payload: Record<string, string>): Promise<Result> {
  const response = await fetch(`/api/signup/${step}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  }).catch(() => null);
  if (!response) return { ok: false, error: "Network error. Please try again.", retryAfter: 0 };
  const body = (await response.json().catch(() => ({}))) as Record<string, unknown>;
  if (response.ok) return { ok: true, body };
  const retryAfter = Number(response.headers.get("retry-after") ?? "0");
  const detail = typeof body.detail === "string" ? body.detail : "Something went wrong.";
  const error = retryAfter > 0 ? `${detail} Try again in ${formatWait(retryAfter)}.` : detail;
  return { ok: false, error, retryAfter };
}

const INPUT =
  "min-h-10 rounded-lg border border-zinc-300 px-3 py-2 focus:border-brand focus:outline-2 focus:outline-brand-soft";

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-1 text-sm">
      {label}
      {children}
    </label>
  );
}

/** Counts down to zero once a second. */
function useCountdown(): [number, (seconds: number) => void] {
  const [left, setLeft] = useState(0);
  useEffect(() => {
    if (left <= 0) return;
    const timer = setTimeout(() => setLeft((s) => s - 1), 1000);
    return () => clearTimeout(timer);
  }, [left]);
  return [left, setLeft];
}

export function SignupForm() {
  const router = useRouter();
  const [step, setStep] = useState<Step>("email");
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [resendIn, setResendIn] = useCountdown();

  const requestCode = async (address: string) => {
    setBusy(true);
    setError(null);
    const result = await post("code", { email: address });
    setBusy(false);
    if (!result.ok) {
      setError(result.error);
      if (result.retryAfter > 0) setResendIn(result.retryAfter);
      return false;
    }
    setResendIn(Number(result.body.resend_after_seconds ?? 60));
    const minutes = Math.round(Number(result.body.expires_in_seconds ?? 900) / 60);
    setNotice(`We sent a 6-digit code to ${address}. It expires in ${minutes} minutes.`);
    return true;
  };

  const submitEmail = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const address = String(new FormData(event.currentTarget).get("email") ?? "").trim();
    setEmail(address);
    if (await requestCode(address)) setStep("code");
  };

  const submitCode = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const code = String(new FormData(event.currentTarget).get("code") ?? "").replace(/\s/g, "");
    setBusy(true);
    setError(null);
    const result = await post("verify", { email, code });
    setBusy(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setNotice(null);
    setStep("password");
  };

  const submitPassword = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const password = String(form.get("password") ?? "");
    const problem = passwordProblem(password, String(form.get("confirm") ?? ""));
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    const result = await post("complete", {
      full_name: String(form.get("full_name") ?? "").trim(),
      organisation_name: String(form.get("organisation_name") ?? "").trim(),
      password,
    });
    if (result.ok) {
      router.replace("/");
      return;
    }
    setBusy(false);
    setError(result.error);
    if (result.error.includes("start again")) setStep("email");
  };

  const startOver = () => {
    setStep("email");
    setError(null);
    setNotice(null);
  };

  return (
    <div className="flex flex-col gap-4">
      <ol className="flex gap-2 text-xs font-semibold text-zinc-500" aria-label="Sign-up steps">
        {(["email", "code", "password"] as const).map((s, i) => (
          <li
            key={s}
            aria-current={s === step ? "step" : undefined}
            className={s === step ? "text-brand" : undefined}
          >
            {i + 1}. {s === "email" ? "E-mail" : s === "code" ? "Code" : "Password"}
          </li>
        ))}
      </ol>
      {notice && (
        <p role="status" className="text-sm text-zinc-600">
          {notice}
        </p>
      )}

      {step === "email" && (
        <form onSubmit={submitEmail} className="flex flex-col gap-4">
          <Field label="Work e-mail">
            <input
              name="email"
              type="email"
              required
              maxLength={254}
              autoComplete="email"
              defaultValue={email}
              className={INPUT}
            />
          </Field>
          <ErrorText error={error} />
          <Button type="submit" disabled={busy || resendIn > 0}>
            {busy ? "Sending…" : "Send me a code"}
          </Button>
        </form>
      )}

      {step === "code" && (
        <form onSubmit={submitCode} className="flex flex-col gap-4">
          <Field label="6-digit code">
            <input
              name="code"
              required
              inputMode="numeric"
              pattern="\d{6}"
              maxLength={6}
              autoComplete="one-time-code"
              autoFocus
              className={`${INPUT} tracking-[0.4em]`}
            />
          </Field>
          <ErrorText error={error} />
          <Button type="submit" disabled={busy}>
            {busy ? "Checking…" : "Verify"}
          </Button>
          <div className="flex justify-between text-sm">
            <button
              type="button"
              onClick={() => void requestCode(email)}
              disabled={busy || resendIn > 0}
              className="font-semibold text-brand disabled:text-zinc-400"
            >
              {resendIn > 0 ? `Resend in ${formatWait(resendIn)}` : "Resend code"}
            </button>
            <button type="button" onClick={startOver} className="text-zinc-600 underline">
              Use another e-mail
            </button>
          </div>
        </form>
      )}

      {step === "password" && (
        <form onSubmit={submitPassword} className="flex flex-col gap-4">
          <p className="text-sm text-zinc-600">
            {email} is verified. Finish your account.
          </p>
          <Field label="Your name">
            <input name="full_name" required maxLength={200} autoComplete="name" className={INPUT} />
          </Field>
          <Field label="Organisation">
            <input
              name="organisation_name"
              required
              maxLength={200}
              autoComplete="organization"
              className={INPUT}
            />
          </Field>
          {/* Lets password managers save the new credentials against the e-mail. */}
          <input type="hidden" name="username" autoComplete="username" value={email} readOnly />
          <Field label="Password">
            <input
              name="password"
              type="password"
              required
              minLength={MIN_PASSWORD_LENGTH}
              maxLength={128}
              autoComplete="new-password"
              aria-describedby="password-hint"
              className={INPUT}
            />
          </Field>
          <p id="password-hint" className="-mt-2 text-xs text-zinc-500">
            At least {MIN_PASSWORD_LENGTH} characters. A short phrase is easy to remember.
          </p>
          <Field label="Repeat password">
            <input
              name="confirm"
              type="password"
              required
              autoComplete="new-password"
              className={INPUT}
            />
          </Field>
          <ErrorText error={error} />
          <Button type="submit" disabled={busy}>
            {busy ? "Creating account…" : "Create account"}
          </Button>
        </form>
      )}

      <p className="text-center text-sm text-zinc-600">
        Already have an account?{" "}
        <Link href="/login" className="font-semibold text-brand">
          Sign in
        </Link>
      </p>
    </div>
  );
}
