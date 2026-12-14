"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Flag, LoaderCircle, LockKeyhole, LogOut, Maximize2, MessageCircle, Minimize2, RefreshCw, Send, UserPlus, Users, X } from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { useDialog } from "@/components/ui/confirm-dialog";
import { PasswordField, TextField } from "@/components/ui/form-controls";
import { useI18n } from "@/i18n/i18n-provider";
import { boardRoomsApi, type BoardRoom, type RoomSummary } from "@/lib/api/board-rooms";
import { ApiError } from "@/lib/api/client";
import type { BoardGameApiType } from "@/lib/api/community";
import { formatRoomTime, roomClockValues } from "@/lib/games/room-clock";
import { toggleRoomFullscreen, type RoomFullscreen } from "@/lib/games/room-fullscreen";
import { roomSessionKey } from "@/lib/games/room-session";
import { CaroMark, ChessPiece, describePiece, XiangqiPiece } from "./board-pieces";

const SIDES: Record<BoardGameApiType, [string, string]> = {
  chess: ["white", "black"],
  xiangqi: ["red", "black"],
  go: ["black", "white"],
  caro: ["x", "o"],
};
const WS_URL = process.env.NEXT_PUBLIC_WS_URL ?? "ws://localhost:8000/ws/feed";

export function BoardRoomsPanel({
  gameType,
  onActiveChange,
  onRoomChange,
  onCompleted,
}: {
  gameType: BoardGameApiType;
  onActiveChange: (active: boolean) => void;
  onRoomChange: (inRoom: boolean) => void;
  onCompleted: () => void;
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
  const [clock, setClock] = useState<{ turnSeconds: number | null; matchSeconds: number | null }>({ turnSeconds: null, matchSeconds: null });
  const [restoreStatus, setRestoreStatus] = useState<"loading" | "failed" | "idle">("loading");
  const [restoreAttempt, setRestoreAttempt] = useState(0);
  const [fullscreen, setFullscreen] = useState<RoomFullscreen>(null);
  const completedRef = useRef(false);
  const roomRequestInFlight = useRef(false);
  const roomViewRef = useRef<HTMLDivElement>(null);
  const messagesRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const messages = messagesRef.current;
    if (messages) messages.scrollTop = messages.scrollHeight;
  }, [room?.id, room?.messages[room.messages.length - 1]?.id, fullscreen]);

  useEffect(() => {
    function syncFullscreen() {
      if (!roomViewRef.current || document.fullscreenElement !== roomViewRef.current) {
        setFullscreen((current) => current === "native" ? null : current);
      }
    }
    document.addEventListener("fullscreenchange", syncFullscreen);
    return () => document.removeEventListener("fullscreenchange", syncFullscreen);
  }, []);

  useEffect(() => {
    if (!room) setFullscreen(null);
  }, [room]);

  useEffect(() => {
    if (fullscreen !== "viewport") return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !document.querySelector("dialog[open]")) setFullscreen(null);
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [fullscreen]);

  async function toggleFullscreen() {
    if (!roomViewRef.current) return;
    try {
      setFullscreen(await toggleRoomFullscreen(roomViewRef.current, document, fullscreen));
    } catch (error) {
      console.error("Could not change room fullscreen", error);
      setError(t("community.games.rooms.fullscreenError"));
    }
  }

  function rememberRoom(roomId: string | null) {
    if (!user) return;
    try {
      const key = roomSessionKey(gameType, user.id);
      if (roomId) sessionStorage.setItem(key, roomId);
      else sessionStorage.removeItem(key);
    } catch (error) {
      console.error("Could not update the saved room", error);
      setError(t("community.games.rooms.storageError"));
    }
  }

  function applyRoom(next: BoardRoom) {
    setRoom((current) => current && current.id === next.id && next.revision >= current.revision ? next : current);
  }

  const refreshRooms = useCallback(async () => {
    try {
      setRooms((await boardRoomsApi.list(gameType)).rooms);
    } catch {
      setError(t("community.games.rooms.operationError"));
    }
  }, [gameType, t]);

  useEffect(() => {
    void refreshRooms();
  }, [refreshRooms]);

  useEffect(() => {
    if (room) return;
    if (!user) {
      setRestoreStatus("idle");
      return;
    }
    let roomId: string | null;
    try {
      roomId = sessionStorage.getItem(roomSessionKey(gameType, user.id));
    } catch (error) {
      console.error("Could not read the saved room", error);
      setError(t("community.games.rooms.storageError"));
      setRestoreStatus("idle");
      return;
    }
    if (!roomId) {
      setRestoreStatus("idle");
      return;
    }
    let cancelled = false;
    setRestoreStatus("loading");
    void boardRoomsApi.action(roomId, "heartbeat").then((result) => {
      if (cancelled) return;
      if ("left" in result || "closed" in result) {
        throw new Error("Unexpected room heartbeat response");
      }
      setRoom(result);
      setError("");
      setRestoreStatus("idle");
    }).catch((error: unknown) => {
      if (cancelled) return;
      if (error instanceof ApiError && [401, 403, 404, 422].includes(error.status)) {
        setError(t("community.games.rooms.disconnected"));
        rememberRoom(null);
        setRestoreStatus("idle");
      } else {
        console.error("Could not restore the room", error);
        setRestoreStatus("failed");
      }
    });
    return () => { cancelled = true; };
  }, [gameType, user?.id, room?.id, restoreAttempt, t]);

  useEffect(() => {
    onActiveChange(Boolean(room?.state && !room.state.terminal));
  }, [room, onActiveChange]);

  useEffect(() => {
    onRoomChange(Boolean(room) || restoreStatus !== "idle");
    return () => onRoomChange(false);
  }, [room?.id, restoreStatus, onRoomChange]);

  useEffect(() => {
    if (!room?.serverTime) {
      setClock({ turnSeconds: null, matchSeconds: null });
      return;
    }
    const { turnDeadline, matchStartedAt, matchEndedAt, serverTime } = room;
    const started = performance.now();
    const update = () => setClock(roomClockValues(turnDeadline, matchStartedAt, matchEndedAt, serverTime, performance.now() - started));
    update();
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, [room?.turnDeadline, room?.matchStartedAt, room?.matchEndedAt, room?.serverTime]);

  useEffect(() => {
    if (!room?.state || !room.state.terminal) {
      completedRef.current = false;
    } else if (!completedRef.current && room.players.some((player) => player.id === user?.id)) {
      completedRef.current = true;
      onCompleted();
    }
  }, [room, user?.id, onCompleted]);

  useEffect(() => {
    if (!room) return;
    const roomId = room.id;
    let cancelled = false;
    let ended = false;
    let socket: WebSocket | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let attempts = 0;
    let lastHeartbeat = 0;
    let lastPing = 0;

    function syncRoom() {
      lastHeartbeat = Date.now();
      void boardRoomsApi.action(roomId, "heartbeat").then((result) => {
        if (cancelled) return;
        if (!("left" in result) && !("closed" in result)) {
          applyRoom(result);
          if (socket?.readyState === WebSocket.OPEN) {
            setError((current) => current === t("community.games.rooms.reconnecting") ? "" : current);
          }
        }
      }).catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiError && (err.status === 403 || err.status === 404)) {
          ended = true;
          socket?.close();
          setRoom((current) => current?.id === roomId ? null : current);
          setError(t("community.games.rooms.disconnected"));
          rememberRoom(null);
          onCompleted();
        } else {
          setError(t("community.games.rooms.reconnecting"));
        }
      });
    }

    function connect() {
      if (cancelled || ended) return;
      const url = new URL(WS_URL);
      if (["localhost", "127.0.0.1"].includes(url.hostname) && ["localhost", "127.0.0.1"].includes(window.location.hostname)) {
        url.hostname = window.location.hostname;
      }
      url.pathname = url.pathname.replace(/\/feed\/?$/, `/rooms/${encodeURIComponent(roomId)}`);
      socket = new WebSocket(url);
      const current = socket;
      current.onopen = () => {
        if (cancelled) return;
        attempts = 0;
        syncRoom();
      };
      current.onmessage = (message) => {
        if (cancelled || message.data === "pong") return;
        try {
          const event: { type?: string; room?: BoardRoom } = JSON.parse(message.data as string);
          if (event.type === "room.updated" && event.room?.id === roomId && typeof event.room.revision === "number") {
            applyRoom(event.room);
            setError((value) => value === t("community.games.rooms.reconnecting") ? "" : value);
          } else if (event.type === "room.closed" || event.type === "room.removed") {
            ended = true;
            setRoom((value) => value?.id === roomId ? null : value);
            setError(t("community.games.rooms.disconnected"));
            rememberRoom(null);
            onCompleted();
            void refreshRooms();
          }
        } catch (err) {
          console.error("Invalid room WebSocket message", err);
          current.close();
        }
      };
      current.onclose = () => {
        if (cancelled || ended) return;
        setError(t("community.games.rooms.reconnecting"));
        const delay = Math.min(1000 * 2 ** attempts, 15000);
        attempts += 1;
        retryTimer = setTimeout(connect, delay);
      };
    }

    connect();
    const interval = window.setInterval(() => {
      if (socket?.readyState === WebSocket.OPEN) {
        if (Date.now() - lastPing >= 20000) {
          socket.send("ping");
          lastPing = Date.now();
        }
        if (Date.now() - lastHeartbeat >= 20000) syncRoom();
      } else {
        syncRoom();
      }
    }, 4000);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
      window.clearTimeout(retryTimer);
      socket?.close();
    };
  }, [room?.id, t, onCompleted, refreshRooms]);

  async function createRoom() {
    if (roomRequestInFlight.current || !roomName.trim() || roomPassword.length < 4) return;
    roomRequestInFlight.current = true;
    setLoading(true);
    setError("");
    try {
      const result = await boardRoomsApi.create(gameType, roomName.trim(), roomPassword);
      setRoom(result.room);
      rememberRoom(result.room.id);
      setRoomName("");
      setRoomPassword("");
    } catch (err) {
      setError(t(err instanceof ApiError && err.status === 0
        ? "community.games.rooms.createConnectionError"
        : err instanceof ApiError && err.status === 429
          ? "community.games.rooms.rateLimitError"
          : "community.games.rooms.operationError"));
    } finally {
      roomRequestInFlight.current = false;
      setLoading(false);
    }
  }

  async function joinRoom() {
    if (roomRequestInFlight.current || !joinRoomId || joinPassword.length < 4) return;
    roomRequestInFlight.current = true;
    setLoading(true);
    setError("");
    try {
      const result = await boardRoomsApi.join(joinRoomId, joinPassword);
      setRoom(result.room);
      rememberRoom(result.room.id);
      setJoinRoomId(null);
      setJoinPassword("");
    } catch (err) {
      setError(t(err instanceof ApiError && err.status === 429
        ? "community.games.rooms.rateLimitError"
        : "community.games.rooms.operationError"));
    } finally {
      roomRequestInFlight.current = false;
      setLoading(false);
    }
  }

  async function act(action: Parameters<typeof boardRoomsApi.action>[1], payload?: object): Promise<boolean> {
    if (!room) return false;
    setLoading(true);
    setError("");
    try {
      const result = await boardRoomsApi.action(room.id, action, payload);
      if ("closed" in result) {
        onCompleted();
        setError("");
        rememberRoom(null);
        setRoom(null);
        await refreshRooms();
      } else if ("left" in result) {
        setError("");
        rememberRoom(null);
        setRoom(null);
        await refreshRooms();
      } else {
        if (result.state?.terminal && !room.state?.terminal && result.players.some((player) => player.id === user?.id)) {
          completedRef.current = true;
          onCompleted();
        }
        applyRoom(result);
      }
      return true;
    } catch {
      setError(t("community.games.rooms.operationError"));
      return false;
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
      if (!(await act("surrender"))) return;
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

  if (restoreStatus !== "idle") {
    return (
      <div className="board-rooms-notice" role="status">
        <p>{t(restoreStatus === "loading" ? "community.games.rooms.restoring" : "community.games.rooms.restoreError")}</p>
        {restoreStatus === "failed" ? (
          <button type="button" className="community-quiz-primary" onClick={() => setRestoreAttempt((attempt) => attempt + 1)}>
            {t("community.games.rooms.retryRestore")}
          </button>
        ) : null}
      </div>
    );
  }

  if (!room) {
    return (
      <div className="board-rooms">
        <div className="board-rooms-heading">
          <div>
            <h2>{t("community.games.rooms.title")}</h2>
            <p>{t("community.games.rooms.introduction")}</p>
          </div>
          <button type="button" className="board-rooms-icon-button" onClick={() => { setError(""); void refreshRooms(); }} aria-label={t("community.games.rooms.refresh")}>
            <RefreshCw size={16} />
          </button>
        </div>

        {!user ? (
          <p className="board-rooms-notice">{t("community.games.rooms.signIn")}</p>
        ) : (
          <form className="board-rooms-create" aria-busy={loading} onSubmit={(event) => { event.preventDefault(); void createRoom(); }}>
            <TextField id="board-room-name" label={t("community.games.rooms.name")} value={roomName} maxLength={80} autoComplete="off" disabled={loading} onChange={(event) => setRoomName(event.target.value)} />
            <div className="board-rooms-create-password">
              <PasswordField id="board-room-password" label={t("community.games.rooms.password")} icon={LockKeyhole} value={roomPassword} maxLength={128} autoComplete="new-password" disabled={loading} aria-describedby="board-room-password-hint" aria-invalid={roomPassword.length > 0 && roomPassword.length < 4} onChange={(event) => setRoomPassword(event.target.value)} />
              <small id="board-room-password-hint" className={roomPassword.length > 0 && roomPassword.length < 4 ? "invalid" : undefined}>{t("community.games.rooms.passwordHint")}</small>
            </div>
            <button type="submit" className="community-quiz-primary" aria-live="polite" disabled={loading || roomName.trim().length === 0 || roomPassword.length < 4}>
              {loading ? <LoaderCircle className="ui-spin" size={16} aria-hidden="true" /> : <UserPlus size={16} aria-hidden="true" />}
              {t(loading ? "community.games.rooms.creating" : "community.games.rooms.create")}
            </button>
            {error && !joinRoomId ? <p className="board-rooms-error" role="alert">{error}</p> : null}
          </form>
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
                <button type="button" className="community-quiz-primary" onClick={() => { setError(""); setJoinPassword(""); setJoinRoomId(item.id); }}>
                  {t("community.games.rooms.join")}
                </button>
              ) : null}
            </article>
          ))}
        </section>

        {joinRoomId ? (
          <div className="board-rooms-dialog" role="dialog" aria-modal="true" aria-labelledby="board-room-join-title">
            <form onSubmit={(event) => { event.preventDefault(); void joinRoom(); }} aria-busy={loading}>
              <h3 id="board-room-join-title">{t("community.games.rooms.joinTitle", { name: rooms.find((item) => item.id === joinRoomId)?.name ?? "" })}</h3>
              <div className="board-rooms-create-password">
                <PasswordField id="board-room-join-password" label={t("community.games.rooms.password")} icon={LockKeyhole} value={joinPassword} maxLength={128} autoComplete="current-password" autoFocus disabled={loading} aria-describedby="board-room-join-hint" aria-invalid={joinPassword.length > 0 && joinPassword.length < 4} onChange={(event) => setJoinPassword(event.target.value)} />
                <small id="board-room-join-hint" className={joinPassword.length > 0 && joinPassword.length < 4 ? "invalid" : undefined}>{t("community.games.rooms.passwordHint")}</small>
              </div>
              {error ? <p className="board-rooms-error" role="alert">{error}</p> : null}
              <div>
                <button type="button" className="community-quiz-secondary" disabled={loading} onClick={() => { setJoinRoomId(null); setError(""); }}>{t("community.games.rooms.cancel")}</button>
                <button type="submit" className="community-quiz-primary" aria-live="polite" disabled={loading || joinPassword.length < 4}>
                  {loading ? <LoaderCircle className="ui-spin" size={16} aria-hidden="true" /> : null}
                  {t(loading ? "community.games.rooms.joining" : "community.games.rooms.join")}
                </button>
              </div>
            </form>
          </div>
        ) : null}
        {error && !user ? <p className="board-rooms-error" role="alert">{error}</p> : null}
      </div>
    );
  }

  const seatIndex = room.seats.findIndex((id) => id === user?.id);
  const ownSide = seatIndex >= 0 ? SIDES[gameType][seatIndex] : null;
  const state = room.state;
  const grid = state?.board ?? [];
  const active = Boolean(state && !state.terminal);
  const finished = Boolean(state?.terminal);
  const ready = room.ready ?? [];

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
    <div ref={roomViewRef} className={`board-room-play${fullscreen ? " is-fullscreen" : ""}${fullscreen === "viewport" ? " is-viewport-fullscreen" : ""}`}>
      <header className="board-room-header">
        <div>
          <span>{t("community.games.rooms.title")}</span>
          <h2>{room.name}</h2>
        </div>
        <div>
          <button type="button" className="board-room-fullscreen-toggle" onClick={() => void toggleFullscreen()} aria-pressed={Boolean(fullscreen)}>
            {fullscreen ? <Minimize2 size={16} aria-hidden="true" /> : <Maximize2 size={16} aria-hidden="true" />}
            {t(fullscreen ? "community.games.rooms.exitFullscreen" : "community.games.rooms.enterFullscreen")}
          </button>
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
                  <div className="board-room-seat-player">
                    <strong>{room.members.find((member) => member.id === room.seats[seat])?.name}</strong>
                    {!active && ready.includes(room.seats[seat] ?? "") ? <small>{t("community.games.rooms.readyLabel")}</small> : null}
                  </div>
                ) : (
                  <button type="button" disabled={loading || active} onClick={() => void act("seat", { seat })}>{t("community.games.rooms.takeSeat")}</button>
                )}
              </div>
            ))}
            {room.seats.includes(user?.id ?? "") ? (
              <div className="board-room-seat-actions">
                <button type="button" className="community-quiz-secondary" disabled={active || loading} onClick={() => void act("seat", { seat: seatIndex })}>{t("community.games.rooms.leaveSeat")}</button>
                {room.seats.every(Boolean) && !active ? (
                  <button type="button" className="community-quiz-primary" disabled={loading} aria-pressed={ready.includes(user?.id ?? "")} onClick={() => void act("start")}>
                    {ready.includes(user?.id ?? "") ? t("community.games.rooms.cancelReady") : t("community.games.rooms.start")}
                  </button>
                ) : null}
              </div>
            ) : null}
            {room.seats.every(Boolean) && !active ? (
              <p role="status">{t("community.games.rooms.readyCount", { count: ready.length })}</p>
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
                        const index = room.players.findIndex((item) => item.id === player.id);
                        return index >= 0 && SIDES[gameType][index] === state.winner;
                      })?.name ?? String(state.winner ?? "") })
                  : turnName
                    ? t("community.games.rooms.currentTurn", { name: turnName })
                    : t("community.games.rooms.waiting")}
              </p>
              {active && clock.turnSeconds !== null ? (
                <p className={`board-room-clock${clock.turnSeconds <= 30 ? " is-low" : ""}`} role="timer">
                  {t(clock.turnSeconds <= 30 ? "community.games.rooms.graceTime" : "community.games.rooms.timeLeft", {
                    time: formatRoomTime(clock.turnSeconds <= 30 ? clock.turnSeconds : clock.turnSeconds - 30),
                  })}
                </p>
              ) : null}
              {clock.matchSeconds !== null ? <p className="board-room-clock" role="timer">{t("community.games.rooms.matchTime", { time: formatRoomTime(clock.matchSeconds) })}</p> : null}
              {finished && room.endReason === "timeout" ? <p className="board-room-timeout">{t("community.games.rooms.timeout")}</p> : null}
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
                <div className="board-room-actions">
                  {gameType === "go" ? (
                    <button type="button" className="community-quiz-secondary" disabled={loading || state.turn !== ownSide} onClick={() => void act("move", { move: { pass: true } })}>
                      {t("community.games.rooms.pass")}
                    </button>
                  ) : null}
                  <button type="button" className="community-quiz-secondary board-room-surrender" disabled={loading} onClick={() => void surrender()}>
                    <Flag size={15} /> {t("community.games.rooms.surrender")}
                  </button>
                </div>
              ) : null}
              {finished ? <p className="board-rooms-no-points">{t("community.games.rooms.points")}</p> : null}
            </>
          )}
          {error ? <p className="board-rooms-error" role="alert">{error}</p> : null}
        </main>

        <aside className="board-room-chat">
          <h3><MessageCircle size={15} /> {t("community.games.rooms.chat")}</h3>
          <div ref={messagesRef} className="board-room-messages">
            {room.messages.length === 0 ? <p>{t("community.games.rooms.chatEmpty")}</p> : null}
            {room.messages.map((message) => (
              <div className={message.authorId === user?.id ? "is-own" : "is-other"} key={message.id}>
                <strong>{message.authorName}</strong>
                <p>{message.message}</p>
              </div>
            ))}
          </div>
          <form onSubmit={(event) => {
            event.preventDefault();
            if (chatMessage.trim()) {
              const message = chatMessage.trim();
              void act("chat", { message }).then((sent) => {
                if (sent) setChatMessage((current) => current.trim() === message ? "" : current);
              });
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
