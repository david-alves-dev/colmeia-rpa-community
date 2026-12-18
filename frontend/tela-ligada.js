// Keeps the screen on while the office or the dashboard (and so the Mix) is
// open: on a TV or tablet left on the wall, the device would otherwise sleep
// or start its screensaver. Uses the Screen Wake Lock API (HTTPS only). The
// browser drops the lock whenever the tab is hidden, so it is asked again on
// return; browsers that refuse it without a tap get it on the first touch.
(function () {
  if (!("wakeLock" in navigator)) return;
  // the Mix's office is an iframe: the dashboard around it holds the lock
  if (window.self !== window.top) return;

  let trava = null;
  let pedindo = false;

  async function pedir() {
    if (trava || pedindo || document.visibilityState !== "visible") return;
    pedindo = true;
    try {
      trava = await navigator.wakeLock.request("screen");
      trava.addEventListener("release", () => {
        trava = null;
      });
    } catch {
      // refused (battery saver, no tap yet, not HTTPS): tried again later
    } finally {
      pedindo = false;
    }
  }

  document.addEventListener("visibilitychange", pedir);
  for (const evento of ["pointerdown", "keydown"]) {
    document.addEventListener(evento, pedir, { passive: true });
  }
  pedir();
})();
