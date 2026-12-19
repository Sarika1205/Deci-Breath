import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { VitePWA } from "vite-plugin-pwa";
import { NAME, PALETTE, TAGLINE_EN, TITLE } from "./src/brand";

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      // og.png is matched only if the brand workstream has added it to public/.
      includeAssets: ["favicon.svg", "logo.svg", "og.png"],
      manifest: {
        name: TITLE,
        short_name: NAME,
        description: TAGLINE_EN,
        theme_color: PALETTE.sand,
        background_color: PALETTE.sand,
        display: "standalone",
        start_url: "/",
        icons: [{ src: "/logo.svg", sizes: "any", type: "image/svg+xml", purpose: "any" }],
      },
      workbox: {
        navigateFallbackDenylist: [/^\/api\//],
        maximumFileSizeToCacheInBytes: 4 * 1024 * 1024,
        // Not precached, so installing the app never downloads them up front (low-bandwidth users):
        // MapLibre and the non-English locales are cached at runtime the first time they are used.
        globIgnores: ["**/assets/maplibre-*.js", "**/assets/maplibre-gl-*.css", "**/assets/hi-*.js", "**/assets/ta-*.js", "**/assets/kn-*.js"],
        runtimeCaching: [
          { urlPattern: /\/assets\/(maplibre|hi|ta|kn)-[^/]+\.(js|css)$/, handler: "CacheFirst", options: { cacheName: "lazy-chunks", expiration: { maxEntries: 20 } } },
          { urlPattern: /\/api\/v1\/places(\?|$)/, handler: "StaleWhileRevalidate", options: { cacheName: "places" } },
          { urlPattern: /\/api\/v1\/cities\/.*\/surface\//, handler: "StaleWhileRevalidate", options: { cacheName: "surfaces" } },
          { urlPattern: /^https:\/\/tiles\.openfreemap\.org\//, handler: "CacheFirst", options: { cacheName: "tiles", expiration: { maxEntries: 800 } } },
        ],
      },
    }),
  ],
  server: { port: 5173, proxy: { "/api": (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env.VITE_API_URL ?? "http://localhost:8000" } },
  build: {
    outDir: "dist", sourcemap: true, chunkSizeWarningLimit: 1500,
    // MapLibre is imported dynamically (map/NoiseMap.tsx); keep it in one named chunk off the initial path.
    rollupOptions: { output: { manualChunks: { maplibre: ["maplibre-gl"] } } },
  },
});
