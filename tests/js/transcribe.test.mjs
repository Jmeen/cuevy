// node --test tests/js — the transcriber against a fake Gemini Live socket and a fake clock.
import assert from 'node:assert/strict';
import { test } from 'node:test';

const sockets = [];
class FakeSocket {
  constructor(url) { this.url = url; this.sent = []; sockets.push(this); queueMicrotask(() => this.onopen && this.onopen()); }
  send(text) { this.sent.push(JSON.parse(text)); }
  close() { this.closedByClient = true; }
  serve(message) { return this.onmessage({ data: JSON.stringify(message) }); }
  ready() { return this.serve({ setupComplete: {} }); }
  drop() { this.onclose && this.onclose(); }
  refuse(code, reason) { this.onclose && this.onclose({ code, reason }); }
  kinds() {
    return this.sent.map((m) => (m.setup ? 'setup' : m.realtimeInput.activityStart ? 'start'
      : m.realtimeInput.activityEnd ? 'end' : 'audio'));
  }
}
let worker = null;
globalThis.WebSocket = FakeSocket;
globalThis.Worker = class { constructor() { worker = this; } };
globalThis.URL.createObjectURL = () => 'blob:clock';

const { Transcriber, refusal } = await import('../../web/js/transcribe.js');
const tick = (now = Date.now()) => worker.onmessage({ data: now });
const pcm = () => new Int16Array(2400).buffer;
const flushAsync = () => new Promise((resolve) => setTimeout(resolve, 0));

function make() {
  const finals = [];
  const statuses = [];
  let tokens = 0;
  const transcriber = new Transcriber({
    getToken: async () => ({ token: `t${++tokens}`, model: 'm', sample_rate: 24000,
      config: { response_modalities: ['TEXT'], input_audio_transcription: { language_codes: ['ko-KR'] } } }),
    onInterim: () => {},
    onFinal: (turn) => finals.push(turn),
    onStatus: (state, detail) => statuses.push([state, detail]),
  });
  return { transcriber, finals, statuses };
}

function speak(transcriber, chunks = 4) {
  for (let i = 0; i < chunks; i++) transcriber.chunk({ pcm: pcm(), speech: true, db: -20 });
  for (let i = 0; i < 5; i++) transcriber.chunk({ pcm: pcm(), speech: false, db: -60 });
}

test('a turn is bracketed and its text becomes a final sentence', async () => {
  sockets.length = 0;
  const { transcriber, finals } = make();
  await transcriber.start(7);
  await flushAsync();
  await sockets[0].ready();
  speak(transcriber);
  assert.deepEqual(sockets[0].kinds().filter((k) => k !== 'audio'), ['setup', 'start', 'end']);
  await sockets[0].serve({ serverContent: { inputTranscription: { text: 'SSO 되나요?' } } });
  assert.equal(finals.length, 1);
  assert.equal(finals[0].seq, 7);
  assert.equal(finals[0].text, 'SSO 되나요?');
  // Its turnComplete comes later and must not finish the next turn.
  speak(transcriber);
  await sockets[0].serve({ serverContent: { turnComplete: true } });
  await sockets[0].serve({ serverContent: { inputTranscription: { text: '두 번째' } } });
  assert.deepEqual(finals.map((f) => f.text), ['SSO 되나요?']);
  await sockets[0].serve({ serverContent: { turnComplete: true } });
  assert.deepEqual(finals.map((f) => f.text), ['SSO 되나요?', '두 번째']);
  await transcriber.abort();
});

test('a session swap never splits a turn', async () => {
  sockets.length = 0;
  const { transcriber } = make();
  await transcriber.start();
  await flushAsync();
  await sockets[0].ready();
  for (let i = 0; i < 3; i++) transcriber.chunk({ pcm: pcm(), speech: true, db: -20 });
  await transcriber.rotateSoon();          // a new session while someone is talking
  await flushAsync();
  await sockets[1].ready();
  for (let i = 0; i < 2; i++) transcriber.chunk({ pcm: pcm(), speech: true, db: -20 });
  for (let i = 0; i < 5; i++) transcriber.chunk({ pcm: pcm(), speech: false, db: -60 });
  assert.deepEqual(sockets[0].kinds().filter((k) => k !== 'audio'), ['setup', 'start', 'end']);
  assert.equal(sockets[0].kinds().filter((k) => k === 'audio').length, 10);
  assert.deepEqual(sockets[1].kinds(), ['setup']);
  speak(transcriber);                      // the next turn goes to the new session
  assert.deepEqual(sockets[1].kinds().filter((k) => k !== 'audio'), ['setup', 'start', 'end']);
  await transcriber.abort();
});

test('turns waiting for text are sent again after a drop, in order, without duplicate text', async () => {
  sockets.length = 0;
  const { transcriber, finals } = make();
  await transcriber.start();
  await flushAsync();
  await sockets[0].ready();
  speak(transcriber);                                   // turn 1 ended, no text yet
  for (let i = 0; i < 3; i++) transcriber.chunk({ pcm: pcm(), speech: true, db: -20 });  // turn 2 open
  await sockets[0].serve({ serverContent: { inputTranscription: { text: '반쯤' } } });  // goes to turn 1
  assert.equal(finals.length, 1);                       // turn 1 done at its text
  sockets[0].drop();
  speak(transcriber, 1);                                // turn 2 ends while reconnecting
  await new Promise((resolve) => setTimeout(resolve, 650));
  await sockets[1].ready();
  assert.deepEqual(sockets[1].kinds().filter((k) => k !== 'audio'), ['setup', 'start', 'end']);
  assert.equal(sockets[1].kinds().filter((k) => k === 'audio').length, 9);  // all of turn 2's audio
  await sockets[1].serve({ serverContent: { inputTranscription: { text: '다시 보낸 턴' } } });
  assert.deepEqual(finals.map((f) => f.text), ['반쯤', '다시 보낸 턴']);
  await transcriber.abort();
});

test('stopping reports turns whose text never came as gaps', async () => {
  sockets.length = 0;
  const { transcriber, finals, statuses } = make();
  await transcriber.start();
  await flushAsync();
  await sockets[0].ready();
  speak(transcriber);
  const stopping = transcriber.stop();
  tick(Date.now() + 20000);
  await stopping;
  assert.equal(finals.length, 0);
  assert.deepEqual(statuses.filter(([state]) => state === 'gap').length, 1);
});

test('a turnComplete before its text does not hand that text to the next turn', async () => {
  sockets.length = 0;
  const { transcriber, finals, statuses } = make();
  await transcriber.start(1);
  await flushAsync();
  await sockets[0].ready();
  await sockets[0].serve({ serverContent: { turnComplete: true } });  // the session sends them
  speak(transcriber);
  speak(transcriber);
  await sockets[0].serve({ serverContent: { turnComplete: true } });
  await sockets[0].serve({ serverContent: { inputTranscription: { text: '첫 턴' } } });
  assert.deepEqual(finals.map((f) => [f.seq, f.text]), [[1, '첫 턴']]);
  await sockets[0].serve({ serverContent: { inputTranscription: { text: '둘째 턴' } } });
  await sockets[0].serve({ serverContent: { turnComplete: true } });
  assert.deepEqual(finals.map((f) => [f.seq, f.text]), [[1, '첫 턴'], [2, '둘째 턴']]);
  assert.equal(statuses.filter(([state]) => state === 'gap').length, 0);
  await transcriber.abort();
});

test('a text that comes seconds after its turnComplete still goes to its own turn', async () => {
  sockets.length = 0;
  const { transcriber, finals, statuses } = make();
  await transcriber.start(1);
  await flushAsync();
  await sockets[0].ready();
  await sockets[0].serve({ serverContent: { turnComplete: true } });
  speak(transcriber);
  speak(transcriber);
  await sockets[0].serve({ serverContent: { turnComplete: true } });
  tick(Date.now() + 2100);                 // review 3: 2.1 s later
  await sockets[0].serve({ serverContent: { inputTranscription: { text: '첫 턴' } } });
  assert.deepEqual(finals.map((f) => [f.seq, f.text]), [[1, '첫 턴']]);
  assert.equal(statuses.filter(([state]) => state === 'gap').length, 0);
  await transcriber.abort();
});

test('a resent turn waits for the new session, not the old session clock', async () => {
  sockets.length = 0;
  const { transcriber, statuses } = make();
  await transcriber.start(1);
  await flushAsync();
  await sockets[0].ready();
  await sockets[0].serve({ serverContent: { turnComplete: true } });
  speak(transcriber);
  await sockets[0].serve({ serverContent: { turnComplete: true } });  // completed, no text yet
  sockets[0].drop();
  await new Promise((resolve) => setTimeout(resolve, 650));
  await sockets[1].ready();
  tick(Date.now() + 3000);                 // past the old session's moment, within LOST_MS
  assert.equal(statuses.filter(([state]) => state === 'gap').length, 0);
  await transcriber.abort();
});

test('a resent turn never lands inside a turn open on the new session', async () => {
  sockets.length = 0;
  const { transcriber } = make();
  await transcriber.start();
  await flushAsync();
  await sockets[0].ready();
  speak(transcriber);                       // turn 1 waits for text on session A
  await transcriber.rotateSoon();
  await flushAsync();
  await sockets[1].ready();
  for (let i = 0; i < 3; i++) transcriber.chunk({ pcm: pcm(), speech: true, db: -20 });  // turn 2 open on B
  sockets[0].drop();                        // A drops: turn 1 must go to B, but not now
  assert.deepEqual(sockets[1].kinds().filter((k) => k !== 'audio'), ['setup', 'start']);
  for (let i = 0; i < 5; i++) transcriber.chunk({ pcm: pcm(), speech: false, db: -60 });
  assert.deepEqual(sockets[1].kinds().filter((k) => k !== 'audio'), ['setup', 'start', 'end', 'start', 'end']);
  await transcriber.abort();
});

test('a session that must end soon has its open turn cut in time', async () => {
  sockets.length = 0;
  const { transcriber } = make();
  await transcriber.start();
  await flushAsync();
  await sockets[0].ready();
  for (let i = 0; i < 3; i++) transcriber.chunk({ pcm: pcm(), speech: true, db: -20 });
  await sockets[0].serve({ goAway: { timeLeft: '2s' } });
  tick(Date.now() + 1000);
  assert.ok(sockets[0].kinds().includes('end'));
  await transcriber.abort();
});

test('starting again after a failed start listens again, and a late token opens nothing', async () => {
  sockets.length = 0;
  const { transcriber } = make();
  await transcriber.start();
  await transcriber.abort();
  await transcriber.start();
  await flushAsync();
  await sockets[1].ready();
  speak(transcriber);
  assert.ok(sockets[1].kinds().includes('start'));
  const rotating = transcriber.rotateSoon();  // token on its way…
  const count = sockets.length;
  await transcriber.abort();                  // …the meeting ends first
  await rotating;
  assert.equal(sockets.length, count);
});

test('an ended turn with no text for 8 s becomes a gap', async () => {
  sockets.length = 0;
  const { transcriber, statuses } = make();
  await transcriber.start();
  await flushAsync();
  await sockets[0].ready();
  speak(transcriber);
  tick(Date.now() + 9000);
  assert.equal(statuses.filter(([state]) => state === 'gap').length, 1);
  await transcriber.abort();
});

test('a text that comes after its turn was given up on goes to no other turn', async () => {
  sockets.length = 0;
  const realNow = Date.now;
  let shift = 0;
  Date.now = () => realNow() + shift;
  try {
    const { transcriber, finals, statuses } = make();
    await transcriber.start(1);
    await flushAsync();
    await sockets[0].ready();
    await sockets[0].serve({ serverContent: { turnComplete: true } });  // the session sends them
    const ended = Date.now();
    speak(transcriber);                                   // turn 1
    await sockets[0].serve({ serverContent: { turnComplete: true } });  // before its text
    shift = 7000;
    speak(transcriber);                                   // turn 2, 7 s later
    tick(ended + 8100);                                   // turn 1 is given up on
    assert.equal(statuses.filter(([state]) => state === 'gap').length, 1);
    await sockets[0].serve({ serverContent: { inputTranscription: { text: 'late turn 1' } } });
    await sockets[0].serve({ serverContent: { turnComplete: true } });
    assert.deepEqual(finals, []);                         // not turn 2's text
    await new Promise((resolve) => setTimeout(resolve, 650));
    await sockets[1].ready();                             // turn 2 goes again, on its own
    assert.deepEqual(sockets[1].kinds().filter((k) => k !== 'audio'), ['setup', 'start', 'end']);
    await sockets[1].serve({ serverContent: { inputTranscription: { text: 'turn 2' } } });
    assert.deepEqual(finals.map((f) => [f.seq, f.text]), [[2, 'turn 2']]);
    await transcriber.abort();
  } finally {
    Date.now = realNow;
  }
});

test('a turn dropped because too many wait takes its session with it', async () => {
  sockets.length = 0;
  const { transcriber, finals, statuses } = make();
  await transcriber.start(1);
  await flushAsync();
  await sockets[0].ready();
  await sockets[0].serve({ serverContent: { turnComplete: true } });  // the session sends them
  for (let i = 0; i < 7; i++) speak(transcriber, 1);    // seven turns, no text yet: turn 1 is dropped
  assert.equal(statuses.filter(([state]) => state === 'gap').length, 1);
  await sockets[0].serve({ serverContent: { inputTranscription: { text: 'late turn 1' } } });
  await sockets[0].serve({ serverContent: { turnComplete: true } });
  assert.deepEqual(finals, []);                         // not given to turn 2
  await new Promise((resolve) => setTimeout(resolve, 650));
  await sockets[1].ready();                             // turns 2..7 go again, in order
  assert.equal(sockets[1].kinds().filter((k) => k === 'start').length, 6);
  await sockets[1].serve({ serverContent: { inputTranscription: { text: 'two' } } });
  assert.deepEqual(finals.map((f) => [f.seq, f.text]), [[2, 'two']]);
  await transcriber.abort();
});

test('a session refused before it is ready backs off and says why', async () => {
  sockets.length = 0;
  const { transcriber, statuses } = make();
  await transcriber.start(1);
  await flushAsync();
  sockets[0].refuse(1011, 'Your prepayment credits are depleted. Please go to AI Studio');
  assert.equal(transcriber.failures, 1);
  const last = statuses[statuses.length - 1];
  assert.equal(last[0], 'reconnecting');
  assert.equal(last[1].message, 'Gemini 결제(크레딧)를 확인해 주세요');
  // A session that comes up resets the backoff; one that only opened does not.
  await new Promise((resolve) => setTimeout(resolve, 1100));
  assert.equal(sockets.length, 2);
  assert.equal(transcriber.failures, 1);
  await sockets[1].ready();
  assert.equal(transcriber.failures, 0);
  await transcriber.stop();
});

test('refusal reasons in plain words', () => {
  assert.equal(refusal(1011, 'Resource has been exhausted (e.g. check quota).'), 'Gemini 사용량 한도에 걸렸어요');
  assert.equal(refusal(1008, 'Unauthenticated'), 'Gemini 연결이 거부됐어요');
  assert.equal(refusal(1006, ''), '');
});
