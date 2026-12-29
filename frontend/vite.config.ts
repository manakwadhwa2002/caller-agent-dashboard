import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".");
  const api = new URL(env.VITE_API_URL || "http://localhost:8100").origin;
  // Browser calls go to the voice agent. When it shares the API's address, that is all we need.
  const talk = new URL(env.VITE_TALK_URL || api.replace("http", "ws")).origin;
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
              content: `default-src 'self'; connect-src ${api} ${talk}; img-src 'self' data:; style-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'`,
            },
          },
        ],
      },
    ],
  };
});
