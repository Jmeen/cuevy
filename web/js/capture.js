// Audio in: the room microphone (getUserMedia) or, for tests, a WAV file played through the
// same graph. Nothing else in the page knows where audio comes from (02 3.3): a native
// wrapper later supplies window.cuevyNative.audio() and nothing downstream changes.

let wakeLock = null;

async function keepScreenOn() {
  try {
    if ('wakeLock' in navigator) wakeLock = await navigator.wakeLock.request('screen');
  } catch { /* not allowed here: the page still works, the screen may dim */ }
}

async function graph(context, connectSource, onChunk) {
  await context.audioWorklet.addModule('/js/worklet.js');
  const node = new AudioWorkletNode(context, 'cuevy-capture', { numberOfInputs: 1, numberOfOutputs: 1 });
  node.port.onmessage = (event) => onChunk(event.data);
  const silent = context.createGain();
  silent.gain.value = 0;
  node.connect(silent).connect(context.destination);  // keeps the graph pulled
  const source = connectSource(context);
  source.connect(node);
  return { node, source };
}

export async function openMicrophone(onChunk) {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: false, noiseSuppression: true, autoGainControl: true },
  });
  const context = new AudioContext();
  let node;
  try {
    ({ node } = await graph(context, (ctx) => ctx.createMediaStreamSource(stream), onChunk));
  } catch (error) {  // the microphone was granted: give it back before failing
    stream.getTracks().forEach((t) => t.stop());
    await context.close().catch(() => {});
    throw error;
  }
  await keepScreenOn();
  const track = stream.getAudioTracks()[0];
  return {
    kind: 'mic',
    label: track ? track.label : '',
    onEnded(callback) { if (track) track.addEventListener('ended', callback); },
    async pause() { await context.suspend(); },
    async resume() { await context.resume(); },
    async close() {
      node.port.onmessage = null;
      stream.getTracks().forEach((t) => t.stop());
      await context.close();
      if (wakeLock) { wakeLock.release().catch(() => {}); wakeLock = null; }
    },
  };
}

export async function openFile(file, onChunk, { audible = true } = {}) {
  const context = new AudioContext();
  let player;
  try {
    const buffer = await context.decodeAudioData(await file.arrayBuffer());
    await graph(context, (ctx) => {
      player = ctx.createBufferSource();
      player.buffer = buffer;
      if (audible) player.connect(ctx.destination);
      return player;
    }, onChunk);
  } catch (error) {
    await context.close().catch(() => {});
    throw error;
  }
  player.start();
  return {
    kind: 'file',
    label: file.name,
    onEnded(callback) { player.addEventListener('ended', callback); },
    async pause() { await context.suspend(); },
    async resume() { await context.resume(); },
    async close() { try { player.stop(); } catch { /* already ended */ } await context.close(); },
  };
}

export async function openAudio(onChunk, file = null) {
  if (window.cuevyNative && window.cuevyNative.audio) return window.cuevyNative.audio(onChunk);
  if (file) return openFile(file, onChunk);
  return openMicrophone(onChunk);
}
