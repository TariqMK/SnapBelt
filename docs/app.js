// Runs the live previews and points the download buttons at the latest release.
"use strict";

const $ = (id) => document.getElementById(id);
const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
const press = (group, on) => group.forEach((b) => b.setAttribute("aria-pressed", on(b)));

/* ---------- The made-up photos, with the sizes SnapBelt gives them ---------- */

const PHOTOS = ["blue-hour", "red-canyon", "heron-lake", "green-valley", "evening-pines", "first-frost", "salt-flats", "north-ridge"]
  .map((name) => {
    const tall = name === "evening-pines";
    const [w, h] = tall ? [3240, 4320] : [4320, 3240];
    const cropped = Math.round((w * 2) / 3); // 3:2
    return { name, w, h, sizes: { orig: [w, h], crop: [w, cropped], web: [2400, 1600], social: [cropped, cropped] } };
  });
const px = ([w, h]) => `${w} × ${h} px`;
const src = (photo, kind) => `img/${photo.name}${{ orig: "", crop: "", warm: "-warm", web: "-web", social: "-warm" }[kind]}.webp`;

/* ---------- The app window ---------- */

const crop = (shape) => [["Crop by", "Shape, such as 16:9"], ["Shape width", shape], ["Shape height", shape === "3" ? "2" : "1"], ["Keep", "Centre"]];
const save = (name, quality) => [["Save to", "A new file"], ["Folder", "SnapBelt"], ["File name", `{name}-${name}`], ["File type", "JPEG"], ["Quality", quality, quality]];
// size: the photo's size after the step. look: the image after it. before: the image before it, for the slider.
const STEPS = [
  { name: "Crop or extend", note: "3:2, centre", size: "crop", look: "orig", frame: true, set: crop("3") },
  { name: "Temperature", note: "Warmth 15", size: "crop", look: "warm", before: "orig", set: [["Warmth", 15, 57.5], ["Tint", 0, 50]] },
  { name: "Resize", note: "Width 2400 px", size: "web", look: "warm", branch: "Web", set: [["Width", "2400 px"], ["Height", "Automatic"], ["Method", "Sharp"]] },
  { name: "Text watermark", note: "Heron & Vale", size: "web", look: "web", before: "warm", branch: "Web", set: [["Text", "Heron & Vale"], ["Size", "5 %"], ["Opacity", 100, 100], ["Position", "Bottom right"]] },
  { name: "Save", note: "JPEG, quality 85", size: "web", look: "web", branch: "Web", set: save("web", 85) },
  { name: "Crop or extend", note: "1:1, centre", size: "social", look: "warm", frame: true, square: true, branch: "Social", set: crop("1") },
  { name: "Save", note: "JPEG, quality 90", size: "social", look: "warm", square: true, branch: "Social", set: save("social", 90) },
];

const app = { step: 0, folded: false, shut: [], photo: 0, view: "photo", run: "ready", done: 0 };
let split = 50;

function drawChain() {
  const photo = PHOTOS[app.photo];
  const stop = (step, i) => {
    const row = `<button type="button" class="stop" data-step="${i}" aria-expanded="${i === app.step && !app.folded}"><img class="${step.square ? "sq" : ""}" src="${src(photo, step.look)}" alt=""><span><b>${step.name}</b><small>${step.note}</small></span></button>`;
    if (i !== app.step) return row;
    if (app.folded) return `<div class="open">${row}</div>`;
    const fields = step.set.map(([label, value, slide]) => `<div>${label}<span${slide === undefined ? `>${value}` : ` class="slide"><i style="--v:${slide}%"></i><u>${value}</u>`}</span></div>`);
    return `<div class="open">${row}<div class="set">${fields.join("")}</div></div>`;
  };
  const rows = STEPS.map(stop);
  const arrow = '<svg class="ic" viewBox="0 0 16 16"><path d="M5 6.5L8 9.5l3-3"/></svg>';
  const branch = (name, from, to) => {
    const shut = app.shut.includes(name) && STEPS[app.step].branch !== name; // The selected step is never hidden.
    return `<div class="branch"><button type="button" class="fold" data-branch="${name}" aria-expanded="${!shut}">${arrow}${name}<small>8 files</small></button>${shut ? "" : rows.slice(from, to).join("")}</div>`;
  };
  const chain = $("chain");
  chain.innerHTML = rows.slice(0, 2).join("") + branch("Web", 2, 5) + branch("Social", 5, 7);
  const open = chain.querySelector(".open");
  chain.scrollTop = Math.max(0, open.offsetTop - chain.offsetTop + open.offsetHeight + 12 - chain.clientHeight);
}

function drawStage() {
  const photo = PHOTOS[app.photo], step = STEPS[app.step];
  const image = (kind, extra = "") => `<img ${extra} src="${src(photo, kind)}" alt="">`;
  let ratio = step.square ? 1 : 1.5, inside;
  if (step.frame) {
    // The whole photo with the part that is kept inside a white line.
    ratio = step.square ? 1.5 : photo.w / photo.h;
    const keep = step.square ? [100 / 1.5, 100] : [100, (ratio / 1.5) * 100];
    const [x, y] = keep.map((k) => (100 - k) / 2);
    const cut = x ? [`left:0;top:0;bottom:0;width:${x}%`, `right:0;top:0;bottom:0;width:${x}%`] : [`left:0;right:0;top:0;height:${y}%`, `left:0;right:0;bottom:0;height:${y}%`];
    inside = image(step.look) + cut.map((c) => `<i class="veil" style="${c}"></i>`).join("") + `<i class="crop" style="inset:${y}% ${x}%"></i>`;
  } else if (step.before) {
    inside = image(step.before) + image(step.look, 'class="after"') + `<i class="rule"></i><span class="tag l">Before</span><span class="tag r">After</span><input type="range" min="0" max="100" value="${split}" aria-label="Compare before and after">`;
  } else inside = image(step.look);
  $("stage").innerHTML = `<div class="shot" style="--r:${ratio};--x:${split}%">${inside}</div>`;
  $("cap1").textContent = `${photo.name}.jpg`;
  $("cap2").textContent = `After ${step.name.toLowerCase()}: ${px(photo.sizes[step.size])}`;
}

function drawResults() {
  const cell = (photo, kind, name, extra = "") => `<div class="cell"><img src="${src(photo, kind)}" alt="" style="aspect-ratio:${kind === "social" ? 1 : kind === "web" ? 1.5 : photo.w / photo.h}"><span>${name}.jpg</span><small><i>${px(photo.sizes[kind])}${extra && ", "}</i>${extra && `<b>${extra}</b>`}</small></div>`;
  const rows = PHOTOS.map((photo, i) => {
    const saved = app.run === "saved" || (app.run === "saving" && i < app.done) ? "saved" : "";
    return `<div class="row">${cell(photo, "orig", photo.name)}${cell(photo, "web", `${photo.name}-web`, saved)}${cell(photo, "social", `${photo.name}-social`, saved)}</div>`;
  });
  $("results").innerHTML = `<div class="row head"><span>Photo</span><span>Web <small>8 files</small></span><span>Social <small>8 files</small></span></div>${rows.join("")}`;
}

function drawBar() {
  const [first, second, button] = {
    ready: ["8 photos, 16 new files", "Originals stay as they are", "Save Photos"],
    saving: [`Saved ${app.done} of 8 photos`, `${PHOTOS[Math.min(app.done, 7)].name}.jpg`, "Cancel"],
    saved: ["16 files saved", "No problems", "Undo Save"],
    undone: ["Undone", "16 files moved to the Trash", "Save Photos"],
  }[app.run];
  $("line1").textContent = first;
  $("line2").textContent = second;
  $("go").textContent = button;
  $("go").classList.toggle("quiet", app.run === "saving" || app.run === "saved");
  $("progress").classList.toggle("on", app.run === "saving");
  $("progress").firstElementChild.style.transform = `scaleX(${app.done / 8})`;
}

function setApp(change) {
  Object.assign(app, change);
  $("one").hidden = app.view !== "photo";
  $("results").hidden = app.view !== "results";
  press(document.querySelectorAll(".views button"), (b) => b.dataset.view === app.view);
  press($("strip").querySelectorAll("button"), (b) => Number(b.dataset.photo) === app.photo);
  if ("step" in change || "photo" in change || "shut" in change) { drawChain(); drawStage(); }
  if ("run" in change || "done" in change) drawResults();
  drawBar();
}

function pressGo() {
  if (app.run === "saving") setApp({ run: "ready", done: 0 });
  else if (app.run === "saved") setApp({ run: "undone", done: 0 });
  else setApp(still || paused ? { run: "saved", done: 8, view: "results" } : { run: "saving", done: 0, view: "results" });
}

// The story, in seconds: walk the chain on one photo, look at the results, save, undo, next photo.
const STORY = {
  4: () => setApp({ step: 1 }), 9: () => setApp({ step: 2 }), 12: () => setApp({ step: 3 }), 17: () => setApp({ step: 5 }),
  21: () => setApp({ view: "results" }), 25: pressGo, 39: pressGo,
  44: () => { appTime = 0; split = 50; setApp({ view: "photo", run: "ready", done: 0, step: 0, photo: (app.photo + 1) % 8 }); },
};
let appTime = 0, appAuto = true;

function tickApp() {
  if (app.run === "saving") setApp(app.done < 7 ? { done: app.done + 1 } : { run: "saved", done: 8 });
  if (appAuto) STORY[++appTime]?.();
}

function startApp() {
  $("strip").innerHTML = PHOTOS.map((p, i) => `<button type="button" data-photo="${i}" aria-label="${p.name}.jpg" aria-pressed="false"><img src="${src(p, "orig")}" alt=""></button>`).join("");
  setApp({ step: 0, photo: 0, run: "ready", done: 0 });
  $("app").addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    appAuto = false; // The visitor has taken over.
    const { step, photo, view, branch } = button.dataset;
    if (step !== undefined) {
      const again = Number(step) === app.step && app.view === "photo"; // A click on the open step hides or shows its settings.
      setApp({ step: Number(step), view: "photo", folded: again && !app.folded });
      $("chain").querySelector(`[data-step="${step}"]`).focus({ preventScroll: true });
    } else if (branch) { // A click on the name of a branch hides or shows its steps.
      const open = button.getAttribute("aria-expanded") === "true";
      const shut = app.shut.filter((name) => name !== branch);
      if (!open) setApp({ shut });
      else setApp({ shut: [...shut, branch], ...(STEPS[app.step].branch === branch && { step: 1, folded: true }) });
      $("chain").querySelector(`[data-branch="${branch}"]`).focus({ preventScroll: true });
    } else if (photo !== undefined) setApp({ photo: Number(photo) });
    else if (view) setApp({ view });
    else pressGo();
  });
  $("stage").addEventListener("input", (event) => {
    appAuto = false;
    split = event.target.value;
    event.target.parentElement.style.setProperty("--x", `${split}%`);
  });
}

/* ---------- One photo, two versions ---------- */

let flowTime = 0, flowPhoto = 0;

function layer(box, photo) {
  // Two stacked images, so one can fade into the other.
  let [front, back] = box.children;
  if (!front) {
    box.innerHTML = '<img alt=""><img alt="">';
    [front, back] = box.children;
  }
  if (back.classList.contains("on")) [front, back] = [back, front];
  back.src = src(photo, box.dataset.pic);
  back.classList.add("on");
  front.classList.remove("on");
}

function drawFlow() {
  const flow = $("flow"), photo = PHOTOS[flowPhoto];
  flow.querySelectorAll("[data-at]").forEach((s) => s.classList.toggle("now", Number(s.dataset.at) === flowTime));
  const show = (kind) => {
    layer(flow.querySelector(`[data-pic=${kind}]`), photo);
    flow.querySelector(`[data-name=${kind}]`).textContent = `${photo.name}${kind === "orig" ? "" : `-${kind}`}.jpg`;
    const size = flow.querySelector(`[data-size=${kind}]`);
    if (size) size.textContent = px(photo.sizes[kind]);
  };
  flow.classList.toggle("busy", flowTime < 6); // The results stay hidden until this photo has been through every step.
  if (flowTime === 0) show("orig");
  if (flowTime === 6) { show("web"); show("social"); }
}

function tickFlow() {
  flowTime = (flowTime + 1) % 9;
  if (flowTime === 0) flowPhoto = (flowPhoto + 1) % 8;
  drawFlow();
}

function startFlow() {
  drawFlow();
  flowTime = 6; // Start with a finished photo, not empty boxes.
  drawFlow();
}

/* ---------- Before and after ---------- */

function startCompare() {
  const box = $("compare");
  box.querySelector("input").addEventListener("input", (event) => box.style.setProperty("--x", `${event.target.value}%`));
  $("picks").addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    $("after").src = `img/look-${button.dataset.look}.webp`;
    press($("picks").querySelectorAll("button"), (b) => b === button);
  });
}

/* ---------- Undo ---------- */

let undoState = "ready", undoTime = 0, undoAuto = true;

function setUndo(state) {
  const replaced = (s) => s === "saved";
  const changed = replaced(state) !== replaced(undoState);
  undoState = state;
  const [first, second, button] = {
    ready: ["8 files replaced", "You will be asked first", "Save Photos"],
    ask: ["8 files replaced", "You will be asked first", "Save Photos"],
    saved: ["8 files saved", "No problems", "Undo Save"],
    undone: ["Undone", "8 originals put back", "Save Photos"],
  }[state];
  $("u1").textContent = first;
  $("u2").textContent = second;
  $("ugo").textContent = button;
  $("ugo").classList.toggle("quiet", state === "saved");
  $("ask").classList.toggle("on", state === "ask");
  $("ask").inert = state !== "ask";
  $("unote").textContent = replaced(state) ? "Cropped, warmed and watermarked" : "Eight originals";
  if (changed) $("ugrid").querySelectorAll(".pic").forEach((box, i) => { box.dataset.pic = replaced(state) ? "web" : "orig"; layer(box, PHOTOS[i]); });
}

function tickUndo() {
  if (!undoAuto) return;
  undoTime = (undoTime + 1) % 19;
  const state = { 4: "ask", 7: "saved", 13: "undone", 0: "ready" }[undoTime];
  if (state) setUndo(state);
}

function startUndo() {
  $("ugrid").innerHTML = '<div class="pic" data-pic="orig"></div>'.repeat(8) + '<div class="note" id="unote"></div>';
  $("ugrid").querySelectorAll(".pic").forEach((box, i) => layer(box, PHOTOS[i]));
  setUndo("ready");
  const act = (id, next) => $(id).addEventListener("click", () => { undoAuto = false; setUndo(next()); });
  act("ugo", () => (undoState === "saved" ? "undone" : "ask"));
  act("uno", () => "ready");
  act("uyes", () => "saved");
  $("ugo").addEventListener("click", () => { if (undoState === "ask") $("uno").focus({ preventScroll: true }); });
  for (const id of ["uno", "uyes"]) $(id).addEventListener("click", () => $("ugo").focus({ preventScroll: true }));
}

/* ---------- The clock ---------- */

let paused = still;

function startClock() {
  if (still) { $("pause").hidden = true; return; }
  $("pause").addEventListener("click", () => {
    paused = !paused;
    $("pause").textContent = paused ? "Play previews" : "Pause previews";
    if (!paused) { appAuto = undoAuto = true; appTime = 43; undoTime = 18; } // Start each story again.
  });
  setInterval(() => {
    if (document.hidden || paused) return;
    tickApp(); tickFlow(); tickUndo();
  }, 1000);
}

/* ---------- Downloads ---------- */

const REPO = "TariqMK/SnapBelt";
const ASSET = { windows: /windows-x64\.exe$/i, macos: /macos-arm64\.zip$/i, linux: /linux-x64\.tar\.gz$/i };
const OS_NAME = { windows: "Windows", macos: "macOS", linux: "Linux" };

function detectOS() {
  const platform = (navigator.userAgentData?.platform || navigator.platform || "").toLowerCase();
  const ua = navigator.userAgent.toLowerCase();
  if (/android|iphone|ipad|ipod/.test(ua) || (platform.includes("mac") && navigator.maxTouchPoints > 1)) return null; // Phones and tablets.
  if (platform.includes("win")) return "windows";
  if (platform.includes("mac")) return "macos";
  if (platform.includes("linux")) return "linux";
  return null;
}

async function wireDownloads() {
  const os = detectOS();
  const hero = $("hero-download");
  const card = (key) => document.querySelector(`.platform[data-os="${key}"]`);
  if (os) {
    hero.textContent = `Download for ${OS_NAME[os]}`;
    card(os).classList.add("detected");
  }
  try {
    const res = await fetch(`https://api.github.com/repos/${REPO}/releases/latest`, { headers: { Accept: "application/vnd.github+json" } });
    if (!res.ok) return;
    const rel = await res.json();
    for (const [key, pattern] of Object.entries(ASSET)) {
      const asset = rel.assets?.find((a) => pattern.test(a.name));
      if (!asset) continue;
      card(key).querySelector(".btn").href = asset.browser_download_url;
      card(key).querySelector(".size").textContent = `${(asset.size / 1048576).toFixed(0)} MB`;
      if (key === os) hero.href = asset.browser_download_url;
    }
    const date = new Date(rel.published_at).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
    $("dl-version").textContent = `${rel.tag_name} · released ${date}`;
    $("hero-meta").textContent = `${rel.tag_name} · Free · Offline · No tracking`;
  } catch {
    // Offline, rate-limited or no release yet: the links still open the Releases page.
  }
}

startApp();
startFlow();
startCompare();
startUndo();
startClock();
wireDownloads();
