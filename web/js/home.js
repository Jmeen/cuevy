// Screen 1: decks and a new meeting with its goal answers (질문 + 완료 조건, 01 F4), started
// from the default five. Calendar and the deck brief's suggestions come in S3 (01 2.1).

import { $, api, element } from './api.js';

export async function openHome({ onStart }) {
  const root = $('#home');
  root.hidden = false;
  const deckList = $('#deck-list');
  const message = $('#home-message');

  async function refresh() {
    const decks = await api('GET', '/v1/decks');
    deckList.replaceChildren(...(decks.length ? decks.map((deck) => element('li', {},
      element('label', {}, element('input', { type: 'checkbox', value: deck.id, name: 'deck' }),
        ` ${deck.name} · ${deck.page_count}쪽`),
      deck.warning ? element('p', { class: 'warning small' }, deck.warning) : null,
      element('button', { type: 'button', class: 'link', onclick: async () => {
        if (!confirm(`${deck.name}을(를) 지울까요?`)) return;
        await api('DELETE', `/v1/decks/${deck.id}`); refresh();
      } }, '삭제'))) : [element('li', { class: 'muted' }, '아직 올린 덱이 없어요. 덱이 없으면 전사만 해요.')]));
  }

  $('#deck-file').onchange = async (event) => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    message.textContent = `${file.name} 읽는 중…`;
    try {
      await api('PUT', `/v1/decks?name=${encodeURIComponent(file.name)}`, file);
      message.textContent = '';
      refresh();
    } catch (error) { message.textContent = error.message; }
  };

  const rows = $('#goal-rows');
  const MAX_GOALS = 7;
  function goalRow(goal = {}) {
    const row = element('li', { class: 'goal-row' },
      element('input', { name: 'goal-label', maxlength: '40', placeholder: '항목 (예: 예산)', value: goal.label || '', 'aria-label': '항목' }),
      element('input', { name: 'goal-question', maxlength: '120', placeholder: '물을 질문', value: goal.question || '', 'aria-label': '물을 질문' }),
      element('input', { name: 'goal-done', maxlength: '120', placeholder: '무엇을 들으면 확보인가', value: goal.done_when || '', 'aria-label': '완료 조건' }),
      element('button', { type: 'button', class: 'link', 'aria-label': '항목 빼기', onclick: () => { row.remove(); syncAdd(); } }, '빼기'));
    return row;
  }
  const syncAdd = () => { $('#goal-add').hidden = rows.children.length >= MAX_GOALS; };
  $('#goal-add').onclick = () => { rows.append(goalRow()); syncAdd(); };
  const defaults = await api('GET', '/v1/goals/default').catch(() => []);
  rows.replaceChildren(...defaults.map((goal) => goalRow(goal)));
  syncAdd();
  const goals = () => [...rows.children].map((row) => ({
    label: row.querySelector('[name=goal-label]').value.trim(),
    question: row.querySelector('[name=goal-question]').value.trim(),
    done_when: row.querySelector('[name=goal-done]').value.trim(),
  })).filter((goal) => goal.label || goal.question);

  const form = $('#meeting-form');
  const language = form.elements.language;
  const lite = form.elements.lite;
  lite.onchange = () => { $('#goal-editor').hidden = lite.checked; };  // nothing is tracked in a lite meeting
  const syncTranslate = () => { form.elements.translate.closest('label').hidden = language.value === 'ko'; };
  language.onchange = syncTranslate;
  syncTranslate();

  form.onsubmit = async (event) => {
    event.preventDefault();
    const decks = [...document.querySelectorAll('input[name=deck]:checked')].map((box) => box.value);
    try {
      const { id } = await api('POST', '/v1/meetings', {
        customer: form.elements.customer.value.trim(),
        language: language.value,
        translate: form.elements.translate.checked,
        coaching: !lite.checked,
        goals: goals(),
        planned_minutes: Math.min(480, Math.max(5, Number(form.elements.minutes.value) || 60)),
        deck_ids: decks,
        notice_ok: form.elements.notice.checked,
      });
      onStart(id, form.elements.replay && form.elements.replay.files[0]);
    } catch (error) { message.textContent = error.message; }
  };

  if (new URLSearchParams(location.search).has('replay')) $('#replay-field').hidden = false;
  await refresh();
}
