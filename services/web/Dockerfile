FROM node:22-alpine
WORKDIR /app
# Everything runs as the unprivileged `node` user, who must own /app:
# `vite preview` writes a compiled copy of vite.config.ts into node_modules/.vite-temp.
RUN chown node:node /app
USER node
COPY --chown=node:node package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY --chown=node:node . .
ARG VITE_CONTROL_URL=http://localhost:47800
ENV VITE_CONTROL_URL=$VITE_CONTROL_URL
RUN npm run build
EXPOSE 5173
CMD ["npx", "vite", "preview", "--host", "0.0.0.0", "--port", "5173"]
