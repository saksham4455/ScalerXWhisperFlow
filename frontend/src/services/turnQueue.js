export function createTurnQueue() {
  const pending = [];
  let flushing = false;

  return {
    enqueue(turn) {
      pending.push({ turn });
    },
    clear() {
      pending.length = 0;
    },
    get size() {
      return pending.length;
    },
    async flush(send) {
      if (flushing) return;
      flushing = true;
      try {
        while (pending.length) {
          const item = pending[0];
          await send(item.turn);
          const itemIndex = pending.indexOf(item);
          if (itemIndex !== -1) pending.splice(itemIndex, 1);
        }
      } finally {
        flushing = false;
      }
    },
  };
}
