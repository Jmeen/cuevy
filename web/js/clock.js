// A Worker clock: page timers slow down when the tab is hidden (02 3.1, 2차 3.5 실험);
// a Worker's interval kept time in that test. Every deadline in the page checks this tick.

const source = 'setInterval(() => postMessage(Date.now()), 100);';
let worker = null;
const listeners = new Set();

export function onTick(listener) {
  if (!worker) {
    worker = new Worker(URL.createObjectURL(new Blob([source], { type: 'text/javascript' })));
    worker.onmessage = (event) => listeners.forEach((fn) => fn(event.data));
  }
  listeners.add(listener);
  return () => listeners.delete(listener);
}
