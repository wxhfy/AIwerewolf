import { useId } from "react";

// 每个席位都有独立外观，与本局身份无关。
const people = [
  ["#84a8be", "#24223a", "#fcceab", "#b7d4e2"],
  ["#609a9b", "#152334", "#e4af86", "#356361"],
  ["#bc98c7", "#e8cfc8", "#ffd7b9", "#614977"],
  ["#c2855b", "#462832", "#ecb18c", "#7d3834"],
  ["#d4a078", "#7c3830", "#fbd6b6", "#315450"],
  ["#7499bd", "#b7bdc8", "#dfae93", "#223f61"],
  ["#a4b981", "#35243d", "#f6bc95", "#566740"],
  ["#b77876", "#201d2d", "#c18666", "#682f3b"],
  ["#77b6af", "#ccdacf", "#f0c6a5", "#356372"],
  ["#8b7eb5", "#422f55", "#eab692", "#553768"],
  ["#d89c82", "#492739", "#fcd6ad", "#904746"],
  ["#97adc8", "#a48c67", "#cc9670", "#4c4865"],
];

export default function Portrait({ seat }: { seat: number }) {
  const id = useId().replace(/:/g, "");
  const [sky, hair, skin, coat] = people[seat - 1];
  const long = seat % 2 === 1,
    beard = seat === 4 || seat === 8 || seat === 12;
  return (
    <svg className="face" viewBox="0 0 100 100" aria-hidden="true">
      <defs>
        <linearGradient id={id + "sky"} x2="0" y2="1">
          <stop stopColor={sky} />
          <stop offset="1" stopColor="#1a2537" />
        </linearGradient>
        <linearGradient id={id + "hair"} x1="0" x2=".7" y2="1">
          <stop stopColor={hair} />
          <stop offset=".55" stopColor={hair} />
          <stop offset="1" stopColor="#13172a" />
        </linearGradient>
        <linearGradient id={id + "skin"} x2=".8" y2="1">
          <stop stopColor="#ffdfbf" />
          <stop offset=".7" stopColor={skin} />
          <stop offset="1" stopColor="#b67467" />
        </linearGradient>
      </defs>
      <path fill={"url(#" + id + "sky)"} d="M0 0h100v100H0z" />
      <circle cx="50" cy="46" r="38" fill="none" stroke="#fff4bd" opacity=".55" />
      <path d="M11 30l2 5 3 1-3 1-2 5-1-5-4-1 4-1zm77 22 1 4 4 2-4 1-1 4-1-4-4-1 4-2z" fill="#f6e6b2" />
      <g transform={seat % 3 === 0 ? "translate(100) scale(-1 1)" : undefined}>
        {long && (
          <path
            d="M21 40Q16 9 50 8q30 0 31 32t10 46l-16-6 5 9H19l4-8-13 5q14-18 11-46"
            fill={"url(#" + id + "hair)"}
          />
        )}
        <path d="M5 100q4-17 25-23l7-6h26l7 6q26 9 27 23" fill={coat} />
        <path d="M38 61h22l1 18-11 13-13-14z" fill={skin} />
        <path d="M38 64h22l-1 9-17 7-4-4" fill="#663e54" opacity=".45" />
        <path d="M27 45q-11-6-5 9l7 5m43-14q10-6 4 9l-7 5" fill={skin} />
        <path
          d={
            long
              ? "M26 40Q23 19 49 19t23 24L69 59q-4 10-20 16-15-6-20-17z"
              : "M25 39Q25 19 49 19t24 22l-4 20-12 11-10 3-16-10z"
          }
          fill={"url(#" + id + "skin)"}
        />
        <path d="M49 43l-4 13 6 1m-4-26 23 12-2 15-10 12 14-7 2-24-16-15z" fill="#994e48" opacity=".35" />
        {beard && <path d="M27 49l10 12 10-2 11 2 12-10-3 13-17 15-17-11z" fill={hair} />}
        <path
          d="M43 63q5 2 10-1"
          stroke={beard ? "#e7ad89" : "#9c5053"}
          strokeWidth="1.8"
          fill="none"
          strokeLinecap="round"
        />
        <path d="M30 45q6-4 13 1l-3 4-6-1zm23 1q6-4 13-1l-3 4-7 1z" fill="#fff2dd" />
        {[36, 59].map((x) => (
          <g key={x}>
            <ellipse cx={x} cy="46.7" rx="3.1" ry={long ? 3.9 : 3.2} fill="#2a2031" />
            <circle cx={x} cy="48" r="1.5" fill={sky} />
            <circle cx={x - 1} cy="45" r=".85" fill="white" />
          </g>
        ))}
        <path
          d="M29 43q4 1 7 0l7 2m10 0 8-2 6 1"
          fill="none"
          stroke="#372134"
          strokeWidth={long ? 1.8 : 1.1}
        />
        <path
          d={long ? "M30 39q5-4 12 0m12 0q7-4 12 0" : "M30 37l12 3m12 0 12-3"}
          stroke="#432635"
          strokeWidth={long ? 1.8 : 3}
          fill="none"
          strokeLinecap="round"
        />
        <path
          fill={"url(#" + id + "hair)"}
          d={
            [
              "M22 52Q7 16 37 12q10-10 30 0l-3 2q21 3 11 38L64 27q-5 9-23 13l8-9q-10 9-22 9l1 13z",
              "M24 57Q13 34 24 21L15 26Q25 10 44 11L39 5Q73 1 78 25l6-2-10 30-8-21-8-7 3 10-12-9Q44 39 28 41z",
              "M24 56Q11 30 29 14 38 6 54 9q17-2 24 23l-4 25-5-15Q58 33 54 21l-2 17-7-9-3 7-12 2-2 17z",
              "M22 47Q11 17 33 15l-4-6 17 4Q65 2 78 8l-6 9 9-2-4 15-4 19-6-22Q56 30 38 29l-12 7-1 14z",
            ][seat % 4]
          }
        />
        <path d="M25 28Q31 13 49 14L39 17q20-9 29 2L50 17l-11 6 2-5z" fill="#fff0d0" opacity=".19" />
        {long && (
          <>
            <path d="M26 37q1 24 10 38L24 64 20 46zm44-3-2 31-6 14 13-15 2-23" fill={hair} />
            <path d="M69 56l3 6-3 7-3-7z" fill="#ffe7a1" />
          </>
        )}
        {(seat === 6 || seat === 10) && (
          <path
            d="M27 45a9 8 0 1 0 18 0 9 8 0 1 0-18 0m24 0a9 8 0 1 0 18 0 9 8 0 1 0-18 0M45 45h6"
            stroke="#543a38"
            strokeWidth="1.7"
            fill="#fff1"
          />
        )}
        {seat % 4 === 3 && <path d="M21 25l29 6 29-7-6 5-23 5-24-4zm26 6 3-5 3 5-3 6z" fill="#efcb8e" />}
        <path d="M15 100 21 73l13-4 16 20 16-20 14 4 8 27" fill={coat} />
        <path d="m22 76 28 14 28-14-19 24H40" fill="#0b1227" opacity=".53" />
        <path d="M22 76 50 90l28-14M31 84l9 16m29-17-10 17" fill="none" stroke="#dfbf84" strokeWidth="1.4" />
        <path d="m50 84 5 6-5 7-5-7z" fill={sky} stroke="#ffeab2" strokeWidth="2" />
      </g>
    </svg>
  );
}
