export type RoomFullscreen = "native" | "viewport" | null;

export async function toggleRoomFullscreen(
  element: HTMLElement,
  doc: Document,
  current: RoomFullscreen,
): Promise<RoomFullscreen> {
  if (current === "viewport") return null;
  if (doc.fullscreenElement === element) {
    await doc.exitFullscreen();
    return null;
  }
  if (doc.fullscreenEnabled === false || typeof element.requestFullscreen !== "function") return "viewport";
  await element.requestFullscreen();
  return "native";
}
