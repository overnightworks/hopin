import adapter from "@sveltejs/adapter-static";
import { sveltekit } from "@sveltejs/kit/vite";
import { defineConfig } from "vitest/config";

export default defineConfig(({ mode }) => ({
    build: {
        // The maps feed the browser coverage report; the bundle carries no pointer to them and the image ships none.
        sourcemap: "hidden",
        // Pilot: an unminified page build keeps the constructs and ranges of the source for the V8 join.
        minify: false,
    },
    // Svelte's mount needs its browser build under Vitest; the page build resolves as before.
    resolve: mode === "test" ? { conditions: ["browser"] } : undefined,
    test: {
        sequence: { shuffle: true },
        environment: "node",
        include: ["src/**/*.test.ts"],
        coverage: {
            provider: "custom",
            customProviderModule: "./scripts/vitest-raw-coverage-provider.js",
            // The raw V8 records the pilot's join reads, beside the reports below.
            coverageReportOptions: { outputDir: "coverage/v8-raw", reports: ["raw"] },
            include: ["src/lib/**/*.ts"],
            // wire.ts and the words modules are generated; a fixture is test code.
            exclude: ["src/lib/**/wire.ts", "src/lib/words/**", "**/*.test.ts", "**/*.fixture.ts"],
            reporter: [
                ["text", { skipFull: false }],
                ["lcov", { projectRoot: ".." }],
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
    ],
}));
