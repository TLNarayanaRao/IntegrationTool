import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { verifyStudioChunks } from "./scripts/verify-studio-chunks.mjs";
import metadata from "./package.json" with { type: "json" };

export default defineConfig({
  plugins: [react(), {
    // React Fast Refresh injects an inline preamble script in development,
    // which the production Content-Security-Policy would block.
    name: "mina-dev-csp",
    apply: "serve",
    transformIndexHtml: html => html.replace(/\s*<meta http-equiv="Content-Security-Policy"[^>]*>/, ""),
  }, {
    name: "mina-verify-studio-chunks",
    apply: "build",
    async writeBundle(options, bundle) {
      if (options.dir) await verifyStudioChunks(options.dir, Object.values(bundle));
    },
  }],
  define: {
    "import.meta.env.VITE_APP_VERSION": JSON.stringify(process.env.MINA_VERSION || process.env.VITE_APP_VERSION || metadata.version),
  },
  build: {
    rolldownOptions: {
      output: {
        // Assign shared dependencies first. Keep ActivityEditor and MapperStudio
        // together because they reference each other during initialization.
        codeSplitting: {
          groups: [
            { name: "styles", test: /\.css$/ },
            { name: "vendor", test: /node_modules/ },
            { name: "icons", test: /\.svg(?:\?|$)/ },
            { name: "mapping", test: /[\\/]src[\\/](?:mapper|mappingSourceTrace|MappingConnections|[tT]ransformation|[sS]chema|[xX]path)/ },
            // Activity-specific panels live in their own module so the
            // activity-editor chunk stays under the 450 kB per-chunk budget.
            // Listed first: a group also captures its dependencies.
            { name: "activity-panels", test: /[\\/]src[\\/]ActivityPanels\.tsx$/ },
            // Activity pack contracts used by ActivityEditor, kept out of its size-budgeted chunk.
            { name: "activity-packs", test: /[\\/]src[\\/]activities[\\/]/ },
            { name: "activity-editor", test: /[\\/]src[\\/]ActivityEditor\.tsx$/ },
            {
              debugName: "workspace",
              test: /[\\/]src[\\/].*\.tsx?$/,
              // Only group static imports. Dialogs opened on demand stay lazy.
              name(id, context) {
                return context.getModuleInfo(id)?.importers.some(path => /[\\/]src[\\/]main\.tsx$/.test(path))
                  ? "workspace" : null;
              },
            },
          ],
        },
      },
    },
  },
  server: { proxy: { "/api": "http://127.0.0.1:8787" } },
});
