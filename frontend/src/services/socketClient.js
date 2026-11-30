import { NGO_SOCKET_URL } from "../config/api.js";

const listeners = new Set();
const connectionListeners = new Set();
let socket;
let reconnectTimer;
let attempts = 0;
let enabled = false;
let connectionStatus = "disconnected";

function updateConnectionStatus(status) {
  connectionStatus = status;
  connectionListeners.forEach((listener) => listener(status));
}

function connect() {
  if (!enabled || socket?.readyState === WebSocket.OPEN || socket?.readyState === WebSocket.CONNECTING) return;
  updateConnectionStatus(attempts ? "reconnecting" : "connecting");
  const connection = new WebSocket(NGO_SOCKET_URL);
  socket = connection;
  connection.onopen = () => {
    if (socket !== connection) {
      connection.close();
      return;
    }
    attempts = 0;
    updateConnectionStatus("connected");
  };
  connection.onmessage = (event) => {
    if (socket !== connection) return;
    try {
      const payload = JSON.parse(event.data);
      listeners.forEach((listener) => listener(payload));
    } catch (error) {
      console.error("Could not parse NGO socket event.", error);
    }
  };
  connection.onclose = () => {
    if (socket !== connection) return;
    socket = undefined;
    if (enabled) {
      updateConnectionStatus("reconnecting");
      scheduleReconnect();
    } else {
      updateConnectionStatus("disconnected");
    }
  };
  connection.onerror = () => connection.close();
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

export function subscribeToNgoEvents(listener, onConnectionChange) {
  listeners.add(listener);
  if (onConnectionChange) {
    connectionListeners.add(onConnectionChange);
    onConnectionChange(connectionStatus);
  }
  enabled = true;
  queueMicrotask(connect);
  return () => {
    listeners.delete(listener);
    if (onConnectionChange) connectionListeners.delete(onConnectionChange);
    if (listeners.size === 0) {
      enabled = false;
      window.clearTimeout(reconnectTimer);
      reconnectTimer = undefined;
      const closingSocket = socket;
      socket = undefined;
      closingSocket?.close();
      updateConnectionStatus("disconnected");
    }
  };
}
