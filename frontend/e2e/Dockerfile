# Browser tests. Chromium comes from Playwright's own download.
FROM node:24-bookworm-slim
RUN npm install -g pnpm@10.18.0
WORKDIR /app
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile && pnpm exec playwright install --with-deps chromium
COPY . .
CMD ["pnpm", "e2e"]
