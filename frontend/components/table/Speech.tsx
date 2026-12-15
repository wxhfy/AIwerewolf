import { useLayoutEffect, useRef, useState } from "react";

// A highlight hides the unread tail. Layout, copy and screen readers always
// see a single complete sentence. Never re-render the whole board per letter.
export default function Speech({ text, animate }: { text: string; animate: boolean }) {
  const line = useRef<HTMLParagraphElement>(null);
  const [skipped, skip] = useState(false);
  const [typing, setTyping] = useState(false);
  useLayoutEffect(() => {
    const node = line.current?.firstChild;
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    if (!animate || skipped || motion.matches || !node || text.length < 3 ||
        !CSS.highlights || typeof Highlight === "undefined") {
      setTyping(false);
      skip(true);
      return;
    }
    const offsets = typeof Intl.Segmenter === "function"
      ? Array.from(new Intl.Segmenter("zh").segment(text), item => item.index)
      : Array.from(text.matchAll(/./gu), item => item.index);
    const tail = document.createRange();
    tail.setStart(node, offsets[1] ?? text.length);
    tail.setEnd(node, text.length);
    const highlight = new Highlight(tail);
    CSS.highlights.set("village-unread", highlight);
    setTyping(true);
    const reveal = () => skip(true);
    const start = performance.now();
    const duration = Math.min(3200, offsets.length * 45);
    const timer = window.setInterval(() => {
      const i = 1 + Math.floor(((performance.now() - start) / duration) * offsets.length);
      if (i >= offsets.length) reveal();
      else tail.setStart(node, offsets[i]);
    }, 35);
    motion.addEventListener("change", reveal);
    return () => {
      clearInterval(timer);
      motion.removeEventListener("change", reveal);
      if (CSS.highlights.get("village-unread") === highlight) CSS.highlights.delete("village-unread");
    };
  }, [text, animate, skipped]);
  return (
    <>
      {/* The Next CSS compiler drops custom highlight selectors. */}
      <style>{".announcement p::highlight(village-unread){color:transparent;text-shadow:none}"}</style>
      <p ref={line} aria-live="polite" aria-atomic="true"
        data-typing={typing || undefined}
        role={typing ? "button" : undefined}
        tabIndex={typing ? 0 : undefined}
        title={typing ? "点按显示完整发言" : undefined}
        onClick={() => skip(true)}
        onKeyDown={e => {
          if (typing && (e.key === "Enter" || e.key === " ")) {
            e.preventDefault();
            skip(true);
          }
        }}
      >{text}</p>
    </>
  );
}
