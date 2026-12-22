const chinese = "零 一 二 三 四 五 六 七 八 九 十 十一 十二".split(" ");
export const numbers = (text) =>
    text.replace(/(十二|十一|[一二三四五六七八九十])(?=\s*号)/g, (n) => chinese.indexOf(n));

// Python's \d and int() accept full-width and other decimal digits. Translate
// digits alone so the punctuation that delimits a public stance stays intact.
function decimalDigit(char) {
    if (char <= "9") return char;
    const code = char.codePointAt(0);
    let first = code;
    while (/\p{Nd}/u.test(String.fromCodePoint(first - 1))) first--;
    return String((code - first) % 10);
}

export const digits = text => text.replace(/\p{Nd}/gu, decimalDigit);

// Parse the speaker's own declaration. Never rewrite the recorded speech.
export function report(text, version = 7) {
    if (version < 8) return text;
    if (/(?:如果|假如|要是|[说“「])\s*我[是跳]预言家|^我[是跳]预言家。?[^。！!]*[？?]|撤回|说错|收回|口误|不对/.test(text))
        return text.replace(/我[是跳]预言家。?[^。！!？?]*/g, "");
    return text.replace(/^我[是跳]预言家[。，,:：\s]*我?(?:昨[晚夜]|首夜|第[一二三四五六七八九十\d]+夜)?我?((?:查验|验|查)[了过出到]?)?\s*(\d{1,2})\s*号[，,\s]*(?:结果)?是?(查杀|金水|好人|狼人?)(?=[。！!，,；;]|$)/, (line, verb, seat, result) =>
        !verb && !/查杀|金水/.test(result) ? line :
        "我是预言家，" + (/金水|好人/.test(result) ? "验了" + seat + "号，是好人" : "查杀" + seat + "号"));
}
