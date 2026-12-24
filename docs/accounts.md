# Accounts and sign-up

Anyone can create an account (turn it off with `SIGNUP_ENABLED=false`); it opens a new
organisation with the person as its admin, named after them: the form does not ask for one, and
the companies to model are added inside the app. `assiduous-admin create-user` still works for
seeding.

1. **E-mail.** `POST /auth/signup/code` e-mails a 6-digit code. The answer is the same
   whether or not the address has an account; a registered address gets a "you already have
   an account" e-mail instead of a code, so the form can't be used to find out who is
   registered.
2. **Code.** `POST /auth/signup/verify` checks it and returns a signup token (15 minutes).
   The web app keeps that token in an `httpOnly` cookie limited to `/api/signup`.
3. **Password.** `POST /auth/signup/complete` checks the password policy, creates the
   organisation and the user, and signs them in. The token works once.

| Protection | Default (setting) |
| --- | --- |
| Code stored as HMAC-SHA256 keyed by a key derived from the server secret, never in clear | — |
| Code lifetime | 15 min (`SIGNUP_CODE_TTL_MINUTES`) |
| Wrong guesses before the code is void | 5 (`SIGNUP_CODE_MAX_ATTEMPTS`) |
| Wait between two codes for one address | 60 s (`SIGNUP_RESEND_COOLDOWN_SECONDS`) |
| Codes per address per hour | 5 (`SIGNUP_MAX_CODES_PER_EMAIL_PER_HOUR`) |
| Codes per client IP per hour | 20 (`SIGNUP_MAX_CODES_PER_IP_PER_HOUR`) |
| Password | 12–128 characters, not repetitive, not containing the e-mail (NIST 800-63B style) |

A newer code voids the older one; requests for one address are serialised with a Postgres
advisory lock so parallel calls can't slip past the limits. Over-limit calls get `429` with
`Retry-After`. E-mail is sent after the response, so a slow or failing provider neither delays
the answer nor shows in it (failures are logged).

**E-mail providers** (`EMAIL_BACKEND`): `console` writes the e-mail to the API log (local
only; refused in staging/production) and `smtp` works with any provider. Free options:
[Brevo](https://www.brevo.com/free-smtp-server/) (300 e-mails a day,
`smtp-relay.brevo.com:587`) or Gmail with an app password (`smtp.gmail.com:587`). Docker
Compose includes [Mailpit](https://mailpit.axllent.org/), which catches every e-mail at
http://localhost:8025.

The per-IP limit uses the client address. Behind a reverse proxy, set uvicorn's
`FORWARDED_ALLOW_IPS` to the proxy's address so `X-Forwarded-For` is trusted only from it.
