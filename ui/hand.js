// Hand control: track one hand on the camera, read the gesture, send it to the server.
// MediaPipe Hand Landmarker runs here in the browser (21 landmarks per hand, ~30 fps).
//   point (index only)      -> cursor follows the fingertip
//   pinch (thumb + index)   -> press and drag; open to drop
//   point and hold still    -> mark the spot for the agent
//   four fingers + swipe    -> switch desktop left / right
import { FilesetResolver, HandLandmarker } from "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.5.0/vision_bundle.mjs";

const $ = (id) => document.getElementById(id);
const WASM = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.5.0/wasm";
const MODEL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task";
// The part of the camera image that maps to the whole screen (hands rarely reach the edges).
const REGION = { x0: 0.2, x1: 0.8, y0: 0.15, y1: 0.7 };
const HOLD_MS = 1200, HOLD_MOVE = 0.015, SWIPE_DX = 0.2, SWIPE_MS = 450, SWIPE_COOLDOWN = 1000;

let landmarker = null, socket = null, lastSent = 0, lastGesture = "none";
let pinching = false, smooth = null, hold = null, swipeTrail = [], lastSwipe = 0;

const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
const clamp = (v) => Math.min(1, Math.max(0, v));

function classify(lm) {
  const size = dist(lm[0], lm[9]);
  const pinchDistance = dist(lm[4], lm[8]) / size;
  pinching = pinching ? pinchDistance < 0.38 : pinchDistance < 0.25;  // hysteresis: no flicker
  const up = [[8, 6], [12, 10], [16, 14], [20, 18]].map(([tip, pip]) => dist(lm[tip], lm[0]) > dist(lm[pip], lm[0]) * 1.15);
  if (pinching) return "pinch";
  if (up.every(Boolean)) return "four";
  if (up[0] && !up[1] && !up[2] && !up[3]) return "point";
  return "none";
}

function toScreen(point) {
  const x = $("hand-mirror").checked ? 1 - point.x : point.x;
  return { x: clamp((x - REGION.x0) / (REGION.x1 - REGION.x0)), y: clamp((point.y - REGION.y0) / (REGION.y1 - REGION.y0)) };
}

// Smoothing that follows fast moves closely and holds still when the hand is almost still.
function smoothed(p) {
  if (!smooth) return (smooth = { ...p });
  const speed = dist(p, smooth), a = Math.min(1, 0.15 + speed * 12);
  smooth.x += (p.x - smooth.x) * a; smooth.y += (p.y - smooth.y) * a;
  return { ...smooth };
}

function connect() {
  if (socket && socket.readyState <= 1) return;
  socket = new WebSocket(`ws://${location.host}/hand`);
  socket.onmessage = (event) => {
    const done = JSON.parse(event.data);
    if (done.marked) {
      $("hand-marked").textContent = `Pointed at (${done.marked.x}, ${done.marked.y}). What should the agent do there?`;
      $("hand-task-box").hidden = false;
      $("hand-task").focus();
    }
    if (done.switched) $("hand-status").textContent = `Switched desktop ${done.switched}.`;
  };
}

function send(message) {
  if (!socket || socket.readyState !== 1) return connect();
  socket.send(JSON.stringify(message));
}

function draw(lm, gesture, holdProgress) {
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
  const [tx, ty] = at(lm[8]);
  ctx.strokeStyle = gesture === "pinch" ? "#f43f5e" : gesture === "point" ? "#8b5cf6" : "#22c55e";
  ctx.lineWidth = 3; ctx.beginPath(); ctx.arc(tx, ty, 12, 0, 7); ctx.stroke();
  if (holdProgress > 0) {
    ctx.strokeStyle = "#facc15"; ctx.beginPath();
    ctx.arc(tx, ty, 18, -Math.PI / 2, -Math.PI / 2 + holdProgress * 2 * Math.PI); ctx.stroke();
  }
}

function step() {
  requestAnimationFrame(step);
  const video = $("camera"), mode = $("hand-mode").value;
  window.handActive = mode !== "off" && !!video.srcObject;
  if (!window.handActive || !landmarker || !video.videoWidth) { draw(null); return; }
  const result = landmarker.detectForVideo(video, performance.now());
  const lm = result.landmarks && result.landmarks[0];
  const now = performance.now();
  if (!lm) {
    smooth = null; hold = null; swipeTrail = []; pinching = false;
    if (lastGesture !== "none") send({ gesture: "none" });
    lastGesture = "none";
    $("hand-status").textContent = "No hand seen.";
    draw(null);
    return;
  }
  const gesture = classify(lm);
  const p = smoothed(toScreen(lm[8]));
  const message = { gesture, x: p.x, y: p.y };

  // Point and hold still: mark the spot once, until the finger moves away.
  let holdProgress = 0;
  if (gesture === "point") {
    if (!hold || dist(p, hold.p) > (hold.done ? 0.04 : HOLD_MOVE)) hold = { p, t: now, done: false };
    else if (!hold.done) {
      holdProgress = (now - hold.t) / HOLD_MS;
      if (holdProgress >= 1) { message.mark = true; hold.done = true; holdProgress = 0; }
    }
  } else hold = null;

  // Four fingers: a quick horizontal slide of the wrist switches desktop.
  if (gesture === "four") {
    const wx = $("hand-mirror").checked ? 1 - lm[0].x : lm[0].x;
    swipeTrail = swipeTrail.filter((s) => now - s.t < SWIPE_MS).concat([{ x: wx, t: now }]);
    const dx = wx - swipeTrail[0].x;
    if (Math.abs(dx) > SWIPE_DX && now - lastSwipe > SWIPE_COOLDOWN) {
      message.swipe = dx > 0 ? "right" : "left"; lastSwipe = now; swipeTrail = [];
    }
  } else swipeTrail = [];

  if (message.mark || message.swipe || gesture !== lastGesture || now - lastSent > 33) {
    send(message); lastSent = now;
  }
  lastGesture = gesture;
  $("hand-status").textContent = { point: "Pointing: the cursor follows your index finger. Hold still to mark the spot.",
    pinch: "Pinch: holding and dragging.", four: "Four fingers: slide left or right to switch desktop.",
    none: "Hand seen. Point with your index finger." }[gesture];
  draw(lm, gesture, holdProgress);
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
  if (mode === "on" && !confirm("Hand control will move your mouse, click and drag on this Mac. Hide your hand or pick Off to stop. Turn it on?")) {
    event.target.value = "off";
  }
  await fetch("/hand/mode", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: event.target.value }) });
  if (event.target.value !== "off" && !landmarker) load().catch((e) => { $("hand-status").textContent = `Hand tracker failed: ${e.message}`; });
});

$("hand-task-send").addEventListener("click", async () => {
  const text = $("hand-task").value.trim();
  if (!text) return;
  const response = await fetch("/hand/task", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
  if (!response.ok) { const d = await response.json().catch(() => ({})); alert(d.detail || "Request failed"); return; }
  $("hand-task").value = ""; $("hand-task-box").hidden = true;
});
$("hand-task").addEventListener("keydown", (e) => { if (e.key === "Enter") $("hand-task-send").click(); });

requestAnimationFrame(step);
