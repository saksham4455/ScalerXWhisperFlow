import assert from "node:assert/strict";
import test from "node:test";
import { subscribeToNgoEvents } from "../src/services/socketClient.js";

test("a stale WebSocket error does not close the replacement connection", async () => {
  const originalWebSocket = globalThis.WebSocket;
  const originalWindow = globalThis.window;
  const connections = [];
  let nextTimer = 0;

  class MockWebSocket {
    static CONNECTING = 0;
    static OPEN = 1;
    static CLOSED = 3;

    constructor(url) {
      this.url = url;
      this.readyState = MockWebSocket.CONNECTING;
      connections.push(this);
    }

    close() {
      this.readyState = MockWebSocket.CLOSED;
      this.onclose?.();
    }
  }

  globalThis.WebSocket = MockWebSocket;
  globalThis.window = {
    setTimeout() {
      return ++nextTimer;
    },
    clearTimeout() {},
  };

  try {
    const firstUnsubscribe = subscribeToNgoEvents(() => {});
    await new Promise((resolve) => queueMicrotask(resolve));
    const firstConnection = connections[0];
    firstUnsubscribe();

    const statuses = [];
    const secondUnsubscribe = subscribeToNgoEvents(() => {}, (status) => statuses.push(status));
    await new Promise((resolve) => queueMicrotask(resolve));
    const secondConnection = connections[1];
    firstConnection.onerror();

    assert.equal(secondConnection.readyState, MockWebSocket.CONNECTING);
    secondConnection.readyState = MockWebSocket.OPEN;
    secondConnection.onopen();
    assert.equal(statuses.at(-1), "connected");
    secondUnsubscribe();
  } finally {
    globalThis.WebSocket = originalWebSocket;
    if (originalWindow === undefined) delete globalThis.window;
    else globalThis.window = originalWindow;
  }
});
