// Match the public text boundaries in backend/engine/game.py, including the
// historical cleanup of human messages. Saved games compare each event verbatim.
const planning = /我分析清楚了局势|我已经分析清楚|我需要发言|需要发言巩固|让我看看|我先看看|轮到我发言|我应该|我会发言/;
function visible(line) {
    const clean = line.replace(/^[- _*#]+|[- _*#]+$/g, "");
    if (planning.test(clean) || /^(思考|分析|推理)[:：]/.test(clean)) return false;
    return !/^(好的[，,]|好，).*(分析|局势|现在我是|需要)/.test(clean);
}

export function segments(text) {
    let cleaned = text.trim().replace(/\r\n/g, "\n");
    if (cleaned.startsWith("```")) {
        const lines = cleaned.split("\n").slice(1);
        if (lines.at(-1)?.trim() === "```") lines.pop();
        cleaned = lines.join("\n").trim();
    }
    for (const label of ["发言", "我说", "公开发言", "speech"]) {
        for (const end of ["：", ":"]) {
            const prefix = label + end;
            if (cleaned.toLowerCase().startsWith(prefix)) cleaned = cleaned.slice(prefix.length).trim();
        }
    }
    if (/^(['"])[\s\S]*\1$/.test(cleaned)) cleaned = cleaned.slice(1, -1).trim();
    if (cleaned.startsWith("“") && cleaned.endsWith("”")) cleaned = cleaned.slice(1, -1).trim();
    const body = cleaned.split("\n").map(s => s.trim()).filter(visible).join("\n").trim();
    if (!body) return ["过。"];
    return body.split(/\n{2,}/).flatMap(paragraph => {
        if ([...paragraph].length <= 140) return [paragraph];
        const sentences = paragraph.match(/[^。！？!?；;\n]+[。！？!?；;]?/g)?.map(s => s.trim()).filter(Boolean);
        if (!sentences?.length) return [paragraph];
        const parts = [];
        let current = "";
        for (const sentence of sentences) {
            if (current && [...current].length + [...sentence].length > 140) {
                parts.push(current);
                current = "";
            }
            current += sentence;
        }
        return [...parts, current];
    });
}
