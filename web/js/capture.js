// Audio in: the room microphone (getUserMedia); for a video call, the microphone mixed with
// the computer's sound from a screen share (the other side's voices); or, for tests, a WAV
// file played through the same graph. Nothing else in the page knows where audio comes from (02 3.3): a native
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

// A video call (Zoom, Meet, Teams): the seller's microphone plus the sound the computer plays,
// taken from a screen share with "share system audio" on. Only the sound is used; the picture
// is never read or sent. One mono stream, as in a room: no speaker names either way.
export const canShareSound = () => Boolean(navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia);

export async function openCall(onChunk) {
  const display = await navigator.mediaDevices.getDisplayMedia({
    video: true,  // browsers share sound only with a picture
    audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    systemAudio: 'include', windowAudio: 'system', selfBrowserSurface: 'exclude', monitorTypeSurfaces: 'include',
  }).catch((error) => {
    if (error.name === 'NotAllowedError') throw new Error('화면 공유를 취소했어요. 듣기 시작을 다시 누르세요.');
    throw error;
  });
  const shared = display.getAudioTracks()[0];
  if (!shared) {
    display.getTracks().forEach((t) => t.stop());
    throw new Error('컴퓨터 소리가 공유되지 않았어요. "전체 화면"을 고르고 "시스템 오디오도 공유"를 켠 뒤 다시 들어 주세요.');
  }
  let mic = null;
  const context = new AudioContext();
  let node;
  try {
    mic = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: false, noiseSuppression: true, autoGainControl: true },
    });
    ({ node } = await graph(context, (ctx) => {
      const mix = ctx.createGain();
      mix.channelCount = 1; mix.channelCountMode = 'explicit'; mix.channelInterpretation = 'speakers';
      ctx.createMediaStreamSource(mic).connect(mix);
      ctx.createMediaStreamSource(new MediaStream([shared])).connect(mix);
      return mix;
    }, onChunk));
  } catch (error) {  // give back the share and the microphone before failing
    display.getTracks().forEach((t) => t.stop());
    if (mic) mic.getTracks().forEach((t) => t.stop());
    await context.close().catch(() => {});
    throw error;
  }
  await keepScreenOn();
  return {
    kind: 'call',
    label: '마이크 + 컴퓨터 소리',
    // "공유 중지" in the browser bar, or the microphone going away, stops listening.
    onEnded(callback) { shared.addEventListener('ended', callback); mic.getAudioTracks()[0]?.addEventListener('ended', callback); },
    async pause() { await context.suspend(); },
    async resume() { await context.resume(); },
    async close() {
      node.port.onmessage = null;
      display.getTracks().forEach((t) => t.stop());
      mic.getTracks().forEach((t) => t.stop());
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

export async function openAudio(onChunk, file = null, source = 'mic') {
  if (window.cuevyNative && window.cuevyNative.audio) return window.cuevyNative.audio(onChunk);
  if (file) return openFile(file, onChunk);
  if (source === 'call') return openCall(onChunk);
  return openMicrophone(onChunk);
}
