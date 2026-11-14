# ── FASA Frontend Dockerfile ──
# Multi-stage build:
#   Stage 1 (builder): Installs deps + builds React/Vite production bundle
#   Stage 2 (runtime): Serves static files via Nginx with API reverse proxy

# ── Stage 1: Build ──
FROM node:18-alpine AS builder

WORKDIR /app

# Copy package manifests first for layer caching
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

# Copy all frontend source and build
COPY frontend/ .
RUN npm run build

# ── Stage 2: Serve ──
FROM nginx:alpine

# Remove the default Nginx site configuration
RUN rm /etc/nginx/conf.d/default.conf

# Install our custom Nginx config (reverse proxy for /api → backend)
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf

# Copy the production build output from Stage 1
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
