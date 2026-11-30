import assert from "node:assert/strict";
import test from "node:test";
import {
  addNgoEvent,
  removeNgoSessionEvents,
} from "../src/services/ngoEventHistory.js";

test("keeps every turn from a session in newest-first order", () => {
  const firstTurn = { session_id: "session-a", timestamp: "1", state: "CHECK_IN" };
  const secondTurn = { session_id: "session-a", timestamp: "2", state: "CONFIRMED" };

  assert.deepEqual(addNgoEvent([firstTurn], secondTurn), [secondTurn, firstTurn]);
});

test("wiping a session removes all of that session's event history", () => {
  const events = [
    { session_id: "session-a", timestamp: "2" },
    { session_id: "session-b", timestamp: "1" },
    { session_id: "session-a", timestamp: "1" },
  ];

  assert.deepEqual(removeNgoSessionEvents(events, "session-a"), [events[1]]);
});
