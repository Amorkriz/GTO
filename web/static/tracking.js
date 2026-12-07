const byId = id => document.getElementById(id);
const streets = {preflop:"翻牌前", flop:"翻牌", turn:"转牌", river:"河牌"};
const moves = {fold:"弃牌", check:"过牌", call:"跟注", bet:"下注", raise:"加注", allin:"全下"};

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

export function createTracking({post, owner, getToken, source, fallbackFrame, onState}) {
  let current = null;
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
    const signature = JSON.stringify(hand);
    if (lastHand === signature) return;
    lastHand = signature;
    const list = byId("hand-timeline");
    list.replaceChildren();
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
    if (id && byId("hand-picker").value === id) renderHand(hands.hand);
  }
  function apply(state) {
    statusVersion++;
    current = state.run ? state : null;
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
    try {
      const version = statusVersion;
      const state = await post("live/status", {preview:!document.hidden});
      if (version === statusVersion) apply(state);
      if (Date.now()-catalogRefresh >= 3500) {
        catalogRefresh = Date.now();
        await catalog();
      }
    } catch (err) { info("tracking-error",err.message); }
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
  byId("opponent-picker").onchange = byId("hand-picker").onchange = () => catalog().catch(err => info("profile-error",err.message));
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
  return {change, poll, get state() { return current; },
    async advice(note) { if (current) apply(await post("live/advice", {run:current.run,note})); },
    leave() {
      stopFrames();
      if (current?.source === "web" && current.owner === owner) post("live/stop",{run:current.run},{keepalive:true}).catch(()=>{});
    }};
}
