import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { isSameOrigin } from "@/lib/same-origin";
import {
  API_URL,
  SESSION_COOKIE,
  SESSION_MAX_AGE_SECONDS,
  SIGNUP_COOKIE,
  SIGNUP_MAX_AGE_SECONDS,
} from "@/lib/server-config";

// Sign-up in three calls: /api/signup/code -> /api/signup/verify -> /api/signup/complete.
// The proof that the e-mail was verified (signup token) lives in an httpOnly cookie between
// the last two steps, so page scripts never see it; the final step swaps it for a session.

const STEPS = new Set(["code", "verify", "complete"]);
const COOKIE_OPTIONS = {
  httpOnly: true,
  secure: process.env.NODE_ENV === "production",
  sameSite: "strict",
} as const;

function fail(detail: string, status: number) {
  return NextResponse.json({ detail }, { status });
}

async function callApi(path: string, body: unknown, request: NextRequest) {
  const headers = new Headers({ "Content-Type": "application/json" });
  // Lets the API rate-limit per client. Trusted only where FORWARDED_ALLOW_IPS allows it.
  const forwardedFor = request.headers.get("x-forwarded-for");
  if (forwardedFor) headers.set("X-Forwarded-For", forwardedFor);
  return fetch(`${API_URL}/api/v1/auth/signup/${path}`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    cache: "no-store",
  }).catch(() => null);
}

function asText(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

/** Passes the API's answer on (detail text and Retry-After), hiding anything else. */
async function relayError(upstream: Response | null) {
  if (!upstream) return fail("Sign-up service unavailable", 502);
  const body = (await upstream.json().catch(() => ({}))) as { detail?: unknown };
  const detail =
    typeof body.detail === "string"
      ? body.detail
      : upstream.status === 422
        ? "Please check the details you entered"
        : "Something went wrong. Please try again.";
  const response = fail(detail, upstream.status >= 500 ? 502 : upstream.status);
  const retryAfter = upstream.headers.get("retry-after");
  if (retryAfter) response.headers.set("Retry-After", retryAfter);
  return response;
}

export async function POST(request: NextRequest, ctx: RouteContext<"/api/signup/[step]">) {
  const { step } = await ctx.params;
  if (!STEPS.has(step)) return fail("Not found", 404);
  if (!isSameOrigin(request.headers.get("origin"), request.headers.get("host"))) {
    return fail("Cross-site request refused", 403);
  }
  const input = ((await request.json().catch(() => null)) ?? {}) as Record<string, unknown>;
  const store = await cookies();

  if (step === "code") {
    const email = asText(input.email);
    if (!email) return fail("E-mail is required", 422);
    const upstream = await callApi("code", { email }, request);
    if (!upstream?.ok) return relayError(upstream);
    return NextResponse.json(await upstream.json(), { status: 202 });
  }

  if (step === "verify") {
    const email = asText(input.email);
    const code = asText(input.code);
    if (!email || !code) return fail("E-mail and code are required", 422);
    const upstream = await callApi("verify", { email, code }, request);
    if (!upstream?.ok) return relayError(upstream);
    const { signup_token: token } = (await upstream.json()) as { signup_token: string };
    store.set(SIGNUP_COOKIE, token, {
      ...COOKIE_OPTIONS,
      path: "/api/signup",
      maxAge: SIGNUP_MAX_AGE_SECONDS,
    });
    return NextResponse.json({ ok: true });
  }

  const token = store.get(SIGNUP_COOKIE)?.value;
  if (!token) return fail("Your sign-up session has expired. Please start again.", 400);
  const fullName = asText(input.full_name);
  const organisationName = asText(input.organisation_name);
  const password = asText(input.password);
  if (!fullName || !organisationName || !password) {
    return fail("Name, organisation and password are required", 422);
  }
  const upstream = await callApi(
    "complete",
    {
      signup_token: token,
      full_name: fullName,
      organisation_name: organisationName,
      password,
    },
    request,
  );
  if (!upstream?.ok) {
    // A used or expired token can't be retried; a weak password can.
    if (upstream?.status === 400 || upstream?.status === 409) {
      store.delete({ name: SIGNUP_COOKIE, path: "/api/signup" });
    }
    return relayError(upstream);
  }
  const { access_token: session } = (await upstream.json()) as { access_token: string };
  store.delete({ name: SIGNUP_COOKIE, path: "/api/signup" });
  store.set(SESSION_COOKIE, session, {
    ...COOKIE_OPTIONS,
    path: "/",
    maxAge: SESSION_MAX_AGE_SECONDS,
  });
  return NextResponse.json({ ok: true }, { status: 201 });
}
