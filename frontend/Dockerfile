FROM node:24-slim
WORKDIR /app
COPY frontend/package*.json ./
RUN npm ci && chown node:node /app /app/node_modules
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/public public
COPY frontend/src src
USER node
CMD ["npm","run","dev","--","--host","0.0.0.0"]
