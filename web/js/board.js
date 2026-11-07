// The goal-answer board on the right of screen 2 (01 기능 3): the gauge (secured / all), each
// goal with its state and one-line summary, "질문함" once the seller asked it, and the goal the
// suggested question is for. Correcting is a side path: tapping the mark moves the state on
// (the person's word is kept from then on); tapping the summary shows the turn it came from.
// Under the goals, the deck's keypoints: covered once the talk touched them, whoever spoke.

import { api, element } from './api.js';

const MARK = { open: '☐', partial: '◐', secured: '☑' };
const NAME = { open: '미확보', partial: '일부 확보', secured: '확보' };
const NEXT = { open: 'partial', partial: 'secured', secured: 'open' };

export class BoardView {
  constructor(root, meetingId, { onJump = () => {} } = {}) {
    this.root = root;
    this.meetingId = meetingId;
    this.onJump = onJump;
    this.goals = [];
    this.keypoints = [];
    this.gauge = { secured: 0, total: 0, percent: 0 };
    this.suggested = null;
  }

  update({ goals, gauge, keypoints }) {
    this.goals = goals || [];
    if (keypoints) this.keypoints = keypoints;
    this.gauge = gauge || this.gauge;
    this.render();
  }

  suggest(suggestion) {
    this.suggested = suggestion && suggestion.goal ? suggestion.goal : null;
    this.render();
  }

  async cycle(goal) {
    const status = NEXT[goal.status];
    goal.status = status;   // shown at once; the server's board event follows
    goal.user_edited = true;
    this.render();
    await api('POST', `/v1/meetings/${this.meetingId}/goals/${goal.id}`, { status }).catch(() => {});
  }

  render() {
    const { secured, total, percent } = this.gauge;
    const partial = this.goals.filter((goal) => goal.status === 'partial').length;
    const partialWidth = total ? Math.round((100 * partial) / total) : 0;
    const final = this.goals.some((goal) => goal.final);
    // Phone and iPad portrait show only this strip; a tap opens the whole board under it.
    const strip = element('button', { type: 'button', class: 'goal-strip', 'aria-expanded': String(this.root.classList.contains('open')),
      onclick: () => { this.root.classList.toggle('open'); this.render(); } },
      element('strong', {}, `${percent}% · ${secured}/${total}`),
      this.goals.map((goal) => element('span', { class: `chip ${goal.status}` }, `${MARK[goal.status]} ${goal.label}`)));
    this.root.replaceChildren(strip, element('div', { class: 'board-full' }, ...[
      element('h2', {}, '목표 답변', final ? element('span', { class: 'muted small' }, ' · 최종') : null),
      element('div', { class: 'gauge', role: 'img', 'aria-label': `${total}개 중 ${secured}개 확보, ${percent}%` },
        element('div', { class: 'gauge-fill', style: `width:${percent}%` }),
        element('div', { class: 'gauge-partial', style: `width:${partialWidth}%` })),
      element('p', { class: 'gauge-text' }, element('strong', {}, `${percent}%`), ` ${secured}/${total} 확보`,
        partial ? element('span', { class: 'muted' }, ` · 일부 ${partial}`) : null),
      element('ul', { class: 'goals' }, this.goals.map((goal) => this.item(goal))),
      this.keypoints.length ? element('div', { class: 'keypoints' },
        element('h3', {}, '키포인트 전달 ', element('span', { class: 'muted small' }, '(대화에서 다뤄짐)')),
        element('div', { class: 'chips' }, this.keypoints.map((point) => element('button', {
          type: 'button', class: `chip${point.covered_seq ? ' covered' : ''}`, title: point.quote ? `“${point.quote}”` : point.page,
          onclick: () => point.covered_seq && this.onJump(point.covered_seq),
        }, `${point.covered_seq ? '☑' : '☐'} ${point.text}`)))) : null,
    ].filter(Boolean)));
  }

  item(goal) {
    const suggested = goal.id === this.suggested && goal.status !== 'secured';
    return element('li', { class: `goal ${goal.status}${suggested ? ' suggested' : ''}` },
      element('button', { type: 'button', class: 'mark', title: `${NAME[goal.status]} · 눌러서 바꾸기`,
        'aria-label': `${goal.label} ${NAME[goal.status]}, 눌러서 바꾸기`, onclick: () => this.cycle(goal) }, MARK[goal.status]),
      element('div', { class: 'goal-body' },
        element('p', { class: 'goal-label' }, goal.label,
          goal.asked_seq ? element('span', { class: 'badge' }, '질문함') : null,
          goal.user_edited ? element('span', { class: 'badge muted' }, '직접 고침') : null,
          suggested ? element('span', { class: 'hint' }, ' ← 지금 물어보기 좋음') : null),
        goal.summary
          ? element('button', { type: 'button', class: 'summary link', title: goal.quote ? `“${goal.quote}”` : '',
            onclick: () => goal.seq && this.onJump(goal.seq) }, `“${goal.summary}”`)
          : null,
        goal.next_question ? element('p', { class: 'muted small' }, `다음에 물을 것: ${goal.next_question}`) : null));
  }
}
