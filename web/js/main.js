// Sign-in and the three screens (#/ home, #/live/<id>, #/result/<id>). No sidebar: settings
// are a dialog behind the menu at the top right.

import { $, api } from './api.js';
import { openHome } from './home.js';
import { openLive } from './live.js';
import { applyTheme, mountMenu } from './menu.js';
import { openResult } from './result.js';

let replayFile = null;
const SCREENS = ['#login', '#home', '#live', '#result'];

function hideAll() { SCREENS.forEach((id) => { $(id).hidden = true; }); }

async function route() {
  hideAll();
  const live = location.hash.match(/^#\/live\/([a-z0-9]+)$/);
  if (live) {
    await openLive(live[1], { replayFile, onEnded: (id) => { location.hash = `#/result/${id}`; } });
    replayFile = null;
    return;
  }
  const result = location.hash.match(/^#\/result\/([a-z0-9]+)$/);
  if (result) {
    mountMenu($('#result .topbar'));
    await openResult(result[1]);
    return;
  }
  mountMenu($('#home .topbar'));
  await openHome({ onStart: (id, file) => { replayFile = file || null; location.hash = `#/live/${id}`; } });
}

async function showLogin() {
  hideAll();
  $('#login').hidden = false;
  const options = await api('GET', '/v1/auth/options').catch(() => ({ google: false, dev: false }));
  $('#login-google').hidden = !options.google;
  $('#login-form').hidden = !options.dev;
  const outcome = new URLSearchParams(location.search).get('login');
  if (outcome === 'refused') $('#login-message').textContent = '아직 초대받지 않은 계정이에요. 운영자에게 초대를 요청해 주세요.';
  if (outcome === 'denied') $('#login-message').textContent = '로그인을 마치지 못했어요. 다시 시도해 주세요.';
  if (!options.google && !options.dev) $('#login-message').textContent = '이 서버에는 로그인 방법이 설정되지 않았어요.';
  $('#login-form').onsubmit = async (event) => {
    event.preventDefault();
    try {
      await api('POST', '/v1/login', { token: event.target.elements.token.value.trim() });
      location.reload();
    } catch (failure) { $('#login-message').textContent = failure.message; }
  };
}

async function boot() {
  try {
    applyTheme((await api('GET', '/v1/me')).theme);
  } catch (error) {
    if (error.status !== 401) throw error;
    await showLogin();
    return;
  }
  // Into a meeting without a reload (a replay file lives only in memory); anywhere else with
  // one, so the live screen's microphone, stream and timers are surely gone.
  window.addEventListener('hashchange', () => (location.hash.startsWith('#/live/') ? route() : location.reload()));
  await route();
}

boot().catch((error) => { document.body.prepend(document.createTextNode(`오류: ${error.message}`)); });
