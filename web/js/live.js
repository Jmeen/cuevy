// Screen 2, the live dashboard (01 2.2). Wires the microphone, the Gemini Live connection,
// the server's event stream, the big card, the captions and the goal-answer board. With
// coaching off (라이트) the card and the board are hidden.

import { $, api, element } from './api.js';
import { BoardView } from './board.js';
import { canShareSound, openAudio } from './capture.js';
import { mountCaptions } from './captions.js';
import { CardView } from './card.js';
import { onTick } from './clock.js';
import { themeButton } from './menu.js';
import { Transcriber } from './transcribe.js';

const STATUS = { idle: '대기', listening: '● 듣는 중', paused: '일시정지', reconnecting: '다시 연결 중…', error: '연결 문제', ended: '종료됨' };

export async function openLive(meetingId, { replayFile = null, onEnded } = {}) {
  const root = $('#live');
  // Listen before the first snapshot. Events that arrive before the screen is built wait in
  // `early`, and every 'open' (the first one too) reloads the snapshot and merges it, so
  // nothing said in between is missed.
  const stream = new EventSource(`/v1/meetings/${meetingId}/stream`);
  const early = [];
  let handle = (name, data) => early.push([name, data]);
  ['turn', 'translation', 'card_start', 'card_line', 'card_end', 'board', 'suggest', 'resync'].forEach((name) => {
    stream.addEventListener(name, (event) => handle(name, JSON.parse(event.data)));
  });
  stream.addEventListener('open', () => handle('resync', {}));

  const snapshot = await api('GET', `/v1/meetings/${meetingId}`);
  const meeting = snapshot.meeting;
  root.hidden = false;
  root.classList.toggle('lite', !meeting.coaching);
  $('#live-title').textContent = meeting.customer || meeting.title || '미팅';

  // Seconds from the end of a sentence (page clock) to when its text, answer or translation
  // reached this screen: the latencies 02 5.2 and 5.3 budget for, measured where they are felt.
  const ended = new Map();          // seq → t_end
  const cardSeq = new Map();        // card id → heard seq
  const timed = new Set();
  const measure = (name, seq, key = `${name}:${seq}`) => {
    if (!ended.has(seq) || timed.has(key)) return;
    timed.add(key);
    api('POST', `/v1/meetings/${meetingId}/events`, { name, value: Date.now() / 1000 - ended.get(seq) }).catch(() => {});
  };
  const reportShown = (texts) => api('POST', `/v1/meetings/${meetingId}/shown`, { texts: texts.slice(0, 10) }).catch(() => {});
  const card = new CardView($('#card'), { onShown: reportShown, visible: () => meeting.coaching });
  const captions = mountCaptions('#captions', meetingId);
  const board = new BoardView($('#board'), meetingId, { onJump: (seq) => captions.jump(seq) });

  function merge(fresh) {
    fresh.turns.forEach((turn) => {
      captions.turn(turn);
      if (turn.translation) captions.translation({ seq: turn.seq, text: turn.translation });
    });
    card.restore(fresh.cards, (seq) => captions.text(seq));
    board.update(fresh);
    card.suggest(fresh.suggestion || {});
    board.suggest(fresh.suggestion);
  }
  merge(snapshot);
  snapshot.notes.forEach((note) => captions.note(note.t, note.text));
  async function sync() {
    const fresh = await api('GET', `/v1/meetings/${meetingId}`).catch(() => null);
    if (fresh) merge(fresh);
  }

  let state = meeting.status === 'live' ? 'idle' : 'ended';
  const status = $('#live-status');
  const setState = (next, detail = '') => { state = next; status.dataset.state = next; status.textContent = STATUS[next] + (detail ? ` · ${detail}` : ''); };
  setState(state);

  // Events from the server ------------------------------------------------------------------
  const handlers = {
    turn: (turn) => captions.turn(turn),
    translation: (data) => { captions.translation(data); measure('translation_after_end_s', data.seq); },
    card_start: (data) => { cardSeq.set(data.id, data.heard_seq); card.start(data); },
    card_line: (data) => {
      if (!card.line(data)) missed();
      if (data.kind === 'answer') measure('card_line_after_end_s', cardSeq.get(data.id), `card:${data.id}`);
    },
    card_end: (data) => { if (!card.end(data)) sync(); },  // its start was missed: the snapshot has it now
    board: (data) => board.update(data),
    suggest: (data) => { card.suggest(data); board.suggest(data); },
    resync: () => sync(),
  };
  let missedTimer = null;
  function missed() {  // lines of a card never started here: look again once it can be stored
    if (!missedTimer) missedTimer = setTimeout(() => { missedTimer = null; sync(); }, 1500);
  }
  handle = (name, data) => handlers[name](data);
  early.splice(0).forEach(([name, data]) => handle(name, data));

  // The server's clock minus ours, from the quickest of three round trips: turns carry it so
  // the server counts the 8 s from the end of the question, network time included. Measured
  // again every 5 s until it works, each try given up after 3 s; starting waits for it a
  // little. Without it the server makes no card by itself (a tap still asks).
  let closed = false;   // ended here: nothing new starts and the clock stops measuring
  const within = (promise, ms) => Promise.race([promise, new Promise((resolve) => setTimeout(() => resolve(null), ms))]);
  let clockOffset = null;
  async function measureOnce() {
    let best = null;
    for (let i = 0; i < 3 && !closed; i++) {
      const sent = Date.now();
      const reply = await within(api('GET', '/v1/time').catch(() => null), 3000);
      const back = Date.now();
      if (!reply) continue;
      if (!best || back - sent < best.rtt) best = { rtt: back - sent, offset: reply.now - (sent + back) / 2000 };
    }
    if (best) clockOffset = best.offset;
    return clockOffset !== null;
  }
  const clockReady = (async () => {
    while (!closed && !(await measureOnce())) await new Promise((resolve) => setTimeout(resolve, 5000));
  })();

  // Finished sentences to the server, in order, retried until they arrive ------------------
  const outbox = [];
  let flushing = null;
  function flush() {
    if (!flushing) {
      flushing = (async () => {
        while (outbox.length) {
          try {
            // sent_at on the page's clock, like t_end: the server counts the 8 s from the question.
            await api('POST', `/v1/meetings/${meetingId}/turns`,
              { ...outbox[0], sent_at: Date.now() / 1000, clock_offset: clockOffset });
            outbox.shift();
          } catch (error) {
            if (error.status === 404 || error.status === 422) { outbox.shift(); continue; }
            await new Promise((resolve) => setTimeout(resolve, 2000));
          }
        }
      })().finally(() => { flushing = null; });
    }
    return flushing;
  }

  const firstSeq = () => Math.max(snapshot.turns.reduce((max, turn) => Math.max(max, turn.seq), 0), lastSeq) + 1;
  let lastSeq = 0;
  // A new transcriber for every start, so a failed start leaves nothing behind.
  const makeTranscriber = () => new Transcriber({
    getToken: () => api('POST', `/v1/meetings/${meetingId}/token`),
    onInterim: (text) => { captions.interim(text); if (meeting.coaching) card.interim(text); },
    onFinal: (turn) => {
      lastSeq = Math.max(lastSeq, turn.seq);
      ended.set(turn.seq, turn.t_end);
      measure('final_after_end_s', turn.seq);
      outbox.push(turn); flush();
    },
    onStatus: (next, detail) => {
      if (next === 'gap') captions.gap('이 구간은 전사되지 않았어요.');
      else setState(next, detail.message || '');
    },
  });
  let transcriber = null;
  let audio = null;

  // Controls ----------------------------------------------------------------------------------
  const startButton = $('#live-start');
  const sourceSelect = $('#live-source');
  sourceSelect.hidden = Boolean(replayFile) || !canShareSound() || state === 'ended';  // phones cannot share sound
  const pauseButton = $('#live-pause');
  const endButton = $('#live-end');
  const endGroup = $('#live-end-group');
  const moreButton = $('#live-end-more');
  const endMenu = $('#live-end-menu');
  const cancelButton = $('#live-cancel');
  const translateBox = $('#live-translate');
  const coachingBox = $('#live-coaching');
  if (!root.querySelector('.theme-button')) $('#live .controls').prepend(themeButton());
  translateBox.checked = meeting.translate;
  translateBox.closest('label').hidden = meeting.language === 'ko';
  coachingBox.checked = meeting.coaching;
  startButton.hidden = state === 'ended';
  pauseButton.hidden = true;
  endGroup.hidden = state === 'ended';

  // A start in progress is one promise; ending waits for it and then closes whatever it
  // opened, so nothing opened after the end is left running.
  let starting = null;
  startButton.onclick = () => {
    if (!starting) starting = begin().finally(() => { starting = null; });
    return starting;
  };
  async function begin() {
    startButton.disabled = true;
    try {
      await within(clockReady, 3000);
      if (closed) return;
      transcriber = makeTranscriber();
      await transcriber.start(firstSeq());
      if (closed) return;
      // The last chunks may come after a release, hence transcriber?.
      audio = await openAudio((chunk) => transcriber?.chunk(chunk), replayFile, sourceSelect.value);
      if (closed) return;
      audio.onEnded(() => { if (state === 'listening') lost(); });
      setState('listening', audio.kind === 'file' ? `재생: ${audio.label}` : audio.kind === 'call' ? audio.label : '');
      sourceSelect.disabled = true;
      startButton.hidden = true;
      pauseButton.hidden = false;
      pauseButton.textContent = '일시정지';
    } catch (error) {
      // Give back what was opened (Live session, clock, microphone) so a retry starts clean.
      if (transcriber) {
        await transcriber.abort();
        lastSeq = Math.max(lastSeq, transcriber.nextSeq - 1);  // numbers it used are not reused
        transcriber = null;
      }
      if (audio) { await audio.close().catch(() => {}); audio = null; }
      if (closed) return;
      setState('error', error.message || '마이크를 열 수 없어요');
      startButton.disabled = false;
      sourceSelect.disabled = false;
    }
  }
  async function release() {
    // Let go of the Live session and the microphone; what was heard is sent first.
    const [heard, opened] = [transcriber, audio];  // taken at once: an end and a lost microphone may overlap
    transcriber = null; audio = null;
    if (heard) {
      await heard.stop();
      lastSeq = Math.max(lastSeq, heard.nextSeq - 1);
    }
    if (opened) await opened.close().catch(() => {});
  }
  async function lost() {
    // The microphone (or the test file) stopped by itself: a paused state that cannot resume,
    // so the start button comes back and opens everything again.
    await release();
    if (closed) return;
    setState('paused', '오디오가 끊겼어요');
    pauseButton.hidden = true;
    startButton.hidden = false;
    startButton.disabled = false;
    sourceSelect.disabled = false;
    startButton.textContent = '다시 듣기';
  }
  pauseButton.onclick = async () => {
    if (state === 'paused') {
      await audio.resume(); transcriber.resume(); setState('listening'); pauseButton.textContent = '일시정지';
    } else {
      transcriber.pause(); await audio.pause(); setState('paused'); pauseButton.textContent = '다시 듣기';
    }
  };
  endButton.onclick = async () => {
    if (!confirm('미팅을 종료할까요? 종료하면 결과 화면으로 가요.')) return;
    endButton.disabled = true;
    closed = true;
    startButton.hidden = true;
    if (starting) await starting;  // a start under way finishes first; its pieces are closed below
    await release();  // every turn is either sent or reported as a gap
    while (outbox.length || flushing) await flush();  // all of them stored before the end
    await api('POST', `/v1/meetings/${meetingId}/end`).catch(() => {});
    stream.close();
    setState('ended');
    if (onEnded) onEnded(meetingId);
  };
  // The end button's menu: 미팅 취소 ends without a result. Nothing is judged or summed up
  // afterwards, and the meeting with everything heard so far is deleted.
  const showMenu = (open) => { endMenu.hidden = !open; moreButton.setAttribute('aria-expanded', String(open)); };
  moreButton.onclick = (event) => { event.stopPropagation(); showMenu(endMenu.hidden); };
  document.addEventListener('click', (event) => { if (!endGroup.contains(event.target)) showMenu(false); });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape') showMenu(false); });
  cancelButton.onclick = async () => {
    showMenu(false);
    if (!confirm('미팅을 취소할까요? 결과를 만들지 않고 지금까지의 전사와 기록을 모두 지워요. 되돌릴 수 없어요.')) return;
    cancelButton.disabled = true;
    endButton.disabled = true;
    closed = true;
    if (starting) await starting;
    if (transcriber) { await transcriber.abort(); transcriber = null; }  // nothing more is sent
    if (audio) { await audio.close().catch(() => {}); audio = null; }
    outbox.length = 0;
    stream.close();
    await api('DELETE', `/v1/meetings/${meetingId}`).catch(() => {});
    setState('ended');
    location.hash = '#/';
  };
  translateBox.onchange = () => api('POST', `/v1/meetings/${meetingId}/switches`, { translate: translateBox.checked });
  coachingBox.onchange = async () => {
    await api('POST', `/v1/meetings/${meetingId}/switches`, { coaching: coachingBox.checked });
    meeting.coaching = coachingBox.checked;
    root.classList.toggle('lite', !meeting.coaching);
    if (meeting.coaching) card.reveal();
  };

  window.addEventListener('beforeunload', (event) => {
    if (state === 'listening' || state === 'paused') { event.preventDefault(); event.returnValue = ''; }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && state === 'listening') api('POST', `/v1/meetings/${meetingId}/events`, { name: 'page_hidden', value: 1 }).catch(() => {});
  });

  const started = meeting.started * 1000;
  const elapsed = $('#live-elapsed');
  onTick((now) => {
    const seconds = Math.max(0, Math.floor((now - started) / 1000));
    elapsed.textContent = `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
  });

  if (window.screen && window.screen.isExtended) {
    root.prepend(element('p', { class: 'warning' }, '외부 화면이 연결돼 있어요. 큐비 창이 고객 화면에 보이지 않는지 확인하세요.'));
  }
}
