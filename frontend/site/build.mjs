import { workerBuild } from "./quick/worker-build.mjs";
import { prepareArt } from "./art.mjs";
import { build, transform } from "esbuild";
import { createHash } from "node:crypto";
import { cpSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import postcss from "postcss";
import tailwind from "tailwindcss";
import { fileURLToPath } from "node:url";

process.chdir(fileURLToPath(new URL(".", import.meta.url)));
rmSync("dist", { recursive: true, force: true });
mkdirSync("dist");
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

const art = await prepareArt();
const read = (path) => readFileSync(path, "utf8");
let html = read("index.html");
for (const loader of ["css", "js"]) {
    const { code } = await transform(read("arrival." + loader), { loader, minify: true });
    html = html.replace("/* arrival." + loader + " */", () => code);
}
const digest = file => "sha256-" + createHash("sha256").update(readFileSync("dist/" + file)).digest("base64");
await build({
    entryPoints: ["worker.js"],
    outfile: "dist/worker.js",
    ...workerBuild,
});
// Keep the browser engine small enough to start alongside the lobby.
if (statSync("dist/worker.js").size > 48 * 1024) throw new Error("QuickTable worker exceeds 48 KiB");
writeFileSync(
    "dist/licenses.txt",
    [
        "Moon Village — https://github.com/wxhfy/AIwerewolf",
        read("../../LICENSE"),
        "Preact",
        read("node_modules/preact/LICENSE"),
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
    charset: "utf8",
    platform: "browser",
    tsconfig: "../tsconfig.json",
    external: ["/moon/*"],
    define: { "process.env.NODE_ENV": '"production"', "process.env.NEXT_PUBLIC_BACKEND_ORIGIN": '""' },
    alias: {
        // Only Pages uses the compatibility renderer. Next.js keeps React.
        "react-dom": "preact/compat",
        react: "preact/compat",
        "next/link": "./navigation.jsx",
        "next/navigation": "./navigation.jsx",
        "next/image": "./image.jsx",
        "@/components/table/transport": "./store.js",
        "@/lib/viewer": "./store.js",
    },
});
// Block accidental inclusion of a second renderer in the Pages download.
const gameBytes = gzipSync(readFileSync("dist/game.js")).length;
if (gameBytes > 64 * 1024) throw new Error("Pages game.js exceeds 64 KiB gzipped: " + gameBytes);
const reset = await postcss([tailwind({ content: [{ raw: "<body/>", extension: "html" }] })]).process(
    "@tailwind base;",
    { from: undefined },
);
// After the playable lanterns so the HTML parser can show them as the rest streams in.
// The deferred app sees its styles without a separate render-blocking request.
const css = reset.css + "\n" + read("dist/game.css").replaceAll("/moon/", "./moon/") + "\n" + art;
const styles = await transform(css, { loader: "css", minify: true });
if (/<\/style/i.test(styles.code)) throw new Error("Unsafe inline stylesheet");
writeFileSync("dist/index.html", html.replace("/* game.css */", () => styles.code));
rmSync("dist/game.css");
const files = readdirSync("dist", { recursive: true })
    .filter((f) => statSync("dist/" + f).isFile())
    .sort();
const integrity = Object.fromEntries(files.map(file => [file, digest(file)]));
// 大厅已有的图片和字体直接复用。首次安装把其余资源分三组，慢包不会阻塞其他组。
const lobby = new Set(["ink.webp", "title.webp", "paper.webp", "menu.woff2", "paint.webp", "edge.webp"]);
const packed = files.filter(file => file === "licenses.txt" || file === "moon/OFL.txt" ||
    (file.startsWith("moon/") && /\.(webp|woff2)$/.test(file) && !lobby.has(file.slice("moon/".length))));
function group(file) {
    if (file.includes("/portraits/") || file === "moon/dawn.webp") return "seats.pack";
    if (file === "licenses.txt" || file.includes("/cast/") || ["moon/nightfall.webp", "moon/nocturne.webp"].includes(file)) return "cast.pack";
    return "sky.pack";
}
const packs = Object.entries(Object.groupBy(packed, group)).map(([path, items]) => {
    writeFileSync("dist/" + path, Buffer.concat(items.map(file => readFileSync("dist/" + file))));
    return {
        path,
        integrity: digest(path),
        files: items.map(file => [file, statSync("dist/" + file).size]),
    };
});
const hash = createHash("sha256").update(JSON.stringify([integrity, packs]));
const worker = read("sw.js");
const version = hash.update(worker).digest("hex").slice(0, 16);
writeFileSync(
    "dist/sw.js",
    "const VERSION=" + JSON.stringify(version) + ", FILES=" + JSON.stringify(integrity) + ";\n" +
    "const PACKS=" + JSON.stringify(packs) + ";\n" + worker,
);
console.log("Pages", version, files.length, "assets, game.js gzip", gameBytes, "bytes");

// Publish the optional film outside FILES. Let the host serve byte ranges
// and keep the game cache version independent of edits to the recording.
mkdirSync("dist/demo");
cpSync("demo/index.html", "dist/demo/index.html");
for (const film of ["moon-village", "council"]) {
    cpSync("../../docs/assets/" + film + ".mp4", "dist/demo/" + film + ".mp4");
}

// Serve the standalone guide on demand, outside the game's offline manifest.
cpSync("../benchmark/ranking", "dist/ranking", { recursive: true });
mkdirSync("dist/architecture");
cpSync("../../docs/architecture/system-architecture.html", "dist/architecture/index.html");

// A self-contained ballot puzzle. Its assets are never downloaded by the lobby.
const example = await build({
    entryPoints: ["demo/branches.js"], bundle: true, write: false, minify: true, charset: "utf8",
});
let story = read("demo/branches.html");
for (const name of ["paper.webp", "nightfall.webp", "portraits/4.webp"]) {
    const data = readFileSync("dist/moon/" + name).toString("base64");
    story = story.replaceAll('"' + name.split("/").pop() + '"', '"data:image/webp;base64,' + data + '"');
}
mkdirSync("dist/demo/branches");
writeFileSync("dist/demo/branches/index.html", story.replace("/* branches.js */", () => example.outputFiles[0].text));
