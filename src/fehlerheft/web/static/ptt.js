// Push-to-talk and playback of the partner's replies (FR1, FR1.1, FR1.5, FR2.1). Our own small MIT-licensed script; nothing is loaded from the network (NFR2).
// The learner holds the "Hold to talk" button (or Space) to record; releasing uploads the recording to the session's
// turn URL. The server decides everything else. The button lives inside #conversation, which is swapped after every
// turn, so all listeners are delegated to the document. It also drives the audio buttons and their progress, the
// side panel's switches, the elapsed time and the scroll to the newest turn.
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

  // Recording and sending are states of this script, not of the elements: a swap brings new ones, which get them again.
  function showComposerState() {
    var recording = state !== null;
    var b = button();
    if (b) {
      b.setAttribute("aria-pressed", recording ? "true" : "false");
      b.disabled = uploading;
    }
    var redo = document.querySelector(".redo-button"); // hidden in the page: without this script it cannot confirm
    if (redo) {
      redo.hidden = false;
      redo.disabled = recording || uploading;
    }
    var sendReview = document.querySelector(".send-review"); // hidden in the page: the review needs HTMX
    if (sendReview) {
      sendReview.hidden = false;
      sendReview.disabled = uploading;
    }
    var indicator = document.getElementById("ptt-indicator");
    if (indicator) { indicator.hidden = !recording; }
    var sending = document.getElementById("ptt-sending");
    if (sending) { sending.hidden = !uploading; }
  }

  function setBusy(on) {
    uploading = on;
    showComposerState();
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
    showComposerState();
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
      showComposerState();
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
      showComposerState();
      return;
    }
    window.clearTimeout(pending.timer);
    state = null;
    showComposerState();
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
      target.outerHTML = html; // the new fragment has a fresh button
    }
    var fresh = retarget ? target : document.getElementById("conversation");
    if (window.htmx && fresh) { window.htmx.process(fresh); }
    setBusy(false);
    prepareReplies(retarget ? 0 : releasedAt); // a retargeted response is not the reply to this recording
    applyTextToggle();
    if (!retarget) { scrollToNewest(); }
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

  // The speed slider does nothing with Space, so Space keeps recording while it has the focus.
  function isSlider(element) {
    return !!element && element.tagName === "INPUT" && element.type === "range";
  }

  function isTextField(element) {
    if (!element || isSlider(element)) { return false; }
    var tag = element.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || element.isContentEditable === true;
  }

  // A control clicked with the pointer gives the focus back, so that Space records again. One reached with the keyboard
  // keeps it: Space then belongs to that control.
  var byPointer = false;
  document.addEventListener("pointerdown", function () { byPointer = true; }, true);
  document.addEventListener("keydown", function () { byPointer = false; }, true);
  document.addEventListener("focusin", function (event) { // a click on the switch or on its row's label
    var control = event.target;
    if (byPointer && control && control.getAttribute && control.getAttribute("role") === "switch") { control.blur(); }
  });

  document.addEventListener("click", function (event) { // the same for these, which get the focus by the click
    var target = event.target;
    if (!event.detail || !target || !target.closest) { return; } // no detail: pressed with the keyboard
    var control = target.closest(".redo-button, .theme-button, .fix summary")
      || target.closest(".review-turn, .turn-review .btn");
    if (control) { control.blur(); }
  });
  // A confirmed Redo removes turns that may be playing: stop the sound, which also lets the server delete the files.
  document.addEventListener("htmx:beforeRequest", function (event) {
    var form = event.target;
    if (form && form.classList && form.classList.contains("redo-form")) {
      clearMessage(); // such as an earlier refusal to redo
      pauseOthers(null);
    }
  });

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
    if (active && active !== document.body && active !== b && !isSlider(active)) { return; } // Space is that control's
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
        labelButtons(element, "Play");
      });
    }
  }

  // An audio element and its button are linked by name (data-audio), wherever each of them sits.
  function buttonsFor(element) {
    return document.querySelectorAll('.replay[data-audio="' + element.id + '"]');
  }

  function labelButtons(element, label) {
    buttonsFor(element).forEach(function (b) { b.querySelector(".replay-label").textContent = label; });
  }

  // An element that failed to load is not playing, though the browser may not call it paused.
  function isPlaying(element) {
    return !element.paused && !element.ended && !element.error;
  }

  // While an element plays, its button pauses it; otherwise the button plays it from the start again.
  function showPlayback(element) {
    var playing = isPlaying(element);
    buttonsFor(element).forEach(function (b) {
      b.classList.toggle("is-playing", playing);
      b.querySelector(".replay-label").textContent = playing ? "Pause" : b.dataset.label;
      var turn = b.closest(".turn");
      if (turn) { turn.classList.toggle("is-playing", playing); }
    });
    showProgress(element);
  }

  function clock(totalSeconds) {
    var seconds = Math.max(0, Math.floor(totalSeconds));
    var hours = Math.floor(seconds / 3600);
    var minutes = Math.floor((seconds % 3600) / 60);
    var two = function (n) { return (n < 10 ? "0" : "") + n; };
    return (hours ? hours + ":" + two(minutes) : minutes) + ":" + two(seconds % 60);
  }

  // Only a partner reply has a progress bar. A recording may report an infinite duration: then only the time shows.
  function showProgress(element) {
    var box = document.querySelector('[data-progress="' + element.id + '"]');
    if (!box) { return; }
    var idle = element.ended || !!element.error || (element.paused && !element.currentTime);
    var appears = box.hidden && !idle;
    var following = appears && atNewest(); // the bar makes the bubble taller: stay with the newest turn
    box.hidden = idle;
    var known = isFinite(element.duration) && element.duration > 0;
    var bar = box.querySelector("progress");
    var total = box.querySelector(".progress-total");
    bar.hidden = !known;
    total.hidden = !known;
    if (known) {
      bar.value = Math.min(1, element.currentTime / element.duration);
      total.textContent = clock(element.duration);
    }
    box.querySelector(".progress-now").textContent = clock(element.currentTime);
    if (following) { scrollToNewest(); }
  }

  document.addEventListener("click", function (event) {
    var target = event.target && event.target.closest ? event.target.closest(".replay") : null;
    if (!target) { return; }
    var element = document.getElementById(target.dataset.audio);
    if (!element) { return; }
    if (event.detail > 0) { target.blur(); } // a click, not the keyboard
    if (isPlaying(element)) {
      element.pause();
    } else {
      if (element.error) { clearMessage(); }
      restart(element); // loads a failed element again
    }
  });
  ["play", "pause", "ended", "emptied"].forEach(function (name) { // media events do not bubble, so: capture
    document.addEventListener(name, function (event) {
      if (event.target && event.target.tagName === "AUDIO") { showPlayback(event.target); }
    }, true);
  });
  document.addEventListener("error", function (event) {
    var element = event.target;
    if (!element || element.tagName !== "AUDIO") { return; }
    var wanted = !element.paused; // a file that fails while it is only preloaded waits until someone asks for it
    showPlayback(element);
    if (wanted) { say("That audio could not be played. Is Fehlerheft still running?"); }
  }, true);
  ["timeupdate", "durationchange"].forEach(function (name) {
    document.addEventListener(name, function (event) {
      if (event.target && event.target.tagName === "AUDIO") { showProgress(event.target); }
    }, true);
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
  // "Recasts" (FR3.3): saved on the profile, which the partner reads before every reply.
  document.addEventListener("change", function (event) {
    var toggle = event.target;
    if (!toggle || toggle.id !== "recasts-switch") { return; }
    var sent = toggle.checked;
    var keyboard = !byPointer && document.activeElement === toggle;
    var body = new URLSearchParams();
    body.append("recasts", sent ? "true" : "false");
    var done = function (saved) {
      toggle.disabled = false;
      if (keyboard && document.activeElement === document.body) { toggle.focus(); } // disabling it took the focus
      if (!saved) {
        toggle.checked = !sent;
        say("The recasts setting could not be saved.");
      }
    };
    toggle.disabled = true; // one save at a time, or an older answer could undo a newer choice
    fetch(toggle.dataset.url, { method: "POST", body: body, credentials: "same-origin" }).then(function (response) {
      done(response.ok);
    }).catch(function () { done(false); });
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
  // A switch that puts a class on the whole page, off (no class) by default. The choice is kept in localStorage, so it
  // survives the conversation being swapped. ``checkedMeansClass`` says whether a checked switch is the one that sets it.
  function pageSwitch(id, key, className, checkedMeansClass, changed) {
    var inMemory = null; // the fallback when localStorage is blocked: the choice lasts until reload

    function classOn() {
      try {
        var stored = window.localStorage.getItem(key);
        if (stored !== null) { return stored === "1"; }
      } catch (e) { /* storage blocked: use the in-memory choice */ }
      return inMemory === true;
    }

    function apply() {
      var on = classOn();
      document.documentElement.classList.toggle(className, on);
      var toggle = document.getElementById(id);
      if (toggle) { toggle.checked = on === checkedMeansClass; }
    }

    document.addEventListener("change", function (event) {
      var toggle = event.target;
      if (!toggle || toggle.id !== id) { return; }
      var next = toggle.checked === checkedMeansClass;
      inMemory = next;
      try { window.localStorage.setItem(key, next ? "1" : "0"); } catch (e) { /* storage blocked: kept in memory */ }
      document.documentElement.classList.toggle(className, next);
      if (changed) { changed(); }
    });
    return apply;
  }

  // "Show partner text" off (listening practice). A "Show text" button reveals one reply.
  var applyTextToggle = pageSwitch("toggle-partner-text", "fehlerheft.hidePartnerText", "hide-partner-text", false, function () {
    document.querySelectorAll(".turn.text-shown").forEach(function (li) { li.classList.remove("text-shown"); });
  });
  // "Word pictures" (FR1.6): the cues are always in the page, and this class shows them.
  var applyCueToggle = pageSwitch("toggle-cues", "fehlerheft.showCues", "show-cues", true);

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || !target.classList || !target.classList.contains("show-text")) { return; }
    var turn = target.closest(".turn");
    if (turn) { turn.classList.add("text-shown"); }
  });
  document.addEventListener("htmx:afterSwap", applyTextToggle);
  document.addEventListener("htmx:afterSwap", showComposerState);
  document.addEventListener("DOMContentLoaded", showComposerState);
  if (document.readyState !== "loading") { showComposerState(); }
  document.addEventListener("DOMContentLoaded", applyTextToggle);
  if (document.readyState !== "loading") { applyTextToggle(); }
  document.addEventListener("htmx:afterSwap", applyCueToggle);
  document.addEventListener("DOMContentLoaded", applyCueToggle);
  if (document.readyState !== "loading") { applyCueToggle(); }
  document.addEventListener("htmx:afterSwap", prepareReplies);
  document.addEventListener("DOMContentLoaded", prepareReplies);
  if (document.readyState !== "loading") { prepareReplies(); }

  // After a swap of the conversation the newest turn is brought into view, above the docked composer.
  // Not scrollIntoView: that keeps the page's scroll-padding free below the target, which here is the composer's own.
  function scrollToNewest() {
    var end = document.getElementById("conversation-end");
    if (end) { window.scrollTo(window.scrollX, window.scrollY + end.getBoundingClientRect().bottom - window.innerHeight); }
  }

  function atNewest() {
    var end = document.getElementById("conversation-end");
    return !!end && Math.abs(end.getBoundingClientRect().bottom - window.innerHeight) < 4;
  }

  function scrollOnLoad() {
    if (document.querySelector("#conversation-end[data-scroll-on-load]")) { scrollToNewest(); }
  }

  // htmx:afterSettle, not afterSwap: the start form scrolls to the top in between. An edited turn is not a swap of
  // the conversation, so it stays where the learner is.
  document.addEventListener("htmx:afterSettle", function (event) {
    var id = event.target && event.target.id;
    if (id === "conversation" || id === "shell") { scrollOnLoad(); }
  });
  document.addEventListener("DOMContentLoaded", scrollOnLoad);
  if (document.readyState !== "loading") { scrollOnLoad(); }
  // The vendored fonts arrive after that and can wrap lines differently, which moves the newest turn.
  window.addEventListener("load", function () { document.fonts.ready.then(scrollOnLoad); });

  // Elapsed time (the header): counted from the session's start in UTC; an ended session's time stands still.
  window.setInterval(function () {
    document.querySelectorAll("[data-started-ms]:not([data-ended-ms])").forEach(function (element) {
      var seconds = (Date.now() - Number(element.dataset.startedMs)) / 1000;
      var text = clock(seconds);
      element.textContent = text.length < 5 ? "0" + text : text; // 04:12, as the server writes it
    });
  }, 1000);
})();
