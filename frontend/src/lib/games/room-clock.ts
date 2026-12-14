export function roomClockValues(
  deadline: string | null,
  startedAt: string | null,
  endedAt: string | null,
  serverTime: string,
  elapsedMs: number,
): { turnSeconds: number | null; matchSeconds: number | null } {
  const now = Date.parse(serverTime) + elapsedMs;
  const turnSeconds = deadline ? Math.max(0, Math.ceil((Date.parse(deadline) - now) / 1000)) : null;
  const matchSeconds = startedAt
    ? Math.max(0, Math.floor(((endedAt ? Date.parse(endedAt) : now) - Date.parse(startedAt)) / 1000))
    : null;
  return { turnSeconds, matchSeconds };
}

export function formatRoomTime(seconds: number): string {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = String(seconds % 60).padStart(2, "0");
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${remainder}` : `${minutes}:${remainder}`;
}
