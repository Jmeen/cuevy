// Screen 3, the result (01 2.3): the goal table judged on the whole transcript, what is still
// to ask, keypoints, questions the deck could not answer, the full transcript with search,
// one-click Markdown, and delete. A lite meeting gets its table on request ([결과 만들기]).
// Not minutes: no free summary, no scores, no speaker shares.

import { $, api, clock, element } from './api.js';

const STATUS = { open: '☐ 미확보', partial: '◐ 일부', secured: '☑ 확보' };
const MISSED = { 'dropped:late': '8초 넘김', 'dropped:timeout': '8초 넘김', 'dropped:provider': '연결 문제' };

export async function openResult(meetingId) {
  const root = $('#result');
  root.hidden = false;
  let data = await api('GET', `/v1/meetings/${meetingId}`);
  const started = Date.now();

  async function waitForFinal() {
    // wrapup runs after the end (up to about a minute): the table shows the meeting's own
    // judgement first and is replaced when the final one arrives.
    while (data.meeting.coaching && data.goals.length && !data.goals.some((g) => g.final) && Date.now() - started < 90000) {
      await new Promise((resolve) => setTimeout(resolve, 3000));
      data = await api('GET', `/v1/meetings/${meetingId}`).catch(() => data);
      render();
    }
  }

  const turnText = (seq) => (data.turns.find((t) => t.seq === seq) || {}).text || '';
  const turnTime = (seq) => { const t = data.turns.find((item) => item.seq === seq); return t ? clock(t.t_start) : ''; };

  function missed() {
    return data.cards.filter((card) => card.verdict === 'none' || (card.dropped || '').startsWith('none:') || MISSED[card.dropped])
      .map((card) => ({ seq: card.heard_seq, text: turnText(card.heard_seq), why: MISSED[card.dropped] || '덱에 없음' }))
      .filter((item, index, all) => item.text && all.findIndex((other) => other.seq === item.seq) === index);
  }

  function markdown(withTranscript) {
    const m = data.meeting;
    const cell = (text) => String(text || '').replace(/\|/g, '\\|').replace(/\s+/g, ' ').trim();
    const lines = [`# ${m.customer || m.title || '미팅'} · ${new Date(m.started * 1000).toLocaleString('ko-KR')}`, ''];
    if (data.goals.length) {
      lines.push(`목표 답변 ${data.gauge.secured}/${data.gauge.total} 확보 (${data.gauge.percent}%)`, '',
        '| 항목 | 상태 | 확보한 답 | 근거 |', '| --- | --- | --- | --- |',
        ...data.goals.map((g) => `| ${cell(g.label)} | ${cell(STATUS[g.status])} | ${cell(g.summary)} | ${g.seq ? cell(`${turnTime(g.seq)} “${g.quote}”`) : ''} |`), '');
      const open = data.goals.filter((g) => g.status !== 'secured');
      if (open.length) lines.push('## 다음에 물을 것', ...open.map((g) => `- ${g.label}: ${g.next_question || g.question}`), '');
    }
    if (data.keypoints && data.keypoints.length) {
      lines.push('## 키포인트', ...data.keypoints.map((k) => `- [${k.covered_seq ? 'x' : ' '}] ${k.text}`), '');
    }
    const gaps = missed();
    if (gaps.length) lines.push('## 답 못 찾은 질문', ...gaps.map((g) => `- ${g.text} (${g.why})`), '');
    if (withTranscript) {
      lines.push('## 전사');
      data.turns.forEach((t) => lines.push(`- ${clock(t.t_start)} ${t.text}${t.translation ? ` (${t.translation})` : ''}`));
      data.notes.forEach((n) => lines.push(`- ${clock(n.t)} 메모: ${n.text}`));
    }
    return lines.join('\n');
  }

  function goalTable() {
    if (!data.goals.length) return null;
    const final = data.goals.some((g) => g.final);
    return element('section', { class: 'panel' },
      element('h2', {}, `목표 답변 ${data.gauge.secured}/${data.gauge.total} 확보 · ${data.gauge.percent}%`,
        element('span', { class: 'muted small' }, final ? ' · 전체 전사로 최종 판정' : data.meeting.coaching ? ' · 최종 판정 중…' : '')),
      element('table', { class: 'goal-table' },
        element('thead', {}, element('tr', {}, ['항목', '상태', '확보한 답', '근거'].map((h) => element('th', {}, h)))),
        element('tbody', {}, data.goals.map((g) => element('tr', { class: g.status },
          element('td', {}, g.label), element('td', {}, STATUS[g.status]), element('td', {}, g.summary || ''),
          element('td', { class: 'small' }, g.seq ? element('button', { type: 'button', class: 'link', onclick: () => jump(g.seq) },
            `${turnTime(g.seq)} “${g.quote}”`) : ''))))));
  }

  function liteForm() {
    // A lite meeting tracked nothing: write the goals now and judge them on the transcript.
    const rows = element('ol', { class: 'goal-rows' }, data.goals.map((g) => element('li', { class: 'goal-row' },
      element('input', { name: 'label', value: g.label, 'aria-label': '항목' }),
      element('input', { name: 'question', value: g.question, 'aria-label': '물을 질문' }),
      element('input', { name: 'done', value: g.done_when, 'aria-label': '완료 조건' }))));
    const status = element('p', { class: 'muted small' });
    return element('section', { class: 'panel' },
      element('h2', {}, '결과 만들기'),
      element('p', { class: 'muted small' }, '전사만 한 미팅이에요. 받아야 했던 답을 적으면 전체 전사로 확보 여부를 판정해요.'),
      rows,
      element('button', { type: 'button', onclick: async (event) => {
        event.target.disabled = true; status.textContent = '판정하는 중…';
        const goals = [...rows.children].map((row) => ({ label: row.querySelector('[name=label]').value.trim(),
          question: row.querySelector('[name=question]').value.trim(), done_when: row.querySelector('[name=done]').value.trim() }));
        try { data = await api('POST', `/v1/meetings/${meetingId}/result`, { goals }); render(); }
        catch (error) { status.textContent = error.message; event.target.disabled = false; }
      } }, '결과 만들기'), status);
  }

  async function copy(text) {
    // The clipboard API needs permission some browsers refuse; then the older copy command;
    // and if that fails too, the text is shown selected for the person to copy.
    try { await navigator.clipboard.writeText(text); return true; } catch { /* next way */ }
    const box = element('textarea', { class: 'copy-box', readonly: true, 'aria-label': '마크다운' });
    box.value = text;
    root.querySelector('.result-actions').after(box);
    box.select();
    let done = false;
    try { done = document.execCommand('copy'); } catch { done = false; }
    if (done) box.remove();
    return done;
  }

  function jump(seq) {
    const line = root.querySelector(`[data-seq="${seq}"]`);
    if (line) { line.scrollIntoView({ block: 'center', behavior: 'smooth' }); line.classList.add('jumped'); setTimeout(() => line.classList.remove('jumped'), 2500); }
  }

  function transcript() {
    const search = element('input', { type: 'search', placeholder: '전사 검색', 'aria-label': '전사 검색' });
    const items = [...data.turns.map((t) => ({ t: t.t_start, seq: t.seq, text: t.text, translation: t.translation })),
      ...data.notes.map((n) => ({ t: n.t, text: `메모: ${n.text}`, note: true }))].sort((a, b) => a.t - b.t);
    const list = element('ol', { class: 'captions-list result-transcript' }, items.map((item) => element('li',
      { class: `caption${item.note ? ' note' : ''}`, 'data-seq': item.seq ?? '' },
      element('time', {}, clock(item.t)),
      element('div', {}, element('p', { class: 'original' }, item.text),
        item.translation ? element('p', { class: 'translation' }, item.translation) : null))));
    search.addEventListener('input', () => {
      const word = search.value.trim().toLowerCase();
      [...list.children].forEach((li) => { li.hidden = Boolean(word) && !li.textContent.toLowerCase().includes(word); });
    });
    return element('section', { class: 'panel' }, element('h2', {}, `전체 전사 · ${data.turns.length}문장`), search, list);
  }

  function render() {
    const m = data.meeting;
    const minutes = m.ended ? Math.round((m.ended - m.started) / 60) : null;
    const withTranscript = element('input', { type: 'checkbox' });
    const copied = element('span', { class: 'muted small', role: 'status' });
    const open = data.goals.filter((g) => g.status !== 'secured');
    const gaps = missed();
    const lite = !m.coaching && !data.goals.some((g) => g.final);
    $('#result-title').textContent = `${m.customer || m.title || '미팅'} · ${new Date(m.started * 1000).toLocaleDateString('ko-KR')}${minutes !== null ? ` · ${minutes}분` : ''}`;
    $('#result-body').replaceChildren(...[
      element('div', { class: 'result-actions' },
        element('button', { type: 'button', onclick: async () => {
          copied.textContent = await copy(markdown(withTranscript.checked)) ? '복사했어요' : '아래 글을 선택해 복사하세요';
        } }, '마크다운 복사'),
        element('label', { class: 'check' }, withTranscript, '전사 포함'), copied,
        element('button', { type: 'button', class: 'danger', onclick: async () => {
          if (!confirm('이 미팅의 전사와 결과를 모두 지울까요? 되돌릴 수 없어요.')) return;
          await api('DELETE', `/v1/meetings/${meetingId}`); location.hash = '#/';
        } }, '미팅 삭제')),
      lite ? liteForm() : goalTable(),
      !lite && open.length ? element('section', { class: 'panel' }, element('h2', {}, '다음에 물을 것'),
        element('ul', {}, open.map((g) => element('li', {}, element('strong', {}, `${g.label} `), g.next_question || g.question)))) : null,
      data.keypoints && data.keypoints.length ? element('section', { class: 'panel' }, element('h2', {}, '키포인트'),
        element('div', { class: 'chips' }, data.keypoints.map((k) => element('span', { class: `chip${k.covered_seq ? ' covered' : ''}` },
          `${k.covered_seq ? '☑' : '☐'} ${k.text}`)))) : null,
      gaps.length ? element('section', { class: 'panel' }, element('h2', {}, '답 못 찾은 질문 ', element('span', { class: 'muted small' }, '덱 보강 목록')),
        element('ul', {}, gaps.map((g) => element('li', {}, g.text, element('span', { class: 'badge muted' }, g.why))))) : null,
      transcript(),
    ].filter(Boolean));
  }

  render();
  waitForFinal();
}
