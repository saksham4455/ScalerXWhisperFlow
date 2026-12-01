import assert from "node:assert/strict";
import test from "node:test";
import {
  calculateStressMetrics,
  composeSpokenResponse,
  detectSilence,
  getStressScore,
  registerDadiAudioElement,
  startMicCapture,
} from "../src/services/audioEngine.js";

test("composes the reply and every recipe step for speech", () => {
  assert.equal(
    composeSpokenResponse("Warm the pan.", ["Add spices.", "Simmer gently."]),
    "Warm the pan. Step 1: Add spices. Step 2: Simmer gently.",
  );
});

test("detects empty and quiet samples as silence", () => {
  assert.equal(detectSilence([]), true);
  assert.equal(detectSilence([0.001, -0.001]), true);
});

test("does not mark louder samples as silence", () => {
  assert.equal(detectSilence([0.1, -0.1]), false);
});

test("returns a bounded stress score and handles empty frames", () => {
  assert.equal(getStressScore([]), 0);
  assert.ok(getStressScore([0.1, 0.1, 0.1]) >= 0);
  assert.ok(getStressScore([0.1, 0.9, 0.1]) > getStressScore([0.1, 0.1, 0.1]));
});

test("measures internal pauses and computes speaking pace from word count", () => {
  const frames = [0, 0.1, 0.12, 0.001, 0.001, 0.001, 0.11, 0, 0];
  const metrics = calculateStressMetrics(frames, 0.45, 4);
  assert.ok(metrics.pauseRatio > 0);
  assert.ok(metrics.wordsPerSec > 0);
  assert.ok(metrics.speakingPaceWpm > 0);
  assert.ok(metrics.stressScore >= 0 && metrics.stressScore <= 100);
});

test("does not count the trailing VAD silence as a speech pause", () => {
  const metrics = calculateStressMetrics([0, 0.1, 0.12, 0.1, 0, 0, 0], 0.35, 3);
  assert.equal(metrics.pauseRatio, 0);
});

test("records WebM and stops 1.3 seconds after speech ends without resetting paused audio", async () => {
  const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  const originalWindow = globalThis.window;
  const originalRecorder = globalThis.MediaRecorder;
  const originalPerformance = globalThis.performance;
  const intervals = new Map();
  let intervalId = 0;
  let now = 0;
  let hasSpeech = true;
  let tracksStopped = false;
  const audio = {
    pauseCount: 0,
    currentTime: 9,
    pause() {
      this.pauseCount += 1;
    },
  };

  class FakeRecorder {
    static isTypeSupported(type) {
      return type === "audio/webm;codecs=opus";
    }

    constructor(_stream, options) {
      this.state = "inactive";
      this.mimeType = options?.mimeType || "audio/webm";
    }

    start(timeslice) {
      this.timeslice = timeslice;
      this.state = "recording";
    }

    stop() {
      this.state = "inactive";
      this.ondataavailable({ data: new Blob(["recorded"], { type: this.mimeType }) });
      this.onstop();
    }
  }

  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: {
      mediaDevices: {
        async getUserMedia() {
          return {
            getTracks: () => [{ stop: () => { tracksStopped = true; } }],
          };
        },
      },
    },
  });
  globalThis.MediaRecorder = FakeRecorder;
  globalThis.performance = { now: () => now };
  globalThis.window = {
    AudioContext: class {
      state = "running";
      createMediaStreamSource() {
        return { connect() {} };
      }
      createAnalyser() {
        return {
          fftSize: 8,
          getByteTimeDomainData(samples) {
            samples.fill(hasSpeech ? 141 : 128);
          },
        };
      }
      async close() {
        this.state = "closed";
      }
    },
    setInterval(callback, delay) {
      intervals.set(++intervalId, { callback, delay });
      return intervalId;
    },
    clearInterval(id) {
      intervals.delete(id);
    },
  };
  registerDadiAudioElement(audio);

  try {
    const capture = await startMicCapture();
    assert.equal(capture.recorder.timeslice, 250);
    assert.equal([...intervals.values()][0].delay, 50);
    const tick = [...intervals.values()][0].callback;
    now += 50;
    tick();
    hasSpeech = false;
    for (let frame = 0; frame < 27; frame += 1) {
      now += 50;
      tick();
    }
    const recording = await capture.finished;
    assert.equal(recording.speechDetected, true);
    assert.ok(recording.blob.size > 0);
    assert.equal(audio.pauseCount, 1);
    assert.equal(audio.currentTime, 9);
    assert.equal(tracksStopped, true);
  } finally {
    registerDadiAudioElement(null);
    if (originalNavigator) {
      Object.defineProperty(globalThis, "navigator", originalNavigator);
    } else {
      delete globalThis.navigator;
    }
    if (originalWindow === undefined) delete globalThis.window;
    else globalThis.window = originalWindow;
    if (originalRecorder === undefined) delete globalThis.MediaRecorder;
    else globalThis.MediaRecorder = originalRecorder;
    globalThis.performance = originalPerformance;
  }
});
