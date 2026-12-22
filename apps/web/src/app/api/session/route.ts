import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { isSameOrigin } from "@/lib/same-origin";
import { API_URL, SESSION_COOKIE, SESSION_MAX_AGE_SECONDS } from "@/lib/server-config";

/** Log in: exchange e-mail and password for an API token kept in an httpOnly cookie. */
export async function POST(request: NextRequest) {
  if (!isSameOrigin(request.headers.get("origin"), request.headers.get("host"))) {
    return NextResponse.json({ detail: "Cross-site request refused" }, { status: 403 });
  }
  const body: unknown = await request.json().catch(() => null);
  const { email, password } = (body ?? {}) as { email?: unknown; password?: unknown };
  if (typeof email !== "string" || typeof password !== "string") {
    return NextResponse.json({ detail: "E-mail and password are required" }, { status: 422 });
  }
  const headers = new Headers({ "Content-Type": "application/json" });
  // Lets the API limit guesses per client. Trusted only where FORWARDED_ALLOW_IPS allows it.
  const forwardedFor = request.headers.get("x-forwarded-for");
  if (forwardedFor) headers.set("X-Forwarded-For", forwardedFor);
  const response = await fetch(`${API_URL}/api/v1/auth/login`, {
    method: "POST",
    headers,
    body: JSON.stringify({ email, password }),
    cache: "no-store",
  }).catch(() => null);
  if (response?.status === 429 || response?.status === 503) {
    const retryAfter = response.headers.get("retry-after") ?? "30";
    return NextResponse.json(
      { detail: `Too many attempts. Try again in ${retryAfter} seconds` },
      { status: response.status, headers: { "Retry-After": retryAfter } },
    );
  }
  if (!response?.ok) {
    const status = response?.status === 401 ? 401 : 502;
    const detail = status === 401 ? "Invalid e-mail or password" : "Login service unavailable";
    return NextResponse.json({ detail }, { status });
  }
  const { access_token: token } = (await response.json()) as { access_token: string };
  (await cookies()).set(SESSION_COOKIE, token, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "strict",
    path: "/",
    maxAge: SESSION_MAX_AGE_SECONDS,
  });
  return NextResponse.json({ ok: true });
}

/** Log out. */
export async function DELETE(request: NextRequest) {
  if (!isSameOrigin(request.headers.get("origin"), request.headers.get("host"))) {
    return NextResponse.json({ detail: "Cross-site request refused" }, { status: 403 });
  }
  (await cookies()).delete(SESSION_COOKIE);
  return NextResponse.json({ ok: true });
}
