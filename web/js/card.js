// The big card (01 2.2 큰 카드 표시 규칙, F10): one card at a time, answers first. A card being
// read stays 20 s, counted from when its answer appeared; questions that come meanwhile wait
// as chips, opened only by a tap. A card the server drops (8 s passed) leaves the screen.
// What actually reaches the screen is reported back (signal S: the seller reading it aloud).
// "찾는 중" shows when the live caption looks like a question. No sound, no blinking.
// With no answer to show (none, or its 20 s are over), the card holds the suggested next
// question (01 기능 4). A new suggestion waits while someone is talking (a live caption in
// the last 3 s), so the card does not change under a customer's answer.

import { element } from './api.js';
import { onTick } from './clock.js';

const HOLD_MS = 20000;
const SEARCHING_MS = 3000;
const RESTORE_MS = 20000;
const TALKING_MS = 3000;
const QUESTION = /(\?|나요|까요|가요|죠|는요|은요|습니까|인가요|되나요|있나요|어때요|얼마|언제|어떻게|무엇|뭐|몇|궁금|\bhow\b|\bwhat\b|\bdo you\b|\bcan\b|ですか|ますか)/i;

export class CardView {
  constructor(root, { onShown = () => {}, visible = () => true } = {}) {
    this.root = root;
    this.visible = visible;   // false while coaching is off and the card area is hidden
    this.report = (texts) => { if (this.visible() && texts.length) onShown(texts); };
    this.cards = new Map();   // id → {id, heard, lines, page, quote, follow, status, readingSince}
    this.current = null;
    this.chips = [];
    this.searchingUntil = 0;
    this.suggestion = null;   // {goal, label, question, emphasis}
    this.waiting = undefined; // a suggestion (or null to clear) held while someone talks
    this.heardAt = 0;
    this.reportedQuestion = '';
    this.mode = '';
    onTick((now) => this.tick(now));
    this.render();
  }

  interim(text) {
    this.heardAt = Date.now();
    if (QUESTION.test(text) && !this.busy()) { this.searchingUntil = Date.now() + SEARCHING_MS; this.render(); }
  }

  suggest(data) {
    const next = data && data.question ? data : null;
    if (Date.now() - this.heardAt < TALKING_MS) { this.waiting = next; return; }
    this.waiting = undefined;
    this.suggestion = next;
    this.render();
  }

  showsSuggestion() {
    return Boolean(this.suggestion) && (!this.current || !this.busy());
  }

  busy() {
    // A "덱에 없음" card holds nothing: a question the deck can answer takes its place at once
    // (11-06 실측: a customer's remark became a none card and held two real answers back).
    const card = this.current;
    if (!card || card.status === 'none') return false;
    if (!card.readingSince) return card.status === 'streaming';  // waiting for its first line
    return Date.now() - card.readingSince < HOLD_MS;
  }

  start(data) {
    if (this.cards.has(data.id)) return;
    const card = { id: data.id, heard: data.heard, lines: [], page: null, quote: '', follow: '', status: 'streaming' };
    this.cards.set(card.id, card);
    this.searchingUntil = 0;
    if (this.busy()) this.chips.push(card.id);
    else this.current = card;
    this.render();
  }

  line(data) {
    // Returns false for a card it does not know (its start was missed): the page resyncs.
    const card = this.cards.get(data.id);
    if (!card) return false;
    if (card.status !== 'streaming') return true;  // already complete from a snapshot
    if (data.kind === 'answer' && card.lines.includes(data.text)) return true;
    if (data.kind === 'page') card.page = data;
    else if (data.kind === 'quote') card.quote = data.text;
    else if (data.kind === 'follow') card.follow = data.text;
    else card.lines.push(data.text);
    if (card === this.current) {
      // The 20 s start when an answer is on a screen someone can see.
      if (data.kind === 'answer' && !card.readingSince && this.visible()) card.readingSince = Date.now();
      if (data.kind === 'answer' || data.kind === 'follow') this.report([data.text]);
      this.render();
    }
    return true;
  }

  end(data) {
    const card = this.cards.get(data.id);
    if (!card) return false;
    card.status = data.status;
    if (data.status === 'none') {
      card.lines = [data.none_line]; card.page = null; card.quote = '';
      if (card === this.current && !card.readingSince) card.readingSince = Date.now();
    }
    if (data.status === 'dropped') {
      this.chips = this.chips.filter((id) => id !== card.id);
      if (card === this.current) this.current = null;   // 8 s passed: not shown any more
      this.cards.delete(card.id);
    }
    this.render();
    return true;
  }

  open(id) {
    const card = this.cards.get(id);
    this.chips = this.chips.filter((other) => other !== id);
    if (!card) return;
    this.current = card;
    card.readingSince = card.lines.length ? Date.now() : null;
    this.report([...card.lines, card.follow].filter(Boolean));
    this.render();
  }

  reveal() {
    // The card area came back (coaching on again): what is on it now counts as shown.
    if (this.showsSuggestion()) { this.reportedQuestion = ''; this.render(); return; }
    const card = this.current;
    if (!card) return;
    if (card.lines.length) card.readingSince = Date.now();  // its 20 s start now, not while hidden
    this.report([...card.lines, card.follow].filter(Boolean));
  }

  restore(cards, heardText = () => '') {
    // After a reconnect or a resync: bring the screen in line with the stored cards. A card
    // whose end was missed is finished or removed; a recent card never seen is placed by the
    // same rules as a live one (a chip while another card is being read).
    for (const stored of cards) {
      const status = stored.dropped ? stored.dropped.split(':')[0] : 'done';
      const known = this.cards.get(stored.id);
      if (known) {
        if (known.status !== 'streaming') continue;
        if (status === 'dropped') { this.end({ id: stored.id, status: 'dropped' }); continue; }
        known.lines = stored.lines.slice();
        known.follow = stored.follow || '';
        known.page = stored.pages[0] ? { text: stored.pages[0].label, deck: stored.pages[0].deck, no: stored.pages[0].no } : null;
        known.quote = stored.pages[0] ? stored.pages[0].quote || '' : '';
        known.status = status;
        if (known === this.current) {
          if (!known.readingSince) known.readingSince = Date.now();
          this.report([...known.lines, known.follow].filter(Boolean));
        }
        continue;
      }
      if (status === 'dropped' || Date.now() / 1000 - stored.created > RESTORE_MS / 1000) continue;
      const source = stored.pages[0];
      const card = { id: stored.id, heard: heardText(stored.heard_seq), lines: stored.lines.slice(),
        follow: stored.follow || '', status,
        page: source ? { text: source.label, deck: source.deck, no: source.no } : null,
        quote: source ? source.quote || '' : '' };
      this.cards.set(card.id, card);
      if (this.busy()) { this.chips.push(card.id); continue; }
      this.current = card;
      card.readingSince = Date.now();
      this.report([...card.lines, card.follow].filter(Boolean));
    }
    this.render();
  }

  tick(now) {
    if (this.searchingUntil && now > this.searchingUntil) { this.searchingUntil = 0; this.render(); }
    if (this.waiting !== undefined && now - this.heardAt >= TALKING_MS) this.suggest(this.waiting);
    if ((this.showsSuggestion() ? 'suggest' : 'card') !== this.mode) this.render();  // an answer's 20 s ended
  }

  renderSuggestion(root) {
    const { label, question, emphasis } = this.suggestion;
    root.classList.toggle('emphasis', Boolean(emphasis));
    root.append(
      element('p', { class: 'card-kind' }, emphasis ? `곧 끝나요 · 아직 못 받은 답: ${label}` : `지금 물어보기 좋은 질문 · ${label}`),
      element('div', { class: 'card-answer' }, element('p', {}, question)));
    if (this.reportedQuestion !== question) { this.reportedQuestion = question; this.report([question]); }
  }

  render() {
    const root = this.root;
    root.replaceChildren();
    const card = this.current;
    this.mode = this.showsSuggestion() ? 'suggest' : 'card';
    root.classList.toggle('suggest', this.mode === 'suggest');
    root.classList.remove('emphasis');
    if (this.mode === 'suggest') {
      this.renderSuggestion(root);
    } else if (!card) {
      root.append(element('p', { class: 'card-empty' },
        this.searchingUntil ? '찾는 중…' : '고객 질문이 들리면 덱에서 답을 찾아 여기에 띄워요.'));
    } else {
      const source = card.page ? element('p', { class: 'card-source' },
        card.page.deck
          ? element('a', { class: 'chip', href: `/v1/decks/${card.page.deck}/file#page=${card.page.no}`, target: '_blank', rel: 'noopener' }, `근거 ${card.page.text}`)
          : element('span', { class: 'chip' }, `근거 ${card.page.text}`),
        card.quote ? element('span', { class: 'quote' }, ` “${card.quote}”`) : null) : null;
      root.append(...[  // append() would print a missing part as "null"
        card.heard ? element('p', { class: 'card-kind' }, '들은 질문') : null,
        card.heard ? element('p', { class: 'card-heard' }, `“${card.heard}”`) : null,
        element('div', { class: 'card-answer' }, card.lines.length
          ? card.lines.map((line) => element('p', {}, line))
          : element('p', { class: 'muted' }, '답을 찾는 중…')),
        source,
        card.follow ? element('p', { class: 'card-follow' }, element('strong', {}, '이어서 '), card.follow) : null,
      ].filter(Boolean));
      if (this.searchingUntil) root.append(element('p', { class: 'muted small' }, '다음 질문 찾는 중…'));
    }
    if (this.chips.length) {
      const bar = element('div', { class: 'chips' });
      this.chips.forEach((id) => {
        const chip = this.cards.get(id);
        bar.append(element('button', { class: 'chip', type: 'button', onclick: () => this.open(id) }, `질문 1개 더: ${chip.heard.slice(0, 24)}`));
      });
      root.append(bar);
    }
  }
}
