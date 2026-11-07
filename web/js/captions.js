// Live captions with translations under the original, a quick note box, and "find an answer
// for this sentence" on tap (01 기능 2, F10). No speaker names: one microphone hears everyone.

import { $, api, clock, element } from './api.js';

export class Captions {
  constructor(root, meetingId) {
    this.root = root;
    this.meetingId = meetingId;
    this.list = element('ol', { class: 'captions-list', 'aria-live': 'polite' });
    this.interimLine = element('p', { class: 'caption interim', hidden: true });
    this.lines = new Map();
    const input = element('input', { type: 'text', placeholder: '빠른 메모 (Enter)', maxlength: '2000', 'aria-label': '빠른 메모' });
    input.addEventListener('keydown', async (event) => {
      if (event.key !== 'Enter' || !input.value.trim()) return;
      const text = input.value.trim();
      input.value = '';
      this.note(Date.now() / 1000, text);
      try { await api('POST', `/v1/meetings/${this.meetingId}/notes`, { t: Date.now() / 1000, text }); } catch { input.value = text; }
    });
    root.replaceChildren(element('h2', {}, '자막'), this.list, this.interimLine, element('div', { class: 'memo' }, input));
  }

  stickToBottom(update) {
    const atBottom = this.list.scrollHeight - this.list.scrollTop - this.list.clientHeight < 40;
    update();
    if (atBottom) this.list.scrollTop = this.list.scrollHeight;
  }

  turn(turn) {
    if (this.lines.has(turn.seq)) return;
    const translation = element('p', { class: 'translation', hidden: !turn.translation }, turn.translation || '');
    const line = element('li', { class: 'caption', 'data-seq': turn.seq },
      element('time', {}, clock(turn.t_start)),
      element('div', {},
        element('p', { class: 'original' }, turn.text),
        translation),
      element('button', { type: 'button', class: 'ask', title: '이 문장에 대한 답 찾기', 'aria-label': '이 문장에 대한 답 찾기',
        onclick: () => api('POST', `/v1/meetings/${this.meetingId}/ask`, { seq: turn.seq }).catch(() => {}) }, '답 찾기'));
    this.lines.set(turn.seq, { line, translation });
    this.stickToBottom(() => {
      const after = [...this.list.children].find((item) => Number(item.dataset.seq) > turn.seq);
      this.list.insertBefore(line, after || null);
      this.interimLine.hidden = true;
    });
  }

  jump(seq) {
    // From the board: the turn a goal's answer came from, shown and marked for a moment.
    const found = this.lines.get(seq);
    if (!found) return;
    found.line.scrollIntoView({ block: 'center', behavior: 'smooth' });
    found.line.classList.add('jumped');
    setTimeout(() => found.line.classList.remove('jumped'), 2500);
  }

  text(seq) {
    const found = this.lines.get(seq);
    return found ? found.line.querySelector('.original').textContent : '';
  }

  translation({ seq, text }) {
    const found = this.lines.get(seq);
    if (!found) return;
    this.stickToBottom(() => { found.translation.textContent = text; found.translation.hidden = false; });
  }

  interim(text) {
    this.stickToBottom(() => { this.interimLine.textContent = text; this.interimLine.hidden = !text; });
  }

  note(t, text) {
    this.stickToBottom(() => this.list.append(element('li', { class: 'caption note' },
      element('time', {}, clock(t)), element('p', {}, `메모: ${text}`))));
  }

  gap(message) {
    this.stickToBottom(() => this.list.append(element('li', { class: 'caption gap' }, element('p', {}, message))));
  }
}

export function mountCaptions(selector, meetingId) { return new Captions($(selector), meetingId); }
