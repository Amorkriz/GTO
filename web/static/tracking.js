const byId = id => document.getElementById(id);
const streets = {preflop:"翻牌前", flop:"翻牌", turn:"转牌", river:"河牌"};
const moves = {fold:"弃牌", check:"过牌", call:"跟注", bet:"下注", raise:"加注", allin:"全下"};
export const actionNames = {...moves, all_in:"全下", unclear:"信息不足"};

export function adviceContext(number, reading, time) {
  const date = time && new Date(time*1000);
  const stamp = date && date.toLocaleTimeString("zh-CN", {hour12:false});
  const dated = date && date.toDateString() !== new Date().toDateString()
    ? date.toLocaleDateString("zh-CN")+" "+stamp : stamp;
  return [number && "第 "+number+" 手", streets[reading?.street],
    reading?.hero && "手牌 "+reading.hero, reading?.board && "公共牌 "+reading.board, dated].filter(Boolean).join(" · ");
}

export function trackingAdviceView(state, last, offline = false) {
  const hand = state?.hand;
  const turn = !offline && !state?.gap && state?.decision;
  if (turn) {
    const context = adviceContext(hand?.number, turn.reading, turn.time);
    if (turn.phase === "done" && turn.result) {
      const r = turn.result;
      return {mode:r.action === "unclear" ? "waiting" : "current", status:"本次行动", action:actionNames[r.action],
        amount:r.amount, reason:r.reason, context};
    }
    if (turn.phase === "error") return {mode:"error", status:"本次行动", action:"分析失败", reason:turn.error, context, button:"重试分析"};
    if (turn.phase === "ready") return {mode:"pending", status:"本次行动", action:"轮到你行动", context, button:"请求本次建议"};
    return {mode:"pending", status:"本次行动", action:"AI 正在分析…", context};
  }
  const finishing = !offline && state?.review_pending;
  if (finishing && !last) return {mode:"pending", status:"上次行动 · 回看", action:"等待上一条分析返回",
    context:adviceContext(finishing.number, finishing, finishing.time)};
  if (last) {
    const r = last.result;
    return {mode:"past", status:"上次建议 · 回看", action:actionNames[r.action], amount:r.amount, reason:r.reason,
      context:adviceContext(last.number, r, last.time)};
  }
  if (offline) return {mode:"waiting", status:"正在重连", action:"等待连接工作台"};
  if (!state) return {mode:"waiting", status:"未采集", action:"等待连接牌桌"};
  if (state.gap) return {mode:"waiting", status:"采集间断", action:"等待清晰牌桌"};
  if (!state.auto) return {mode:"waiting", status:"自动分析已关闭", action:"等待轮到你", reason:"轮到你时，可在这里请求建议。"};
  return {mode:"waiting", status:"自动分析已开启", action:"等待轮到你", reason:"识别到行动按钮后，建议会自动显示在这里。"};
}

function textNode(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}
function info(id, text) {
  const node = byId(id);
  node.textContent = text;
  node.hidden = !text;
}
function row(title, text) {
  const div = document.createElement("div");
  div.className = "tracking-row";
  div.append(textNode("strong", title), textNode("span", text));
  return div;
}
function options(select, choices, placeholder) {
  const previous = select.value;
  const signature = JSON.stringify(choices);
  if (signature === select.dataset.choices) return;
  select.dataset.choices = signature;
  select.replaceChildren(new Option(placeholder, ""), ...choices.map(([id, label]) => new Option(label, id)));
  if (choices.some(([id]) => id === previous)) select.value = previous;
}

export function createTracking({post, owner, getToken, source, fallbackFrame, analyzeImage, onState}) {
  let current = null;
  let lastAdvice = null;
  let snapshotView = null;
  let webWorker = null, clone = null, generation = 0, statusVersion = 0, serial = Promise.resolve();
  let catalogRefresh = 0, lastHand = null, displayedHand = null, bindTarget = null, lastProfile = null, localError = "";

  function stopFrames() {
    generation++;
    webWorker?.terminate();
    webWorker = null;
    clone?.stop();
    clone = null;
  }
  function webFrames(trackSource, run) {
    stopFrames();
    const rev = generation;
    async function fallback() {
      let seq = Math.max(1, Date.now());
      while (rev === generation && trackSource.track.readyState === "live") {
        try {
          const image = await fallbackFrame(trackSource);
          if (rev !== generation) break;
          await post("live/frame", {run, owner, seq:++seq, image});
          localError = "";
        } catch (err) { localError = err.message; }
        await new Promise(resolve => setTimeout(resolve, 250));
      }
    }
    try {
      clone = trackSource.track.clone();
      webWorker = new Worker("/capture-worker.js");
      const resume = () => {
        if (rev !== generation || !webWorker) return;
        webWorker.terminate();
        webWorker = null;
        clone?.stop();
        clone = null;
        fallback();
      };
      webWorker.onmessage = ({data}) => { if (rev === generation) { localError = data.error || ""; resume(); } };
      webWorker.onerror = resume;
      const config = {run, owner, token:getToken()};
      if (window.MediaStreamTrackProcessor) {
        config.stream = new MediaStreamTrackProcessor({track:clone, maxBufferSize:1}).readable;
        webWorker.postMessage(config, [config.stream]);
      } else {
        config.track = clone;
        webWorker.postMessage(config, [clone]);
      }
    } catch {
      webWorker?.terminate();
      webWorker = null;
      clone?.stop();
      clone = null;
      fallback();
    }
  }

  async function start(item) {
    const kind = item?.kind === "mirror" ? "mirror" : item?.kind === "live" ? "web" : "";
    if (!kind) return;
    const state = await post("live/start", {source:kind, owner, run:current?.run, auto:byId("auto-advice").checked});
    apply(state);
    if (kind === "web" && source() === item) webFrames(item, state.run);
  }
  async function stop() {
    stopFrames();
    const run = current?.run;
    if (run) await post("live/stop", {run});
    apply({run:null});
  }
  function change(previous, next) {
    stopFrames();
    serial = serial.catch(() => {}).then(async () => {
      if (source() !== next) return;
      if (previous && previous !== next && current?.run) await stop();
      if (next?.kind === "mirror" || next?.kind === "live") await start(next);
    }).catch(err => { localError = err.message; info("tracking-error",localError); });
  }
  function renderHand(hand) {
    displayedHand = hand;
    byId("seat-binding").hidden = !hand;
    const selected = byId("hand-picker").value;
    const signature = selected+" "+JSON.stringify(hand);
    if (lastHand === signature) return;
    lastHand = signature;
    const list = byId("hand-timeline");
    list.replaceChildren();
    const saved = selected && hand?.id === selected && hand.last_advice;
    const review = byId("hand-last-advice");
    review.hidden = !saved;
    if (saved) {
      const r = saved.result;
      review.textContent = "本手最近的 AI 建议 · "+adviceContext(saved.number,r,saved.time)+"　"+
        [actionNames[r.action], r.amount, r.reason].filter(Boolean).join("　");
    }
    byId("hand-amounts").hidden = !hand?.samples?.length;
    const amounts = byId("amount-history");
    amounts.replaceChildren();
    if (!hand) {
      byId("hand-summary").textContent = current?.run ? "采集中，等待确认一手牌。" : "连接镜像或网页牌桌即可开始连续采集。";
      byId("seat-roster").textContent = "尚未确认本手对手。";
      return;
    }
    byId("hand-summary").textContent = "第 " + hand.number + " 手 · " + (hand.ended || streets[hand.street]) +
      " · 手牌 " + (hand.hero || "未读清") + (hand.board ? " · 公共牌 " + hand.board : "") +
      (hand.interrupted ? " · 本手有未观测时段" : "");
    for (const [key, label] of Object.entries(streets)) {
      if (!(key in hand.streets)) continue;
      const groups = [];
      for (const e of hand.events.filter(e => e.street === key)) {
        const action = (e.seat ? e.seat+"号" : "我") + moves[e.action] +
          (e.amount != null && ["bet","call","raise"].includes(e.action) ? " "+e.amount : "");
        if (groups.length && groups[groups.length-1].frame === e.frame) groups[groups.length-1].actions.push(action);
        else groups.push({frame:e.frame, actions:[action]});
      }
      list.append(row(label, (hand.streets[key] ? hand.streets[key]+"　" : "") +
        (groups.map(g => g.actions.join(" / ")).join(" → ") || "尚无已确认行动")));
    }
    for (const s of hand.samples || []) {
      const parts = [];
      if (s.pot != null) parts.push("底池 "+s.pot);
      for (const [field,label] of [["bets","投入至"],["stacks","后手"]]) {
        for (const [seat,amount] of Object.entries(s[field] || {})) parts.push((seat === "0" ? "我" : seat+"号")+label+" "+amount);
      }
      amounts.append(row(streets[s.street], parts.join("　")));
    }
    const roster = byId("seat-roster");
    roster.replaceChildren(textNode("span", hand.roster.length ? "本手对手　" : "本手尚无已确认昵称。"));
    for (const player of hand.roster) {
      const button = textNode("button", player.seat+"号 "+player.name+(player.uid ? " · ID 已确认" : ""));
      button.type = "button";
      button.className = "roster-player";
      button.onclick = async () => {
        const data = await post("profiles", {account:player.key});
        renderAccounts(data.accounts);
        byId("opponent-picker").value = player.key;
        renderProfile(data.profile);
      };
      roster.append(button);
    }
  }
  function renderAccounts(accounts) {
    byId("opponent-count").textContent = accounts.length;
    options(byId("opponent-picker"), accounts.map(p => [p.key,p.name+" · "+(p.uid ? "ID "+p.uid : "本桌昵称")+" · "+p.hands+"手"]), "选择对手");
  }
  function renderProfile(profile) {
    const panel = byId("opponent-stats");
    if ((profile?.key || "") !== panel.dataset.account) byId("account-id").value = "";
    panel.dataset.account = profile?.key || "";
    const signature = JSON.stringify(profile);
    if (lastProfile === signature) return;
    lastProfile = signature;
    panel.replaceChildren();
    byId("bind-account").hidden = !profile || Boolean(profile.uid);
    if (!profile) {
      panel.textContent = "选择对手查看各街行动。确认 WPK ID 后可跨桌合并。";
      return;
    }
    panel.append(textNode("p", profile.name+" · "+(profile.uid ? "WPK ID "+profile.uid : "本桌昵称，ID 待核实")+
      " · 已观察 "+profile.hands+" 手、"+profile.actions+" 个行动"));
    const grid = document.createElement("div");
    grid.className = "opponent-grid";
    function rate(label, m) {
      if (!m.n) return "";
      return label+" "+m.yes+"/"+m.n+"（估计 "+Math.round(100*m.mean)+"%，95% 区间 "+
        Math.round(100*m.lo)+"–"+Math.round(100*m.hi)+"%）";
    }
    for (const [s, data] of Object.entries(profile.streets)) {
      const values = [rate("主动下注/加注",data.pressure),rate("面对下注弃牌",data.fold)].filter(Boolean);
      if (values.length) grid.append(row(streets[s], values.join("　")+"　"+(data.hint || "倾向未确定。")));
    }
    if (!grid.children.length) grid.append(textNode("small","等待观察到该对手的决策。"));
    panel.append(grid);
  }
  async function catalog() {
    const account = byId("opponent-picker").value, id = byId("hand-picker").value;
    const [players, hands] = await Promise.all([post("profiles", {account}), post("hands", {hand:id})]);
    renderAccounts(players.accounts);
    if (byId("opponent-picker").value === account) renderProfile(players.profile);
    options(byId("hand-picker"), hands.hands.map(h => [h.id,
      new Date(h.started*1000).toLocaleTimeString("zh-CN",{hour12:false})+" · 第 "+h.number+" 手 · "+h.hero]), "当前手牌");
    if (byId("hand-picker").value === id) renderHand(id ? hands.hand : current?.hand || null);
  }
  function renderTrackingAdvice(offline = false) {
    const view = snapshotView || trackingAdviceView(current, lastAdvice, offline);
    byId("tracking-advice").dataset.mode = view.mode;
    for (const [id, text] of [["tracking-advice-status",view.status], ["tracking-action",view.action],
        ["tracking-amount",view.amount], ["tracking-reason",view.reason], ["tracking-decision-context",view.context],
        ["tracking-request",view.button]]) {
      const node = byId(id);
      if (node.textContent !== (text || "")) node.textContent = text || "";
      node.hidden = !text;
    }
  }
  function apply(state) {
    statusVersion++;
    current = state.run ? state : null;
    if ("last_advice" in state) lastAdvice = state.last_advice;
    const turn = current?.decision;
    if (turn?.phase === "done" && turn.result && current.hand && (!lastAdvice || turn.time >= lastAdvice.time)) {
      lastAdvice = {id:turn.id, number:current.hand.number, result:turn.result, time:turn.time};
    }
    renderTrackingAdvice();
    const item = source();
    byId("tracking-state").textContent = current ? (state.gap ? "等待清晰画面" : "持续采集中") : "未采集";
    byId("tracking-state").classList.toggle("live", Boolean(current && !current.gap));
    byId("tracking-toggle").textContent = current ? "停止采集" : "开始采集";
    byId("tracking-toggle").disabled = !current && !["live","mirror"].includes(item?.kind);
    if (current) byId("auto-advice").checked = state.auto;
    byId("frame-counts").textContent = current ? "采集 "+state.frames+" 帧 · 重复 "+state.duplicates+" 帧 · OCR "+state.recognized+" 帧" : "采集已停止";
    info("tracking-error", localError || current?.error || "");
    if (!byId("hand-picker").value) renderHand(current?.hand || null);
    onState(current);
  }
  async function poll() {
    const version = statusVersion;
    let received = false;
    try {
      const state = await post("live/status", {preview:!document.hidden});
      received = true;
      if (version === statusVersion) apply(state);
      if (Date.now()-catalogRefresh >= 3500) {
        catalogRefresh = Date.now();
        await catalog();
      }
    } catch (err) {
      if (!received && version === statusVersion) {
        byId("tracking-state").textContent = "正在重连";
        byId("tracking-state").classList.remove("live");
        renderTrackingAdvice(true);
      }
      info("tracking-error",err.message);
    }
    setTimeout(poll, document.hidden ? 1700 : 700);
  }

  byId("tracking-toggle").onclick = () => {
    localError = "";
    serial = serial.catch(() => {}).then(() => current ? stop() : start(source()))
      .catch(err => { localError = err.message; info("tracking-error",localError); });
  };
  byId("auto-advice").onchange = async () => {
    try { if (current) apply(await post("live/auto", {run:current.run,auto:byId("auto-advice").checked})); }
    catch (err) { info("tracking-error",err.message); }
  };
  byId("opponent-picker").onchange = () => catalog().catch(err => info("profile-error",err.message));
  byId("hand-picker").onchange = () => {
    byId("hand-last-advice").hidden = true;
    catalog().catch(err => info("tracking-error",err.message));
  };
  async function requestAdvice(note) {
    const run = current?.run;
    if (!run) return;
    const state = await post("live/advice", {run, decision:current.decision?.id, note});
    if (current?.run === run) apply(state);
  }
  byId("tracking-request").onclick = () => {
    if (snapshotView) return analyzeImage();
    return requestAdvice(byId("note").value.trim()).catch(err => info("tracking-error",err.message));
  };
  for (let i = 1; i <= 8; i++) byId("binding-seat").add(new Option(i+"号", String(i)));
  byId("seat-binding").ontoggle = () => {
    bindTarget = byId("seat-binding").open ? displayedHand : null;
    byId("binding-target").textContent = bindTarget ? "第 "+bindTarget.number+" 手 · "+
      new Date(bindTarget.started*1000).toLocaleTimeString("zh-CN",{hour12:false}) : "";
    byId("seat-account-id").value = "";
  };
  byId("bind-seat").onsubmit = async event => {
    event.preventDefault();
    const hand = bindTarget?.id;
    if (!hand) return;
    try {
      await post("profiles/seat",{hand,seat:Number(byId("binding-seat").value),uid:byId("seat-account-id").value.trim()});
      byId("seat-account-id").value = "";
      await catalog();
      info("profile-error","");
    } catch(err) { info("profile-error",err.message); }
  };
  byId("bind-account").onsubmit = async event => {
    event.preventDefault();
    try {
      const data = await post("profiles/bind", {account:byId("opponent-picker").value, uid:byId("account-id").value.trim()});
      byId("account-id").value = "";
      const list = await post("profiles",{account:data.account});
      renderAccounts(list.accounts);
      byId("opponent-picker").value = data.account;
      renderProfile(list.profile);
      info("profile-error","");
    } catch(err) { info("profile-error",err.message); }
  };
  return {change, poll, advice:requestAdvice, get state() { return current; },
    showSnapshot(view) {
      if (!snapshotView && !view) return;
      snapshotView = view;
      renderTrackingAdvice();
    },
    leave() {
      stopFrames();
      if (current?.source === "web" && current.owner === owner) post("live/stop",{run:current.run},{keepalive:true}).catch(()=>{});
    }};
}
