// Locally synthesised cues. No audio files on the critical path.
let context: AudioContext | undefined;
const ringing = new Set<OscillatorNode>();
type Note = [hz: number, delay: number, seconds: number, volume: number, endHz?: number, wave?: OscillatorType];
const cues: Record<string, Note[]> = {
  night: [[196, 0, 1.65, .035, 147], [294, .16, 1.8, .02, 220], [98, .32, 1.6, .022]],
  day: [[523, 0, .75, .033], [659, .16, .9, .03], [784, .34, 1.2, .026]],
  vote: [[460, 0, .11, .05, 185, "triangle"], [730, .04, .08, .015, 380]],
  death: [[155, 0, .8, .06, 65, "triangle"], [123, .15, 1.2, .038, 92]],
  whisper: [[165, 0, .42, .015, 120], [247, .08, .5, .011, 185]],
  check: [[660, 0, .62, .025], [990, .12, .76, .018]],
  badge: [[392, 0, .36, .036], [587, .14, .7, .034]],
  prompt: [[440, 0, .45, .03], [554, .12, .6, .02]],
  end: [[262, 0, 1.2, .04], [392, .17, 1.2, .032], [523, .35, 1.5, .03], [784, .55, 1.4, .018]],
};

export function soundEnabled() {
  try {
    return localStorage.getItem("moon.sound") === "yes";
  } catch {
    return false;
  }
}

function play(notes: Note[]) {
  if (!window.AudioContext || document.hidden || !soundEnabled()) return;
  const audio = context ??= new AudioContext();
  if (audio.state === "suspended") void audio.resume().catch(() => {});
  for (const [hz, delay, duration, peak, endHz = hz, wave = "sine"] of notes) {
    const oscillator = audio.createOscillator();
    const gain = audio.createGain();
    const when = audio.currentTime + delay;
    oscillator.type = wave;
    oscillator.frequency.setValueAtTime(hz, when);
    oscillator.frequency.exponentialRampToValueAtTime(endHz, when + duration);
    gain.gain.setValueAtTime(0, when);
    gain.gain.linearRampToValueAtTime(peak, when + Math.min(.025, duration / 10));
    gain.gain.exponentialRampToValueAtTime(.0001, when + duration);
    oscillator.connect(gain).connect(audio.destination);
    ringing.add(oscillator);
    oscillator.onended = () => {
      ringing.delete(oscillator);
      oscillator.disconnect();
      gain.disconnect();
    };
    oscillator.start(when);
    oscillator.stop(when + duration);
  }
}

export function silence() {
  for (const note of ringing) note.stop();
  ringing.clear();
}

export function chime(frequency = 440) {
  play([[frequency, 0, .64, .035], [frequency * 1.5, .06, .67, .021]]);
}

export function cue(kind: string) {
  if (Object.hasOwn(cues, kind)) play(cues[kind]);
}
