import "server-only";

/** Base URL of the FastAPI service, reached from the Next.js server (never from the browser). */
export const API_URL = (process.env.API_URL ?? "http://localhost:8000").replace(/\/$/, "");

export const SESSION_COOKIE = "assiduous_session";

/** Matches the API's access token lifetime (JWT_ACCESS_TOKEN_TTL_MINUTES, default 30). */
export const SESSION_MAX_AGE_SECONDS =
  Number(process.env.SESSION_MAX_AGE_MINUTES ?? "30") * 60;
