(function () {
  // Part 01. Chat controls
  var root = document.querySelector("[data-ph-chatbot]");
  if (!root) return;

  var postUrl = root.getAttribute("data-ph-chat-url");
  if (!postUrl) return;

  var toggleBtn = document.getElementById("ph-chatbot-toggle");
  var panel = document.getElementById("ph-chatbot-panel");
  var closeBtn = document.getElementById("ph-chatbot-close");
  var messagesEl = document.getElementById("ph-chatbot-messages");
  var form = document.getElementById("ph-chatbot-form");
  var input = document.getElementById("ph-chatbot-input");
  var send = form.querySelector("button");
  var resizeGrip = document.getElementById("ph-chatbot-resize-grip");
  var SIZE_KEY = "pawhub_chatbot_panel_size_v2";
  var MIN_W = 304;
  var MIN_H = 384;

  // Part 02. Message bubbles and scrolling
  function scrollToBottom() {
    if (!messagesEl) return;
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function appendBubble(role, text, extraClass) {
    if (!messagesEl) return;
    var wrap = document.createElement("div");
    wrap.className =
      "ph-chatbot-msg ph-chatbot-msg--" +
      (role === "user" ? "user" : "bot") +
      (extraClass ? " " + extraClass : "");
    var bubble = document.createElement("div");
    bubble.className = "ph-chatbot-bubble";
    // Only line breaks and paired **bold** markers have special meaning.
    text.split("\n").forEach(function (line, index) {
      if (index) bubble.appendChild(document.createElement("br"));
      line.split(/\*\*([^*]+)\*\*/g).forEach(function (part, i) {
        if (!part) return;
        if (i % 2) {
          var strong = document.createElement("strong");
          strong.textContent = part;
          bubble.appendChild(strong);
        } else {
          bubble.appendChild(document.createTextNode(part));
        }
      });
    });
    wrap.appendChild(bubble);
    messagesEl.appendChild(wrap);
    scrollToBottom();
  }

  // Part 03. Open and close the chat
  function setOpen(open) {
    if (!panel || !toggleBtn) return;
    panel.classList.toggle("ph-chatbot-panel--closed", !open);
    panel.setAttribute("aria-hidden", open ? "false" : "true");
    toggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      panel.removeAttribute("inert");
    } else {
      panel.setAttribute("inert", "");
    }
    if (!open) toggleBtn.focus();
    if (open) {
      window.setTimeout(function () {
        if (!panel.hasAttribute("inert")) input.focus();
      }, 200);
    }
  }

  // Part 04. Save and restore panel size
  function saveCurrentSize() {
    if (!panel) return;
    try {
      localStorage.setItem(
        SIZE_KEY,
        JSON.stringify({ w: panel.offsetWidth, h: panel.offsetHeight }),
      );
    } catch (e) {}
  }

  function applySavedSize() {
    if (!panel) return;
    try {
      var raw = localStorage.getItem(SIZE_KEY);
      if (!raw) return;
      var obj = JSON.parse(raw);
      var w = Number(obj && obj.w);
      var h = Number(obj && obj.h);
      if (!w || !h) return;
      panel.style.width = w + "px";
      panel.style.height = h + "px";
    } catch (e) {}
  }

  function clamp(n, min, max) {
    return Math.max(min, Math.min(max, n));
  }

  function maxPanelWidth() {
    return Math.max(MIN_W, window.innerWidth - 20);
  }

  function maxPanelHeight() {
    return Math.max(MIN_H, window.innerHeight - 80);
  }

  // Part 05. Send messages and display replies
  function removeTyping() {
    if (!messagesEl) return;
    var t = messagesEl.querySelector(".ph-chatbot-msg--typing");
    if (t) t.remove();
  }

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    var message = input.value.trim();
    if (!message || send.disabled) return;
    send.disabled = true;
    input.readOnly = true;
    input.value = "";
    appendBubble("user", message);
    appendBubble("bot", "Thinking…", "ph-chatbot-msg--typing");
    var controller = new AbortController();
    var timer = setTimeout(function () {
      controller.abort();
    }, 30000);
    try {
      var response = await fetch(postUrl, { // send the message to the backend for processing
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: message }),
        signal: controller.signal,
      });

      // receive the JSON response and display the response
      var data = await response.json();
      if (!data.reply) throw new Error("Missing reply");
      if (!response.ok) input.value = message;
      appendBubble("bot", data.reply); // display in the chatbot interface
    } catch (error) {
      input.value = message;
      appendBubble("bot", "Could not reach the assistant. Please try again.");

    }
    // check if the response is not ok and display the error message from the server if available
     finally {
      clearTimeout(timer);
      removeTyping();
      send.disabled = false;
      input.readOnly = false;
      if (!panel.hasAttribute("inert")) input.focus();
    }
  });

  // Part 06. Panel buttons, resizing and keyboard controls
  if (toggleBtn) {
    toggleBtn.addEventListener("click", function () {
      setOpen(true);
    });
  }
  if (closeBtn) {
    closeBtn.addEventListener("click", function () {
      setOpen(false);
    });
  }

  if (panel && typeof ResizeObserver !== "undefined") {
    var ro = new ResizeObserver(function () {
      saveCurrentSize();
    });
    ro.observe(panel);
  } else if (panel) {
    panel.addEventListener("mouseup", saveCurrentSize);
  }

  if (resizeGrip && panel) {
    resizeGrip.addEventListener("mousedown", function (ev) {
      if (window.innerWidth <= 576) return;
      ev.preventDefault();
      var startX = ev.clientX;
      var startY = ev.clientY;
      var startW = panel.offsetWidth;
      var startH = panel.offsetHeight;

      function onMove(mev) {
        var nextW = clamp(startW + (mev.clientX - startX), MIN_W, maxPanelWidth());
        var nextH = clamp(startH + (mev.clientY - startY), MIN_H, maxPanelHeight());
        panel.style.width = nextW + "px";
        panel.style.height = nextH + "px";
      }

      function onUp() {
        document.removeEventListener("mousemove", onMove);
        document.removeEventListener("mouseup", onUp);
        saveCurrentSize();
      }

      document.addEventListener("mousemove", onMove);
      document.addEventListener("mouseup", onUp);
    });
  }

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && panel && !panel.classList.contains("ph-chatbot-panel--closed")) {
      setOpen(false);
    }
  });

  applySavedSize();
})();
