FROM node:22-alpine AS build
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_STANDALONE=1 BACKEND_ORIGIN=http://backend:8000
WORKDIR /app
ARG NPM_REGISTRY
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --legacy-peer-deps --replace-registry-host=always --no-audit --no-fund --registry="${NPM_REGISTRY:-https://registry.npmjs.org}"
COPY . .
RUN npm run build

FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3001 HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/public ./public
USER node
EXPOSE 3001
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=5 CMD wget -qO- http://127.0.0.1:3001/ > /dev/null || exit 1
CMD ["node", "server.js"]
