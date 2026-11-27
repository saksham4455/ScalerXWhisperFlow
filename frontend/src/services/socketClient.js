import { NGO_SOCKET_URL } from "../config/api";

const listeners = new Set();
let socket;
let reconnectTimer;
let attempts = 0;
let enabled = false;

function connect() {
  if (!enabled || socket?.readyState === WebSocket.OPEN || socket?.readyState === WebSocket.CONNECTING) return;
  socket = new WebSocket(NGO_SOCKET_URL);
  socket.onopen = () => {
    attempts = 0;
  };
  socket.onmessage = (event) => {
    try {
      const payload = JSON.parse(event.data);
      listeners.forEach((listener) => listener(payload));
    } catch (error) {
      console.error("Could not parse NGO socket event.", error);
    }
  };
  socket.onclose = () => scheduleReconnect();
  socket.onerror = () => socket?.close();
}

function scheduleReconnect() {
  if (!enabled || reconnectTimer) return;
  const delay = Math.min(1000 * 2 ** attempts, 15000);
  attempts += 1;
  reconnectTimer = window.setTimeout(() => {
    reconnectTimer = undefined;
    connect();
  }, delay);
}

export function subscribeToNgoEvents(listener) {
  listeners.add(listener);
  enabled = true;
  connect();
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) {
      enabled = false;
      window.clearTimeout(reconnectTimer);
      reconnectTimer = undefined;
      socket?.close();
      socket = undefined;
    }
  };
}
