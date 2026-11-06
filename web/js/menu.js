// The one settings place (01 2장: 사이드바 없음, 오른쪽 위 메뉴의 대화상자): account, this
// month's use, how long meetings are kept, the calendar, sign out and delete the account.

import { $, api, element } from './api.js';

const KEEP = [['', '직접 지울 때까지'], ['30', '30일 뒤 자동 삭제'], ['90', '90일 뒤 자동 삭제'], ['365', '365일 뒤 자동 삭제']];

export function mountMenu(topbar) {
  if (topbar.querySelector('.menu-button')) return;
  const dialog = $('#settings');
  topbar.append(element('button', { type: 'button', class: 'menu-button link', 'aria-haspopup': 'dialog',
    onclick: () => openSettings(dialog) }, '설정'));
}

async function openSettings(dialog) {
  const me = await api('GET', '/v1/me');
  const keep = element('select', { 'aria-label': '보관 기간' },
    KEEP.map(([value, label]) => element('option', { value, selected: String(me.retention_days ?? '') === value }, label)));
  const saved = element('span', { class: 'muted small', role: 'status' });
  keep.onchange = async () => {
    await api('POST', '/v1/settings', { retention_days: keep.value ? Number(keep.value) : null });
    saved.textContent = '저장했어요';
  };
  dialog.replaceChildren(...[  // replaceChildren() would print a missing part as "null"
    element('h2', {}, '설정'),
    element('p', {}, me.email || me.account),
    element('p', { class: 'muted small' }, `이번 달 사용 ${me.minutes_used}분 / ${me.minutes_limit}분`),
    element('label', {}, '전사와 결과 보관', keep), saved,
    element('p', { class: 'muted small' }, '지운 미팅은 백업에 최대 7일 남았다가 사라져요.'),
    me.calendar ? element('p', { class: 'small' }, '캘린더 연결은 홈의 "다가오는 미팅"에서 하고 끊어요.') : null,
    element('div', { class: 'dialog-actions' },
      element('button', { type: 'button', class: 'link', onclick: async () => { await api('POST', '/v1/logout'); location.href = '/'; } }, '로그아웃'),
      element('button', { type: 'button', class: 'danger', onclick: async () => {
        const typed = prompt('계정과 모든 미팅·덱을 지워요. 되돌릴 수 없어요. 계속하려면 "삭제"라고 입력하세요.');
        if (typed !== '삭제') return;
        await api('DELETE', '/v1/account'); location.href = '/';
      } }, '계정 삭제'),
      element('button', { type: 'button', onclick: () => dialog.close() }, '닫기')),
  ].filter(Boolean));
  dialog.showModal();
}
