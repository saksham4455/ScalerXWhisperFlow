import assert from "node:assert/strict";
import test from "node:test";
import { resolveApiConfig } from "../src/config/api.js";

test("supports deployed API and WebSocket URLs and enforces secure WebSockets", () => {
  assert.deepEqual(
    resolveApiConfig({
      VITE_API_URL: "https://rasoi-api.example.com/",
      VITE_WS_URL: "https://rasoi-api.example.com",
    }),
    {
      apiBaseUrl: "https://rasoi-api.example.com",
      ngoSocketUrl: "wss://rasoi-api.example.com/ws/ngo",
    },
  );
});

test("uses the legacy API setting and derives the WebSocket protocol", () => {
  assert.deepEqual(
    resolveApiConfig({ VITE_API_BASE_URL: "http://localhost:8000" }),
    {
      apiBaseUrl: "http://localhost:8000",
      ngoSocketUrl: "ws://localhost:8000/ws/ngo",
    },
  );
});
