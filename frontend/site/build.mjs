import { build } from "esbuild";
import { execFileSync } from "node:child_process";
import { brotliCompressSync } from "node:zlib";
import { createHash } from "node:crypto";
import { cpSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import postcss from "postcss";
import tailwind from "tailwindcss";
import { fileURLToPath } from "node:url";

process.chdir(fileURLToPath(new URL(".", import.meta.url)));
rmSync("dist", { recursive: true, force: true });
mkdirSync("dist");
execFileSync("python", ["engine.py"], { stdio: "inherit" });
// Quick games use numbered seat portraits. Only the historical excerpt
// needs named portraits on Pages. Read its actual roster, not a second list.
const replay = await build({
    entryPoints: ["../lib/demoReplayData.ts"],
    bundle: true,
    write: false,
    format: "esm",
});
const replaySource = Buffer.from(replay.outputFiles[0].contents).toString("base64");
const { demoReplay } = await import("data:text/javascript;base64," + replaySource);
const cast = JSON.parse(readFileSync("../components/table/cast.json", "utf8"));
const portraits = new Set(
    demoReplay.players.map(({ name }) => {
        if (!Object.hasOwn(cast, name)) throw new Error("Missing excerpt portrait for " + name);
        return cast[name] + ".webp";
    }),
);
cpSync("../public/moon", "dist/moon", {
    recursive: true,
    filter(src) {
        const normalized = src.replaceAll("\\", "/");
        if (normalized.includes("/cast/")) return portraits.has(normalized.split("/").at(-1));
        return !normalized.includes("/.") && (!statSync(src).isFile() || /\.(webp|woff2|txt)$/.test(src));
    },
});
cpSync("index.html", "dist/index.html");
for (const file of ["pyodide.asm.js", "pyodide-lock.json"])
    cpSync("node_modules/pyodide/" + file, "dist/" + file);
const read = (path) => readFileSync(path, "utf8");
// Pages does not allow custom Content-Encoding headers. The worker decodes
// this binary in the background, independently of browser Brotli support.
writeFileSync("dist/engine.bin", brotliCompressSync(readFileSync("node_modules/pyodide/pyodide.asm.wasm")));
cpSync("node_modules/brotli-dec-wasm/pkg/brotli_dec_wasm_bg.wasm", "dist/decoder.wasm");
// Only the bundled Pyodide loader receives our fetch adapter.
const loader = read("node_modules/pyodide/pyodide.js");
await build({
    entryPoints: ["worker.js"],
    outfile: "dist/worker.js",
    bundle: true,
    platform: "browser",
    define: { "import.meta.url": "self.location.href" },
    banner: { js: `function installRuntime(fetch) {\n${loader}\n}` },
});
writeFileSync(
    "dist/licenses.txt",
    [
        "Moon Village — https://github.com/wxhfy/AIwerewolf",
        read("../../LICENSE"),
        "Pyodide source — https://github.com/pyodide/pyodide/tree/0.27.7",
        read("licenses/pyodide.txt"),
        "brotli-dec-wasm — https://github.com/ustclug-dev/brotli-dec-wasm",
        read("node_modules/brotli-dec-wasm/LICENSE-MIT.txt"),
        "CPython — https://github.com/python/cpython/tree/v3.12.7",
        read("licenses/python.txt"),
        "React, ReactDOM, Scheduler",
        read("../node_modules/react/LICENSE"),
        "Tailwind CSS",
        read("../node_modules/tailwindcss/LICENSE"),
        "idb",
        read("node_modules/idb/LICENSE"),
        "Font",
        read("dist/moon/OFL.txt"),
    ].join("\n\n"),
);
await build({
    entryPoints: ["entry.jsx"],
    outfile: "dist/game.js",
    bundle: true,
    minify: true,
    jsx: "automatic",
    platform: "browser",
    tsconfig: "../tsconfig.json",
    external: ["/moon/*"],
    define: { "process.env.NODE_ENV": '"production"', "process.env.NEXT_PUBLIC_BACKEND_ORIGIN": '""' },
    alias: {
        "next/link": "./navigation.jsx",
        "next/navigation": "./navigation.jsx",
        "next/image": "./image.jsx",
        "@/components/table/transport": "./store.js",
        "@/lib/viewer": "./store.js",
    },
});
const reset = await postcss([tailwind({ content: [{ raw: "<body/>", extension: "html" }] })]).process(
    "@tailwind base;",
    { from: undefined },
);
writeFileSync("dist/game.css", reset.css + "\n" + read("dist/game.css").replaceAll("/moon/", "./moon/"));
const files = readdirSync("dist", { recursive: true })
    .filter((f) => statSync("dist/" + f).isFile())
    .sort();
const integrity = Object.fromEntries(
    files.map((file) => [
        file,
        "sha256-" +
            createHash("sha256")
                .update(readFileSync("dist/" + file))
                .digest("base64"),
    ]),
);
const hash = createHash("sha256").update(JSON.stringify(integrity));
const worker = read("sw.js");
const version = hash.update(worker).digest("hex").slice(0, 16);
writeFileSync(
    "dist/sw.js",
    "const VERSION=" + JSON.stringify(version) + ", FILES=" + JSON.stringify(integrity) + ";\n" + worker,
);
console.log("Pages", version, files.length, "assets");

// Publish the optional film outside FILES. Let the host serve byte ranges
// and keep the game cache version independent of edits to the recording.
mkdirSync("dist/demo");
cpSync("demo/index.html", "dist/demo/index.html");
cpSync("../../docs/assets/moon-village.mp4", "dist/demo/moon-village.mp4");
