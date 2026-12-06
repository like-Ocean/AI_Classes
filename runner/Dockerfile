FROM node:24-alpine@sha256:c20202e30389495313c0525dea9595a486ff2b09dda6bdf40bf95706e2498a54 AS base
WORKDIR /app
RUN mkdir -p /run/homework && chown node:node /run/homework && chmod 0700 /run/homework

FROM base AS relay
COPY relay.mjs ./
USER node
CMD ["node", "relay.mjs"]

FROM base AS runner
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund
COPY server.mjs guest.mjs limits.mjs guest-output.mjs quickjs.mjs lua.mjs lua-stdio.lua ./
USER node
CMD ["node", "server.mjs"]
