import adapter from "@sveltejs/adapter-static";
import { sveltekit } from "@sveltejs/kit/vite";
import istanbul from "vite-plugin-istanbul";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

// The sources both test layers count, so the two reports name the same files.
// wire.ts and the words modules are generated; a fixture is test code.
const coverageSources = {
    include: ["src/**/*.ts", "src/**/*.svelte"],
    exclude: ["src/**/*.d.ts", "src/**/wire.ts", "src/lib/words/**", "**/*.test.ts", "**/*.fixture.{ts,svelte}"],
};

export default defineConfig(({ mode }) => ({
    build: {
        // The maps feed the browser coverage report; the bundle carries no pointer to them and the image ships none.
        sourcemap: "hidden",
    },
    // Svelte's mount needs its browser build under Vitest; the page build resolves as before.
    resolve: mode === "test" ? { conditions: ["browser"] } : undefined,
    test: {
        sequence: { shuffle: true },
        environment: "node",
        include: ["src/**/*.test.ts"],
        coverage: {
            provider: "istanbul",
            ...coverageSources,
            reporter: [
                ["text", { skipFull: false }],
                ["lcov", { projectRoot: ".." }],
                // The counters the pilot's join adds the browser's to.
                "json",
            ],
            thresholds: { branches: 100, lines: 100, functions: 100, statements: 100 },
        },
    },
    plugins: [
        sveltekit({
            adapter: adapter({
                pages: "../src/hopin/web/build",
                assets: "../src/hopin/web/build",
                fallback: "index.html",
            }),
            // Absolute asset paths: the sign-in pages are served at /login and /auth/callback, where kit's relative default would resolve wrongly.
            paths: { relative: false },
            // The crawler would follow the card's /auth/start link and fail the build on a route that is not a page.
            prerender: { crawl: false },
            compilerOptions: {
                // A video somebody sends in the chat: HopIn has no captions of it, and an empty track would claim some.
                warningFilter: ({ code, filename }) =>
                    !(code === "a11y_media_has_caption" && filename?.endsWith("src/routes/(call)/+layout.svelte")),
            },
            dynamicCompileOptions: ({ filename }) => (filename.includes("node_modules") ? undefined : { runes: true }),
        }),
        // Pilot: the page build carries counters only when the environment asks.
        ...(loadEnv(mode, ".", "HOPIN_").HOPIN_INSTRUMENTED
            ? [
                  istanbul({
                      ...coverageSources,
                      extension: [".ts", ".svelte"],
                      requireEnv: false,
                      forceBuildInstrument: true,
                  }),
              ]
            : []),
    ],
}));
