# Stage 1: type-check and build the static dashboard.
FROM node:24-slim AS build
WORKDIR /app
COPY package.json package-lock.json .npmrc ./
RUN npm ci --no-fund --no-audit
COPY . .
RUN npm run build

# Stage 2: serve it with nginx, which also proxies /api/* to the API container
# (the same job the Vite dev server's proxy does during development).
FROM nginx:1.28-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
