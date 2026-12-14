import { apiJson } from "@/lib/api/client";
import type { BoardGameApiType, BoardGameState } from "@/lib/api/community";

export type RoomMember = { id: string; name: string };
export type BoardRoom = {
  id: string;
  name: string;
  gameType: BoardGameApiType;
  hostId: string;
  members: RoomMember[];
  seats: [string | null, string | null];
  ready: string[];
  state: BoardGameState | null;
  initialState: BoardGameState;
  players: RoomMember[];
  messages: { id: string; authorId: string; authorName: string; message: string; createdAt: string }[];
  vote: { creatorId: string; targetId: string; votes: Record<string, boolean>; expiresAt: string } | null;
  revision: number;
  turnDeadline: string | null;
  matchStartedAt: string | null;
  matchEndedAt: string | null;
  endReason: "timeout" | null;
  serverTime: string;
};
export type RoomSummary = { id: string; name: string; memberCount: number };
export type ActiveRoomSummary = RoomSummary & { gameType: BoardGameApiType; players: RoomMember[] };
export type RoomAction = "heartbeat" | "close" | "leave" | "seat" | "start" | "move" | "surrender" | "chat" | "start_vote" | "vote";

export const boardRoomsApi = {
  active: () => apiJson<{ rooms: ActiveRoomSummary[] }>("/api/games/rooms/active", {
    signal: AbortSignal.timeout(10000), cache: "no-store",
  }),
  list: (gameType: BoardGameApiType) =>
    apiJson<{ rooms: RoomSummary[] }>(`/api/games/rooms?game_type=${encodeURIComponent(gameType)}`, {
      signal: AbortSignal.timeout(10000), cache: "no-store",
    }),
  create: (gameType: BoardGameApiType, name: string, password: string) =>
    apiJson<{ room: BoardRoom }>("/api/games/rooms", {
      signal: AbortSignal.timeout(10000), method: "POST", json: { gameType, name, password },
    }),
  join: (id: string, password: string) =>
    apiJson<{ room: BoardRoom }>(`/api/games/rooms/${encodeURIComponent(id)}/join`, {
      signal: AbortSignal.timeout(10000), method: "POST", json: { password },
    }),
  action: (id: string, action: RoomAction, payload: object = {}) =>
    apiJson<BoardRoom | { left: true } | { closed: true }>(
      `/api/games/rooms/${encodeURIComponent(id)}/action`,
      { signal: AbortSignal.timeout(10000), method: "POST", json: { action, payload } },
    ),
};
