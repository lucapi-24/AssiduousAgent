import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { isSafePath, isSameOrigin, needsOriginCheck } from "@/lib/same-origin";
import { API_URL, SESSION_COOKIE } from "@/lib/server-config";

// Backend-for-frontend: forwards browser calls to the API with the token from the httpOnly
// session cookie, so the token never reaches JavaScript and the API needs no CORS for the app.

const FORWARDED_RESPONSE_HEADERS = ["content-type", "content-disposition", "retry-after", "x-request-id"];

async function forward(request: NextRequest, ctx: RouteContext<"/api/backend/[...path]">) {
  const { path } = await ctx.params;
  if (!isSafePath(path)) {
    return NextResponse.json({ detail: "Not found" }, { status: 404 });
  }
  if (
    needsOriginCheck(request.method) &&
    !isSameOrigin(request.headers.get("origin"), request.headers.get("host"))
  ) {
    return NextResponse.json({ detail: "Cross-site request refused" }, { status: 403 });
  }
  const store = await cookies();
  const token = store.get(SESSION_COOKIE)?.value;
  if (!token) {
    return NextResponse.json({ detail: "Not authenticated" }, { status: 401 });
  }

  const headers = new Headers({ Authorization: `Bearer ${token}` });
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("Content-Type", contentType);
  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  const upstream = await fetch(`${API_URL}/api/v1/${path.join("/")}${request.nextUrl.search}`, {
    method: request.method,
    headers,
    body: hasBody ? request.body : undefined,
    // Streams the upload instead of buffering it (needed for request bodies in Node fetch).
    ...(hasBody ? { duplex: "half" } : {}),
    cache: "no-store",
  } as RequestInit).catch(() => null);
  if (!upstream) {
    return NextResponse.json({ detail: "The API is not reachable" }, { status: 502 });
  }

  if (upstream.status === 401) store.delete(SESSION_COOKIE);
  const responseHeaders = new Headers();
  for (const name of FORWARDED_RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  return new NextResponse(upstream.body, { status: upstream.status, headers: responseHeaders });
}

export const GET = forward;
export const POST = forward;
export const PUT = forward;
