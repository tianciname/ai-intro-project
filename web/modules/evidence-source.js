/** Apply an optional millisecond range to a media player. */
export function bindMediaLocator(player, locator) {
  if (locator?.start_ms == null) return;
  player.addEventListener("loadedmetadata", () => { player.currentTime = locator.start_ms / 1000; });
  if (locator.end_ms != null) {
    player.addEventListener("timeupdate", () => {
      if (player.currentTime >= locator.end_ms / 1000) player.pause();
    });
  }
}
