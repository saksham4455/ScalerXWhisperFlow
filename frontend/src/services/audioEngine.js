const FRAME_INTERVAL_MS = 50;
const PAUSE_MIN_MS = 150;
const PAUSE_MAX_MS = 450;
const DEFAULT_NOISE_FLOOR = 0.035;
const SILENCE_THRESHOLD = 0.02;

let activeCapture;
let dadiAudioElement;

export function registerDadiAudioElement(element) {
  dadiAudioElement = element;
}

export function composeSpokenResponse(replyText, recipeSteps = []) {
  const steps = recipeSteps.map((step, index) => `Step ${index + 1}: ${step}`);
  return [replyText, ...steps].filter(Boolean).join(" ");
}

export function stopDadiAudio() {
  if (dadiAudioElement) {
    dadiAudioElement.pause();
    dadiAudioElement.currentTime = 0;
  }
  if (typeof window !== "undefined" && window.speechSynthesis) {
    window.speechSynthesis.cancel();
  }
}

export function pauseDadiAudio() {
  if (dadiAudioElement) dadiAudioElement.pause();
  if (typeof window !== "undefined" && window.speechSynthesis) {
    window.speechSynthesis.cancel();
  }
}

export function detectSilence(samples, threshold = DEFAULT_NOISE_FLOOR) {
  if (!samples?.length) return true;
  let energy = 0;
  for (const sample of samples) energy += sample * sample;
  return Math.sqrt(energy / samples.length) < threshold;
}

export function calculateStressMetrics(
  frameLoudness,
  durationSeconds,
  wordCount = null,
) {
  if (!frameLoudness?.length || durationSeconds <= 0) {
    return {
      rmsJitter: 0,
      pauseRatio: 0,
      wordsPerSec: 0,
      speakingPaceWpm: 0,
      stressScore: 0,
    };
  }

  const activeFrames = frameLoudness
    .map((value, index) => (value >= DEFAULT_NOISE_FLOOR ? index : -1))
    .filter((index) => index >= 0);

  if (!activeFrames.length) {
    return {
      rmsJitter: 0,
      pauseRatio: 0,
      wordsPerSec: 0,
      speakingPaceWpm: 0,
      stressScore: 0,
    };
  }

  const activeLoudness = activeFrames.map((frame) => frameLoudness[frame]);
  const average = activeLoudness.reduce((sum, value) => sum + value, 0) / activeLoudness.length;
  const variance = activeLoudness.reduce(
    (sum, value) => sum + (value - average) ** 2,
    0,
  ) / activeLoudness.length;
  const rmsJitter = Math.sqrt(variance);
  const firstActive = activeFrames[0];
  const lastActive = activeFrames[activeFrames.length - 1];
  const spanFrames = lastActive - firstActive + 1;
  const minPauseFrames = Math.ceil(PAUSE_MIN_MS / FRAME_INTERVAL_MS);
  const maxPauseFrames = Math.floor(PAUSE_MAX_MS / FRAME_INTERVAL_MS);
  let internalPauseFrames = 0;
  let index = firstActive + 1;
  while (index < lastActive) {
    if (frameLoudness[index] >= SILENCE_THRESHOLD) {
      index += 1;
      continue;
    }
    const pauseStart = index;
    while (index <= lastActive && frameLoudness[index] < SILENCE_THRESHOLD) {
      index += 1;
    }
    const pauseLength = index - pauseStart;
    if (
      pauseLength >= minPauseFrames
      && pauseLength <= maxPauseFrames
      && index <= lastActive
    ) {
      internalPauseFrames += pauseLength;
    }
  }

  const pauseRatio = internalPauseFrames / spanFrames;
  const speakingDuration = durationSeconds * spanFrames / frameLoudness.length;
  const wordsPerSec = Number.isInteger(wordCount) && wordCount > 0
    ? wordCount / speakingDuration
    : 0;
  const speakingPaceWpm = wordsPerSec * 60;
  const jitterScore = Math.min(100, rmsJitter * 500);
  const pauseScore = Math.min(100, pauseRatio * 250);
  const paceScore = wordsPerSec
    ? Math.min(100, Math.abs(wordsPerSec - 2.4) * 30)
    : 0;
  const stressScore = wordsPerSec
    ? jitterScore * 0.4 + pauseScore * 0.3 + paceScore * 0.3
    : (jitterScore * 0.4 + pauseScore * 0.3) / 0.7;

  return {
    rmsJitter,
    pauseRatio,
    wordsPerSec,
    speakingPaceWpm,
    stressScore: Math.round(stressScore),
  };
}

export function getStressScore(frameLoudness, durationSeconds = 1, wordCount = null) {
  return calculateStressMetrics(frameLoudness, durationSeconds, wordCount).stressScore;
}

export async function startMicCapture({
  onSpeech,
  noiseFloor = DEFAULT_NOISE_FLOOR,
  silenceMs = 1300,
  maxDurationMs = 30000,
} = {}) {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("Microphone access is not available in this browser.");
  }
  if (typeof MediaRecorder === "undefined") {
    throw new Error("Audio recording is not supported in this browser.");
  }

  await stopMicCapture();
  pauseDadiAudio();

  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  let audioContext;
  try {
    audioContext = new window.AudioContext();
    if (audioContext.state === "suspended") await audioContext.resume();
    const source = audioContext.createMediaStreamSource(stream);
    const analyser = audioContext.createAnalyser();
    analyser.fftSize = 2048;
    source.connect(analyser);

    const preferredType = "audio/webm;codecs=opus";
    const mimeType = MediaRecorder.isTypeSupported(preferredType) ? preferredType : "";
    const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    const chunks = [];
    const frameLoudness = [];
    const samples = new Uint8Array(analyser.fftSize);
    const startedAt = performance.now();
    let speechDetected = false;
    let silenceStartedAt = null;
    let stopped = false;
    let intervalId;
    let resolveFinished;
    let rejectFinished;

    const finished = new Promise((resolve, reject) => {
      resolveFinished = resolve;
      rejectFinished = reject;
    });

    const controller = {
      stream,
      analyser,
      recorder,
      finished,
      stop() {
        if (stopped) return finished;
        stopped = true;
        window.clearInterval(intervalId);
        if (recorder.state === "recording") recorder.stop();
        return finished;
      },
    };

    recorder.ondataavailable = (event) => {
      if (event.data.size) chunks.push(event.data);
    };
    recorder.onerror = (event) => {
      controller.stop();
      rejectFinished(event.error || new Error("Microphone recording failed."));
    };
    recorder.onstop = async () => {
      window.clearInterval(intervalId);
      stream.getTracks().forEach((track) => track.stop());
      if (activeCapture === controller) activeCapture = undefined;
      try {
        if (audioContext.state !== "closed") await audioContext.close();
        const durationSeconds = (performance.now() - startedAt) / 1000;
        const metrics = calculateStressMetrics(frameLoudness, durationSeconds);
        resolveFinished({
          blob: new Blob(chunks, { type: recorder.mimeType || "audio/webm" }),
          durationSeconds,
          frameLoudness,
          speechDetected,
          metrics,
        });
      } catch (error) {
        rejectFinished(error);
      }
    };

    recorder.start(250);
    activeCapture = controller;
    intervalId = window.setInterval(() => {
      analyser.getByteTimeDomainData(samples);
      let energy = 0;
      for (const sample of samples) {
        const normalized = (sample - 128) / 128;
        energy += normalized * normalized;
      }
      const loudness = Math.sqrt(energy / samples.length);
      frameLoudness.push(loudness);

      const now = performance.now();
      if (loudness >= noiseFloor) {
        if (!speechDetected) {
          speechDetected = true;
          onSpeech?.();
        }
        silenceStartedAt = null;
      } else if (speechDetected && loudness < SILENCE_THRESHOLD) {
        silenceStartedAt ??= now;
        if (now - silenceStartedAt >= silenceMs) controller.stop();
      } else if (speechDetected) {
        silenceStartedAt = null;
      }

      if (now - startedAt >= maxDurationMs) controller.stop();
    }, FRAME_INTERVAL_MS);

    return controller;
  } catch (error) {
    stream.getTracks().forEach((track) => track.stop());
    if (audioContext && audioContext.state !== "closed") await audioContext.close();
    throw error;
  }
}

export async function stopMicCapture() {
  if (activeCapture) {
    await activeCapture.stop();
  }
}
