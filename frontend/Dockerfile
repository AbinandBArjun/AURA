FROM node:24.22.3-bookworm-slim@sha256:e0e989b967dacc279681ed81774b2ce9eeebbb0efb8e0c427573235bebf1eda1 AS build

ARG TARGETPLATFORM
WORKDIR /app
COPY package.json package-lock.json ./
RUN test "$TARGETPLATFORM" = linux/amd64 && npm ci --include=dev --ignore-scripts --no-audit --no-fund

COPY index.html tsconfig.json vite.config.ts ./
COPY src/ ./src/
COPY public/ ./public/
ENV VITE_API_BASE_URL=/api/v1
RUN npm run build && test -s dist/index.html

FROM nginx/nginx-unprivileged:1.30.8-alpine@sha256:f6f29b441b4413a6e053eb91757f5ed58667c082771b5064d30b9d2c35fd7b35
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist/ /usr/share/nginx/aura/
USER 101:101
EXPOSE 8080
