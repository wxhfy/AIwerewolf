import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import sharp from "sharp";

// Small, recognizable first paints, generated from the same art as the final frame.
// Only the Pages build changes. The API client retains the original assets.
const folder = "dist/moon/";
async function preview(path, width) {
    const image = await sharp(folder + path).resize({ width }).webp({
        quality: 42, alphaQuality: 40, effort: 6,
    }).toBuffer();
    return 'url("data:image/webp;base64,' + image.toString("base64") + '")';
}

async function fit(path, width, alphaQuality = 80) {
    const source = readFileSync(folder + path);
    const smaller = await sharp(source).resize({ width, withoutEnlargement: true })
        .webp({ quality: 82, alphaQuality, effort: 6 }).toBuffer();
    if (smaller.length < source.length) writeFileSync(folder + path, smaller);
}

export async function prepareArt() {
    const rules = [];
    // Title ink is transparent. Swap the two images once decoded to avoid double outlines.
    rules.push(`.menu h1{background-image:var(--village-title,${await preview("title.webp", 256)})}`);
    await fit("title.webp", 1100, 65);
    // Retain the panoramic crop. Keep more horizontal resolution on the wide table.
    await fit("ink.webp", 1800);
    await fit("paper.webp", 400);
    await fit("paint.webp", 480);
    for (const name of ["dawn", "nocturne"]) await fit(name + ".webp", 2400);
    for (const name of ["sunrise", "nightfall"]) await fit(name + ".webp", 2080);
    const views = [
        [".valley", "ink"],
        [".landscape", "dawn"],
        [".landscape::before", "nocturne"],
        [".sceneSky", "sunrise"],
        [".dusk .sceneSky", "nightfall"],
    ];
    for (const [selector, name] of views) {
        const path = name + ".webp";
        const small = await preview(path, 240);
        // Opaque WebP layers share the existing responsive position and size.
        const full = `url("./moon/${path}")`;
        const layer = name === "ink" ? `var(--village-ink,${full})` : full;
        rules.push(`${selector}{background-image:${layer},${small}}`);
    }
    for (const group of ["portraits", "cast"]) {
        for (const file of readdirSync(folder + group).sort()) {
            if (!file.endsWith(".webp")) continue;
            const path = group + "/" + file;
            const small = await preview(path, 40);
            rules.push(`img[src$="/moon/${path}"]{background:${small} center/cover no-repeat}`);
            await fit(path, 288);
        }
    }
    return rules.join("\n");
}
