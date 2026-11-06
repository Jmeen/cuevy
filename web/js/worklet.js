// AudioWorklet: microphone frames → 24 kHz 16-bit PCM in 100 ms chunks, each with a speech
// decision and its loudness. The speech gate is core/speech_gate.py's rule: it learns the
// room's background level and asks for voice-band energy above it. One-pole filters stand in
// for the FFT band split (100 Hz–4 kHz).

const RATE = 24000;
const CHUNK = RATE / 10;           // 100 ms
const MIN_RMS = 0.002;
const NOISE_MARGIN = 2.0;
const MIN_VOICE_RATIO = 0.4;
const HISTORY = 80;                // ~8 s of chunks for the background estimate

function coefficient(cutoff, rate) {
  const rc = 1 / (2 * Math.PI * cutoff);
  const dt = 1 / rate;
  return { hp: rc / (rc + dt), lp: dt / (rc + dt) };
}

class Capture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / RATE;  // input samples per output sample
    this.position = 0;
    this.previous = 0;
    this.out = new Int16Array(CHUNK);
    this.filled = 0;
    this.levels = [];
    this.hpC = coefficient(100, RATE).hp;
    this.lpC = coefficient(4000, RATE).lp;
    this.hpY = 0; this.hpX = 0; this.lpY = 0;
    this.sumAll = 0; this.sumBand = 0;
  }

  push(value) {
    const x = Math.max(-1, Math.min(1, value));
    this.hpY = this.hpC * (this.hpY + x - this.hpX);
    this.hpX = x;
    this.lpY += this.lpC * (this.hpY - this.lpY);
    this.sumAll += x * x;
    this.sumBand += this.lpY * this.lpY;
    this.out[this.filled++] = x < 0 ? x * 0x8000 : x * 0x7fff;
    if (this.filled === CHUNK) this.flush();
  }

  flush() {
    const voice = Math.sqrt(this.sumBand / CHUNK);
    const all = Math.sqrt(this.sumAll / CHUNK);
    const ratio = this.sumAll > 0 ? this.sumBand / this.sumAll : 0;
    const sorted = [...this.levels].sort((a, b) => a - b);
    const floor = sorted.length ? sorted[Math.floor(sorted.length * 0.1)] : 0;
    this.levels.push(voice);
    if (this.levels.length > HISTORY) this.levels.shift();
    const speech = voice >= Math.max(MIN_RMS, floor * NOISE_MARGIN) && ratio >= MIN_VOICE_RATIO;
    const db = all > 0 ? 20 * Math.log10(all) : -120;
    const pcm = this.out.slice(0).buffer;
    this.port.postMessage({ pcm, speech, db }, [pcm]);
    this.filled = 0; this.sumAll = 0; this.sumBand = 0;
  }

  process(inputs) {
    const input = inputs[0] && inputs[0][0];
    if (!input) return true;
    // Linear resampling across block boundaries.
    for (let i = 0; i < input.length; i++) {
      const current = input[i];
      while (this.position <= 1) {
        this.push(this.previous + (current - this.previous) * this.position);
        this.position += this.step;
      }
      this.position -= 1;
      this.previous = current;
    }
    return true;
  }
}

registerProcessor('cuevy-capture', Capture);
