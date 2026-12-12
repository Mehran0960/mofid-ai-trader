// Align full market/context collection to quarter-hour UTC boundaries.
export function isFullMarketCollectionTick(scheduledTimeMs) {
  const value = Number(scheduledTimeMs);
  const timestamp = Number.isFinite(value) && value > 0 ? value : Date.now();
  return new Date(timestamp).getUTCMinutes() % 15 === 0;
}
