// Pilot: joins Vitest's raw V8 records with the browser tests' records of the same commit and prints, per source file,
// the branches as Vitest, the browser layer and the join count them. The browser records are mapped through that run's
// page build, the same way browser-coverage-report.js maps them.
// Usage: node scripts/join-v8-coverage.js <Vitest coverage directory> <browser records directory> <page build directory> <report directory>
// The browser records directory holds one browser-coverage-raw-<shard> directory for each shard named in E2E_SHARDS.
import { existsSync } from "node:fs";
import { readFile, readdir } from "node:fs/promises";
import path from "node:path";
import { CoverageReport } from "monocart-coverage-reports";
import { compile } from "svelte/compiler";
import { transformWithOxc } from "vite";

const [vitestDirectory, browserDirectory, buildDirectory, reportDirectory] = process.argv
    .slice(2)
    .map((argument) => path.resolve(argument));
const shards = (process.env.E2E_SHARDS ?? "").split(" ").filter(Boolean);
if (shards.length === 0) throw new Error("E2E_SHARDS names no shard");
const repositoryRoot = path.resolve(import.meta.dirname, "../..");

// The sources of both layers, with the exclude list of vite.config.ts.
const inScope = (name) =>
    name.startsWith("frontend/src/") &&
    /\.(ts|svelte)$/.test(name) &&
    !name.includes("?") &&
    !/\.d\.ts$|\.test\.ts$|\.fixture\.(ts|svelte)$|\/wire\.ts$/.test(name) &&
    !name.startsWith("frontend/src/lib/words/");

async function readRecord(file) {
    try {
        return JSON.parse(await readFile(file, "utf8"));
    } catch (error) {
        throw new Error(`cannot read the record ${file}`, { cause: error });
    }
}

// Every record of one input; an input that sent nothing fails the join.
async function recordsOf(directory) {
    const names = existsSync(directory) ? (await readdir(directory)).filter((name) => name.endsWith(".json")) : [];
    if (names.length === 0) throw new Error(`no records in ${directory}`);
    return names.map((name) => path.join(directory, name));
}

const vitestRecords = path.join(vitestDirectory, "v8-raw", "raw");
const vitestFiles = await recordsOf(vitestRecords);
// Monocart reads this directory itself and must not be the one to meet a broken file.
for (const file of vitestFiles) await readRecord(file);
if (!vitestFiles.some((file) => path.basename(file).startsWith("coverage-"))) {
    throw new Error(`no counters in ${vitestRecords}`);
}

const browserFiles = [];
for (const shard of shards) {
    browserFiles.push(...(await recordsOf(path.join(browserDirectory, `browser-coverage-raw-${shard}`))));
}

const bundlePath = (entry) => path.join(buildDirectory, new URL(entry.url).pathname);
// Vite's own preload helper is a bundle with no map and no source of ours.
const hasMap = (entry) => entry.url.includes("/_app/") && existsSync(`${bundlePath(entry)}.map`);

async function withBundleAndMap(entry) {
    const bundle = bundlePath(entry);
    return {
        ...entry,
        source: await readFile(bundle, "utf8"),
        sourceMap: await readRecord(`${bundle}.map`),
    };
}

// A source neither layer loaded enters the join as compiled code that never ran.
async function compiled(entry) {
    const file = path.join(repositoryRoot, entry.sourcePath);
    const { code, map } = entry.sourcePath.endsWith(".svelte")
        ? compile(entry.source, { filename: file, runes: true }).js
        : await transformWithOxc(entry.source, file);
    entry.source = code;
    entry.sourceMap = { ...map, sources: [entry.url], sourcesContent: [await readFile(file, "utf8")] };
}

async function count(name, { vitest, browser, untested }) {
    const report = new CoverageReport({
        name,
        baseDir: repositoryRoot,
        outputDir: path.join(reportDirectory, name),
        inputDir: vitest ? [vitestRecords] : null,
        reports: [["lcovonly", { file: "lcov.info" }]],
        sourceFilter: inScope,
        outputFilter: (file) => inScope(file.sourcePath ?? file),
        all: untested
            ? {
                  dir: [path.join(repositoryRoot, "frontend/src")],
                  filter: (file) => /\.(ts|svelte)$/.test(file),
                  transformer: compiled,
              }
            : null,
    });
    await report.cleanCache();
    if (browser) {
        for (const file of browserFiles) {
            const bundles = (await readRecord(file)).result.filter(hasMap);
            if (bundles.length > 0) await report.add(await Promise.all(bundles.map(withBundleAndMap)));
        }
    }
    const { files } = await report.generate();
    return new Map(files.map((file) => [file.sourcePath, file.summary]));
}

// Vitest's own count, from the lcov the same run wrote.
async function officialCount() {
    const report = await readFile(path.join(vitestDirectory, "lcov.info"), "utf8");
    return new Map(
        report
            .split("end_of_record")
            .filter((record) => record.includes("SF:"))
            .map((record) => {
                const fields = new Map(
                    record
                        .trim()
                        .split("\n")
                        .map((line) => line.split(/:(.*)/s)),
                );
                const pair = (found, hit) => ({ total: Number(fields.get(found)), covered: Number(fields.get(hit)) });
                return [
                    fields.get("SF"),
                    { lines: pair("LF", "LH"), branches: pair("BRF", "BRH"), functions: pair("FNF", "FNH") },
                ];
            }),
    );
}

const official = await officialCount();
const vitestAlone = await count("vitest", { vitest: true });
const browserAlone = await count("browser", { browser: true });
const joined = await count("join", { vitest: true, browser: true, untested: true });

const shown = (summaries, name) => {
    const branches = summaries.get(name)?.branches;
    return branches ? `${branches.covered}/${branches.total}` : "-";
};
const names = [...new Set([...official.keys(), ...joined.keys()])].sort();
console.log("Branches covered/found per file (PILOT-1)");
console.log("| file | Vitest | Vitest records in Monocart | browser | join |");
console.log("|---|---|---|---|---|");
let both = 0;
const differing = [];
for (const name of names) {
    console.log(
        `| ${name} | ${[official, vitestAlone, browserAlone, joined].map((all) => shown(all, name)).join(" | ")} |`,
    );
    if (official.has(name) && browserAlone.has(name)) {
        both += 1;
        const totals = [official, browserAlone, joined].map((all) => all.get(name)?.branches.total);
        if (new Set(totals).size > 1) differing.push(name);
    }
}
console.log(`Files both layers report: ${both}; with differing branch totals: ${differing.length}`);

console.log("Joined total and shares (PILOT-5)");
for (const [group, matches] of [
    ["all", () => true],
    [".ts", (name) => name.endsWith(".ts")],
    [".svelte", (name) => name.endsWith(".svelte")],
]) {
    const members = [...joined].filter(([name]) => matches(name));
    const shares = ["lines", "branches", "functions"].map((kind) => {
        const covered = members.reduce((sum, [, summary]) => sum + summary[kind].covered, 0);
        const total = members.reduce((sum, [, summary]) => sum + summary[kind].total, 0);
        return `${kind} ${covered}/${total} (${((100 * covered) / total).toFixed(2)} %)`;
    });
    console.log(`${group}, ${members.length} files: ${shares.join(", ")}`);
}

console.log("Uncovered in the join");
const lcov = await readFile(path.join(reportDirectory, "join", "lcov.info"), "utf8");
for (const record of lcov.split("end_of_record").filter((part) => part.includes("SF:"))) {
    const lines = record.trim().split("\n");
    const missed = lines.flatMap((line) => {
        const [kind, value] = line.split(/:(.*)/s);
        const fields = value?.split(",") ?? [];
        if (kind === "DA" && fields[1] === "0") return [`line ${fields[0]}`];
        if (kind === "BRDA" && ["0", "-"].includes(fields[3])) return [`branch ${fields[0]}:${fields[1]}.${fields[2]}`];
        if (kind === "FNDA" && fields[0] === "0") return [`function ${fields[1]}`];
        return [];
    });
    if (missed.length > 0)
        console.log(`${lines.find((line) => line.startsWith("SF:")).slice(3)}: ${missed.join(", ")}`);
}
