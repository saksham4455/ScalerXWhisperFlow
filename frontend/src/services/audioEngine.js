let currentStream;
let audioContext;

export async function startMicCapture() {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("Microphone access is not available in this browser.");
  }
  currentStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  audioContext = new window.AudioContext();
  const source = audioContext.createMediaStreamSource(currentStream);
  const analyser = audioContext.createAnalyser();
  source.connect(analyser);
  return { stream: currentStream, analyser };
}

export async function stopMicCapture() {
  currentStream?.getTracks().forEach((track) => track.stop());
  currentStream = undefined;
  if (audioContext && audioContext.state !== "closed") {
    await audioContext.close();
  }
  audioContext = undefined;
}

export function detectSilence(samples, threshold = 0.015) {
  if (!samples?.length) return true;
  let energy = 0;
  for (const sample of samples) energy += sample * sample;
  return Math.sqrt(energy / samples.length) < threshold;
}

export function getStressScore(samples) {
  if (!samples?.length) return 0;
  // TODO [TEAMMATE: AUDIO] Replace this placeholder with Web Audio AnalyserNode features.
  let energy = 0;
  for (const sample of samples) energy += sample * sample;
  return Math.min(100, Math.round(Math.sqrt(energy / samples.length) * 250));
}
