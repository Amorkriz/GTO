import {actionNames, adviceContext, createTracking} from "./tracking.js";

const $ = (id) => document.getElementById(id);
const streetNames = {preflop: "翻牌前", flop: "翻牌圈", turn: "转牌圈", river: "河牌圈", unknown: "街道未知"};
const tabId = crypto.randomUUID();
const history = [];
let token = "";
let ready = false;
let source = null;
let selection = 0;
let choosing = false;
let job = null;
let latest = null;
let mini = null;
let shortcutActive = false;
let events;
let liveState = null;
let attachInitial = true;
let recordedDecision = "";

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function message(id, text = "") {
  $(id).textContent = text;
  $(id).hidden = !text;
}

function clock(time) {
  return new Date(time).toLocaleTimeString("zh-CN", {hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit"});
}

async function refreshStatus() {
  try {
    const response = await fetch("/api/status", {cache: "no-store"});
    if (!response.ok) throw new Error();
    const status = await response.json();
    token = status.token;
    ready = status.ready;
    $("mirror").hidden = !status.nativeMirror;
    $("service-text").textContent = ready ? "ChatGPT 已连接" : "Codex 需要登录";
  } catch {
    ready = false;
    $("service-text").textContent = "本机服务离线";
  }
  $("service").className = "service " + (ready ? "ready" : "offline");
}

async function post(path, body, options = {}, retry = true) {
  if (!token) await refreshStatus();
  const response = await fetch("/api/" + path, {
    method: "POST", headers: {"Content-Type": "application/json", "X-GTO-Session": token},
    body: JSON.stringify(body), ...options,
  });
  if (response.status === 403 && retry) {
    await refreshStatus();
    return post(path, body, options, false);
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求失败，请重试。");
  return data;
}

function shortcutHint() {
  const hint = $("shortcut-hint");
  const text = !source ? "选定牌桌后启用快捷键" : shortcutActive ? "Mac 全局快捷键，在牌桌窗口也能分析" : "当前页面快捷键；也可以点击分析按钮";
  hint.title = text;
  hint.setAttribute("aria-label", "快速分析，Option Shift A。" + text);
  $("shortcut-scope").textContent = source ? (shortcutActive ? "全局快捷键" : "页内快捷键") : "快速分析";
}

async function armShortcut() {
  const current = source;
  try {
    const reply = await post("shortcut", {tab: tabId, active: Boolean(current)});
    if (source === current) shortcutActive = Boolean(reply.global);
  } catch {
    shortcutActive = false;
  }
  shortcutHint();
}

function connectEvents() {
  events = new EventSource("/api/events?tab=" + encodeURIComponent(tabId));
  events.onmessage = ({data}) => {
    if (data === "analyze" && source) analyze();
    if (data === "connected" && source) armShortcut();
    if (data === "inactive") { shortcutActive = false; shortcutHint(); }
  };
  events.onerror = () => { shortcutActive = false; shortcutHint(); };
}

function stopSource() {
  if (source?.stream) {
    for (const track of source.stream.getTracks()) { track.onended = null; track.stop(); }
  }
  if (source?.url) URL.revokeObjectURL(source.url);
  $("live").srcObject = null;
  $("still").removeAttribute("src");
}

function sourceView() {
  const live = source?.kind === "live";
  $("empty-preview").hidden = Boolean(source);
  $("live").hidden = !live;
  $("still").hidden = !source?.image;
  $("active-tools").hidden = !source;
  $("image-types").hidden = Boolean(source);
  $("media-caption").hidden = !source;
  $("source-state").classList.toggle("live", Boolean(source));
  $("source-state-text").textContent = live ? (source.track.muted ? "共享已暂停" : "实时画面") :
    source?.kind === "mirror" ? (liveState ? "镜像已连接 · 持续采集" : "镜像已连接") : source ? "已导入" : "未连接";
  $("source-label").textContent = source?.name || "";
  const w = live ? $("live").videoWidth : source?.kind === "mirror" && liveState?.size ? liveState.size[0] : source?.image.naturalWidth;
  const h = live ? $("live").videoHeight : source?.kind === "mirror" && liveState?.size ? liveState.size[1] : source?.image.naturalHeight;
  $("source-size").textContent = w && h ? w + " × " + h : "";
  shortcutHint();
}

function installSource(next) {
  const previous = source;
  cancelAnalysis();
  stopSource();
  source = next;
  latest = null;
  $("note").value = "";
  message("source-error");
  message("analysis-error");
  if (source?.kind === "live") $("live").srcObject = source.stream;
  if (source?.image) $("still").src = source.image.src;
  sourceView();
  renderAdvice();
  armShortcut();
  tracking.change(previous, next);
}

async function chooseTable() {
  if (choosing) return false;
  if (!navigator.mediaDevices?.getDisplayMedia) {
    message("source-error", "此浏览器不支持选择窗口。请在 Mac 的 Chrome 中打开本页，或导入牌桌截图。");
    return false;
  }
  choosing = true;
  const revision = ++selection;
  let stream;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({
      video: {width: {ideal: 3840}, height: {ideal: 2160}, frameRate: {ideal: 5, max: 12}},
      audio: false, selfBrowserSurface: "exclude", surfaceSwitching: "include",
    });
    if (selection !== revision) { stream.getTracks().forEach((t) => t.stop()); return false; }
    const track = stream.getVideoTracks()[0];
    if (!track) throw new Error("没有找到共享画面。");
    const kind = track.getSettings().displaySurface;
    installSource({kind: "live", stream, track, name: ({browser: "网页标签页", window: "应用窗口", monitor: "显示器"})[kind] || "共享画面"});
    track.onended = () => {
      if (source?.track === track) {
        ++selection; installSource(null);
        message("source-error", "牌桌共享已结束。需要时可重新选择窗口。");
      }
    };
    track.onmute = track.onunmute = sourceView;
    await $("live").play();
    sourceView();
    return Boolean(source?.track === track);
  } catch (err) {
    if (stream && stream === source?.stream) installSource(null);
    else stream?.getTracks().forEach((t) => t.stop());
    message("source-error", err.name === "NotAllowedError"
      ? "未取得共享画面。可以重新选择牌桌；若系统阻止共享，请检查浏览器的屏幕录制权限。"
      : "无法打开共享选择器。可以点「连接 iPhone 镜像」，或在 Chrome 中重新选择牌桌标签页。");
    return false;
  } finally { choosing = false; }
}

async function importFile(file) {
  if (!file) return;
  const revision = ++selection;
  if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 32 * 1024 * 1024) {
    message("source-error", "请选择小于 32 MB 的 PNG、JPG 或 WebP 图片。");
    return;
  }
  const url = URL.createObjectURL(file);
  const image = new Image();
  image.src = url;
  try {
    await image.decode();
    if (revision !== selection) { URL.revokeObjectURL(url); return; }
    installSource({kind: "image", url, image, name: file.name || "粘贴的截图"});
  } catch {
    URL.revokeObjectURL(url);
    message("source-error", "图片无法打开，请重新选择截图。");
  }
}

async function pasteImage() {
  try {
    const items = await navigator.clipboard.read();
    for (const item of items) {
      const type = item.types.find((t) => ["image/png", "image/jpeg", "image/webp"].includes(t));
      if (type) { await importFile(await item.getType(type)); return; }
    }
    message("source-error", "剪贴板里没有图片。复制牌桌截图后按 ⌘V 粘贴。");
  } catch {
    message("source-error", "请在这个页面按 ⌘V 粘贴截图，或点「导入截图」。");
  }
}

async function readMirrorImage(options) {
  const data = await post("mirror-frame", {}, options);
  const image = new Image();
  image.src = data.image;
  await image.decode();
  return image;
}

async function connectMirror() {
  if (choosing) return;
  choosing = true;
  const revision = ++selection;
  try {
    const image = await readMirrorImage();
    if (selection === revision) installSource({kind: "mirror", image, name: "iPhone 镜像"});
  } catch (err) {
    if (selection === revision) message("source-error", err.message);
  } finally { choosing = false; }
}

async function captureFrame(current, signal) {
  let bitmap;
  let drawable;
  if (current.kind === "mirror") {
    drawable = await readMirrorImage({signal});
    if (source !== current || signal.aborted) throw new DOMException("分析已取消", "AbortError");
    current.image = drawable;
    $("still").src = drawable.src;
    sourceView();
  } else if (current.kind === "image") drawable = current.image;
  else {
    if (current.track.readyState !== "live" || current.track.muted) throw new Error("牌桌共享已暂停，请恢复共享后再试。");
    if (window.ImageCapture) {
      const grab = new ImageCapture(current.track).grabFrame();
      let timeout;
      try {
        bitmap = await Promise.race([grab, new Promise((_, reject) => {
          timeout = setTimeout(() => reject(new Error("timeout")), 1200);
        })]);
      } catch { grab.then((lateFrame) => lateFrame.close()).catch(() => {}); }
      finally { clearTimeout(timeout); }
    }
    drawable = bitmap || $("live");
  }
  try {
    const w = drawable.videoWidth || drawable.naturalWidth || drawable.width;
    const h = drawable.videoHeight || drawable.naturalHeight || drawable.height;
    if (!w || !h) throw new Error("正在接收第一帧，请稍后再按分析。");
    const scale = Math.min(1, 2560 / Math.max(w, h));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(w * scale));
    canvas.height = Math.max(1, Math.round(h * scale));
    const ctx = canvas.getContext("2d", {alpha: false});
    ctx.drawImage(drawable, 0, 0, canvas.width, canvas.height);
    const image = canvas.width * canvas.height <= 1024 * 1024
      ? canvas.toDataURL("image/png") : canvas.toDataURL("image/jpeg", .97);
    const thumb = document.createElement("canvas");
    const ratio = Math.min(1, 620 / Math.max(canvas.width, canvas.height));
    thumb.width = Math.max(1, Math.round(canvas.width * ratio));
    thumb.height = Math.max(1, Math.round(canvas.height * ratio));
    thumb.getContext("2d").drawImage(canvas, 0, 0, thumb.width, thumb.height);
    return {image, thumb: thumb.toDataURL("image/jpeg", .74)};
  } finally { bitmap?.close(); }
}

function cancelAnalysis() {
  if (!job) return;
  const current = job;
  job = null;
  clearInterval(current.timer);
  current.controller.abort();
  if (current.sent) post("cancel", {id: current.id}, {keepalive: true}).catch(() => {});
  renderAdvice();
}

async function analyze() {
  if (job || choosing) return;
  message("analysis-error");
  if (liveState && source?.kind !== "image") {
    try { await tracking.advice($("note").value.trim()); }
    catch (err) { message("analysis-error", err.message); }
    return;
  }
  if (!source && !(await chooseTable())) return;
  if (job || !source) return;
  const current = {id: crypto.randomUUID(), controller: new AbortController(), start: Date.now(), sent: false, phase: "ocr"};
  const currentSource = source;
  const note = $("note").value.trim();
  job = current;
  latest = null;
  current.timer = setInterval(renderAdvice, 500);
  renderAdvice();
  try {
    const frame = await captureFrame(currentSource, current.controller.signal);
    if (current !== job || source !== currentSource) return;
    const captured = Date.now();
    current.sent = true;
    const options = {signal: current.controller.signal};
    const reading = await post("recognize", {id: current.id, image: frame.image}, options);
    if (job !== current || source !== currentSource) return;
    latest = {result: {...reading, action: "unclear", amount: "", reason: reading.problem || "已识别牌面，尚未取得模型建议。"},
      reading, elapsed: (Date.now() - current.start) / 1000, modelSeconds: null,
      time: captured, thumb: frame.thumb, note};
    if (!reading.problem) {
      if (!ready) await refreshStatus();
      if (job !== current) return;
      if (!ready) throw new Error("本机 OCR 已完成。请通过 codex login 登录后重试。");
      current.phase = "model";
      renderAdvice();
      const data = await post("analyze", {id: current.id, note}, options);
      if (job !== current || source !== currentSource) return;
      latest.result = data.result;
      latest.modelSeconds = data.model_seconds;
    }
    latest.elapsed = (Date.now() - current.start) / 1000;
    history.unshift(latest);
    history.splice(12);
    if ($("note").value.trim() === note) $("note").value = "";
    renderHistory();
  } catch (err) {
    if (job === current && err.name !== "AbortError") {
      message("analysis-error", err instanceof TypeError ? "连接本机服务失败，请检查服务后重试。" : err.message);
    }
  } finally {
    clearInterval(current.timer);
    if (job === current) { job = null; renderAdvice(); }
  }
}

function formatTimings(entry) {
  const ocr = "本地 OCR " + entry.reading.seconds.toFixed(3) + " 秒";
  const gpt = entry.modelSeconds == null ? (entry.reading.problem ? "GPT 未调用" : "GPT 尚无结果")
    : "GPT " + entry.modelSeconds.toFixed(2) + " 秒";
  return ocr + " · " + gpt + " · 总计 " + entry.elapsed.toFixed(2) + " 秒";
}

function renderAdvice() {
  const live = source?.kind !== "image" && liveState;
  const turn = live?.decision;
  const busy = ["queued","thinking"].includes(turn?.phase);
  const result = live ? (turn?.result || turn?.reading || live.hand) : latest?.result;
  const seconds = job ? Math.floor((Date.now() - job.start) / 1000) : 0;
  const action = live ? (busy ? "正在分析" : turn?.result ? actionNames[turn.result.action] : turn ? "轮到你行动" : "跟踪牌局中")
    : job ? (job.phase === "ocr" ? "正在识别" : "正在分析") : result ? actionNames[result.action] : "等待分析";
  const reason = live ? (turn?.result?.reason || turn?.error || (busy ? "正在结合本手行动和对手历史分析。" : turn ? "已确认行动按钮，可以请求建议。" : "等待轮到你行动。"))
    : job ? (job.phase === "ocr" ? "Mac 正在识别手牌、公共牌和操作按钮…" : "牌面已识别，正在等 ChatGPT 根据文字给出建议。")
    : result?.reason || "截取牌桌后，这里会显示建议和理由。";
  $("suggestion").classList.toggle("busy", Boolean(job) || busy);
  $("suggestion-label").textContent = live ? (turn ? "本次决策 · "+clock(turn.time*1000) : "当前牌局") : latest ? "本帧建议 · " + clock(latest.time) : "推荐行动";
  $("action").textContent = action;
  $("reason").textContent = reason;
  $("amount").textContent = job ? seconds + "s" : result?.amount || "";
  for (const [id, key] of [["hero", "hero"], ["board", "board"], ["pot", "pot"], ["to-call", "to_call"]]) {
    $(id).textContent = result?.[key] || (key === "board" && result?.street === "preflop" ? "翻牌前" : "—");
  }
  const hand = (live ? turn?.reading.made_hand : latest?.reading.made_hand) || "";
  $("made-hand").textContent = hand;
  $("made-hand-row").hidden = !hand;
  message("timings", live ? (turn?.model_seconds != null ? "ChatGPT "+turn.model_seconds.toFixed(2)+" 秒" : "")
    : latest ? (job ? "本地 OCR " + latest.reading.seconds.toFixed(3) + " 秒" : formatTimings(latest)) : "");
  $("ocr-details").hidden = live ? !turn : !latest;
  $("ocr-text").textContent = live ? (turn?.reading.text || "") : latest ? latest.reading.text + (latest.note ? "\n玩家补充 " + latest.note : "") : "";
  $("analyze-label").textContent = live ? (busy ? "正在分析" : !turn ? "等待行动时机" : turn.result ? "已分析当前决策" : "分析当前决策")
    : job ? "分析中 · " + seconds + " 秒" : "分析当前牌局";
  $("analyze").disabled = Boolean(job) || Boolean(live && (!turn || busy || turn.result));
  $("cancel").hidden = !job;
  const imageError = $("analysis-error").textContent;
  const hasImageAdvice = latest?.modelSeconds != null;
  tracking.showSnapshot(source?.kind === "image" ? {
    mode:job ? "pending" : imageError ? "error" : hasImageAdvice && result?.action !== "unclear" ? "current" : "waiting",
    status:"导入截图", action:imageError && !job ? "分析失败" : action, amount:job ? "" : result?.amount,
    reason:imageError || (job || latest ? reason : ""), context:latest ? adviceContext(null,latest.reading,latest.time/1000) : "",
    button:!job && !hasImageAdvice ? "分析截图" : "",
  } : null);
  updateMini();
}

function renderHistory() {
  const body = $("history-body");
  body.replaceChildren();
  $("count").textContent = history.length;
  $("clear").disabled = !history.length;
  if (!history.length) {
    const empty = element("div", undefined, "history-empty");
    empty.append(element("span", undefined, "history-line"), element("span", "本次还没有分析记录"), element("span", undefined, "history-line"));
    body.append(empty);
    return;
  }
  for (const entry of history) {
    const row = element("button", undefined, "history-item");
    row.type = "button";
    row.append(element("time", clock(entry.time)), element("span", streetNames[entry.result.street], "record-street"),
      element("strong", actionNames[entry.result.action]), element("span", entry.result.reason, "record-brief"),
      element("span", "›", "record-open"));
    row.addEventListener("click", () => openRecord(entry));
    body.append(row);
  }
}

function openRecord(entry) {
  const image = element("img");
  if (entry.thumb) { image.src = entry.thumb; image.alt = "本次分析使用的牌桌截图"; }
  else image.hidden = true;
  const r = entry.result;
  const title = actionNames[r.action] + (r.amount ? " · " + r.amount : "");
  const parts = [image, element("h3", title), element("p", r.reason),
    element("p", "手牌 " + (r.hero || "—") + "　公共牌 " + (r.board || "—")),
    element("p", "底池 " + (r.pot || "—") + "　需跟注 " + (r.to_call || "—")), element("p", formatTimings(entry))];
  if (entry.reading.made_hand) parts.push(element("p", "本机算出的牌型 · " + entry.reading.made_hand));
  if (entry.note) parts.push(element("p", "补充信息 · " + entry.note));
  $("record-content").replaceChildren(...parts);
  $("record-title").textContent = streetNames[r.street] + " · " + clock(entry.time);
  $("record-dialog").showModal();
}

function updateMini() {
  if (!mini || mini.closed) return;
  const doc = mini.document;
  if (!doc.getElementById("mini-action")) return;
  doc.getElementById("mini-time").textContent = latest ? clock(latest.time) : "";
  doc.getElementById("mini-action").textContent = $("action").textContent + " " + $("amount").textContent;
  doc.getElementById("mini-reason").textContent = $("analysis-error").textContent || $("reason").textContent;
  doc.getElementById("mini-run").disabled = $("analyze").disabled || !source;
  doc.getElementById("mini-run").textContent = $("analyze-label").textContent;
}

async function toggleMini() {
  if (mini && !mini.closed) { mini.close(); return; }
  try {
    mini = await window.documentPictureInPicture.requestWindow({width: 315, height: 205});
    const doc = mini.document;
    doc.documentElement.lang = "zh-CN"; doc.title = "GTO Desk · 悬浮分析";
    const styles = doc.createElement("link"); styles.rel = "stylesheet"; styles.href = new URL("/style.css", location.href).href;
    doc.head.append(styles);
    doc.body.className = "mini";
    const header = element("div", undefined, "mini-title");
    const time = element("span"); time.id = "mini-time";
    header.append(element("strong", "♠  GTO Desk"), time);
    const action = element("h1"); action.id = "mini-action";
    const reason = element("p"); reason.id = "mini-reason";
    const button = element("button", "分析当前牌局", "btn btn-lime"); button.id = "mini-run"; button.type = "button";
    button.addEventListener("click", analyze);
    doc.body.append(header, action, reason, button);
    $("float").lastChild.textContent = "收起";
    mini.addEventListener("pagehide", () => { mini = null; $("float").lastChild.textContent = "悬浮"; }, {once: true});
    updateMini();
  } catch { message("analysis-error", "此处无法打开悬浮窗，请在 Chrome 中打开工作台后重试。"); }
}

const tracking = createTracking({post, owner:tabId, getToken:() => token, source:() => source, analyzeImage:analyze,
  fallbackFrame:async item => (await captureFrame(item, new AbortController().signal)).image,
  onState(state) {
    liveState = state;
    if (attachInitial && !source && state?.source === "mirror") {
      source = {kind:"mirror", name:"iPhone 镜像", image:new Image()};
      armShortcut();
    }
    attachInitial = false;
    if (source?.kind === "mirror" && state?.source === "mirror" && state.preview &&
        $("still").getAttribute("src") !== state.preview) {
      source.image.onload = sourceView;
      source.image.src = state.preview;
      $("still").src = state.preview;
    }
    const turn = state?.decision;
    if (turn?.phase === "done" && turn.id !== recordedDecision) {
      recordedDecision = turn.id;
      history.unshift({result:turn.result, reading:turn.reading, time:turn.time*1000,
        modelSeconds:turn.model_seconds, elapsed:turn.reading.seconds+turn.model_seconds, thumb:"", note:turn.note});
      history.splice(12);
      renderHistory();
    }
    sourceView();
    renderAdvice();
  }});

$("connect").addEventListener("click", chooseTable);
$("mirror").addEventListener("click", connectMirror);
$("replace").addEventListener("click", chooseTable);
$("disconnect").addEventListener("click", () => { ++selection; installSource(null); });
$("live").addEventListener("resize", sourceView);
$("import").addEventListener("click", () => $("file").click());
$("file").addEventListener("change", () => { importFile($("file").files[0]); $("file").value = ""; });
$("paste").addEventListener("click", pasteImage);
document.addEventListener("paste", (event) => {
  const file = [...(event.clipboardData?.items || [])].find((item) => item.type.startsWith("image/"))?.getAsFile();
  if (file) { event.preventDefault(); importFile(file); }
});
const stage = $("stage");
for (const name of ["dragenter", "dragover"]) stage.addEventListener(name, (event) => {
  event.preventDefault(); stage.classList.add("dragging");
});
stage.addEventListener("dragleave", (event) => { if (!stage.contains(event.relatedTarget)) stage.classList.remove("dragging"); });
stage.addEventListener("drop", (event) => {
  event.preventDefault(); stage.classList.remove("dragging"); importFile(event.dataTransfer.files[0]);
});
$("analyze").addEventListener("click", analyze);
$("cancel").addEventListener("click", cancelAnalysis);
$("clear").addEventListener("click", () => { history.length = 0; renderHistory(); });
$("close-dialog").addEventListener("click", () => $("record-dialog").close());
$("record-dialog").addEventListener("close", () => $("record-content").replaceChildren());
$("float").hidden = !("documentPictureInPicture" in window);
$("float").addEventListener("click", toggleMini);
document.addEventListener("keydown", (event) => {
  if (event.repeat || !source || event.code !== "KeyA" || !event.altKey || !event.shiftKey || event.ctrlKey || event.metaKey) return;
  event.preventDefault();
  if (!shortcutActive) analyze();
});
function updateNav() {
  for (const link of document.querySelectorAll(".nav-link")) {
    const active = link.hash === (location.hash || "#workspace");
    link.classList.toggle("active", active);
    if (active) link.setAttribute("aria-current", "location"); else link.removeAttribute("aria-current");
  }
}
window.addEventListener("hashchange", updateNav);
window.addEventListener("focus", refreshStatus);
window.addEventListener("pageshow", (event) => { if (event.persisted) location.reload(); });
window.addEventListener("pagehide", () => {
  tracking.leave(); cancelAnalysis(); stopSource(); mini?.close(); events?.close();
  if (source && token) post("shortcut", {tab: tabId, active: false}, {keepalive: true}).catch(() => {});
});
updateNav();
refreshStatus().then(() => { connectEvents(); tracking.poll(); });
