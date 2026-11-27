export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

const websocketBase = API_BASE_URL.replace(/^http/, "ws").replace(/\/$/, "");
export const NGO_SOCKET_URL = `${websocketBase}/ws/ngo`;
