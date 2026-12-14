import assert from "node:assert/strict";
import test from "node:test";
import { formatRoomTime, roomClockValues } from "../src/lib/games/room-clock.ts";

test("tracks the main and grace periods to the server deadline", () => {
  const start = "2026-01-01T00:00:00Z";
  const deadline = "2026-01-01T00:01:30Z";
  for (const [elapsed, remaining] of [[0, 90], [60_000, 30], [89_000, 1], [90_000, 0], [91_000, 0]]) {
    assert.deepEqual(roomClockValues(deadline, start, null, start, elapsed), {
      turnSeconds: remaining, matchSeconds: elapsed / 1000,
    });
  }
});

test("freezes finished match time and handles legacy matches and hours", () => {
  const start = "2026-01-01T00:00:00Z";
  assert.equal(roomClockValues(null, start, "2026-01-01T01:02:03Z", start, 8_000_000).matchSeconds, 3723);
  assert.equal(roomClockValues(null, null, null, start, 5_000).matchSeconds, null);
  assert.equal(formatRoomTime(3723), "1:02:03");
  assert.equal(formatRoomTime(5), "0:05");
});
