// Pilot: adds the counters the instrumented page reported in the browser tests to Vitest's on the same source files,
// prints per file the branches as Vitest, the browser and the join count them, and writes the joined lcov.
// Usage: node scripts/merge-istanbul-coverage.js <Vitest coverage directory> <browser counters directory> <report directory>
// The counters directory holds one browser-counters-<shard> directory for each shard named in E2E_SHARDS.
import { existsSync, readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import libCoverage from "istanbul-lib-coverage";
import libReport from "istanbul-lib-report";
import { createSourceMapStore } from "@vitest/istanbul-lib-source-maps";
import reports from "istanbul-reports";

const [vitestDirectory, countersDirectory, reportDirectory] = process.argv
    .slice(2)
    .map((argument) => path.resolve(argument));
const shards = (process.env.E2E_SHARDS ?? "").split(" ").filter(Boolean);
if (shards.length === 0) throw new Error("E2E_SHARDS names no shard");
const frontendDirectory = path.resolve(import.meta.dirname, "..");

function read(file) {
    try {
        return JSON.parse(readFileSync(file, "utf8"));
    } catch (error) {
        throw new Error(`cannot read the counter file ${file}`, { cause: error });
    }
}

const vitestFile = path.join(vitestDirectory, "coverage-final.json");
if (!existsSync(vitestFile)) throw new Error(`no counters in ${vitestFile}`);
const vitest = libCoverage.createCoverageMap(read(vitestFile));

const counted = libCoverage.createCoverageMap({});
for (const shard of shards) {
    const directory = path.join(countersDirectory, `browser-counters-${shard}`);
    const names = existsSync(directory) ? readdirSync(directory).filter((name) => name.endsWith(".json")) : [];
    if (names.length === 0) throw new Error(`no counters in ${directory}`);
    for (const name of names) counted.merge(read(path.join(directory, name)));
    console.log(`browser-counters-${shard}: ${names.length} counter files`);
}
// The instrumented build counts positions in the code the build made; the source map each file carries puts them back
// on the source files Vitest reports. Vitest's own fork of the remapper is used: it places the end of a range inside a
// source map segment, which upstream widens to the next one, and two layers remapped differently share no branch.
// Remapping ends a line's last range at Infinity, which Vitest's JSON file holds as null; written the same way, equal
// ranges are counted as one.
const remapped = await createSourceMapStore().transformCoverage(counted);
const browser = libCoverage.createCoverageMap(JSON.parse(JSON.stringify(remapped)));

// Copies, since a merge changes the map it merges into.
const joined = libCoverage.createCoverageMap({});
for (const layer of [vitest, browser]) joined.merge(libCoverage.createCoverageMap(JSON.parse(JSON.stringify(layer))));

const summaries = (map) =>
    new Map(map.files().map((file) => [path.relative(frontendDirectory, file), map.fileCoverageFor(file).toSummary()]));
const [vitestCounts, browserCounts, joinedCounts] = [vitest, browser, joined].map(summaries);

const shown = (counts, name) => {
    const branches = counts.get(name)?.branches;
    return branches ? `${branches.covered}/${branches.total}` : "-";
};
console.log("Branches covered/found per file (PILOT-1)");
console.log("| file | Vitest | browser | join |");
console.log("|---|---|---|---|");
let both = 0;
let differing = 0;
for (const name of [...joinedCounts.keys()].sort()) {
    console.log(
        `| ${name} | ${[vitestCounts, browserCounts, joinedCounts].map((all) => shown(all, name)).join(" | ")} |`,
    );
    if (vitestCounts.has(name) && browserCounts.has(name)) {
        both += 1;
        const totals = [vitestCounts, browserCounts, joinedCounts].map((all) => all.get(name).branches.total);
        if (new Set(totals).size > 1) differing += 1;
    }
}
console.log(`Files both layers report: ${both}; with differing branch totals: ${differing}`);

console.log("Joined total and shares (PILOT-5)");
for (const [group, matches] of [
    ["all", () => true],
    [".ts", (name) => name.endsWith(".ts")],
    [".svelte", (name) => name.endsWith(".svelte")],
]) {
    for (const [layer, counts] of [
        ["Vitest", vitestCounts],
        ["browser", browserCounts],
        ["join", joinedCounts],
    ]) {
        const members = [...counts].filter(([name]) => matches(name));
        const total = libCoverage.createCoverageSummary();
        for (const [, summary] of members)
            total.merge(libCoverage.createCoverageSummary(structuredClone(summary.data)));
        const shares = ["lines", "branches", "functions"].map(
            (kind) => `${kind} ${total[kind].covered}/${total[kind].total} (${total[kind].pct} %)`,
        );
        console.log(`${group}, ${layer}, ${members.length} files: ${shares.join(", ")}`);
    }
}

console.log("Uncovered in the join");
for (const file of joined.files().sort()) {
    const coverage = joined.fileCoverageFor(file);
    const missed = [
        ...coverage.getUncoveredLines().map((line) => `line ${line}`),
        ...Object.entries(coverage.b).flatMap(([id, hits]) =>
            hits.flatMap((count, index) =>
                count === 0
                    ? [`branch ${coverage.branchMap[id].loc.start.line}:${coverage.branchMap[id].type}[${index}]`]
                    : [],
            ),
        ),
        ...Object.entries(coverage.f).flatMap(([id, count]) =>
            count === 0 ? [`function ${coverage.fnMap[id].name}:${coverage.fnMap[id].decl.start.line}`] : [],
        ),
    ];
    if (missed.length > 0) console.log(`${path.relative(frontendDirectory, file)}: ${missed.join(", ")}`);
}

const context = libReport.createContext({ dir: reportDirectory, coverageMap: joined });
reports.create("lcovonly", { file: "lcov.info", projectRoot: path.resolve(frontendDirectory, "..") }).execute(context);
