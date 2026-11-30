export function addNgoEvent(events, event, limit = 40) {
  return [event, ...events].slice(0, limit);
}

export function removeNgoSessionEvents(events, sessionId) {
  return events.filter((event) => event.session_id !== sessionId);
}
