"use client";

import { useCallback, useEffect, useState } from "react";
import { Flag, LockKeyhole, LogOut, MessageCircle, RefreshCw, Send, UserPlus, Users, X } from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { useDialog } from "@/components/ui/confirm-dialog";
import { useI18n } from "@/i18n/i18n-provider";
import { boardRoomsApi, type BoardRoom, type RoomSummary } from "@/lib/api/board-rooms";
import type { BoardGameApiType } from "@/lib/api/community";
import { CaroMark, ChessPiece, describePiece, XiangqiPiece } from "./board-pieces";

const SIDES: Record<BoardGameApiType, [string, string]> = {
  chess: ["white", "black"],
  xiangqi: ["red", "black"],
  go: ["black", "white"],
  caro: ["x", "o"],
};

export function BoardRoomsPanel({
  gameType,
  onActiveChange,
}: {
  gameType: BoardGameApiType;
  onActiveChange: (active: boolean) => void;
}) {
  const { t } = useI18n();
  const { user } = useAuth();
  const { confirm } = useDialog();
  const [rooms, setRooms] = useState<RoomSummary[]>([]);
  const [room, setRoom] = useState<BoardRoom | null>(null);
  const [roomName, setRoomName] = useState("");
  const [roomPassword, setRoomPassword] = useState("");
  const [joinRoomId, setJoinRoomId] = useState<string | null>(null);
  const [joinPassword, setJoinPassword] = useState("");
  const [chatMessage, setChatMessage] = useState("");
  const [selectedCell, setSelectedCell] = useState<[number, number] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const refreshRooms = useCallback(async () => {
    try {
      setRooms((await boardRoomsApi.list(gameType)).rooms);
      setError("");
    } catch {
      setError(t("community.games.rooms.operationError"));
    }
  }, [gameType, t]);

  useEffect(() => {
    void refreshRooms();
  }, [refreshRooms]);

  useEffect(() => {
    onActiveChange(Boolean(room?.state && !room.state.terminal));
  }, [room, onActiveChange]);

  useEffect(() => {
    if (!room) return;
    const interval = window.setInterval(() => {
      void boardRoomsApi.action(room.id, "heartbeat").then((result) => {
        if (!("left" in result) && !("closed" in result)) setRoom(result);
      }).catch(() => {
        setError(t("community.games.rooms.reconnecting"));
      });
    }, 4000);
    return () => window.clearInterval(interval);
  }, [room?.id, t]);

  async function createRoom() {
    if (!roomName.trim() || roomPassword.length < 4) return;
    setLoading(true);
    setError("");
    try {
      const result = await boardRoomsApi.create(gameType, roomName.trim(), roomPassword);
      setRoom(result.room);
      setRoomName("");
      setRoomPassword("");
    } catch {
      setError(t("community.games.rooms.operationError"));
    } finally {
      setLoading(false);
    }
  }

  async function joinRoom() {
    if (!joinRoomId) return;
    setLoading(true);
    setError("");
    try {
      const result = await boardRoomsApi.join(joinRoomId, joinPassword);
      setRoom(result.room);
      setJoinRoomId(null);
      setJoinPassword("");
    } catch {
      setError(t("community.games.rooms.operationError"));
    } finally {
      setLoading(false);
    }
  }

  async function act(action: Parameters<typeof boardRoomsApi.action>[1], payload?: object) {
    if (!room) return;
    setLoading(true);
    setError("");
    try {
      const result = await boardRoomsApi.action(room.id, action, payload);
      if ("closed" in result) {
        setRoom(null);
        await refreshRooms();
      } else if ("left" in result) {
        setRoom(null);
        await refreshRooms();
      } else {
        setRoom(result);
      }
    } catch {
      setError(t("community.games.rooms.operationError"));
    } finally {
      setLoading(false);
    }
  }

  async function leaveRoom() {
    if (!room) return;
    if (room.state && !room.state.terminal && room.seats.includes(user?.id ?? "")) {
      if (!(await confirm({
        title: t("common.confirmTitle"),
        message: t("community.games.rooms.surrenderConfirm"),
        confirmLabel: t("community.games.rooms.surrender"),
        tone: "danger",
      }))) return;
      await act("surrender");
    }
    await act("leave");
  }

  async function closeRoom() {
    if (!room) return;
    if (!(await confirm({
      title: t("common.confirmTitle"),
      message: t("community.games.rooms.closeConfirm"),
      confirmLabel: t("community.games.rooms.close"),
      tone: "danger",
    }))) return;
    await act("close");
  }

  async function surrender() {
    if (!room) return;
    if (!(await confirm({
      title: t("common.confirmTitle"),
      message: t("community.games.rooms.surrenderConfirm"),
      confirmLabel: t("community.games.rooms.surrender"),
      tone: "danger",
    }))) return;
    await act("surrender");
  }

  if (!room) {
    return (
      <div className="board-rooms">
        <div className="board-rooms-heading">
          <div>
            <h2>{t("community.games.rooms.title")}</h2>
            <p>{t("community.games.rooms.introduction")}</p>
          </div>
          <button type="button" className="board-rooms-icon-button" onClick={() => void refreshRooms()} aria-label={t("community.games.rooms.refresh")}>
            <RefreshCw size={16} />
          </button>
        </div>

        {!user ? (
          <p className="board-rooms-notice">{t("community.games.rooms.signIn")}</p>
        ) : (
          <div className="board-rooms-create">
            <label>
              <span>{t("community.games.rooms.name")}</span>
              <input value={roomName} maxLength={80} onChange={(event) => setRoomName(event.target.value)} />
            </label>
            <label>
              <span>{t("community.games.rooms.password")}</span>
              <div className="board-rooms-password">
                <LockKeyhole size={15} />
                <input type="password" value={roomPassword} maxLength={128} onChange={(event) => setRoomPassword(event.target.value)} />
              </div>
              <small>{t("community.games.rooms.passwordHint")}</small>
            </label>
            <button type="button" className="community-quiz-primary" disabled={loading || roomName.trim().length === 0 || roomPassword.length < 4} onClick={() => void createRoom()}>
              <UserPlus size={16} /> {t("community.games.rooms.create")}
            </button>
          </div>
        )}

        <section className="board-rooms-list">
          <h3>{t("community.games.rooms.available")}</h3>
          {rooms.length === 0 ? <p>{t("community.games.rooms.empty")}</p> : null}
          {rooms.map((item) => (
            <article key={item.id}>
              <div>
                <strong>{item.name}</strong>
                <span><Users size={14} /> {t("community.games.rooms.membersCount", { count: item.memberCount })}</span>
              </div>
              {user ? (
                <button type="button" className="community-quiz-primary" onClick={() => setJoinRoomId(item.id)}>
                  {t("community.games.rooms.join")}
                </button>
              ) : null}
            </article>
          ))}
        </section>

        {joinRoomId ? (
          <div className="board-rooms-dialog" role="dialog" aria-modal="true">
            <div>
              <h3>{t("community.games.rooms.joinTitle", { name: rooms.find((item) => item.id === joinRoomId)?.name ?? "" })}</h3>
              <label>
                <span>{t("community.games.rooms.password")}</span>
                <input type="password" value={joinPassword} maxLength={128} onChange={(event) => setJoinPassword(event.target.value)} />
              </label>
              <div>
                <button type="button" className="community-quiz-secondary" onClick={() => setJoinRoomId(null)}>{t("community.games.rooms.cancel")}</button>
                <button type="button" className="community-quiz-primary" disabled={loading || joinPassword.length < 4} onClick={() => void joinRoom()}>{t("community.games.rooms.join")}</button>
              </div>
            </div>
          </div>
        ) : null}
        {error ? <p className="board-rooms-error" role="alert">{error}</p> : null}
      </div>
    );
  }

  const seatIndex = room.seats.findIndex((id) => id === user?.id);
  const ownSide = seatIndex >= 0 ? SIDES[gameType][seatIndex] : null;
  const state = room.state;
  const grid = state?.board ?? [];
  const active = Boolean(state && !state.terminal);
  const finished = Boolean(state?.terminal);

  function chooseCell(row: number, column: number) {
    if (!room || !state || !active || loading || !ownSide || state.turn !== ownSide) return;
    const target = state.board[row]?.[column] ?? "";
    const occupied = Boolean(target && target !== "." && target !== "-");
    if (gameType === "go" || gameType === "caro") {
      if (!occupied) void act("move", { move: { at: [row, column] } });
      return;
    }
    if (!selectedCell) {
      const ownsPiece = gameType === "chess"
        ? (ownSide === "white" ? target === target.toUpperCase() : target === target.toLowerCase())
        : ownSide === "red"
          ? target === target.toUpperCase()
          : target === target.toLowerCase();
      if (occupied && ownsPiece) setSelectedCell([row, column]);
      return;
    }
    if (selectedCell[0] === row && selectedCell[1] === column) {
      setSelectedCell(null);
      return;
    }
    const move = { from: selectedCell, to: [row, column] };
    setSelectedCell(null);
    void act("move", { move });
  }

  const turnName = room.players.find((player) => {
    const index = room.seats.findIndex((id) => id === player.id);
    return index >= 0 && SIDES[gameType][index] === state?.turn;
  })?.name;

  return (
    <div className="board-room-play">
      <header className="board-room-header">
        <div>
          <span>{t("community.games.rooms.title")}</span>
          <h2>{room.name}</h2>
        </div>
        <div>
          {room.hostId === user?.id ? (
            <button type="button" className="community-quiz-secondary" onClick={() => void closeRoom()}><X size={15} /> {t("community.games.rooms.close")}</button>
          ) : null}
          <button type="button" className="community-quiz-secondary" onClick={() => void leaveRoom()}><LogOut size={15} /> {t("community.games.rooms.leave")}</button>
        </div>
      </header>

      <div className="board-room-layout">
        <aside className="board-room-sidebar">
          <section>
            <h3><Users size={15} /> {t("community.games.rooms.players")}</h3>
            {[0, 1].map((seat) => (
              <div className="board-room-seat" key={seat}>
                <span>{t("community.games.rooms.seat", { number: seat + 1 })}</span>
                {room.seats[seat] ? (
                  <strong>{room.players.find((player) => player.id === room.seats[seat])?.name ?? room.members.find((member) => member.id === room.seats[seat])?.name}</strong>
                ) : (
                  <button type="button" disabled={loading || active} onClick={() => void act("seat", { seat })}>{t("community.games.rooms.takeSeat")}</button>
                )}
              </div>
            ))}
            {room.seats.includes(user?.id ?? "") ? (
              <button type="button" className="community-quiz-secondary" disabled={active || loading} onClick={() => void act("seat", { seat: seatIndex })}>{t("community.games.rooms.leaveSeat")}</button>
            ) : null}
            {room.seats.every(Boolean) && room.hostId === user?.id && !active ? (
              <button type="button" className="community-quiz-primary" disabled={loading} onClick={() => void act("start")}>{t("community.games.rooms.start")}</button>
            ) : null}
            {!room.seats.every(Boolean) ? <p>{t("community.games.rooms.waiting")}</p> : null}
          </section>

          <section className="board-room-members">
            <h3>{t("community.games.rooms.spectator")}</h3>
            {room.members.map((member) => (
              <div key={member.id}>
                <span>{member.name}{member.id === room.hostId ? ` · ${t("community.games.rooms.host")}` : ""}</span>
                {room.hostId === user?.id && member.id !== user.id && !room.seats.includes(member.id) ? (
                  <button type="button" disabled={loading || Boolean(room.vote)} onClick={() => void act("start_vote", { targetId: member.id })}>
                    {t("community.games.rooms.kickVote")}
                  </button>
                ) : null}
              </div>
            ))}
          </section>

          {room.vote ? (
            <section className="board-room-vote">
              <h3>{t("community.games.rooms.voteTitle", { name: room.members.find((member) => member.id === room.vote?.targetId)?.name ?? "" })}</h3>
              <p>{t("community.games.rooms.voteHint")}</p>
              {Object.prototype.hasOwnProperty.call(room.vote.votes, user?.id ?? "") ? (
                <strong>{t("community.games.rooms.voted")}</strong>
              ) : room.vote.targetId !== user?.id ? (
                <div>
                  <button type="button" onClick={() => void act("vote", { approve: true })}>{t("community.games.rooms.approve")}</button>
                  <button type="button" onClick={() => void act("vote", { approve: false })}>{t("community.games.rooms.reject")}</button>
                </div>
              ) : null}
            </section>
          ) : null}
        </aside>

        <main className="board-room-game">
          {!state ? (
            <div className="board-room-empty"><p>{t("community.games.rooms.waiting")}</p></div>
          ) : (
            <>
              <p className="board-room-turn" role="status">
                {finished
                  ? state.result === "draw"
                    ? t("community.games.rooms.draw")
                    : t("community.games.rooms.wins", { name: room.players.find((player) => {
                        const index = room.seats.findIndex((id) => id === player.id);
                        return index >= 0 && SIDES[gameType][index] === state.winner;
                      })?.name ?? String(state.winner ?? "") })
                  : turnName
                    ? t("community.games.rooms.currentTurn", { name: turnName })
                    : t("community.games.rooms.waiting")}
              </p>
              <div className={`board-game-surface board-game-surface-${gameType}`}>
                <div
                  className={`board-game-board board-game-${gameType}`}
                  style={gameType === "go" || gameType === "xiangqi" ? undefined : { gridTemplateColumns: `repeat(${grid[0]?.length ?? 0}, minmax(0, 1fr))` }}
                  role="grid"
                >
                  {gameType === "xiangqi" ? (
                    <div className="xiangqi-river"><span>楚河</span><span>漢界</span></div>
                  ) : null}
                  {grid.flatMap((row, rowIndex) =>
                    row.map((piece: string, columnIndex: number) => {
                      const occupied = Boolean(piece && piece !== "." && piece !== "-");
                      const selected = selectedCell?.[0] === rowIndex && selectedCell[1] === columnIndex;
                      const sideClass = occupied && gameType !== "go" && gameType !== "caro"
                        ? piece === piece.toUpperCase() ? " piece-light-side" : " piece-dark-side"
                        : "";
                      return (
                        <button
                          type="button"
                          role="gridcell"
                          key={`${rowIndex}-${columnIndex}`}
                          className={`board-game-square${selected ? " selected" : ""}${occupied ? " occupied" : ""}${sideClass}${gameType === "go" && occupied ? ` stone-${piece.toLowerCase()}` : ""}`}
                          aria-label={t("community.games.board.cell", { row: rowIndex + 1, column: columnIndex + 1, piece: describePiece(gameType, piece, t) })}
                          disabled={loading || !active || state.turn !== ownSide}
                          onClick={() => chooseCell(rowIndex, columnIndex)}
                          style={gameType === "go"
                            ? { left: `${5.5556 + columnIndex * 11.1111}%`, top: `${5.5556 + rowIndex * 11.1111}%` }
                            : gameType === "xiangqi"
                              ? { left: `${6.25 + columnIndex * 10.9375}%`, top: `${5.5556 + rowIndex * 9.8765}%` }
                              : undefined}
                        >
                          {occupied && gameType !== "go" ? (
                            gameType === "chess" ? <ChessPiece piece={piece} /> :
                            gameType === "xiangqi" ? <XiangqiPiece piece={piece} /> :
                            gameType === "caro" ? <CaroMark piece={piece} /> : piece
                          ) : null}
                        </button>
                      );
                    }),
                  )}
                </div>
              </div>
              {active && room.seats.includes(user?.id ?? "") ? (
                <button type="button" className="community-quiz-secondary board-room-surrender" disabled={loading} onClick={() => void surrender()}>
                  <Flag size={15} /> {t("community.games.rooms.surrender")}
                </button>
              ) : null}
              {finished ? <p className="board-rooms-no-points">{t("community.games.rooms.noPoints")}</p> : null}
            </>
          )}
          {error ? <p className="board-rooms-error" role="alert">{error}</p> : null}
        </main>

        <aside className="board-room-chat">
          <h3><MessageCircle size={15} /> {t("community.games.rooms.chat")}</h3>
          <div className="board-room-messages">
            {room.messages.length === 0 ? <p>{t("community.games.rooms.chatEmpty")}</p> : null}
            {room.messages.map((message) => (
              <div key={message.id}>
                <strong>{message.authorName}</strong>
                <p>{message.message}</p>
              </div>
            ))}
          </div>
          <form onSubmit={(event) => {
            event.preventDefault();
            if (chatMessage.trim()) {
              const message = chatMessage.trim();
              setChatMessage("");
              void act("chat", { message });
            }
          }}>
            <input value={chatMessage} maxLength={1000} placeholder={t("community.games.rooms.chatPlaceholder")} onChange={(event) => setChatMessage(event.target.value)} />
            <button type="submit" aria-label={t("community.games.rooms.send")} disabled={loading || !chatMessage.trim()}><Send size={15} /></button>
          </form>
        </aside>
      </div>
    </div>
  );
}
