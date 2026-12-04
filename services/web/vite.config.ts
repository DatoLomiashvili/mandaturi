import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // keep every asset a real file: the CSP allows fonts only from 'self', not data: URLs
  build: { assetsInlineLimit: 0 },
  // 47801 when run on your computer; the container passes --port 5173 explicitly
  server: { host: "0.0.0.0", port: Number(process.env.WEB_PORT ?? 47801), strictPort: true },
  preview: { host: "0.0.0.0", port: Number(process.env.WEB_PORT ?? 47801), strictPort: true },
});
