import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const backend = "http://127.0.0.1:8765";
const api = ["/chat", "/proposals", "/undo", "/alerts", "/metrics", "/briefing", "/status", "/speak", "/voice", "/health", "/panel", "/pending"];

// The built HUD is served by the VEDA backend at /hud/. In `npm run dev` the API calls are proxied to it.
export default defineConfig({
  base: "/hud/",
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      ...Object.fromEntries(api.map((p) => [p, backend])),
      "/ws": { target: backend.replace("http", "ws"), ws: true },
    },
  },
  test: { environment: "jsdom", globals: true },
});
