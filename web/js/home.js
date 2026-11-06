// Screen 1, home and warm-up (01 2.1): the calendar's coming meetings, decks with their brief
// (keypoints with the page they come from, questions customers are likely to ask), and a new
// meeting whose goal items start from what the last meeting with this customer left open,
// the brief's suggestions and the default set. Picking an event fills the customer and time.

import { $, api, element } from './api.js';

const MAX_GOALS = 7;
const SOURCE = { carry: '지난 미팅에서 못 받음', brief: '덱 브리프 제안', default: '' };
const PAGES = { text: '본문', ai: 'AI가 읽음', unread: '읽지 못함', empty: '빈 쪽', thin: '읽는 중' };

export async function openHome({ onStart }) {
  const root = $('#home');
  root.hidden = false;
  const message = $('#home-message');
  const form = $('#meeting-form');
  const rows = $('#goal-rows');
  let eventId = '';
  let goalsEdited = false;

  // Calendar ------------------------------------------------------------------------------------
  async function showCalendar() {
    const box = $('#calendar');
    const state = await api('GET', '/v1/calendar').catch(() => ({ configured: false }));
    const outcome = new URLSearchParams(location.search).get('calendar');
    const note = outcome === 'denied' || outcome === 'failed' ? element('p', { class: 'warning small' }, '캘린더를 연결하지 못했어요.') : null;
    if (!state.configured) {
      box.replaceChildren(element('p', { class: 'muted small' }, '이 서버에는 캘린더 연결이 설정되지 않았어요. 아래에서 바로 새 미팅을 만들 수 있어요.'));
      return;
    }
    if (!state.connected) {
      box.replaceChildren(...[note, element('p', { class: 'muted small' }, 'Google 캘린더를 읽기 전용으로 연결하면 다가오는 미팅을 골라 바로 준비할 수 있어요.'),
        element('a', { class: 'button', href: '/v1/calendar/connect' }, 'Google 캘린더 연결')].filter(Boolean));
      return;
    }
    const events = state.events || [];
    box.replaceChildren(...[note,
      events.length ? element('ul', { class: 'events' }, events.map((item) => element('li', {},
        element('button', { type: 'button', class: `event${item.id === eventId ? ' picked' : ''}`, onclick: () => pick(item) },
          element('span', { class: 'event-time' }, when(item.start)),
          element('span', {}, item.title),
          item.attendees.length ? element('span', { class: 'muted small' }, item.attendees.slice(0, 3).join(', ')) : null))))
        : element('p', { class: 'muted small' }, state.error || '오늘부터 7일 안에 잡힌 미팅이 없어요.'),
      element('button', { type: 'button', class: 'link', onclick: async () => {
        if (!confirm('캘린더 연결을 끊을까요?')) return;
        await api('POST', '/v1/calendar/disconnect'); showCalendar();
      } }, '연결 끊기')].filter(Boolean));
  }

  function when(seconds) {
    const date = new Date(seconds * 1000);
    const today = new Date().toDateString() === date.toDateString();
    return today ? `오늘 ${date.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false })}`
      : date.toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', weekday: 'short', hour: '2-digit', minute: '2-digit', hour12: false });
  }

  function pick(item) {
    eventId = item.id;
    form.elements.customer.value = item.customer || item.title;
    form.elements.minutes.value = item.minutes;
    showCalendar();
    suggest();
  }

  // Decks and their brief --------------------------------------------------------------------
  const chosen = () => [...document.querySelectorAll('input[name=deck]:checked')].map((box) => box.value);
  let polling = null;
  let reading = new Set();

  async function showDecks() {
    const before = new Set(chosen());
    const decks = await api('GET', '/v1/decks');
    // A chosen deck whose brief just arrived brings its goal suggestions.
    const finished = decks.some((deck) => reading.has(deck.id) && deck.status !== 'reading' && before.has(deck.id));
    reading = new Set(decks.filter((deck) => deck.status === 'reading').map((deck) => deck.id));
    $('#deck-list').replaceChildren(...(decks.length ? decks.map((deck) => deckItem(deck, before.has(deck.id)))
      : [element('li', { class: 'muted' }, '아직 올린 덱이 없어요. 덱이 없으면 덱 답변 없이 미팅해요.')]));
    clearTimeout(polling);
    if (reading.size) polling = setTimeout(showDecks, 3000);
    if (finished) suggest();
  }

  function deckItem(deck, checked) {
    const reading = deck.status === 'reading';
    const counts = Object.entries(deck.pages || {}).map(([status, n]) => `${PAGES[status] || status} ${n}`).join(' · ');
    const brief = deck.brief || {};
    return element('li', {},
      element('label', { class: 'check' }, element('input', { type: 'checkbox', value: deck.id, name: 'deck', checked, onchange: suggest }),
        ` ${deck.name} · ${deck.page_count}쪽`, reading ? element('span', { class: 'muted small' }, ' 읽는 중…') : null),
      counts ? element('p', { class: 'muted small' }, counts) : null,
      deck.warning && !reading ? element('p', { class: 'warning small' }, deck.warning) : null,
      deck.error ? element('p', { class: 'warning small' }, deck.error) : null,
      brief.keypoints && brief.keypoints.length ? element('details', { class: 'brief' },
        element('summary', {}, `브리프 · 키포인트 ${brief.keypoints.length} · 예상 질문 ${(brief.questions || []).length}`),
        element('h3', {}, '꼭 전달할 것'),
        element('ul', {}, brief.keypoints.map((item) => element('li', {}, item.text,
          item.page ? element('a', { class: 'chip', href: `/v1/decks/${deck.id}/file#page=${item.page}`, target: '_blank', rel: 'noopener' }, `p.${item.page}`) : null,
          item.verified ? element('span', { class: 'badge', title: item.quote }, '근거 확인') : element('span', { class: 'badge muted' }, '근거 미확인')))),
        element('h3', {}, '고객이 물을 법한 질문'),
        element('ul', {}, (brief.questions || []).map((item) => element('li', {}, item.question,
          item.page ? element('span', { class: 'chip' }, `p.${item.page}`) : element('span', { class: 'badge muted' }, '덱에 없음'))))) : null,
      element('button', { type: 'button', class: 'link', onclick: async () => {
        if (!confirm(`${deck.name}을(를) 지울까요?`)) return;
        await api('DELETE', `/v1/decks/${deck.id}`); showDecks();
      } }, '삭제'));
  }

  $('#deck-file').onchange = async (event) => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    message.textContent = `${file.name} 올리는 중…`;
    try {
      const { id } = await api('PUT', `/v1/decks?name=${encodeURIComponent(file.name)}`, file);
      message.textContent = '';
      await showDecks();
      const box = document.querySelector(`input[name=deck][value="${id}"]`);
      if (box) { box.checked = true; suggest(); }
    } catch (error) { message.textContent = error.message; }
  };

  // Goal items -----------------------------------------------------------------------------
  function goalRow(goal = {}) {
    const row = element('li', { class: 'goal-row' },
      element('input', { name: 'goal-label', maxlength: '40', placeholder: '항목 (예: 예산)', value: goal.label || '', 'aria-label': '항목' }),
      element('input', { name: 'goal-question', maxlength: '120', placeholder: '물을 질문', value: goal.question || '', 'aria-label': '물을 질문' }),
      element('input', { name: 'goal-done', maxlength: '120', placeholder: '무엇을 들으면 확보인가', value: goal.done_when || '', 'aria-label': '완료 조건' }),
      element('button', { type: 'button', class: 'link', 'aria-label': '항목 빼기', onclick: () => { goalsEdited = true; row.remove(); syncAdd(); } }, '빼기'),
      SOURCE[goal.source] ? element('span', { class: 'badge muted goal-source' }, SOURCE[goal.source]) : null);
    row.addEventListener('input', () => { goalsEdited = true; });
    return row;
  }
  const syncAdd = () => { $('#goal-add').hidden = rows.children.length >= MAX_GOALS; };
  $('#goal-add').onclick = () => { goalsEdited = true; rows.append(goalRow()); syncAdd(); };

  async function suggest() {
    // Until the person edits the list, it follows the customer and the decks chosen.
    if (goalsEdited) return;
    const query = new URLSearchParams({ customer: form.elements.customer.value.trim(), decks: chosen().join(',') });
    const goals = await api('GET', `/v1/goals/suggested?${query}`).catch(() => []);
    if (goalsEdited) return;
    rows.replaceChildren(...goals.map((goal) => goalRow(goal)));
    syncAdd();
  }
  form.elements.customer.addEventListener('change', suggest);

  const goals = () => [...rows.children].map((row) => ({
    label: row.querySelector('[name=goal-label]').value.trim(),
    question: row.querySelector('[name=goal-question]').value.trim(),
    done_when: row.querySelector('[name=goal-done]').value.trim(),
  })).filter((goal) => goal.label || goal.question);

  // Start ----------------------------------------------------------------------------------
  const language = form.elements.language;
  const lite = form.elements.lite;
  lite.onchange = () => { $('#goal-editor').hidden = lite.checked; };  // nothing is tracked in a lite meeting
  const syncTranslate = () => { form.elements.translate.closest('label').hidden = language.value === 'ko'; };
  language.onchange = syncTranslate;
  syncTranslate();

  form.onsubmit = async (event) => {
    event.preventDefault();
    try {
      const { id } = await api('POST', '/v1/meetings', {
        customer: form.elements.customer.value.trim(),
        language: language.value,
        translate: form.elements.translate.checked,
        coaching: !lite.checked,
        goals: goals(),
        planned_minutes: Math.min(480, Math.max(5, Number(form.elements.minutes.value) || 60)),
        deck_ids: chosen(),
        calendar_event_id: eventId,
        notice_ok: form.elements.notice.checked,
      });
      onStart(id, form.elements.replay && form.elements.replay.files[0]);
    } catch (error) { message.textContent = error.message; }
  };

  if (new URLSearchParams(location.search).has('replay')) $('#replay-field').hidden = false;
  await Promise.all([showCalendar(), showDecks()]);
  await suggest();
}
