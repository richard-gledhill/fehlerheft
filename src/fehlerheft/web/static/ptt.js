// Push-to-talk (FR1, FR1.1, FR2.1). Our own small MIT-licensed script; nothing is loaded from the network (NFR2).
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
      if (pending.stopRequested) { stop(); }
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
    upload(new Blob(pending.chunks, { type: pending.mimeType }), pending.mimeType);
  }

  function extensionFor(mimeType) {
    if (mimeType.indexOf("webm") >= 0) { return "webm"; }
    if (mimeType.indexOf("ogg") >= 0) { return "ogg"; }
    if (mimeType.indexOf("mp4") >= 0) { return "m4a"; }
    return "bin";
  }

  function upload(blob, mimeType) {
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
      show(result.response, result.html);
    }).catch(function () {
      setBusy(false);
      say("The recording could not be sent. Is Fehlerheft still running? You can type your turn instead.");
    });
  }

  function show(response, html) {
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
})();
