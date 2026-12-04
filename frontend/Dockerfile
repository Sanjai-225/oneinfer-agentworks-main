# AgentWorks frontend (Next.js 14, standalone output).
# The browser calls this container's same-origin proxy (/api/* -> BACKEND_URL), so NEXT_PUBLIC_API_URL stays
# empty and the image works on any host. BACKEND_URL is read at container START (frontend/.env.docker), not
# at build time. No secrets belong in this container.

# ---- 1. dependencies -----------------------------------------------------------------------------------
FROM node:20-bookworm-slim AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

# ---- 2. build ------------------------------------------------------------------------------------------
FROM node:20-bookworm-slim AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1 \
    NEXT_OUTPUT_STANDALONE=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
# <agentworks-app> for the OneInfer console first (public/widget/agentworks.js), then the site, which serves it.
RUN npm run build:widget && npm run build

# ---- 3. runtime ----------------------------------------------------------------------------------------
FROM node:20-bookworm-slim AS runtime
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
# Standalone output leaves public/ out; it holds widget/agentworks.js, the element the OneInfer console loads.
COPY --from=build --chown=node:node /app/public ./public
USER node
EXPOSE 3000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=5 \
  CMD node -e "fetch('http://127.0.0.1:3000/login').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

CMD ["node", "server.js"]
