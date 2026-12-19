import "server-only";

/** Base URL of the FastAPI service, reached from the Next.js server (never from the browser). */
export const API_URL = (process.env.API_URL ?? "http://localhost:8000").replace(/\/$/, "");

export const SESSION_COOKIE = "assiduous_session";

/** Matches the API's access token lifetime (JWT_ACCESS_TOKEN_TTL_MINUTES, default 30). */
export const SESSION_MAX_AGE_SECONDS =
  Number(process.env.SESSION_MAX_AGE_MINUTES ?? "30") * 60;

/** Holds the proof of a verified e-mail between the code and password steps of sign-up. */
export const SIGNUP_COOKIE = "assiduous_signup";

/** Matches the API's SIGNUP_TOKEN_TTL_MINUTES (default 15). */
export const SIGNUP_MAX_AGE_SECONDS = Number(process.env.SIGNUP_TOKEN_TTL_MINUTES ?? "15") * 60;
