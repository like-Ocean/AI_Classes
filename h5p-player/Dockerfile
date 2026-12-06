FROM node:22-alpine AS runtime
WORKDIR /player
COPY package*.json ./
RUN npm ci --omit=dev --ignore-scripts

FROM nginxinc/nginx-unprivileged:stable-alpine
COPY --from=runtime /player/node_modules/h5p-standalone/dist/ /usr/share/nginx/html/runtime/
COPY index.html player.js /usr/share/nginx/html/
