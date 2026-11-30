const FRAME_INTERVAL_MS = 50;
const PAUSE_LIMIT_MS = 600;
const DEFAULT_NOISE_FLOOR = 0.015;

let activeCapture;
let dadiAudioElement;

export function registerDadiAudioElement(element) {
  dadiAudioElement = element;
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
      speakingPaceWpm: 0,
      stressScore: 0,
    };
  }

  const activeFrames = frameLoudness
    .map((value, index) => (value >= DEFAULT_NOISE_FLOOR ? index : -1))
    .filter((index) => index >= 0);

  if (!activeFrames.length) {
    return { rmsJitter: 0, pauseRatio: 0, speakingPaceWpm: 0, stressScore: 0 };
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
  const maxPauseFrames = Math.floor(PAUSE_LIMIT_MS / FRAME_INTERVAL_MS);
  let internalPauseFrames = 0;
  let index = firstActive + 1;
  while (index < lastActive) {
    if (frameLoudness[index] >= DEFAULT_NOISE_FLOOR) {
      index += 1;
      continue;
    }
    const pauseStart = index;
    while (index <= lastActive && frameLoudness[index] < DEFAULT_NOISE_FLOOR) {
      index += 1;
    }
    const pauseLength = index - pauseStart;
    if (pauseLength <= maxPauseFrames && index <= lastActive) {
      internalPauseFrames += pauseLength;
    }
  }

  const pauseRatio = internalPauseFrames / spanFrames;
  const speakingDuration = durationSeconds * spanFrames / frameLoudness.length;
  const speakingPaceWpm = Number.isInteger(wordCount) && wordCount > 0
    ? wordCount / speakingDuration * 60
    : 0;
  const jitterScore = Math.min(100, rmsJitter * 500);
  const pauseScore = Math.min(100, pauseRatio * 250);
  const paceScore = speakingPaceWpm
    ? Math.min(100, Math.abs(speakingPaceWpm - 125) * 0.45)
    : 0;
  const stressScore = Math.round(speakingPaceWpm
    ? jitterScore * 0.4 + pauseScore * 0.3 + paceScore * 0.3
    : (jitterScore * 0.4 + pauseScore * 0.3) / 0.7);

  return { rmsJitter, pauseRatio, speakingPaceWpm, stressScore };
}

export function getStressScore(frameLoudness, durationSeconds = 1, wordCount = null) {
  return calculateStressMetrics(frameLoudness, durationSeconds, wordCount).stressScore;
}

export async function startMicCapture({
  onSpeech,
  noiseFloor = DEFAULT_NOISE_FLOOR,
  silenceMs = 1200,
  maxDurationMs = 30000,
} = {}) {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("Microphone access is not available in this browser.");
  }
  if (typeof MediaRecorder === "undefined") {
    throw new Error("Audio recording is not supported in this browser.");
  }

  await stopMicCapture();
  stopDadiAudio();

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
    const samples = new Float32Array(analyser.fftSize);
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
      analyser.getFloatTimeDomainData(samples);
      let energy = 0;
      for (const sample of samples) energy += sample * sample;
      const loudness = Math.sqrt(energy / samples.length);
      frameLoudness.push(loudness);

      const now = performance.now();
      if (loudness >= noiseFloor) {
        if (!speechDetected) {
          speechDetected = true;
          stopDadiAudio();
          onSpeech?.();
        }
        silenceStartedAt = null;
      } else if (speechDetected) {
        silenceStartedAt ??= now;
        if (now - silenceStartedAt >= silenceMs) controller.stop();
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
