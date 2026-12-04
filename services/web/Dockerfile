FROM node:22-alpine
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
ARG VITE_CONTROL_URL=http://localhost:47800
ENV VITE_CONTROL_URL=$VITE_CONTROL_URL
RUN npm run build
USER node
EXPOSE 5173
CMD ["npx", "vite", "preview", "--host", "0.0.0.0", "--port", "5173"]
