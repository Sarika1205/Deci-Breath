import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { VitePWA } from "vite-plugin-pwa";

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      includeAssets: ["favicon.svg", "logo.svg"],
      manifest: {
        name: "Maunam",
        short_name: "Maunam",
        description: "Noise maps and legal limits for Indian cities",
        theme_color: "#f4efe4",
        background_color: "#f4efe4",
        display: "standalone",
        start_url: "/",
        icons: [{ src: "/logo.svg", sizes: "any", type: "image/svg+xml", purpose: "any" }],
      },
      workbox: {
        navigateFallbackDenylist: [/^\/api\//],
        maximumFileSizeToCacheInBytes: 4 * 1024 * 1024,
        runtimeCaching: [
          { urlPattern: /\/api\/v1\/cities\/.*\/surface\//, handler: "StaleWhileRevalidate", options: { cacheName: "surfaces" } },
          { urlPattern: /^https:\/\/tiles\.openfreemap\.org\//, handler: "CacheFirst", options: { cacheName: "tiles", expiration: { maxEntries: 800 } } },
        ],
      },
    }),
  ],
  server: { port: 5173, proxy: { "/api": (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env.VITE_API_URL ?? "http://localhost:8000" } },
  build: { outDir: "dist", sourcemap: true, chunkSizeWarningLimit: 1500 },
});
