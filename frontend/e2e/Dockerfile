# Browser tests. Chromium comes from Playwright's own download. Browsers and system packages
# are installed as root; the tests themselves run as the unprivileged "node" user.
FROM node:24-bookworm-slim
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN npm install -g pnpm@10.18.0
WORKDIR /app
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile && pnpm exec playwright install --with-deps chromium
COPY --chown=node:node . .
RUN chown node:node /app
USER node
CMD ["pnpm", "e2e"]
