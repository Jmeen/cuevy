// The one settings place (01 2장: 사이드바 없음, 오른쪽 위 메뉴의 대화상자): account, this
// month's use, how long meetings are kept, the calendar, sign out and delete the account.

import { $, api, element } from './api.js';

const THEMES = [['', '자동 (시스템을 따르고 미팅 화면은 어둡게)'], ['light', '밝게'], ['dark', '어둡게']];
const KEEP = [['', '직접 지울 때까지'], ['30', '30일 뒤 자동 삭제'], ['90', '90일 뒤 자동 삭제'], ['365', '365일 뒤 자동 삭제']];

// The account's screen theme on <html>; none means the default described in app.css.
export function applyTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
}

// One tap: the opposite of what this screen shows now, kept for every screen from then on.
export function themeButton() {
  return element('button', { type: 'button', class: 'link theme-button', title: '밝게 / 어둡게', 'aria-label': '화면 밝게 또는 어둡게',
    onclick: () => {
      const theme = getComputedStyle(document.documentElement).colorScheme === 'dark' ? 'light' : 'dark';
      applyTheme(theme);
      api('POST', '/v1/settings', { theme }).catch(() => {});
    } }, '◐');
}

export function mountMenu(topbar) {
  if (topbar.querySelector('.menu-button')) return;
  const dialog = $('#settings');
  topbar.append(themeButton(), element('button', { type: 'button', class: 'menu-button link', 'aria-haspopup': 'dialog',
    onclick: () => openSettings(dialog) }, '설정'));
}

async function openSettings(dialog) {
  const me = await api('GET', '/v1/me');
  const keep = element('select', { 'aria-label': '보관 기간' },
    KEEP.map(([value, label]) => element('option', { value, selected: String(me.retention_days ?? '') === value }, label)));
  const saved = element('span', { class: 'muted small', role: 'status' });
  const theme = element('select', { 'aria-label': '화면' },
    THEMES.map(([value, label]) => element('option', { value, selected: (me.theme || '') === value }, label)));
  theme.onchange = async () => {
    applyTheme(theme.value);
    await api('POST', '/v1/settings', { theme: theme.value });
    saved.textContent = '저장했어요';
  };
  keep.onchange = async () => {
    await api('POST', '/v1/settings', { retention_days: keep.value ? Number(keep.value) : null });
    saved.textContent = '저장했어요';
  };
  dialog.replaceChildren(...[  // replaceChildren() would print a missing part as "null"
    element('h2', {}, '설정'),
    element('p', {}, me.email || me.account),
    element('p', { class: 'muted small' }, `이번 달 사용 ${me.minutes_used}분 / ${me.minutes_limit}분`),
    element('label', {}, '화면', theme),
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
