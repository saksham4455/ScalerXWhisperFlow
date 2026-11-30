import assert from "node:assert/strict";
import test from "node:test";
import { createTurnQueue } from "../src/services/turnQueue.js";

test("keeps queued turns in memory and flushes them in order after recovery", async () => {
  const queue = createTurnQueue();
  const sent = [];
  let online = false;
  queue.enqueue({ transcript: "first" });
  queue.enqueue({ transcript: "second" });

  await assert.rejects(
    queue.flush(async () => {
      if (!online) throw new Error("offline");
    }),
    /offline/,
  );
  assert.equal(queue.size, 2);

  online = true;
  await queue.flush(async (turn) => sent.push(turn.transcript));
  assert.deepEqual(sent, ["first", "second"]);
  assert.equal(queue.size, 0);
});

test("clearing the queue discards unsent turns", async () => {
  const queue = createTurnQueue();
  queue.enqueue({ transcript: "discard me" });
  queue.clear();
  let sendCount = 0;

  await queue.flush(async () => {
    sendCount += 1;
  });

  assert.equal(sendCount, 0);
  assert.equal(queue.size, 0);
});

test("clearing during a flush does not discard turns queued for the new session", async () => {
  const queue = createTurnQueue();
  const sent = [];
  let releaseFirst;
  queue.enqueue("old session");
  const flush = queue.flush(async (turn) => {
    if (turn === "old session") {
      await new Promise((resolve) => {
        releaseFirst = resolve;
      });
    }
    sent.push(turn);
  });

  await new Promise((resolve) => setImmediate(resolve));
  queue.clear();
  queue.enqueue("new session");
  releaseFirst();
  await flush;

  assert.deepEqual(sent, ["old session", "new session"]);
  assert.equal(queue.size, 0);
});
