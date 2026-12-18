// Hand control: track one hand on the camera, read the gesture, send it to the server.
// MediaPipe Hand Landmarker runs here in the browser (21 landmarks per hand, ~30 fps).
//   index finger only            -> cursor follows the fingertip
//   pinch thumb + index          -> quick pinch = click, two quick = double-click,
//                                   pinch and move = drag; open to drop
//   pinch thumb + middle         -> right-click
//   index + middle up, move      -> scroll
//   point and hold still         -> mark the spot; say (or type) what the agent should do there
//   four fingers + quick slide   -> next / previous desktop (like the trackpad), or app
//   four fingers held still      -> pause / resume hand control
import { FilesetResolver, HandLandmarker } from "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.5.0/vision_bundle.mjs";

const $ = (id) => document.getElementById(id);
const WASM = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.5.0/wasm";
const MODEL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task";
// The part of the camera image that maps to the whole screen (hands rarely reach the edges).
const REGION = { x0: 0.2, x1: 0.8, y0: 0.15, y1: 0.7 };
const HOLD_MS = 1200, HOLD_MOVE = 0.015;          // point and hold still to mark
const PAUSE_MS = 2500, PAUSE_MOVE = 0.025;        // four fingers held very still to pause / resume
const SWIPE_DX = 0.12, SWIPE_MS = 700, SWIPE_COOLDOWN = 900;
const SWIPE_GRACE = 300;  // a fast slide blurs the fingers or loses the hand for a few frames: keep the trail
const DRAG_START = 0.02;                          // pinch must move this far before it drags
const SCROLL_GAIN = 2500;                         // pixels per full camera height

let landmarker = null, socket = null, lastSent = 0, lastGesture = "none";
let pinching = false, rightPinching = false, smooth = null, trail = [];
let hold = null, stillFour = null, swipeTrail = [], lastSwipe = 0, paused = false, lastFour = 0;
let pinchAnchor = null, scrollLast = null, swipeDx = 0, flashUntil = 0;

const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
const clamp = (v) => Math.min(1, Math.max(0, v));
const mirrored = (x) => ($("hand-mirror").checked ? 1 - x : x);

function classify(lm) {
  const size = dist(lm[0], lm[9]);
  const index = dist(lm[4], lm[8]) / size, middle = dist(lm[4], lm[12]) / size;
  pinching = pinching ? index < 0.38 : index < 0.25;  // hysteresis: no flicker at the edge
  rightPinching = !pinching && (rightPinching ? middle < 0.38 : middle < 0.25 && index > 0.45);
  const up = [[8, 6], [12, 10], [16, 14], [20, 18]].map(([tip, pip]) => dist(lm[tip], lm[0]) > dist(lm[pip], lm[0]) * 1.15);
  if (pinching) return "pinch";
  if (rightPinching) return "right";
  if (up.every(Boolean)) return "four";
  if (up[0] && up[1] && !up[2] && !up[3]) return "scroll";
  if (up[0] && !up[1] && !up[2] && !up[3]) return "point";
  return "none";
}

function toScreen(point) {
  return { x: clamp((mirrored(point.x) - REGION.x0) / (REGION.x1 - REGION.x0)),
           y: clamp((point.y - REGION.y0) / (REGION.y1 - REGION.y0)) };
}

// Smoothing that follows fast moves closely and holds still when the hand is almost still.
function smoothed(p) {
  if (!smooth) return (smooth = { ...p });
  const speed = dist(p, smooth), a = Math.min(1, 0.15 + speed * 12);
  smooth.x += (p.x - smooth.x) * a; smooth.y += (p.y - smooth.y) * a;
  return { ...smooth };
}

// Where the pointer was a moment ago: closing a pinch pulls the fingertip, so clicks land
// where you were pointing, not where the pinch moved the finger.
function pointerBefore(now, ms = 150) {
  const old = trail.find((s) => now - s.t <= ms);
  return old ? { ...old.p } : trail.length ? { ...trail[trail.length - 1].p } : null;
}

function connect() {
  if (socket && socket.readyState <= 1) return;
  socket = new WebSocket(`ws://${location.host}/hand`);
  socket.onmessage = (event) => {
    const done = JSON.parse(event.data);
    if (done.marked) onMarked(done.marked);
    if (done.switched) {
      $("hand-status").textContent = done.app ? `Slid ${done.switched}: ${done.app.startsWith("desktop") ? "moved one desktop " + done.switched : "switched to " + done.app}.`
        : done.preview ? `Slid ${done.switched} (Show only: would switch).` : "Slid, but there is no other window to switch to.";
      flashUntil = performance.now() + 1500;
    }
  };
}

function send(message) {
  if (!socket || socket.readyState !== 1) return connect();
  socket.send(JSON.stringify(message));
}

// --- point and speak ----------------------------------------------------------------------
const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
let listening = null;

function onMarked(marked) {
  $("hand-marked").textContent = `Pointed at (${marked.x}, ${marked.y}). Say or type what the agent should do there.`;
  $("hand-task-box").hidden = false;
  $("hand-task").value = "";
  if ($("hand-voice").checked) listen(); else $("hand-task").focus();
}

function listen() {
  if (!Speech) { $("hand-mic").textContent = "No speech in this browser"; $("hand-task").focus(); return; }
  if (listening) listening.abort();
  const recognition = new Speech();
  recognition.lang = navigator.language || "en-US";
  recognition.interimResults = true;
  recognition.maxAlternatives = 1;
  if ("processLocally" in recognition) recognition.processLocally = true;  // on-device when Chrome has it
  recognition.onresult = (event) => {
    const text = Array.from(event.results).map((r) => r[0].transcript).join(" ").trim();
    $("hand-task").value = text;
    if (event.results[event.results.length - 1].isFinal && text) {
      stopListening();
      // Live mode acts on the Mac: a misheard phrase must not run by itself. Confirm first.
      if ($("os-mode").value === "live") { $("hand-mic").textContent = "Heard you. Press Do it (or Enter) to run it live."; $("hand-task").focus(); }
      else sendTask();
    }
  };
  recognition.onerror = (event) => {
    stopListening();
    // On-device speech not installed yet: fall back once to the browser's normal recognizer.
    if (event.error === "language-not-supported" && recognition.processLocally) {
      $("hand-mic").textContent = "On-device speech not available, using the browser's";
      const retry = new Speech(); Object.assign(retry, { lang: recognition.lang, interimResults: true });
      retry.onresult = recognition.onresult; retry.onerror = () => stopListening(); retry.onend = recognition.onend;
      listening = retry; retry.start(); $("hand-mic").classList.add("on");
      return;
    }
    if (event.error !== "aborted") $("hand-mic").textContent = event.error === "no-speech" ? "Didn't hear anything: tap to talk" : `Mic: ${event.error}`;
  };
  recognition.onend = () => stopListening();
  listening = recognition;
  recognition.start();
  $("hand-mic").textContent = "Listening… say what to do";
  $("hand-mic").classList.add("on");
}

function stopListening() {
  if (listening) { listening.onend = null; try { listening.stop(); } catch {} }
  listening = null;
  $("hand-mic").classList.remove("on");
  if ($("hand-mic").textContent.startsWith("Listening")) $("hand-mic").textContent = "🎤 Tap to talk";
}

async function sendTask() {
  const text = $("hand-task").value.trim();
  if (!text) return;
  const response = await fetch("/hand/task", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
  if (!response.ok) { const d = await response.json().catch(() => ({})); alert(d.detail || "Request failed"); return; }
  $("hand-marked").textContent = `Sent to the agent: "${text}"`;
  $("hand-task").value = "";
  setTimeout(() => { $("hand-task-box").hidden = true; }, 2500);
}

// --- drawing ------------------------------------------------------------------------------
function draw(lm, gesture, ring) {
  const video = $("camera"), canvas = $("hand-overlay");
  const w = canvas.clientWidth, h = canvas.clientHeight;
  canvas.width = w; canvas.height = h;
  canvas.style.transform = video.style.transform;
  const ctx = canvas.getContext("2d");
  if (!lm) return;
  // The video is drawn with object-fit: cover; map landmarks the same way.
  const scale = Math.max(w / video.videoWidth, h / video.videoHeight);
  const ox = (w - video.videoWidth * scale) / 2, oy = (h - video.videoHeight * scale) / 2;
  const at = (p) => [ox + p.x * video.videoWidth * scale, oy + p.y * video.videoHeight * scale];
  ctx.strokeStyle = "rgba(255,255,255,.5)"; ctx.setLineDash([4, 4]);
  const [rx0, ry0] = at({ x: $("hand-mirror").checked ? 1 - REGION.x1 : REGION.x0, y: REGION.y0 });
  const [rx1, ry1] = at({ x: $("hand-mirror").checked ? 1 - REGION.x0 : REGION.x1, y: REGION.y1 });
  ctx.strokeRect(rx0, ry0, rx1 - rx0, ry1 - ry0);
  ctx.setLineDash([]);
  ctx.fillStyle = "rgba(255,255,255,.8)";
  for (const p of lm) { const [x, y] = at(p); ctx.beginPath(); ctx.arc(x, y, 2.5, 0, 7); ctx.fill(); }
  const COLORS = { pinch: "#f43f5e", right: "#f97316", point: "#8b5cf6", scroll: "#0ea5e9", four: "#22c55e", none: "#a3a3a3" };
  const [tx, ty] = at(gesture === "four" ? lm[9] : lm[8]);
  ctx.strokeStyle = paused ? "#a3a3a3" : COLORS[gesture]; ctx.lineWidth = 3;
  ctx.beginPath(); ctx.arc(tx, ty, 12, 0, 7); ctx.stroke();
  if (ring > 0) {
    ctx.strokeStyle = "#facc15"; ctx.beginPath();
    ctx.arc(tx, ty, 18, -Math.PI / 2, -Math.PI / 2 + Math.min(ring, 1) * 2 * Math.PI); ctx.stroke();
  }
  if (paused) { ctx.fillStyle = "rgba(0,0,0,.55)"; ctx.fillRect(0, 0, w, 28); ctx.fillStyle = "#fff"; ctx.font = "13px system-ui"; ctx.fillText("Paused: hold four fingers still to resume", 10, 19); }
}

const STATUS = {
  point: "Pointing: the cursor follows your index finger. Hold still to mark the spot.",
  pinch: "Pinch: quick = click, twice = double-click, move = drag.",
  right: "Right-click.",
  scroll: "Two fingers: move up or down to scroll.",
  four: "Four fingers: slide left or right to switch window, hold still to pause.",
  none: "Hand seen. Point with your index finger.",
};

// --- the loop -----------------------------------------------------------------------------
// The loop runs on whichever window is visible: the studio, or the pop-out window when the
// studio is covered (a hidden page's animation frames are paused by the browser).
// In the studio: animation frames. In the pop-out: a tiny worker sends a tick every 33 ms.
// Browsers slow down timers and animation frames of covered pages, but not a worker's timer
// or its messages, and the camera keeps playing because it is visible in the pop-out.
let clock = window, loopId = 0, ticker = null;
function startLoop() {
  const id = ++loopId;
  if (ticker) { ticker.terminate(); ticker = null; }
  if (clock !== window) {
    ticker = new Worker(URL.createObjectURL(new Blob(["setInterval(() => postMessage(0), 33)"], { type: "text/javascript" })));
    ticker.onmessage = () => { if (id === loopId) step(); };
    return;
  }
  const tick = () => { if (id !== loopId) return; requestAnimationFrame(tick); step(); };
  requestAnimationFrame(tick);
}

function step() {
  window.handFrames = (window.handFrames || 0) + 1;  // visible in devtools: is tracking running?
  const video = $("camera"), mode = $("hand-mode").value;
  window.handActive = mode !== "off" && !!video.srcObject;
  if (!window.handActive || !landmarker || !video.videoWidth) { draw(null); return; }
  const result = landmarker.detectForVideo(video, performance.now());
  const lm = result.landmarks && result.landmarks[0];
  const now = performance.now();
  if (!lm) {
    smooth = null; hold = null; stillFour = null; trail = [];
    if (now - lastFour > SWIPE_GRACE) swipeTrail = [];
    pinching = rightPinching = false; pinchAnchor = null; scrollLast = null;
    if (lastGesture !== "none") send({ gesture: "none" });
    lastGesture = "none";
    if (now > flashUntil) $("hand-status").textContent = paused ? "Paused. No hand seen." : "No hand seen.";
    draw(null);
    return;
  }
  const gesture = classify(lm);
  let ring = 0;

  // Four fingers held still: pause or resume (works while paused, so you can always resume).
  if (gesture === "four") {
    const palm = { x: mirrored(lm[9].x), y: lm[9].y };
    if (!stillFour || dist(palm, stillFour.p) > PAUSE_MOVE) stillFour = { p: palm, t: now, done: false };
    else if (!stillFour.done) {
      ring = (now - stillFour.t) / PAUSE_MS;
      if (ring >= 1) {
        paused = !paused; stillFour.done = true; ring = 0;
        send({ gesture: "none" });
      }
    }
  } else stillFour = null;

  if (paused) {
    if (lastGesture !== "paused") send({ gesture: "none" });
    lastGesture = "paused";
    $("hand-status").textContent = "Paused: hold four fingers still for 1.5 s to resume.";
    draw(lm, gesture, ring);
    return;
  }

  const raw = smoothed(toScreen(lm[8]));
  trail = trail.filter((s) => now - s.t < 400).concat([{ p: raw, t: now }]);
  const message = { gesture, x: raw.x, y: raw.y };

  // Pinch: hold the pointer where it was before the pinch closed; drag only after real movement.
  if (gesture === "pinch") {
    if (!pinchAnchor) pinchAnchor = { at: pointerBefore(now) || raw, start: raw, dragging: false };
    const dx = raw.x - pinchAnchor.start.x, dy = raw.y - pinchAnchor.start.y;
    if (!pinchAnchor.dragging && Math.hypot(dx, dy) > DRAG_START) pinchAnchor.dragging = true;
    message.x = pinchAnchor.at.x + (pinchAnchor.dragging ? dx : 0);
    message.y = pinchAnchor.at.y + (pinchAnchor.dragging ? dy : 0);
  } else pinchAnchor = null;

  // Right-click once, when the thumb-middle pinch closes.
  if (gesture === "right" && lastGesture !== "right") message.click = true;

  // Two fingers: vertical movement of the fingertips scrolls.
  if (gesture === "scroll") {
    const y = (lm[8].y + lm[12].y) / 2;
    if (scrollLast !== null) message.dy = Math.round((y - scrollLast) * SCROLL_GAIN);
    scrollLast = y;
  } else scrollLast = null;

  // Point and hold still: mark the spot once, until the finger moves away.
  if (gesture === "point") {
    if (!hold || dist(raw, hold.p) > (hold.done ? 0.04 : HOLD_MOVE)) hold = { p: raw, t: now, done: false };
    else if (!hold.done) {
      ring = (now - hold.t) / HOLD_MS;
      if (ring >= 1) { message.mark = true; hold.done = true; ring = 0; }
    }
  } else hold = null;

  // Four fingers: a horizontal slide of the palm switches window. The trail survives a few
  // frames of blur (fingers read as bent) so a quick slide still counts.
  if (gesture === "four") lastFour = now;
  if (now - lastFour <= SWIPE_GRACE) {
    const px = mirrored(lm[9].x);
    swipeTrail = swipeTrail.filter((s) => now - s.t < SWIPE_MS).concat([{ x: px, t: now }]);
    const dx = px - swipeTrail[0].x;
    swipeDx = dx;
    if (Math.abs(dx) > SWIPE_DX && now - lastSwipe > SWIPE_COOLDOWN) {
      message.swipe = dx > 0 ? "right" : "left"; message.gesture = "four"; message.target = $("hand-slide").value; lastSwipe = now; swipeTrail = []; stillFour = null;
      $("hand-status").dataset.flash = `Slide ${message.swipe}`;
      flashUntil = now + 1200;
    }
  } else { swipeTrail = []; swipeDx = 0; }

  if (message.mark || message.swipe || message.click || message.dy || gesture !== lastGesture || now - lastSent > 33) {
    send(message); lastSent = now;
  }
  lastGesture = gesture;
  if (now < flashUntil) { /* keep the slide / switch message on screen for a moment */ }
  else if (gesture === "four") $("hand-status").textContent = `Four fingers: slide left or right to switch (moved ${Math.round(Math.abs(swipeDx) * 100)}% of ${Math.round(SWIPE_DX * 100)}%). Hold still 2.5 s to pause.`;
  else $("hand-status").textContent = STATUS[gesture];
  draw(lm, gesture, ring);
}

async function load() {
  $("hand-status").textContent = "Loading the hand tracker…";
  const files = await FilesetResolver.forVisionTasks(WASM);
  landmarker = await HandLandmarker.createFromOptions(files, {
    baseOptions: { modelAssetPath: MODEL, delegate: "GPU" }, runningMode: "VIDEO", numHands: 1,
  });
  $("hand-status").textContent = "Hand tracker ready. Start the camera and show your hand.";
  connect();
}

$("hand-mode").addEventListener("change", async (event) => {
  const mode = event.target.value;
  if (mode === "on" && !confirm("Hand control will move your mouse, click, scroll and drag on this Mac. Hold four fingers still, hide your hand or pick Off to stop. Turn it on?")) {
    event.target.value = "off";
  }
  paused = false;
  await fetch("/hand/mode", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: event.target.value }) });
  if (event.target.value !== "off" && !landmarker) load().catch((e) => { $("hand-status").textContent = `Hand tracker failed: ${e.message}`; });
});

$("hand-task-send").addEventListener("click", () => { stopListening(); sendTask(); });
$("hand-task").addEventListener("keydown", (e) => { if (e.key === "Enter") { stopListening(); sendTask(); } });
$("hand-mic").addEventListener("click", () => (listening ? stopListening() : listen()));

// --- pop-out: the camera floats above every app, so tracking keeps running anywhere ---------
let pip = null;
const PIP_CSS = `body{margin:0;background:#111;font:12px system-ui;color:#eee;overflow:hidden}
.camera-wrap{position:relative;width:100%;height:calc(100vh - 26px)}
video{width:100%;height:100%;object-fit:cover;display:block}
#hand-overlay{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
#pip-status{height:26px;line-height:26px;padding:0 8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}`;

async function popOut() {
  if (pip) { pip.close(); return; }
  if (!("documentPictureInPicture" in window)) { alert("This browser has no pop-out window (use Chrome 116 or later)."); return; }
  if (!$("camera").srcObject) { alert("Start the camera first."); return; }
  pip = await documentPictureInPicture.requestWindow({ width: 320, height: 266 });
  const style = pip.document.createElement("style"); style.textContent = PIP_CSS;
  pip.document.head.append(style);
  pip.document.title = "Hand control";
  const wrap = document.querySelector(".camera-wrap");
  const status = pip.document.createElement("div"); status.id = "pip-status";
  pip.document.body.append(wrap, status);
  $("camera").play().catch(() => {});
  $("hand-popout").textContent = "Put camera back";
  clock = pip; startLoop();
  pip.addEventListener("pagehide", () => {
    $("camera-home").append(wrap);
    $("camera").play().catch(() => {});
    $("hand-popout").textContent = "Pop out camera (keeps working over other apps)";
    pip = null; clock = window; startLoop();
  });
}
$("hand-popout").addEventListener("click", popOut);

// The pop-out lives in another document: find its elements there too.
const _byId = document.getElementById.bind(document);
document.getElementById = (id) => _byId(id) || (pip && pip.document.getElementById(id));
// Mirror the status line into the pop-out.
new MutationObserver(() => { const s = pip && pip.document.getElementById("pip-status"); if (s) s.textContent = $("hand-status").textContent; })
  .observe($("hand-status"), { childList: true, characterData: true, subtree: true });

startLoop();
