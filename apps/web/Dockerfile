# syntax=docker/dockerfile:1.7
# Build context: repository root (pnpm workspace).

FROM node:22-alpine AS base
RUN corepack enable
WORKDIR /app

FROM base AS deps
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/web/package.json apps/web/package.json
RUN --mount=type=cache,id=pnpm,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile --filter web...

FROM deps AS build
COPY apps/web apps/web
ENV NEXT_TELEMETRY_DISABLED=1
# sharp only serves next/image optimisation, which is off (images.unoptimized): drop it.
# git does not keep empty folders: without static files, public/ is missing in a fresh clone.
RUN mkdir -p apps/web/public \
    && pnpm --filter web build \
    && rm -rf apps/web/.next/standalone/node_modules/.pnpm/sharp@* \
              apps/web/.next/standalone/node_modules/.pnpm/@img+*

FROM node:22-alpine AS runtime
WORKDIR /app
# API_URL is read at runtime by the Next.js server (BFF); the browser never calls the API directly.
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0 API_URL=http://api:8000
RUN addgroup -S app && adduser -S app -G app
# Code stays owned by root: the app user can run it but not change it.
COPY --from=build /app/apps/web/.next/standalone ./
COPY --from=build /app/apps/web/.next/static ./apps/web/.next/static
COPY --from=build /app/apps/web/public ./apps/web/public
# Next.js writes its render cache here at runtime.
RUN mkdir -p apps/web/.next/cache && chown app:app apps/web/.next/cache
USER app
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 --start-period=30s --start-interval=2s \
    CMD node -e "fetch('http://localhost:3000/login').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"
CMD ["node", "apps/web/server.js"]
