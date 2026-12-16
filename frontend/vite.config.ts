import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// /api goes to the FastAPI backend, so the browser sees one site and the session cookie is first-party.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": { target: "http://localhost:8000" } },
  },
});
