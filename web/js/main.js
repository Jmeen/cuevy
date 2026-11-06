// Sign-in check and the three-screen route (#/ home, #/live/<id>). No sidebar.

import { $, api } from './api.js';
import { openHome } from './home.js';
import { openLive } from './live.js';

let replayFile = null;

function hideAll() { ['#login', '#home', '#live'].forEach((id) => { $(id).hidden = true; }); }

async function route() {
  hideAll();
  const match = location.hash.match(/^#\/live\/([a-z0-9]+)$/);
  if (match) {
    await openLive(match[1], { replayFile, onEnded: () => { location.hash = '#/'; } });
    replayFile = null;
    return;
  }
  await openHome({ onStart: (id, file) => { replayFile = file || null; location.hash = `#/live/${id}`; } });
}

async function boot() {
  try {
    await api('GET', '/v1/me');
  } catch (error) {
    if (error.status !== 401) throw error;
    hideAll();
    $('#login').hidden = false;
    $('#login-form').onsubmit = async (event) => {
      event.preventDefault();
      try {
        await api('POST', '/v1/login', { token: event.target.elements.token.value.trim() });
        location.reload();
      } catch (failure) { $('#login-message').textContent = failure.message; }
    };
    return;
  }
  // Into a meeting without a reload (a replay file lives only in memory); back home with one,
  // so the live screen's microphone, stream and timers are surely gone.
  window.addEventListener('hashchange', () => (location.hash.startsWith('#/live/') ? route() : location.reload()));
  await route();
}

boot().catch((error) => { document.body.prepend(document.createTextNode(`오류: ${error.message}`)); });
