const paths = {
  wolf: "M3 3l6 3 3-1 3 1 6-3-1 8 1 3-4 2-5 6-5-6-4-2 1-3zM4 5l4 6 2 5 2 2 2-2 2-5 4-6M6.5 11.5l3 1.5m8-1.5-3 1.5M10 17h4M12 6v4",
  moon: "M20.7 14A9 9 0 0 1 10 3.3 9 9 0 1 0 20.7 14ZM17 2l.9 3.1L21 6l-3.1.9L17 10l-.9-3.1L13 6l3.1-.9z",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  play: "M6 3l14 9-14 9z",
  next: "M5 5l10 7-10 7zM19 5v14",
  fast: "M2 5l9 7-9 7zM12 5l9 7-9 7z",
  pause: "M8 5v14m8-14v14",
  back: "M20 12H4m6-6-6 6 6 6",
  arrows: "M4 12h16m-6-6 6 6-6 6",
  book: "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14M5 9l4 1m6 0 4-1",
  sound: "M3 9h4l5-5v16l-5-5H3zM16 8q4 4 0 8m3-11q7 7 0 14",
  quiet: "M3 9h4l5-5v16l-5-5H3zM16 10l5 5m0-5-5 5",
  close: "M5 5l14 14M5 19 19 5",
  eye: "M2 12q10-15 20 0-10 15-20 0ZM16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v1m0 18v1",
  swords: "M3 3l4 1 12 13-2 2L4 7zM14 20l6-6m-2 4 3 3M14 9l4-5 3-1-1 4-4 4M10 14l-4 5-2-2 4-5M4 14l6 6m-5-2-3 3",
  crown: "M2 6l6 5 4-8 4 8 6-5-3 12H5zM6 21h12M5 15h14m-8-3 1-2 1 2-1 1z",
  shield: "M12 2l9 4-1 9q-2 4-8 7-6-3-8-7L3 6zM12 5l5.5 3-1 6-4.5 4-4.5-4-1-6zM12 5v13",
  leaf: "M20 3Q5 2 5 13q0 6 7 6 10-1 8-16ZM3 22 16 8m-6 7 5-1m-4-1 1-5",
  mask: "M2 5q10 4 20 0l-2 10-8 6-8-6zM5 10l5 3-4-1zm14 0-5 3 4-1zM11 16h2",
  aim: "M20 12a8 8 0 1 0-16 0 8 8 0 1 0 16 0M12 1v6m0 10v6M1 12h6m10 0h6M12 11v2",
  flask: "M9 3h6M10 3v6L4 19q-1 2 2 2h12q3 0 2-2L14 9V3M7 14h10m-7 3h.1",
  time: "M3 11a9 9 0 1 1 2 7m-2-7V5m0 6h5m4-4v6l4 2",
  random: "M3 6h3q3 0 6 6t6 6h3m-4 3 4-3-4-3M3 18h3q2 0 4-3m4-6q2-3 4-3h3m-4 3 4-3-4-3",
  tick: "M4 12l5 5L20 6",
  pen: "M3 21l5-1L21 7l-4-4L4 16zM14 6l4 4M3 21h18",
  vote: "M7 13l-3-3 8-8 6 6-5 5m-5-4 2 2 4-4M4 14h16l2 7H2z",
  info: "M21 12a9 9 0 1 0-18 0 9 9 0 1 0 18 0M12 11v5m0-9v.5",
} as const;

export function Icon({ name, size = 20 }: {name: keyof typeof paths; size?: number}) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={name === "pause" ? 3.4 : 1.55} strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]}/></svg>;
}

export function Sigil({name}: {name: keyof typeof paths}) {
  return <span className="sigil"><svg aria-hidden="true" viewBox="0 0 80 80" fill="none" stroke="currentColor">
    <path d="M40 2 73 21v38L40 78 7 59V21zM40 7l28 17v32L40 73 12 56V24z" opacity=".4" strokeWidth=".9"/>
    <path d="M40 2v5M7 21l5 3m56 0 5-3M7 59l5-3m56 0 5 3M40 73v5M28 14l12-7 12 7M28 66l12 7 12-7"/>
    <circle cx="40" cy="40" r="23" strokeDasharray="1 4" opacity=".7"/>
    <path d="M3 40l3-5 3 5-3 5zm68 0 3-5 3 5-3 5zM37 6l3-5 3 5-3 5zm0 68 3-5 3 5-3 5z" fill="currentColor" stroke="none"/>
  </svg><Icon name={name} size={34}/></span>;
}
