// The browser's own Gemini Live connection (02 4.5, 5.2). Audio goes straight to Google with
// an ephemeral token; the server only receives finished sentences.
//
// Turns are ours: Google's voice detection is off and activityStart/activityEnd bracket each
// turn the speech gate found. A turn belongs to the session it started on until it is done,
// so a session swap never splits one. Every turn keeps its audio until its text is back:
// when a session drops, its unfinished turns are sent again, in order, to the next one.
// A turn whose text never comes is reported as a gap, never dropped silently.
//
// Which text belongs to which turn follows the existing relay's rule (cloud/gemini_live.py):
// a turn is done at its first finished text; once a session has sent turnComplete, its turns
// end only at it, and a turnComplete after the text of its turn finishes nothing more. A
// turnComplete that comes before its turn's text does not move on to the next turn: texts keep
// going to the oldest waiting turn, which waits for its own text until LOST_MS. A turn given up
// on (no text by LOST_MS, or no turnComplete by SETTLE_MS) leaves its session unable to tell
// whose text comes next, so that session is dropped and its other turns go again to a new one:
// a late text is never given to the turn after it.
// (확인 필요: 실제 메시지 순서는 S0 T1에서 본다.)

import { onTick } from './clock.js';

const WS = 'wss://generativelanguage.googleapis.com/ws/'
  + 'google.ai.generativelanguage.v1alpha.GenerativeService.BidiGenerateContentConstrained';
const PREROLL = 3;            // chunks (100 ms) kept before speech starts
const END_SILENCE = 5;        // 500 ms of silence ends a turn
const MAX_TURN = 300;         // 30 s: a longer turn is cut
const MAX_UNFINISHED = 6;     // turns (with their audio) waiting for text; older ones become gaps
const ROTATE_MS = 9 * 60 * 1000;
const SETTLE_MS = 5000;        // text waiting for a turnComplete that does not come
const GO_AWAY_MARGIN_MS = 1500;  // an open turn is cut this long before a session must end
const LOST_MS = 8000;         // an ended turn with no text after this is a gap
const STOP_WAIT_MS = 4000;
const BACKOFF = [500, 1000, 2000, 4000, 8000];

function base64(buffer) {
  const bytes = new Uint8Array(buffer);
  let text = '';
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

// What Google said when it closed a session that never came up, in words the seller can act on.
export function refusal(code, reason) {
  const text = String(reason || '');
  if (/prepayment|credits|billing|payment/i.test(text)) return 'Gemini 결제(크레딧)를 확인해 주세요';
  if (/quota|rate|exhausted/i.test(text) || code === 1013) return 'Gemini 사용량 한도에 걸렸어요';
  if (/api key|permission|denied|unauthenticated|token/i.test(text) || code === 1008) return 'Gemini 연결이 거부됐어요';
  return text ? text.slice(0, 80) : '';
}

function setupMessage(info) {
  return {
    setup: {
      model: `models/${info.model}`,
      generationConfig: { responseModalities: info.config.response_modalities },
      inputAudioTranscription: { languageCodes: info.config.input_audio_transcription.language_codes },
      realtimeInputConfig: { automaticActivityDetection: { disabled: true } },
    },
  };
}

class Session {
  constructor(info, owner) {
    this.owner = owner;
    this.mime = `audio/pcm;rate=${info.sample_rate}`;
    this.opened = Date.now();
    this.ready = false;
    this.queue = [];
    this.pending = [];          // turns ended here, oldest first, waiting for their text
    this.sendsTurnComplete = false;
    this.texted = 0;            // turns done at their text whose turnComplete may still come
    this.goAway = false;
    this.goAwayAt = 0;          // when Google said it will end this session
    this.closed = false;
    this.ws = new WebSocket(`${WS}?access_token=${encodeURIComponent(info.token)}`);
    this.ws.onopen = () => this.ws.send(JSON.stringify(setupMessage(info)));
    this.ws.onmessage = (event) => this.message(event.data);
    this.ws.onclose = (event = {}) => {
      if (this.closed) return;
      this.closed = true;
      this.closeCode = event.code;
      this.closeReason = event.reason || '';
      owner.sessionClosed(this);
    };
    this.ws.onerror = () => {};
  }

  send(message) {
    if (this.closed) return;
    if (this.ready) this.ws.send(JSON.stringify(message));
    else this.queue.push(message);
  }

  audio(pcm) { this.send({ realtimeInput: { audio: { data: base64(pcm), mimeType: this.mime } } }); }

  async message(data) {
    let message;
    try { message = JSON.parse(typeof data === 'string' ? data : await data.text()); } catch { return; }
    if (message.setupComplete) {
      this.ready = true;
      this.owner.failures = 0;   // a session that came up resets the backoff, not one that only opened
      this.queue.splice(0).forEach((item) => this.ws.send(JSON.stringify(item)));
    }
    if (message.goAway) {
      this.goAway = true;
      const left = parseFloat(String(message.goAway.timeLeft || '').replace('s', ''));
      this.goAwayAt = Date.now() + (Number.isFinite(left) ? left * 1000 : 10000);
      this.owner.rotateSoon();
    }
    const content = message.serverContent;
    if (content) this.owner.content(this, content);
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    this.ws.close();
  }
}

export class Transcriber {
  constructor(handlers) {
    this.handlers = handlers;   // getToken, onInterim, onFinal(turn), onStatus(state, detail)
    this.session = null;
    this.sessions = new Set();  // every session not closed yet, current included
    this.turn = null;           // the open turn
    this.unfinished = [];       // open and ended turns without their text, oldest first
    this.preroll = [];
    this.nextSeq = 1;
    this.paused = false;
    this.started = false;
    this.stopping = false;
    this.rotating = false;
    this.reconnecting = false;
    this.failures = 0;
    this.generation = 0;        // bumped by start/stop: a token that arrives late opens nothing
  }

  async start(firstSeq = 1) {
    this.generation += 1;
    this.stopping = false;
    this.paused = false;
    this.failures = 0;
    this.turn = null;
    this.unfinished = [];
    this.preroll = [];
    this.nextSeq = firstSeq;
    this.session = await this.open();
    this.untick = onTick((now) => this.tick(now));
    this.started = true;
  }

  async open() {
    const generation = this.generation;
    const info = await this.handlers.getToken();
    if (this.stopping || generation !== this.generation) throw new Error('stopped');
    const session = new Session(info, this);
    this.sessions.add(session);
    return session;
  }

  // Audio in --------------------------------------------------------------------------------
  chunk({ pcm, speech, db }) {
    if (!this.started || this.paused || this.stopping) return;
    if (!this.turn) {
      if (!speech) {
        this.preroll.push(pcm);
        if (this.preroll.length > PREROLL) this.preroll.shift();
        return;
      }
      const turn = { seq: this.nextSeq++, t_start: Date.now() - this.preroll.length * 100, text: '',
        chunks: [], dbs: [], silent: 0, session: this.session, ended: false };
      this.turn = turn;
      this.unfinished.push(turn);
      this.trim();
      if (turn.session) turn.session.send({ realtimeInput: { activityStart: {} } });
      this.preroll.splice(0).forEach((early) => this.sendChunk(turn, early));
    }
    const turn = this.turn;
    this.sendChunk(turn, pcm);
    if (speech) { turn.dbs.push(db); turn.silent = 0; } else turn.silent += 1;
    if (turn.silent >= END_SILENCE || turn.chunks.length >= MAX_TURN) this.endTurn();
  }

  sendChunk(turn, pcm) {
    turn.chunks.push(pcm);
    if (turn.session) turn.session.audio(pcm);
  }

  endTurn() {
    const turn = this.turn;
    if (!turn) return;
    this.turn = null;
    turn.ended = true;
    turn.t_end = Date.now() - turn.silent * 100;
    turn.rms_db = turn.dbs.length ? turn.dbs.reduce((a, b) => a + b, 0) / turn.dbs.length : null;
    turn.endedAt = Date.now();
    if (!turn.session) return;  // reconnecting: sent with the others once a session is back
    turn.session.send({ realtimeInput: { activityEnd: {} } });
    turn.session.pending.push(turn);
    if (turn.text && !turn.session.sendsTurnComplete) { turn.session.texted += 1; this.finish(turn); }
    this.resend();  // turns waiting for a session go now that no turn is open on it
  }

  trim() {
    while (this.unfinished.length > MAX_UNFINISHED) {
      const oldest = this.unfinished.find((turn) => turn !== this.turn);
      if (!oldest) break;
      this.giveUp(oldest);
    }
  }

  giveUp(turn) {
    // A turn given up on (too many waiting, no text in time, no turnComplete in time) leaves
    // its session unable to tell whose text comes next: what it says may still be about this
    // turn. So the session goes, and its other turns go again to a new one.
    const session = turn.session;
    this.finish(turn);
    if (session) this.abandon(session);
  }

  // Text back ---------------------------------------------------------------------------------
  content(session, content) {
    if (session.closed) return;  // a dropped session's late words belong to no turn now
    const interim = content.interimInputTranscription && content.interimInputTranscription.text;
    if (interim) this.handlers.onInterim(interim);
    const final = content.inputTranscription && content.inputTranscription.text;
    if (final) {
      const target = session.pending[0] || (this.turn && this.turn.session === session ? this.turn : null);
      if (target) {
        target.text += final;
        target.heardAt = Date.now();
        if (target.completedAt) this.finish(target);  // its turnComplete came first
        else if (target.ended && !session.sendsTurnComplete) { session.texted += 1; this.finish(target); }
      }
    }
    if (content.turnComplete) {
      session.sendsTurnComplete = true;
      const first = session.pending.find((turn) => !turn.completedAt);
      if (session.texted > 0) session.texted -= 1;
      else if (first && first.text) this.finish(first);
      else if (first) first.completedAt = Date.now();  // its text may still come: it waits
    }
  }

  finish(turn) {
    if (turn.done) return;
    turn.done = true;
    if (turn.session) {
      const index = turn.session.pending.indexOf(turn);
      if (index >= 0) turn.session.pending.splice(index, 1);
    }
    this.unfinished = this.unfinished.filter((other) => other !== turn);
    if (this.turn === turn) this.turn = null;
    turn.chunks = null;
    const text = turn.text.trim();
    if (text) {
      this.handlers.onFinal({ seq: turn.seq, text, t_start: turn.t_start / 1000,
        t_end: (turn.t_end || Date.now()) / 1000, rms_db: turn.rms_db ?? null });
    } else {
      this.handlers.onStatus('gap', { seq: turn.seq });
    }
  }

  // Time, rotation, reconnection ------------------------------------------------------------
  tick(now) {
    for (const turn of [...this.unfinished]) {
      if (!turn.ended || !turn.session || turn.done) continue;
      const settled = turn.text && now - turn.heardAt > SETTLE_MS;
      const lost = !turn.text && now - turn.endedAt > LOST_MS;
      if (settled || lost) this.giveUp(turn);
    }
    for (const session of [...this.sessions]) {
      const busy = session.pending.length || (this.turn && this.turn.session === session);
      if (session !== this.session && !busy) { this.sessions.delete(session); session.close(); }
    }
    // A turn still open on a session that must end soon is cut, so it ends while it can.
    if (this.turn && this.turn.session && this.turn.session.goAwayAt
        && now > this.turn.session.goAwayAt - GO_AWAY_MARGIN_MS) this.endTurn();
    const due = this.session && (now - this.session.opened > ROTATE_MS || this.session.goAway);
    if (due) this.rotateSoon();
  }

  async rotateSoon() {
    if (this.rotating || this.reconnecting || this.stopping) return;
    this.rotating = true;
    try {
      this.session = await this.open();  // the open turn stays on its own session
    } catch (error) {
      if (!this.stopping) this.handlers.onStatus('error', { message: String(error) });
    } finally {
      this.rotating = false;
    }
  }

  abandon(session) {
    if (session.closed) return;
    session.close();
    this.sessionClosed(session);
  }

  sessionClosed(session) {
    this.sessions.delete(session);
    // Refused before it was ready (billing, quota, a bad token): wait longer each time, and
    // say why, instead of asking for a new token every half second.
    if (!session.ready) {
      this.failures += 1;
      this.lastRefusal = refusal(session.closeCode, session.closeReason);
    }
    session.pending = [];
    const mine = this.unfinished.filter((turn) => turn.session === session);
    if (this.stopping) { mine.forEach((turn) => this.finish(turn)); return; }
    for (const turn of mine) {
      if (turn.text && turn.ended) this.finish(turn);  // text came; only its end was missing
      else { turn.session = null; turn.text = ''; }
    }
    if (session === this.session) {
      this.session = null;
      this.reconnect();
    } else if (this.session) {
      this.resend();
    }
  }

  async reconnect() {
    if (this.reconnecting) return;
    this.reconnecting = true;
    this.handlers.onStatus('reconnecting', { message: this.lastRefusal || '' });
    while (!this.stopping) {
      await new Promise((resolve) => setTimeout(resolve, BACKOFF[Math.min(this.failures, BACKOFF.length - 1)]));
      if (this.stopping) break;
      try {
        this.session = await this.open();
        this.lastRefusal = '';
        this.resend();
        this.handlers.onStatus('listening', {});
        break;
      } catch (error) {
        this.failures += 1;
        if (!this.stopping) this.handlers.onStatus('error', { message: String(error) });
      }
    }
    this.reconnecting = false;
  }

  resend() {
    // Turns without a session, oldest first, with all the audio they had, to the current one.
    // Never in the middle of a turn open on that session: then it waits for that turn's end.
    const session = this.session;
    if (!session || (this.turn && this.turn.session === session)) return;
    for (const turn of this.unfinished.filter((item) => !item.session)) {
      turn.session = session;
      turn.text = '';           // what the old session said about it counts no more
      turn.completedAt = 0;
      turn.heardAt = 0;
      session.send({ realtimeInput: { activityStart: {} } });
      turn.chunks.forEach((pcm) => session.audio(pcm));
      if (turn.ended) {
        session.send({ realtimeInput: { activityEnd: {} } });
        session.pending.push(turn);
        turn.endedAt = Date.now();
      }
    }
  }

  pause() { this.endTurn(); this.paused = true; this.preroll = []; }

  resume() { this.paused = false; }

  async stop() {
    this.endTurn();
    this.stopping = true;
    this.generation += 1;
    const deadline = Date.now() + STOP_WAIT_MS;
    while (this.unfinished.length && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    [...this.unfinished].forEach((turn) => this.finish(turn));  // late text: reported as gaps
    if (this.untick) this.untick();
    [...this.sessions].forEach((session) => session.close());
    this.sessions.clear();
  }

  async abort() {
    this.stopping = true;
    this.generation += 1;
    if (this.untick) this.untick();
    [...this.sessions].forEach((session) => session.close());
    this.sessions.clear();
  }
}
