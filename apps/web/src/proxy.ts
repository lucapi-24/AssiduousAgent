import { NextResponse, type NextRequest } from "next/server";

// Optimistic check only (no API call): pages without a session cookie go to the login page.
// Every API call is still authorised by the API itself.
const SESSION_COOKIE = "assiduous_session";

export function proxy(request: NextRequest) {
  if (request.cookies.has(SESSION_COOKIE)) return NextResponse.next();
  const login = new URL("/login", request.url);
  login.searchParams.set("next", request.nextUrl.pathname);
  return NextResponse.redirect(login);
}

export const config = {
  matcher: ["/((?!login|signup|api|_next/static|_next/image|favicon.ico).*)"],
};
