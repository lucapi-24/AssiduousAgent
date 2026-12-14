/**
 * CSRF guard for cookie-authenticated mutations: the browser always sends Origin on POST, PUT
 * and DELETE, and it must match the host the request was sent to. The session cookie is also
 * SameSite=Strict; this check is the second layer.
 */
export function isSameOrigin(origin: string | null, host: string | null): boolean {
  if (!origin || !host) return false;
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

export function needsOriginCheck(method: string): boolean {
  return !SAFE_METHODS.has(method.toUpperCase());
}

/** Only plain path segments may be forwarded to the API (no "..", no encoded slashes). */
export function isSafePath(segments: string[]): boolean {
  return segments.length > 0 && segments.every((s) => /^[A-Za-z0-9_-]+$/.test(s));
}
