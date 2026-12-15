// Injected into the generated page (inside the sandboxed preview) by app/server.py.
// Hover shows a box around each part; clicking opens an input to change just that part.
// Parts are found from the <!-- section:id --> markers, so the page layout is not touched.
(function () {
  let editing = true;
  let parts = [];        // [{id, elements}]
  let hovered = null;

  function findParts() {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_COMMENT);
    const open = {};
    const found = [];
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node.nodeValue.trim();
      const start = text.match(/^section:([\w-]+)$/);
      const end = text.match(/^\/section:([\w-]+)$/);
      if (start) open[start[1]] = node;
      if (end && open[end[1]]) {
        const elements = [];
        for (let n = open[end[1]].nextSibling; n && n !== node; n = n.nextSibling) {
          if (n.nodeType === 1) elements.push(n);
        }
        found.push({ id: end[1], elements });
      }
    }
    return found;
  }

  function partFor(target) {
    // Walk up from the target; the first element that belongs to a part decides it.
    for (let node = target; node && node !== document.body; node = node.parentElement) {
      const part = parts.find((p) => p.elements.includes(node));
      if (part) return part;
    }
    return null;
  }

  function box(part) {
    let top = Infinity, left = Infinity, right = -Infinity, bottom = -Infinity;
    for (const el of part.elements) {
      const r = el.getBoundingClientRect();
      if (!r.width && !r.height) continue;
      top = Math.min(top, r.top); left = Math.min(left, r.left);
      right = Math.max(right, r.right); bottom = Math.max(bottom, r.bottom);
    }
    if (top === Infinity) return null;
    return { top: top + scrollY, left: left + scrollX, width: right - left, height: bottom - top };
  }

  const style = document.createElement("style");
  style.textContent = `
    .ail-box { position: absolute; pointer-events: none; z-index: 2147483000;
      border: 2px dashed #e3a857; border-radius: 6px; background: rgba(227,168,87,.08); }
    .ail-box.busy { border-style: solid; background: rgba(227,168,87,.18); }
    .ail-label { position: absolute; top: -22px; left: -2px; background: #3b2416; color: #fff;
      font: 600 11px/20px -apple-system, sans-serif; padding: 0 8px; border-radius: 6px 6px 0 0; }
    .ail-pop { position: absolute; z-index: 2147483001; background: #fff; color: #1f1d1a;
      border: 1px solid #e4dfd6; border-radius: 10px; box-shadow: 0 8px 24px rgba(0,0,0,.18);
      padding: 8px; display: flex; gap: 6px; width: min(420px, 90vw);
      font: 14px -apple-system, sans-serif; }
    .ail-pop input { flex: 1; padding: 7px 9px; border: 1px solid #e4dfd6; border-radius: 8px; font: inherit; }
    .ail-pop button { border: 0; border-radius: 999px; padding: 7px 12px; font: 600 13px -apple-system, sans-serif;
      background: #3b2416; color: #fff; cursor: pointer; }
    .ail-pop button.ail-cancel { background: #f1ece4; color: #1f1d1a; }`;
  document.head.appendChild(style);

  const hoverBox = document.createElement("div");
  hoverBox.className = "ail-box";
  const hoverLabel = document.createElement("div");
  hoverLabel.className = "ail-label";
  hoverBox.appendChild(hoverLabel);
  hoverBox.style.display = "none";
  document.body.appendChild(hoverBox);

  let popup = null;

  function place(el, part) {
    const b = box(part);
    if (!b) return false;
    Object.assign(el.style, { top: b.top + "px", left: b.left + "px", width: b.width + "px", height: b.height + "px" });
    return true;
  }

  function closePopup() { if (popup) { popup.remove(); popup = null; } }

  function openPopup(part) {
    closePopup();
    const b = box(part);
    if (!b) return;
    popup = document.createElement("div");
    popup.className = "ail-pop";
    const input = document.createElement("input");
    input.placeholder = "Change " + part.id + "…";
    const apply = document.createElement("button");
    apply.textContent = "Apply";
    const cancel = document.createElement("button");
    cancel.textContent = "Cancel";
    cancel.className = "ail-cancel";
    popup.append(input, apply, cancel);
    popup.style.top = Math.max(b.top + 8, scrollY + 8) + "px";
    popup.style.left = Math.min(b.left + 8, scrollX + innerWidth - 440) + "px";
    document.body.appendChild(popup);
    input.focus();

    const send = () => {
      const text = input.value.trim();
      if (!text) return;
      parent.postMessage({ type: "ail-edit", id: part.id, text: text.slice(0, 1000) }, "*");
      closePopup();
      const busy = hoverBox.cloneNode(true);
      busy.classList.add("busy");
      busy.firstChild.textContent = part.id + " · updating…";
      busy.style.display = "block";
      place(busy, part);
      document.body.appendChild(busy);
    };
    apply.onclick = send;
    cancel.onclick = closePopup;
    input.onkeydown = (e) => { if (e.key === "Enter") send(); if (e.key === "Escape") closePopup(); };
    popup.addEventListener("click", (e) => e.stopPropagation(), true);
  }

  document.addEventListener("mousemove", (e) => {
    if (!editing || popup) return;
    const part = partFor(e.target);
    if (part !== hovered) {
      hovered = part;
      if (part && place(hoverBox, part)) {
        hoverLabel.textContent = part.id + " · click to change";
        hoverBox.style.display = "block";
      } else {
        hoverBox.style.display = "none";
      }
    }
  });

  document.addEventListener("click", (e) => {
    if (!editing) return;
    if (popup && popup.contains(e.target)) return;
    const part = partFor(e.target);
    e.preventDefault();          // in edit mode, clicks pick a part instead of following links
    e.stopPropagation();
    if (part) openPopup(part); else closePopup();
  }, true);

  window.addEventListener("message", (e) => {
    if (e.source !== parent || !e.data || e.data.type !== "ail-mode") return;
    editing = !!e.data.editing;
    if (!editing) { hoverBox.style.display = "none"; closePopup(); }
  });

  parts = findParts();
  addEventListener("resize", () => { if (hovered) place(hoverBox, hovered); });
  parent.postMessage({ type: "ail-ready", parts: parts.map((p) => p.id) }, "*");
})();
