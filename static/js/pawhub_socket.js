/**
 * Real-time notifications (Socket.IO): join room user_<id>, listen for new_notification.
 * Server: app.py (Flask-SocketIO) + create_notification().
 *
 * Also defines window.PAWHUB_RELATIVE_TIME for owner/sitter pages (notifications,
 * owner applications): elements with data-ph-ts (ISO …Z) and title (KL label).
 */
// Part 01. Live notifications and unread badge
(function () {

  // get the logged-in user ID from base.html
  var uid = window.PAWHUB_USER_ID;
  if (uid === null || uid === undefined) return;

  // pop up a toast notification using PAWHUB_TOAST
  function showToast(message, type, title) {
    if (window.PAWHUB_TOAST) {
      window.PAWHUB_TOAST.show(message, type, title || null);
    }
  }

  // when new notification is received bump unread badge
  function bumpUnreadBadge() {
    var b = document.getElementById("pawhub-notif-badge");
    if (!b) return;
    var n = parseInt(String(b.textContent).trim(), 10);
    if (isNaN(n)) n = 0;
    b.textContent = String(n + 1);
    b.classList.remove("d-none");
  }

  // create Socket.IO connection with websocket and polling transports (fallback)
  var socket = io({ transports: ["websocket", "polling"] });

  // join the room for this user when connected
  socket.on("connect", function () { // on means listen for event
    socket.emit("join", { user_id: uid }); // emit means send event to server
  });

  // receive new_notification event from server, show toast and bump badge
  socket.on("new_notification", function (data) {
    if (!data || !data.message) return; // if no message, ignore

    // if have message, show toast and bump badge
    showToast(
      data.message,
      data.type || data.notif_type || "info",
      data.title
    );

    bumpUnreadBadge();
    try {
      document.dispatchEvent(new CustomEvent("pawhub:new-notification", { detail: data }));
    } catch (e) {}
  });
})();

(function () {
  // Part 02. Kuala Lumpur dates and relative times
  var KL = "Asia/Kuala_Lumpur";
  var tickId = null;

  function parseUtcMs(iso) {
    if (!iso || typeof iso !== "string") return NaN;
    return Date.parse(iso);
  }

  function formatRelative(ms) {
    if (!isFinite(ms)) return "";
    var sec = Math.floor((Date.now() - ms) / 1000);
    if (sec < 45) return "Just now";
    var min = Math.floor(sec / 60);
    if (min < 60) return min <= 1 ? "1 minute ago" : min + " minutes ago";
    var hr = Math.floor(min / 60);
    if (hr < 24) return hr === 1 ? "1 hour ago" : hr + " hours ago";
    var day = Math.floor(hr / 24);
    if (day < 7) return day === 1 ? "1 day ago" : day + " days ago";
    var wk = Math.floor(day / 7);
    if (wk < 5) return wk === 1 ? "1 week ago" : wk + " weeks ago";
    return "";
  }

  function formatKlMedium(iso) {
    var ms = parseUtcMs(iso);
    if (!isFinite(ms)) return "";
    try {
      return new Intl.DateTimeFormat("en-MY", {
        dateStyle: "medium",
        timeStyle: "short",
        timeZone: KL,
      }).format(new Date(ms));
    } catch (e) {
      return "";
    }
  }

  function displayText(iso, labelFallback) {
    var ms = parseUtcMs(iso);
    if (!isFinite(ms)) return labelFallback || "";
    var rel = formatRelative(ms);
    if (rel) return rel;
    if (labelFallback) return labelFallback;
    var kl = formatKlMedium(iso);
    return kl || labelFallback || "";
  }

  function refreshIn(container) {
    var root = container || document;
    if (!root.querySelectorAll) return;
    root.querySelectorAll("[data-ph-ts]").forEach(function (el) {
      var iso = el.getAttribute("data-ph-ts");
      if (!iso) return;
      var label = el.getAttribute("data-ph-label") || el.getAttribute("title") || "";
      el.textContent = displayText(iso, label);
    });
  }

  function startTicker(intervalMs) {
    if (tickId) return;
    var ms = intervalMs > 0 ? intervalMs : 30000;
    tickId = setInterval(function () {
      refreshIn(document);
    }, ms);
  }

  function stopTicker() {
    if (tickId) {
      clearInterval(tickId);
      tickId = null;
    }
  }

  window.PAWHUB_RELATIVE_TIME = {
    refreshIn: refreshIn,
    startTicker: startTicker,
    stopTicker: stopTicker,
    displayText: displayText,
  };
})();
