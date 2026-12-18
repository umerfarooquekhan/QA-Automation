import { fileURLToPath, URL } from "node:url";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig, loadEnv, type Connect, type Plugin } from "vite";

// The marketing pages are plain HTML in public/landing/ and public/demo/. Serve them at /landing and /demo
// in dev and preview (a static host serves the folder's index.html by itself).
const landingRewrite: Connect.NextHandleFunction = (req, _res, next) => {
  for (const page of ["/landing", "/demo"]) {
    if (req.url === page || req.url === `${page}/` || req.url?.startsWith(`${page}/?`)) {
      req.url = `${page}/index.html`;
    }
  }
  next();
};
const landingPage = (): Plugin => ({
  name: "landing-page",
  configureServer: (server) => void server.middlewares.use(landingRewrite),
  configurePreviewServer: (server) => void server.middlewares.use(landingRewrite),
});

// The UI calls /api/... on its own origin; in dev Vite forwards that to the FastAPI server.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  return {
    plugins: [landingPage(), react(), tailwindcss()],
    resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
    server: {
      port: 5173,
      proxy: { "/api": { target: env.API_URL || "http://127.0.0.1:8000", changeOrigin: true } },
    },
  };
});
