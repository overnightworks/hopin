import eslint from "@eslint/js";
import prettier from "eslint-config-prettier";
import svelte from "eslint-plugin-svelte";
import globals from "globals";
import ts from "typescript-eslint";

const FEATURE_IMPORTS = {
    group: ["#lib/features/**", "**/features/**"],
    message: "A feature is removable: the call's code never imports it; the page activates it by name.",
};

export default ts.config(
    { linterOptions: { reportUnusedDisableDirectives: "error" } },
    eslint.configs.recommended,
    ...ts.configs.strictTypeChecked,
    ...svelte.configs.recommended,
    prettier,
    ...svelte.configs.prettier,
    {
        languageOptions: {
            globals: { ...globals.browser, ...globals.node },
            parserOptions: {
                projectService: { allowDefaultProject: ["*.js"] },
                extraFileExtensions: [".svelte"],
            },
        },
    },
    {
        files: ["**/*.svelte", "**/*.svelte.ts"],
        languageOptions: { parserOptions: { parser: ts.parser } },
    },
    {
        files: ["**/*.js"],
        extends: [ts.configs.disableTypeChecked],
    },
    {
        files: ["**/*.svelte"],
        rules: {
            "svelte/no-inline-styles": ["error", { allowTransitions: false }],
            "svelte/no-at-html-tags": "error",
            "no-restricted-syntax": [
                "error",
                { selector: "SvelteStyleElement", message: "Components carry classes only; styles live in hopin.css." },
            ],
        },
    },
    {
        rules: {
            "@typescript-eslint/no-explicit-any": "error",
            // A framework signature can require a parameter the body never reads; its name starts with an underscore.
            "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_" }],
        },
    },
    {
        // The call's code is bundled without any feature, which loads only dynamically.
        ignores: ["src/lib/features/**"],
        rules: { "no-restricted-imports": ["error", { patterns: [FEATURE_IMPORTS] }] },
    },
    { ignores: ["build/", ".svelte-kit/", "coverage/", "../src/hopin/web/build/"] },
);
