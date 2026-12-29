import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const api = loadEnv(mode, ".").VITE_API_URL || "http://localhost:8100";
  return {
    base: "./", // works in any folder, so also on GitHub Pages
    plugins: [
      react(),
      {
        name: "content-security-policy",
        apply: "build",
        transformIndexHtml: () => [
          {
            tag: "meta",
            injectTo: "head-prepend",
            attrs: {
              "http-equiv": "Content-Security-Policy",
              content: `default-src 'self'; connect-src ${new URL(api).origin}; img-src 'self' data:; style-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'`,
            },
          },
        ],
      },
    ],
  };
});
