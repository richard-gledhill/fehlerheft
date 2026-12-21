// Push-to-talk and playback of the partner's replies (FR1, FR1.1, FR1.5, FR2.1). Our own small MIT-licensed script; nothing is loaded from the network (NFR2).
// The learner holds the "Hold to talk" button (or Space) to record; releasing uploads the recording to the session's
// turn URL. The server decides everything else. The button lives inside #conversation, which is swapped after every
// turn, so all listeners are delegated to the document.
(function () {
  "use strict";

  var MIME_TYPES = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"];
  var state = null; // the recording in progress: {recorder, chunks, stream, startedAt, timer, mimeType, cancelled}
  var uploading = false;

  function button() {
    return document.getElementById("ptt-button");
  }

  function say(message) {
    var flash = document.getElementById("flash");
    if (!flash) { return; }
    flash.textContent = "";
    var p = document.createElement("p");
    p.setAttribute("role", "alert");
    p.className = "error";
    p.textContent = message;
    flash.appendChild(p);
  }

  function clearMessage() {
    var flash = document.getElementById("flash");
    if (flash) { flash.textContent = ""; }
  }

  function chooseMimeType() {
    if (typeof MediaRecorder === "undefined") { return null; }
    for (var i = 0; i < MIME_TYPES.length; i++) {
      if (MediaRecorder.isTypeSupported(MIME_TYPES[i])) { return MIME_TYPES[i]; }
    }
    return "";
  }

  function setRecording(on) {
    var b = button();
    if (!b) { return; }
    b.setAttribute("aria-pressed", on ? "true" : "false");
    var indicator = document.getElementById("ptt-indicator");
    if (indicator) { indicator.hidden = !on; }
  }

  function setBusy(on) {
    uploading = on;
    var b = button();
    if (b) { b.disabled = on; }
  }

  function start() {
    var b = button();
    if (!b || state || uploading) { return; }
    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      say("Recording needs a secure page. Open Fehlerheft at http://127.0.0.1 and use a current browser, or type your turn.");
      return;
    }
    var mimeType = chooseMimeType();
    if (mimeType === null) {
      say("This browser cannot record audio. Type your turn instead.");
      return;
    }
    clearMessage();
    var pending = { cancelled: false, startedAt: performance.now() };
    state = pending;
    setRecording(true);
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      if (pending.cancelled) { stopTracks(stream); return; }
      var recorder = mimeType ? new MediaRecorder(stream, { mimeType: mimeType }) : new MediaRecorder(stream);
      pending.recorder = recorder;
      pending.stream = stream;
      pending.chunks = [];
      pending.mimeType = recorder.mimeType || mimeType;
      pending.startedAt = performance.now();
      recorder.ondataavailable = function (event) {
        if (event.data && event.data.size > 0) { pending.chunks.push(event.data); }
      };
      recorder.onstop = function () { finish(pending); };
      recorder.start();
      var seconds = Number(button().dataset.pttMaxSeconds) || 60;
      pending.timer = window.setTimeout(stop, seconds * 1000);
    }).catch(function (error) {
      if (state === pending) { state = null; }
      setRecording(false);
      if (error && (error.name === "NotAllowedError" || error.name === "SecurityError")) {
        say("The microphone is blocked. Allow it for this page in the browser, or type your turn.");
      } else {
        say("The microphone is not available. Type your turn instead.");
      }
    });
  }

  function stop() {
    var pending = state;
    if (!pending) { return; }
    pending.releasedAt = performance.now();
    if (!pending.recorder) { // the microphone prompt is still open: cancel when it answers
      pending.cancelled = true;
      state = null;
      setRecording(false);
      return;
    }
    window.clearTimeout(pending.timer);
    state = null;
    setRecording(false);
    if (pending.recorder.state !== "inactive") { pending.recorder.stop(); }
  }

  function stopTracks(stream) {
    stream.getTracks().forEach(function (track) { track.stop(); });
  }

  function finish(pending) {
    stopTracks(pending.stream);
    var b = button();
    var minSeconds = (b && Number(b.dataset.pttMinSeconds)) || 0.3;
    var held = ((pending.releasedAt || performance.now()) - pending.startedAt) / 1000;
    if (held < minSeconds) { return; } // too short: a slip of the finger, never uploaded
    upload(new Blob(pending.chunks, { type: pending.mimeType }), pending.mimeType, pending.releasedAt);
  }

  function extensionFor(mimeType) {
    if (mimeType.indexOf("webm") >= 0) { return "webm"; }
    if (mimeType.indexOf("ogg") >= 0) { return "ogg"; }
    if (mimeType.indexOf("mp4") >= 0) { return "m4a"; }
    return "bin";
  }

  function upload(blob, mimeType, releasedAt) {
    var b = button();
    if (!b) { return; }
    var form = new FormData();
    form.append("audio", blob, "turn." + extensionFor(mimeType));
    setBusy(true);
    fetch(b.dataset.pttUrl, {
      method: "POST",
      body: form,
      headers: { "HX-Request": "true" }, // the browser adds Origin itself, which the server's guard checks
      credentials: "same-origin"
    }).then(function (response) {
      return response.text().then(function (html) { return { response: response, html: html }; });
    }).then(function (result) {
      show(result.response, result.html, releasedAt);
    }).catch(function () {
      setBusy(false);
      say("The recording could not be sent. Is Fehlerheft still running? You can type your turn instead.");
    });
  }

  function show(response, html, releasedAt) {
    var retarget = response.headers.get("HX-Retarget");
    var fragment = response.headers.get("X-Fragment") || response.ok;
    if (!fragment) {
      setBusy(false);
      say("The recording was not accepted (error " + response.status + "). You can type your turn instead.");
      return;
    }
    var target = retarget ? document.querySelector(retarget) : document.getElementById("conversation");
    if (!target) { setBusy(false); return; }
    if (retarget) {
      target.innerHTML = html;
    } else {
      target.outerHTML = html; // the new fragment has a fresh, enabled button
    }
    var fresh = retarget ? target : document.getElementById("conversation");
    if (window.htmx && fresh) { window.htmx.process(fresh); }
    setBusy(false);
    prepareReplies(retarget ? 0 : releasedAt); // a retargeted response is not the reply to this recording
    applyTextToggle();
  }

  // NFR3: the time from releasing the button to the start of the spoken reply, which only the browser can see. It is
  // sent once, when the new reply (the one that plays by itself) fires "playing". A refusal by the server is ignored.
  // Returns a function that cancels the measurement (used when the browser refuses to play the reply by itself).
  function measureReply(element, releasedAt) {
    var listener = function () {
      var ms = Math.round(performance.now() - releasedAt);
      if (ms < 1 || ms > 120000) { return; }
      var body = new URLSearchParams();
      body.append("reply_ms", String(ms));
      fetch(element.dataset.timingUrl, { method: "POST", body: body, credentials: "same-origin" }).catch(function () {});
    };
    element.addEventListener("playing", listener, { once: true });
    return function () { element.removeEventListener("playing", listener); };
  }

  function isTextField(element) {
    if (!element) { return false; }
    var tag = element.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || element.isContentEditable === true;
  }

  document.addEventListener("pointerdown", function (event) {
    var b = button();
    if (!b || event.button !== 0 || !b.contains(event.target)) { return; }
    event.preventDefault();
    if (b.setPointerCapture) { b.setPointerCapture(event.pointerId); }
    start();
  });
  ["pointerup", "pointercancel"].forEach(function (name) {
    document.addEventListener(name, function () { stop(); });
  });
  document.addEventListener("keydown", function (event) {
    if (event.code !== "Space" || event.repeat || isTextField(event.target)) { return; }
    var b = button();
    if (!b) { return; }
    var active = document.activeElement;
    if (active && active !== document.body && active !== b) { return; } // Space belongs to the focused control
    event.preventDefault();
    start();
  });
  document.addEventListener("keyup", function (event) {
    if (event.code !== "Space" || !state) { return; }
    event.preventDefault();
    stop();
  });
  window.addEventListener("blur", function () { stop(); });

  // Playback of the partner's replies: the newest one plays by itself, every reply can be replayed, and the speed
  // slider sets playbackRate (pitch preserved) on all of them without asking the voice server again.
  var DEFAULT_SPEED = 0.8; // the server's default for a learner who has not used the slider; the slider's value wins
  var AUTOPLAY_DELAY_MS = 700; // the opening line starts a moment after the page appears

  function speed() {
    var slider = document.getElementById("playback-speed");
    return slider ? Number(slider.value) || DEFAULT_SPEED : DEFAULT_SPEED;
  }

  // Only one thing is heard at a time: whenever any audio element starts, every other one is paused.
  function pauseOthers(except) {
    document.querySelectorAll("audio").forEach(function (other) {
      if (other !== except && !other.paused) { other.pause(); }
    });
  }

  // Start an element from 0, whatever state it is in. A seek is not always possible: Firefox records the learner's
  // turns as Ogg without a duration, which it cannot seek in, and a finished element may be unseekable. Loading the
  // source again always works (the server answers Range requests and revalidates), and resets the rate, so it is set after.
  function restart(element) {
    pauseOthers(element);
    var seekable = isFinite(element.duration) && element.seekable && element.seekable.length > 0;
    if (element.readyState === 0 || !seekable) {
      element.load();
    } else {
      try { element.currentTime = 0; } catch (e) { element.load(); }
    }
    if (element.classList.contains("reply")) { applyRate(element); }
    var attempt = element.play();
    if (attempt && attempt.catch) { attempt.catch(function () { /* refused or interrupted by a newer play: nothing to do */ }); }
  }

  function applyRate(audioElement) {
    audioElement.preservesPitch = true;
    audioElement.mozPreservesPitch = true;
    audioElement.webkitPreservesPitch = true;
    audioElement.defaultPlaybackRate = speed();
    audioElement.playbackRate = speed();
  }

  function prepareReplies(releasedAt) {
    var replies = document.querySelectorAll("audio.reply");
    replies.forEach(function (element) {
      applyRate(element);
      if (element.dataset.autoplay === "true" && !element.dataset.autoplayed) {
        element.dataset.autoplayed = "true";
        var measured = typeof releasedAt === "number" && releasedAt > 0 && element.dataset.timingUrl; // not an event
        var cancelMeasure = measured ? measureReply(element, releasedAt) : null;
        var delay = Number(element.dataset.autoplayDelay) || 0; // the opening line waits a moment (set by the server)
        window.setTimeout(function () { autoplay(element, cancelMeasure); }, delay);
      }
    });
  }

  function autoplay(element, cancelMeasure) {
    if (!element.isConnected) { return; } // the conversation was swapped meanwhile
    pauseOthers(element);
    var attempt = element.play();
    if (attempt && attempt.catch) {
      attempt.catch(function () { // the browser refused: the button stays a Play button, and nothing is measured
        if (cancelMeasure) { cancelMeasure(); }
        var replay = element.nextElementSibling;
        if (replay && replay.classList.contains("replay")) { replay.textContent = "Play"; }
      });
    }
  }

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || !target.classList || !target.classList.contains("replay")) { return; }
    var element = target.previousElementSibling;
    if (!element || element.tagName !== "AUDIO") { return; }
    restart(element);
    target.textContent = "Replay";
  });
  document.addEventListener("play", function (event) {
    var element = event.target;
    if (!element || !element.classList || element.tagName !== "AUDIO") { return; }
    pauseOthers(element); // also when the native controls started it
    if (element.classList.contains("reply")) { applyRate(element); }
  }, true);
  document.addEventListener("input", function (event) {
    if (!event.target || event.target.id !== "playback-speed") { return; }
    var output = document.getElementById("playback-speed-value");
    if (output) { output.textContent = event.target.value + "\u00d7"; }
    document.querySelectorAll("audio.reply").forEach(applyRate);
  });
  document.addEventListener("change", function (event) {
    var slider = event.target;
    if (!slider || slider.id !== "playback-speed") { return; }
    var body = new URLSearchParams();
    body.append("speed", slider.value);
    fetch(slider.dataset.url, { method: "POST", body: body, credentials: "same-origin" }).then(function (response) {
      if (!response.ok) { say("The playback speed could not be saved."); }
    }).catch(function () { say("The playback speed could not be saved."); });
  });
  // "Hide partner text" (listening practice): the choice is kept in localStorage and applied to the whole page, so it
  // survives the conversation being swapped. A "Show text" button reveals one reply.
  var HIDE_KEY = "fehlerheft.hidePartnerText";

  var hiddenInMemory = null; // the fallback when localStorage is blocked: the choice lasts until reload

  function textHidden() {
    try {
      var stored = window.localStorage.getItem(HIDE_KEY);
      if (stored !== null) { return stored === "1"; }
    } catch (e) { /* storage blocked: use the in-memory choice */ }
    return hiddenInMemory === true;
  }

  function applyTextToggle() {
    var hidden = textHidden();
    document.documentElement.classList.toggle("hide-partner-text", hidden);
    var toggle = document.getElementById("toggle-partner-text");
    if (toggle) {
      toggle.textContent = hidden ? "Show partner text" : "Hide partner text";
      toggle.setAttribute("aria-pressed", hidden ? "true" : "false");
    }
  }

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || !target.classList) { return; }
    if (target.id === "toggle-partner-text") {
      var next = !textHidden();
      hiddenInMemory = next;
      try { window.localStorage.setItem(HIDE_KEY, next ? "1" : "0"); } catch (e) { /* storage blocked: kept in memory */ }
      document.documentElement.classList.toggle("hide-partner-text", next);
      document.querySelectorAll(".turn.text-shown").forEach(function (li) { li.classList.remove("text-shown"); });
      target.textContent = next ? "Show partner text" : "Hide partner text";
      target.setAttribute("aria-pressed", next ? "true" : "false");
    } else if (target.classList.contains("show-text")) {
      var turn = target.closest(".turn");
      if (turn) { turn.classList.add("text-shown"); }
    }
  });
  document.addEventListener("htmx:afterSwap", applyTextToggle);
  document.addEventListener("DOMContentLoaded", applyTextToggle);
  if (document.readyState !== "loading") { applyTextToggle(); }
  document.addEventListener("htmx:afterSwap", prepareReplies);
  document.addEventListener("DOMContentLoaded", prepareReplies);
  if (document.readyState !== "loading") { prepareReplies(); }
})();
