export function resolveApiConfig(env = {}) {
  const apiBaseUrl = (
    env.VITE_API_URL || env.VITE_API_BASE_URL || "http://127.0.0.1:8000"
  ).replace(/\/+$/, "");
  const websocketBase = apiBaseUrl
    .replace(/^https:/i, "wss:")
    .replace(/^http:/i, "ws:");
  const configuredWebSocketUrl = env.VITE_WS_URL
    ?.replace(/^https:/i, "wss:")
    .replace(/^http:/i, "ws:")
    .replace(/\/+$/, "");

  return {
    apiBaseUrl,
    ngoSocketUrl: configuredWebSocketUrl
      ? configuredWebSocketUrl.endsWith("/ws/ngo")
        ? configuredWebSocketUrl
        : `${configuredWebSocketUrl}/ws/ngo`
      : `${websocketBase}/ws/ngo`,
  };
}

const config = resolveApiConfig(import.meta.env || {});
export const API_BASE_URL = config.apiBaseUrl;
export const NGO_SOCKET_URL = config.ngoSocketUrl;
