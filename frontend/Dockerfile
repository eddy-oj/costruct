FROM node:22-alpine@sha256:c610fcdfb1d5b4740dd70c284ed3cb16bb857e0f7166196e36a5501df7a3aa32 AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG NODE_MAX_OLD_SPACE_SIZE=4096
ARG VITE_PAINT_SNAPSHOT_ENABLED=false
ARG VITE_PAINT_SNAPSHOT_PROJECT_IDS=
ENV VITE_PAINT_SNAPSHOT_ENABLED=${VITE_PAINT_SNAPSHOT_ENABLED} \
    VITE_PAINT_SNAPSHOT_PROJECT_IDS=${VITE_PAINT_SNAPSHOT_PROJECT_IDS}
RUN NODE_OPTIONS="--max-old-space-size=${NODE_MAX_OLD_SPACE_SIZE}" npm run build

FROM nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10 AS runtime
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY nginx-main.conf /etc/nginx/nginx.conf
RUN chown -R nginx:nginx /usr/share/nginx/html
USER nginx
EXPOSE 8080
ENTRYPOINT []
CMD ["nginx", "-g", "daemon off;"]
