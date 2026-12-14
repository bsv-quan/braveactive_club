import type { BoardGameApiType } from "../api/community";

export function roomSessionKey(gameType: BoardGameApiType, userId: string): string {
  return `braveactive:room:${gameType}:${userId}`;
}
