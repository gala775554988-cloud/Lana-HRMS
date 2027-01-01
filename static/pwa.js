/* MADAR HR service-worker registration.
   Manifest, icons and the service worker remain internal assets for the
   store wrapper (TWA/Capacitor). The browser UI intentionally offers no
   installation prompt or hint. */
(function () {
  "use strict";
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
    });
  }
})();
