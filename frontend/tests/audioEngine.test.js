import assert from "node:assert/strict";
import test from "node:test";
import { detectSilence, getStressScore } from "../src/services/audioEngine.js";

test("detects empty and quiet samples as silence", () => {
  assert.equal(detectSilence([]), true);
  assert.equal(detectSilence([0.001, -0.001]), true);
});

test("does not mark louder samples as silence", () => {
  assert.equal(detectSilence([0.1, -0.1]), false);
});

test("returns a bounded stress score and handles empty samples", () => {
  assert.equal(getStressScore([]), 0);
  assert.equal(getStressScore([0.1, -0.1]), 25);
  assert.equal(getStressScore([1, -1]), 100);
});
