import { build } from "esbuild";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { cpSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import postcss from "postcss";
import tailwind from "tailwindcss";
import { fileURLToPath } from "node:url";

process.chdir(fileURLToPath(new URL(".", import.meta.url)));
rmSync("dist", { recursive: true, force: true });
mkdirSync("dist");
execFileSync("python", ["engine.py"], { stdio: "inherit" });
cpSync("../public/moon", "dist/moon", {
    recursive: true,
    filter: (src) => !src.includes("/.") && (!statSync(src).isFile() || /\.(webp|woff2|txt)$/.test(src)),
});
for (const file of ["index.html", "worker.js"]) cpSync(file, "dist/" + file);
for (const file of [
    "pyodide.js",
    "pyodide.asm.js",
    "pyodide.asm.wasm",
    "pyodide-lock.json",
    "python_stdlib.zip",
])
    cpSync("node_modules/pyodide/" + file, "dist/" + file);
const read = (path) => readFileSync(path, "utf8");
writeFileSync(
    "dist/licenses.txt",
    [
        "Moon Village — https://github.com/wxhfy/AIwerewolf",
        read("../../LICENSE"),
        "Pyodide source — https://github.com/pyodide/pyodide/tree/0.27.7",
        read("licenses/pyodide.txt"),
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
