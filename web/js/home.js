// Screen 1 for S1: decks and a new meeting. Calendar, the deck brief and goal answers come in
// S3 (01 2.1).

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

  const form = $('#meeting-form');
  const language = form.elements.language;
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
        coaching: !form.elements.lite.checked,
        deck_ids: decks,
        notice_ok: form.elements.notice.checked,
      });
      onStart(id, form.elements.replay && form.elements.replay.files[0]);
    } catch (error) { message.textContent = error.message; }
  };

  if (new URLSearchParams(location.search).has('replay')) $('#replay-field').hidden = false;
  await refresh();
}
