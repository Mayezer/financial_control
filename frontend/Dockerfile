FROM node:22-alpine AS build
WORKDIR /workspace
COPY package*.json ./
RUN npx --yes npm@11.21.3 ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:stable-alpine AS runtime
RUN apk upgrade --no-cache \
    && sed -i '/^user /d; s|/run/nginx.pid|/tmp/nginx.pid|' /etc/nginx/nginx.conf \
    && chown -R nginx:nginx /var/cache/nginx
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /workspace/dist/financial-control/browser /usr/share/nginx/html
USER nginx
EXPOSE 8080

