"use strict";
// auth gate (dsh-style): a 401 means the login cookie is gone -> back to /login
(function () {
  const _f = window.fetch;
  window.fetch = async function (...a) {
    const r = await _f.apply(this, a);
    if (r && r.status === 401) location.href = "/login";
    return r;
  };
})();
const $ = (s) => document.querySelector(s);
const uiT = (k) => (window.UII18N ? window.UII18N.t(k) : k);
let sid = null, es = null, lastSeq = -1, running = false, userScrolledUp = false,
    streamLive = false;   // true after turn/state (replay done) — gates the thinking indicator
let streamBubble = null, toolCards = {}, subCards = {};
let attachments = [];          // staged uploads for the next message
let workdir = "", filesLoaded = false, mentionItems = [];
let sessTitles = {};              // session id -> display title (dsh window header)
let sessMeta = {};                // session id -> row meta (parent/sub_name/origin/depth — lineage)
let sessDisp = {};                // session id -> display name (sub_name preferred) for lineage labels
let sysTokens = 0;                // system prompt token estimate (from /api/sessions)
let openedFiles = [];            // files opened in preview — listed in sidebar with ✕
let currentPreviewPath = null;   // path shown in the modal right now

function esc(s){
  return String(s).replace(/[&<>"']/g, c => (
    {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
const CHIP_COPY = "<span class='chip-copy' data-i18n-title='chip_copy' title='คัดลอกพาธ'>⧉</span>";
function fmtSize(n){
  n = Number(n) || 0;
  return n < 1024 ? n + " B"
       : n < 1048576 ? (n/1024).toFixed(1) + " KB"
       : (n/1048576).toFixed(1) + " MB";
}
function shortPath(p){
  const parts = String(p).split("/");
  return parts.length > 3 ? ".../" + parts.slice(-2).join("/") : String(p);
}
function fmtTime(ts){
  if (!ts) return "";
  return new Date(ts * 1000).toLocaleTimeString("th-TH",
    {hour: "2-digit", minute: "2-digit"});
}
function nearBottom(){
  const m = $("#messages");
  return m.scrollTop + m.clientHeight >= m.scrollHeight - 120;
}
function scrollBottom(){
  // pinned to bottom unless the user deliberately scrolled up to read history
  if (userScrolledUp) return;
  const m = $("#messages"); m.scrollTop = m.scrollHeight;
}
// robust bottom-pinning: ANY new content (tall cards, images, streams, lazy
// loads) keeps the view glued to the bottom — the old nearBottom()-after-append
// check failed whenever a single element taller than 120px arrived, freezing
// the chat with everything after it invisible below the fold.
// -- hero empty state (dsh New Session): blank session -> centered composer --
let heroTimer = null;
function updateHero(){
  document.querySelector("main").classList.toggle(
    "hero", $("#messages").children.length === 0);
}
function deferHero(){
  clearTimeout(heroTimer);
  heroTimer = setTimeout(updateHero, 300);
}
function setupPinning(){
  const m = $("#messages");
  m.addEventListener("scroll", () => { userScrolledUp = !nearBottom(); });
  new MutationObserver(() => {
    if (!userScrolledUp) scrollBottom();
    clearTimeout(heroTimer);
    updateHero();
  })
    .observe(m, {childList: true, subtree: true, characterData: true});
  document.addEventListener("load", (e) => {
    const t = e.target;
    if (t && t.tagName === "IMG" && m.contains(t)) scrollBottom();
  }, true);
}

// -- markdown (safe: escape first, then re-introduce known tags) -------------
const IMG_EXT = ["png","jpg","jpeg","gif","webp","bmp","svg"];
const VIDEO_EXT = ["mp4","webm","ogv","mov","m4v","mkv","avi"];
const AUDIO_EXT = ["mp3","wav","ogg","oga","m4a","flac","aac"];
const FILE_EXT = IMG_EXT.concat(VIDEO_EXT, AUDIO_EXT, ["pdf","zip","gz","tar","7z","rar","md","txt","csv","tsv","json","jsonl","ndjson","xlsx","xls","docx","doc","pptx","ppt","html","htm","xml","yml","yaml","toml","ini","log","srt","ass","vtt","py","js","ts","tsx","jsx","sh","sql","go","rs","rb","php","java","c","cpp","h"]);
function imgSrc(src){
  if (/^(https?:\/\/|data:|\/)/.test(src)) return src;
  return "/api/file?path=" + encodeURIComponent(src);
}
function md(text){
  const blocks = [];
  let out = esc(text == null ? "" : text);
  out = out.replace(/```([\w-]*)\n?([\s\S]*?)```/g, (m, lang, code) => {
    blocks.push(code);
    return "\u0000B" + (blocks.length - 1) + "\u0000";
  });
  out = out.replace(/`([^`\n]+)`/g, "<code>$1</code>");
  // v0.7.7: bare file paths in prose -> clickable chips (dsh fileMentions parity).
  // Extracted to placeholders BEFORE markdown syntax so () destinations stay intact.
  const fpaths = [];
  out = out.replace(new RegExp("(?<![\\w./:@(-])((?:\\.{1,2}/)?[\\w.@\\-~/]*[\\w\\-~]\\.(" + FILE_EXT.join("|") + "))(?![\\w])", "g"),
    (m, fp) => { fpaths.push(fp); return "\u0000F" + (fpaths.length - 1) + "\u0000"; });
  // v0.7.7: bare http(s) URLs -> clickable anchors (new tab). Markdown ]( destinations
  // excluded via lookbehind; trailing sentence punctuation not swallowed.
  const ulinks = [];
  // URL charset = RFC3986-ish ASCII (no *, no non-ASCII so CJK/Thai after a URL
  // is not absorbed); trailing sentence punctuation trimmed.
  out = out.replace(/(?<!\]\()(https?:\/\/[A-Za-z0-9._~:\/?#\[\]@!$&'()+,;=%-]+)/g, (m, u) => {
    u = u.replace(/[.,;:!?]+$/, "");
    if (!u) return m;
    ulinks.push(u); return "\u0000U" + (ulinks.length - 1) + "\u0000";
  });
  const plainize = (t) => String(t)
    .replace(/\u0000F(\d+)\u0000/g, (m2, i2) => fpaths[+i2])
    .replace(/\u0000U(\d+)\u0000/g, (m3, i3) => ulinks[+i3]);
  out = out.replace(/!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;[^&quot;]*&quot;)?\)/g,
    (m, alt, src) => {
      const e = String(src).toLowerCase().split(".").pop().split("?")[0];
      if (VIDEO_EXT.includes(e))
        return "<video class='md-video' controls data-path='" + esc(src) +
               "' src='" + imgSrc(src) + "'></video>";
      return "<span class='img-wrap'><img class='md-img' alt='" + plainize(alt) +
             "' data-path='" + esc(src) + "' src='" + imgSrc(src) +
             "' loading='lazy'><b class='img-x' title='" + uiT("img_close") + "'>✕</b>" +
             "<span class='img-closed-ph'>🖼 " + uiT("img_closed") + "</span></span>";
    });
  out = out.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (m, txt, href) => {
    if (/^(https?:|mailto:|data:)/i.test(href)) {
      // dsh: tokens inside an anchor stay inert (no nested chip/anchor) — plain text
      const plain = plainize(txt);
      return "<a href='" + href + "' target='_blank' rel='noopener noreferrer'>" + plain + "</a>";
    }
    const h = String(href).split("#")[0];
    const e2 = h.toLowerCase().split(".").pop();
    if (/^(\/|\.\/|\.\.\/)/.test(h) || FILE_EXT.includes(e2))
      return "<span class='file-chip' data-path='" + esc(h) + "' title='" + esc(h) + "'>" + txt + CHIP_COPY + "</span>";
    return txt;
  });
  out = out.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
  out = out.replace(/(^|\W)\*([^*\n]+)\*(?=\W|$)/g, "$1<i>$2</i>");
  out = out.replace(/^######\s+(.+)$/gm, "<h6>$1</h6>");
  out = out.replace(/^#####\s+(.+)$/gm, "<h5>$1</h5>");
  out = out.replace(/^####\s+(.+)$/gm, "<h4>$1</h4>");
  out = out.replace(/^###\s+(.+)$/gm, "<h3>$1</h3>");
  out = out.replace(/^##\s+(.+)$/gm, "<h2>$1</h2>");
  out = out.replace(/^#\s+(.+)$/gm, "<h1>$1</h1>");
  out = out.replace(/^&gt;\s?(.+)$/gm, "<blockquote>$1</blockquote>");
  out = out.replace(/^(?:---|\*\*\*)+$/gm, "<hr>");
  out = out.replace(/(?:^(?:[-*]) .+\n?)+/gm, (blk) =>
    "<ul>" + blk.trim().split("\n")
      .map(l => "<li>" + l.replace(/^[-*] /, "") + "</li>").join("") + "</ul>");
  out = out.replace(/(?:^\d+\. .+\n?)+/gm, (blk) =>
    "<ol>" + blk.trim().split("\n")
      .map(l => "<li>" + l.replace(/^\d+\. /, "") + "</li>").join("") + "</ol>");
  out = out.replace(/(^|\s)@([\w.\-~\/][\w.\-\/]*)/g, (m, pre, p) =>
    pre + "<span class='file-chip' data-path='" + esc(p) + "'>@" + esc(p) + CHIP_COPY + "</span>");
  out = out.replace(/\u0000U(\d+)\u0000/g, (m, i) => {
    const u = ulinks[+i];
    let host = u;
    try { host = new URL(u).hostname || u; } catch (e) {}
    // u is pre-escaped text (no raw <>"') — insert raw; host is esc'd for display
    return "<a href='" + u + "' target='_blank' rel='noopener noreferrer' title='" +
      u + "'>" + esc(host) + "</a>";
  });
  out = out.replace(/\u0000F(\d+)\u0000/g, (m, i) => {
    const fp = fpaths[+i];
    const e2 = fp.toLowerCase().split(".").pop().split("?")[0];
    const ic = VIDEO_EXT.includes(e2) ? "🎬" : IMG_EXT.includes(e2) ? "🖼️" : AUDIO_EXT.includes(e2) ? "🎵" : "📄";
    const nm = fp.split("/").pop() || fp;
    return "<span class='file-chip' data-path='" + esc(fp) + "' title='" + esc(fp) + "'>" + ic + " " + esc(nm) + CHIP_COPY + "</span>";
  });
  out = out.replace(/\u0000B(\d+)\u0000/g, (m, i) =>
    "<pre class='code'><code>" + blocks[+i] + "</code></pre>");
  return out;
}

// -- messages ----------------------------------------------------------------
function addMsg(role, html){
  const div = document.createElement("div");
  div.className = "msg " + role;
  const who = role === "user" ? uiT("who_user") : role === "assistant" ? "hotdogs-harness" : "error";
  div.innerHTML = "<div class='meta'>" + who + "</div><div class='body'>" + html + "</div>";
  $("#messages").appendChild(div);
  scrollBottom();
  return div;
}

// user message: parse the attachment prefix into chips (works on replay too)
function renderUserContent(content, extraAtts){
  let text = String(content || "");
  const chips = (extraAtts || []).map(a => ({
    name: a.name, path: a.path, is_image: a.is_image, size: a.size}));
  const m = text.match(/^\[User uploaded attachments[^\]]*\]\n((?:- .+\n?)+)\n+/);
  if (m){
    m[1].trim().split("\n").forEach(line => {
      const lm = line.match(/^- (image|file): (.+?) \((.+?), (\d+) bytes\)/);
      if (lm) chips.push({is_image: lm[1] === "image", path: lm[2],
                          name: lm[3], size: +lm[4]});
    });
    text = text.slice(m[0].length);
  }
  let h = "";
  if (chips.length){
    h = "<div class='msg-atts'>" + chips.map(c =>
      "<span class='attach-chip" + (c.is_image ? " img" : "") +
      "' data-path='" + esc(c.path) + "' title='" + esc(c.path) + "'>" +
      (c.is_image ? "🖼️" : "📎") + " " + esc(c.name) +
      " <span class='muted'>" + fmtSize(c.size) + "</span>" + CHIP_COPY + "</span>").join("") + "</div>";
  }
  return h + md(text);
}

function ensureStream(){
  if (!streamBubble){
    const div = document.createElement("div");
    div.className = "msg assistant";
    div.innerHTML = "<div class='meta'>hotdogs-harness</div><div class='body'></div>";
    $("#messages").appendChild(div);
    streamBubble = div;
  }
  return streamBubble;
}

// -- tool cards (dsh-style per-tool rendering) --------------------------------
const TOOL_ICON = {
  terminal: "🖥️", read_file: "📄", write_file: "✍️", patch_file: "🩹",
  list_dir: "📁", search_files: "🔎", web_search: "🌐", web_extract: "🌐",
  list_skills: "🧩", view_skill: "🧩", memory_read: "🧠", memory_add: "🧠",
  delegate_task: "🤝", spawn_subagent: "🤖", list_subagents: "🤖",
  todo_write: "📋",
};
const AUTO_OPEN = {todo_write: 1, spawn_subagent: 1, list_subagents: 1};

function toolBody(name, args, result){
  args = args || {};
  result = result == null ? "" : String(result);
  const isErr = result.indexOf("ERROR") === 0;
  const cut = (s, n) => esc(String(s).slice(0, n)) + (String(s).length > n ? "\n…" : "");
  switch (name){
    case "terminal":
      return "<div class='tb-cmd'>$ " + esc(String(args.command || "").slice(0, 400)) + "</div>" +
        (result ? "<pre class='code tb-out'>" + cut(result, 4000) + "</pre>" : "");
    case "read_file": {
      const p = args.path || args.file || "";
      const ext = String(p).toLowerCase().split(".").pop();
      let h = "<div class='tb-file'>📄 " + esc(shortPath(p)) + "</div>";
      if (IMG_EXT.includes(ext) && !isErr)
        h += "<span class='img-wrap'><img class='md-img' data-path='" + esc(p) +
          "' src='/api/file?path=" + encodeURIComponent(p) +
          "'><b class='img-x' title='" + uiT("img_close") + "'>✕</b>" +
          "<span class='img-closed-ph'>🖼 " + uiT("img_closed") + "</span></span>";
      else if (result && !isErr) h += "<pre class='code'>" + cut(result, 1500) + "</pre>";
      else if (isErr) h += "<div class='tb-err'>" + cut(result, 300) + "</div>";
      return h;
    }
    case "write_file":
    case "patch_file": {
      const p = args.path || args.file || "";
      return "<div class='tb-file'>" + (name === "write_file" ? "✍️" : "🩹") +
        " " + esc(shortPath(p)) + "</div>" +
        (isErr ? "<div class='tb-err'>" + cut(result, 300) + "</div>"
               : "<div class='tb-ok'>✓ " + cut(result, 200) + "</div>");
    }
    case "list_dir":
      return "<div class='tb-file'>📁 " + esc(shortPath(args.path || args.dir || ".")) + "</div>" +
        (result ? "<pre class='code'>" + cut(result, 2000) + "</pre>" : "");
    case "search_files": {
      const n = result ? result.split("\n").filter(l => l.trim()).length : 0;
      return "<div class='tb-file'>🔎 " + esc(String(args.pattern || "").slice(0, 80)) +
        " → " + n + " matched lines</div>" +
        (result ? "<pre class='code'>" + cut(result, 2000) + "</pre>" : "");
    }
    case "web_search":
    case "web_extract":
      return "<div class='tb-file'>🌐 " + esc(String(args.query || args.url || "").slice(0, 120)) + "</div>" +
        (result ? "<pre class='code'>" + cut(result, 2500) + "</pre>" : "");
    case "todo_write": {
      const todos = Array.isArray(args.todos) ? args.todos : [];
      if (!todos.length) return "<pre class='code'>" + cut(result, 1000) + "</pre>";
      const done = todos.filter(t => t && t.status === "completed").length;
      let h = "<div class='tb-ok'>📋 " + done + "/" + todos.length + " completed</div><div class='tb-todo'>";
      todos.forEach(t => {
        if (!t) return;
        const mark = t.status === "completed" ? "✅" : t.status === "in_progress" ? "🔶" : "⬜";
        h += "<div class='todo-item " + esc(t.status) + "'>" + mark + " " + esc(t.content) + "</div>";
      });
      return h + "</div>";
    }
    case "spawn_subagent":
      return "<div class='tb-file'>🤖 spawn '<b>" + esc(args.name || "agent") + "</b>'</div>" +
        "<div class='muted tb-task'>" + esc(String(args.task || "").slice(0, 300)) + "</div>" +
        (result ? "<pre class='code'>" + cut(result, 2500) + "</pre>" : "");
    case "delegate_task":
      return "<div class='tb-file'>🤝 delegate</div>" +
        "<div class='muted tb-task'>" + esc(String(args.task || args.goal || "").slice(0, 300)) + "</div>" +
        (result ? "<pre class='code'>" + cut(result, 2000) + "</pre>" : "");
    case "view_skill":
      return "<div class='tb-file'>🧩 " + esc(args.name || "") + "</div>" +
        (result ? "<pre class='code'>" + cut(result, 2000) + "</pre>" : "");
    case "list_skills":
    case "list_subagents":
      return "<pre class='code'>" + cut(result, 2000) + "</pre>";
    case "memory_read":
    case "memory_add":
      return "<div class='tb-file'>🧠 memory</div>" +
        (result ? "<pre class='code'>" + cut(result, 1200) + "</pre>" : "");
    default: {
      let h = "";
      try { h = "<pre class='code'>" + esc(JSON.stringify(args, null, 1).slice(0, 1200)) + "</pre>"; }
      catch (e) {}
      if (result) h += "<pre class='code'>" + cut(result, 2500) + "</pre>";
      return h;
    }
  }
}

function addToolCall(call){
  const div = document.createElement("div");
  div.className = "tool";
  const id = call.id || ("anon_" + Math.random().toString(36).slice(2));
  const name = call.name || "?";
  div.dataset.name = name;
  div.innerHTML =
    "<div class='head'>" + (TOOL_ICON[name] || "⚙") + " " + esc(name) +
    "<span class='state pending'>calling…</span></div>" +
    "<div class='body'>" + toolBody(name, call.args || call.arguments, null) + "</div>";
  div.querySelector(".head").onclick = () => div.classList.toggle("open");
  toolCards[id] = {el: div, done: false, name, args: call.args || call.arguments};
  $("#messages").appendChild(div);
  scrollBottom();
}

function fillToolResult(id, name, content){
  let card = toolCards[id];
  if (!card){
    for (const k of Object.keys(toolCards).reverse()){
      const c = toolCards[k];
      if (!c.done && c.name === name){ card = c; break; }
    }
  }
  if (!card) return;
  card.done = true;
  const st = card.el.querySelector(".state");
  st.textContent = "done";
  st.className = "state done";
  card.el.querySelector(".body").innerHTML = toolBody(card.name, card.args, content);
  if (AUTO_OPEN[card.name]) card.el.classList.add("open");
  scrollBottom();
}

// -- subagent cards in chat ---------------------------------------------------
function addSubCard(ev){
  const div = document.createElement("div");
  div.className = "subcard";
  div.dataset.child = ev.child_id || "";
  div.innerHTML =
    "<div class='head'>🤖 <b>" + esc(ev.name || "?") + "</b>" +
    (ev.label ? " <span class='muted'>" + esc(ev.label) + "</span>" : "") +
    "<span class='state pending'>" + esc(uiT("subcard_running")) + "</span></div>" +
    "<div class='subfeed muted'></div>" +
    "<div class='body muted'></div>";
  div.onclick = () => { if (ev.child_id) selectSession(ev.child_id); };
  subCards[ev.child_id || ("anon_" + Math.random())] = div;
  $("#messages").appendChild(div);
  scrollBottom();
}
function endSubCard(ev){
  const div = subCards[ev.child_id];
  if (!div) return;
  const st = div.querySelector(".state");
  st.textContent = ev.status || "done";
  st.className = "state " + (ev.status === "completed" ? "done" : "err");
  if (ev.duration_s) st.textContent += " · " + ev.duration_s + "s";
  div.querySelector(".body").textContent = ev.summary || "";
  updateSubTrigger();
}
function subActivity(ev){
  const div = subCards[ev.child_id];
  if (!div) return;
  const feed = div.querySelector(".subfeed");
  if (!feed) return;
  const line = document.createElement("div");
  line.className = "subline";
  if (ev.kind === "tool"){
    line.textContent = (TOOL_ICON[ev.tool] || "🛠️") + " " + (ev.tool || "?") +
      (ev.detail ? " · " + ev.detail : "");
  } else {
    line.textContent = "💬 " + (ev.text || "");
  }
  feed.appendChild(line);
  while (feed.children.length > 12) feed.removeChild(feed.firstChild);
  scrollBottom();
}

function setRunning(v){
  running = v;
  $("#status").textContent = v ? "running" : "idle";
  $("#status").className = "status " + (v ? "running" : "idle");
  $("#btn-stop").classList.toggle("hidden", !v);
  $("#btn-send").disabled = v;
}

function renderEvent(ev){
  if (typeof ev.seq === "number") lastSeq = Math.max(lastSeq, ev.seq);
  switch (ev.type){
    case "user/message":
      addMsg("user", renderUserContent(ev.content, null));
      streamBubble = null;
      thinkCard = null;
      // indicator goes BELOW the user bubble — only for live turns, never
      // during replay of an old session (turn/state marks replay done)
      if (streamLive) showThinking();
      break;
    case "assistant/chunk": {
      hideThinking();
      const b = ensureStream().querySelector(".body");
      b.textContent += ev.text;
      scrollBottom();
      break;
    }
    case "assistant/reasoning_delta":
      setThinkText(ev.text || "", false);
      break;
    case "assistant/reasoning":
      setThinkText(ev.content || "", true);
      break;
    case "assistant/message":
      hideThinking();
      if (streamBubble){
        const b = streamBubble.querySelector(".body");
        if (ev.content) b.innerHTML = md(ev.content);
        streamBubble = null;
      } else if (ev.content){
        // no stream bubble (e.g. SSE reconnected mid-turn and chunks were
        // lost) — still render the final message, never drop it silently
        addMsg("assistant", md(ev.content));
      }
      thinkCard = null;
      scrollBottom();
      break;
    case "tool/call":
      (ev.calls || []).forEach(addToolCall);
      break;
    case "tool/result":
      fillToolResult(ev.id, ev.name, ev.content);
      break;
    case "subagent/start": addSubCard(ev); break;
    case "subagent/end": endSubCard(ev); break;
    case "subagent/activity": subActivity(ev); break;
    case "turn/start": setRunning(true); thinkCard = null; break;
    case "turn/state": setRunning(!!ev.running); streamLive = true; break;
    case "turn/end":
      setRunning(false); streamBubble = null;
      hideThinking();
      if (!$("#tab-agents").classList.contains("hidden")) loadAgents();
      if (rbOpen) loadRb(true);
      break;
    case "turn/error":
      hideThinking();
      addMsg("error", esc(ev.error || "unknown error")); setRunning(false);
      break;
    // -- dsh principles (v0.5) ------------------------------------------
    case "approval/asked": addApprovalCard(ev); break;
    case "approval/decided": decideApprovalCard(ev); break;
    // -- ask-user questions (v0.7.2, dsh tool-ask-user port) -------------
    case "ask/pending": addAskCard(ev); break;
    case "ask/answered": decideAskCard(ev); break;
    case "ask/timedout": timeoutAskCard(ev); break;
    case "plan/mode":
      $("#plan-badge").classList.toggle("hidden", !ev.active);
      break;
    case "compaction/summary": addCompactCard(ev); break;
    case "command/run": addCmdCard(ev); break;
  }
}

// -- thinking display (dsh-style: live reasoning card, click to open) -------
let thinkCard = null;
function showThinking(){
  if ($("#thinking-ind")) return;
  const d = document.createElement("div");
  d.id = "thinking-ind";
  d.className = "msg assistant";
  d.innerHTML = "<div class='meta'>hotdogs-harness</div>" +
    "<div class='body'><span class='thinking-dots'>💭 " + uiT("thinking") + "</span></div>";
  $("#messages").appendChild(d);
  scrollBottom();
}
function hideThinking(){ const d = $("#thinking-ind"); if (d) d.remove(); }
function ensureThinkCard(){
  if (thinkCard && thinkCard.isConnected) return thinkCard;
  const div = document.createElement("div");
  div.className = "think-card";
  div.innerHTML =
    "<div class='head'>🧠 model thinking <span class='tlen muted'></span> " +
    "<span class='hint muted'>" + uiT("click_toggle") + "</span></div>" +
    "<div class='tbody'></div>";
  div.querySelector(".head").onclick = () => div.classList.toggle("open");
  $("#messages").appendChild(div);
  thinkCard = div;
  scrollBottom();
  return div;
}
function setThinkText(text, replace){
  if (!text) return;
  hideThinking();
  const c = ensureThinkCard();
  const body = c.querySelector(".tbody");
  body.textContent = replace ? text : body.textContent + text;
  c.querySelector(".tlen").textContent =
    "(" + body.textContent.length.toLocaleString() + " chars)";
  scrollBottom();
}

// -- approval cards (dsh approval/asked + decided audit pair) ---------------
function addApprovalCard(ev){
  const div = document.createElement("div");
  div.className = "approval-card pending";
  div.dataset.rid = ev.request_id || "";
  div.innerHTML =
    "<div class='head'>🔐 approval required — <b>" + esc(ev.tool || "?") + "</b>" +
    "<span class='state pending'>waiting…</span></div>" +
    "<pre class='code app-args'>" + esc(String(ev.args || "").slice(0, 600)) + "</pre>" +
    "<div class='app-btns'><button data-d='allowed-once'>Allow once</button>" +
    "<button data-d='rejected'>Reject</button></div>";
  div.querySelectorAll(".app-btns button").forEach(b => {
    b.onclick = async () => {
      b.disabled = true;
      await api("/api/sessions/" + encodeURIComponent(sid) + "/approve", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({request_id: ev.request_id, decision: b.dataset.d})});
    };
  });
  $("#messages").appendChild(div);
  scrollBottom();
}
// -- ask-user question cards (v0.7.2, dsh QuestionComposer pattern) --------
// dsh parseRecommendedLabel: "(Recommended)"/"(แนะนำ)" suffix becomes a badge,
// and the suffix is stripped from the submitted answer value.
function parseRecommendedLabel(label){
  const m = /\s*\((?:recommended|แนะนำ|推荐)\)\s*$/i.exec(label || "");
  return m ? {label: (label || "").replace(m[0], "").trim(), recommended: true}
           : {label: label || "", recommended: false};
}
function submittedLabel(q, label){
  const stripped = parseRecommendedLabel(label).label;
  return (q.options || []).some(o => o.label === stripped) ? label : stripped;
}
function addAskCard(ev){
  const div = document.createElement("div");
  div.className = "ask-card pending";
  div.dataset.rid = ev.request_id || "";
  const qs = ev.questions || [];
  const hdr = qs.find(q => q.header);
  let html = "<div class='head'>🙋" + (hdr ? "<b class='eyebrow'>" + esc(hdr.header) + "</b>" : "") +
    "<span class='state pending'> " + uiT("ask_pending") + "</span></div>";
  qs.forEach((q, qi) => {
    const multi = !!q.multi_select;
    html += "<div class='ask-q' data-qi='" + qi + "'>";
    html += "<div class='ask-title'>" + esc(q.question || "") + "</div>";
    const opts = q.options || [];
    if (opts.length){
      html += "<div class='ask-opts' role='" + (multi ? "group" : "radiogroup") + "'>";
      opts.forEach((o, oi) => {
        const disp = parseRecommendedLabel(o.label);
        html += "<div class='ask-row' data-oi='" + oi + "'>" +
          "<button type='button' class='ask-opt' role='" + (multi ? "checkbox" : "radio") + "' aria-checked='false' data-oi='" + oi + "'>" +
          (multi ? "<span class='ask-box' aria-hidden='true'></span>"
                 : "<span class='ask-num' aria-hidden='true'>" + (oi + 1) + "</span>") +
          "<span class='ask-copy'><span class='ask-line'><span class='ask-label'>" + esc(disp.label) + "</span>" +
          (disp.recommended ? "<span class='ask-badge'>" + uiT("recommended") + "</span>" : "") + "</span>" +
          (o.description ? "<span class='ask-desc'>" + esc(o.description) + "</span>" : "") +
          "</span></button></div>";
      });
      html += "</div>";
    }
    html += "<div class='ask-custom-row'><span class='ask-ind' aria-hidden='true'>✎</span>" +
      "<input class='ask-custom' type='text' placeholder='" + uiT("ask_custom_ph") + "'></div>";
    html += "</div>";
  });
  html += "<div class='ask-foot'><span class='ask-hint'>" + uiT("ask_hint") + "</span>" +
    "<button class='ask-skip'>" + uiT("skip") + "</button><button class='ask-send' disabled>" + uiT("send_answer") + "</button></div>";
  div.innerHTML = html;

  // drafts: selected labels + custom text per question (dsh draft-store pattern)
  const drafts = qs.map(() => ({selected: [], custom: ""}));
  // dsh initialSelection: recommended options start pre-selected (store FULL
  // labels — comparison in refresh() uses full labels; stripping happens at submit)
  qs.forEach((q, qi) => {
    const rec = (q.options || []).filter(o => parseRecommendedLabel(o.label).recommended)
                                 .map(o => o.label);
    if (rec.length) drafts[qi].selected = q.multi_select ? rec : [rec[0]];
  });
  const sendBtn = div.querySelector(".ask-send");
  const skipBtn = div.querySelector(".ask-skip");
  function refresh(){
    let any = false;
    qs.forEach((q, qi) => {
      const block = div.querySelector(".ask-q[data-qi='" + qi + "']");
      const d = drafts[qi];
      block.querySelectorAll(".ask-row").forEach(row => {
        const label = (q.options || [])[+row.dataset.oi]?.label;
        const sel = d.selected.includes(label);
        row.classList.toggle("sel", sel);
        row.querySelector(".ask-opt").setAttribute("aria-checked", sel ? "true" : "false");
        if (sel) any = true;
      });
      block.querySelector(".ask-custom-row").classList.toggle("active", d.custom !== "");
      if (d.custom.trim()) any = true;
    });
    sendBtn.disabled = !any;
  }
  function pick(qi, oi){
    const q = qs[qi];
    const label = (q.options || [])[oi]?.label;
    if (!label) return;
    const d = drafts[qi];
    if (q.multi_select){
      d.selected = d.selected.includes(label) ? d.selected.filter(x => x !== label)
                                              : [...d.selected, label];
    } else {
      d.selected = [label];
      d.custom = "";
      div.querySelector(".ask-q[data-qi='" + qi + "'] .ask-custom").value = "";
    }
    refresh();
  }
  function buildAnswers(skipAll){
    return qs.map((q, qi) => {
      const d = drafts[qi];
      const custom = d.custom.trim();
      if (skipAll) return {id: q.id, selected: []};
      if (custom !== "" && !q.multi_select) return {id: q.id, selected: [], custom};
      const a = {id: q.id, selected: d.selected.map(l => submittedLabel(q, l))};
      if (custom) a.custom = custom;
      return a;
    });
  }
  function send(answers){
    sendBtn.disabled = true; skipBtn.disabled = true;
    api("/api/sessions/" + encodeURIComponent(sid) + "/answer", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({request_id: ev.request_id, answers})
    }).then(r => {
      if (r && r.ok !== false) decideAskCard({request_id: ev.request_id, answers});
      else { sendBtn.disabled = false; skipBtn.disabled = false; }
    }).catch(() => { sendBtn.disabled = false; skipBtn.disabled = false; });
  }
  div.querySelectorAll(".ask-opt").forEach(btn => {
    btn.onclick = () => pick(+btn.closest(".ask-q").dataset.qi, +btn.dataset.oi);
    btn.onkeydown = e => { if (e.key === "Enter"){ e.preventDefault(); if (!sendBtn.disabled) send(buildAnswers(false)); } };
  });
  div.querySelectorAll(".ask-custom").forEach((inp, qi) => {
    inp.oninput = () => {
      drafts[qi].custom = inp.value;
      if (!qs[qi].multi_select) drafts[qi].selected = [];  // dsh: typing clears single-select
      refresh();
    };
    inp.onkeydown = e => { if (e.key === "Enter" && !e.shiftKey){ e.preventDefault(); if (!sendBtn.disabled) send(buildAnswers(false)); } };
  });
  // number-key quick pick (1-9), dsh-style fast selection
  div.onkeydown = e => {
    if (/^[1-9]$/.test(e.key) && document.activeElement?.tagName !== "INPUT"){
      const q = qs[0];
      const oi = +e.key - 1;
      if ((q.options || []).length > oi){ pick(0, oi); e.preventDefault(); }
    }
  };
  sendBtn.onclick = () => { if (!sendBtn.disabled) send(buildAnswers(false)); };
  skipBtn.onclick = () => send(buildAnswers(true));
  refresh();
  $("#messages").appendChild(div);
  scrollBottom();
}
function decideAskCard(ev){
  const div = document.querySelector(".ask-card[data-rid='" + ev.request_id + "']");
  if (!div || div.classList.contains("answered")) return;
  const st = div.querySelector(".state");
  const summary = (ev.answers || []).map(a => {
    const sel = (a.selected || []).join(", ");
    const cus = a.custom || "";
    return [sel, cus].filter(Boolean).join(" + ");
  }).filter(Boolean).join(" | ") || uiT("empty_paren");
  st.textContent = uiT("answered") + summary;
  st.className = "state done";
  div.classList.remove("pending"); div.classList.add("answered");
  div.querySelectorAll("input, button").forEach(el => { el.disabled = true; });
}
function timeoutAskCard(ev){
  const div = document.querySelector(".ask-card[data-rid='" + ev.request_id + "']");
  if (!div || div.classList.contains("answered") || div.classList.contains("timedout")) return;
  const st = div.querySelector(".state");
  st.textContent = uiT("expired"); st.className = "state err";
  div.classList.remove("pending"); div.classList.add("timedout");
  div.querySelectorAll("input, button").forEach(el => { el.disabled = true; });
}
function decideApprovalCard(ev){
  const div = document.querySelector(".approval-card[data-rid='" + ev.request_id + "']");
  if (!div) return;
  const ok = ev.decision === "allowed-once";
  const st = div.querySelector(".state");
  st.textContent = ev.decision + (ev.reason ? " (" + ev.reason + ")" : "");
  st.className = "state " + (ok ? "done" : "err");
  div.classList.remove("pending");
  const btns = div.querySelector(".app-btns");
  if (btns) btns.remove();
}

// -- compaction + command cards ----------------------------------------------
function addCompactCard(ev){
  const div = document.createElement("div");
  div.className = "compact-card";
  div.innerHTML = "<div class='head'>🗜 compacted " + (ev.shadowed_count || 0) +
    " events → summary <span class='muted'>" + (ev.shadowed_count || 0) + " shadowed</span></div>" +
    "<pre class='code compact-body hidden'>" + esc(String(ev.summary || ev.error || "").slice(0, 4000)) + "</pre>";
  div.querySelector(".head").onclick = () =>
    div.querySelector(".compact-body").classList.toggle("hidden");
  $("#messages").appendChild(div);
}
function addCmdCard(ev){
  const div = document.createElement("div");
  div.className = "cmd-card";
  div.innerHTML = "⌘ /" + esc(ev.name || "?") +
    (ev.args ? " " + esc(String(ev.args).slice(0, 100)) : "") +
    " → <span class='muted'>" + esc(String(ev.result || "").slice(0, 300)) + "</span>";
  $("#messages").appendChild(div);
  scrollBottom();
}

function connect(after){
  if (es){ es.close(); es = null; }
  if (!sid) return;
  streamLive = false;  // replay/catch-up phase — turn/state re-enables live indicators
  es = new EventSource("/api/sessions/" + encodeURIComponent(sid) + "/stream?after=" + after);
  es.onmessage = (e) => { try { renderEvent(JSON.parse(e.data)); } catch (err) {} };
  es.onerror = () => {
    if (es){ es.close(); es = null; }
    if (!sid) return;
    // probe before retrying: a deleted session answers 404 forever — stop
    // the reconnect loop and tell the user instead of a frozen empty chat
    fetch("/api/sessions/" + encodeURIComponent(sid) + "/history")
      .then((r) => {
        if (r.status === 404){
          addMsg("error", uiT("session_deleted"));
          sid = null;
          $("#cur-session").textContent = "(deleted)";
          return;
        }
        setTimeout(() => { if (sid) connect(lastSeq + 1); }, 1500);
      })
      .catch(() => setTimeout(() => { if (sid) connect(lastSeq + 1); }, 1500));
  };
}

async function api(path, opts){
  const r = await fetch(path, opts);
  return r.json();
}

// -- workspaces (dsh-style folder management) --------------------------------
let wsList = [];
let wsByPath = {};
let wsDefault = "";
let wsFilter = null;   // workspace path filter for the session list (+ target cwd for new chats)

// workspace pill in the composer: choose which workspace new chats are created in
function wsSetFilter(p){
  wsFilter = p || null;
  try { localStorage.setItem("hdh-ws-active", wsFilter || ""); } catch (e) {}
  renderWorkspaces();
  loadSessions();
}
const wsSelEl = $("#ws-sel");
if (wsSelEl) wsSelEl.onchange = () => wsSetFilter(wsSelEl.value || null);
const wsAddEl = $("#ws-add");
if (wsAddEl) wsAddEl.onclick = () => wsCreate();   // register a folder from the new-chat page

async function loadWorkspaces(){
  try {
    const d = await api("/api/workspaces");
    wsList = d.workspaces || [];
    wsDefault = d.default_workdir || "";
    wsByPath = {};
    for (const w of wsList) wsByPath[w.path] = w;
    if (wsFilter && !wsByPath[wsFilter]){
      wsFilter = null;   // filtered workspace gone
      try { localStorage.setItem("hdh-ws-active", ""); } catch (e) {}
    }
    renderWorkspaces();
  } catch (e) {}
}

function renderWorkspaces(){
  const box = $("#ws-list");
  if (!box) return;
  box.innerHTML = "";
  for (const w of wsList){
    const div = document.createElement("div");
    div.className = "ws" + (wsFilter === w.path ? " active" : "");
    const miss = w.status !== "ok";
    div.innerHTML = "<div class='t'>📁 <span>" + esc(w.title) + "</span>" +
      (miss ? " <span class='ws-miss' title='" + uiT("ws_missing") + "'>⚠</span>" : "") +
      "<span class='ws-count' title='" + uiT("ws_count") + "'>" + (w.session_count || 0) + "</span></div>" +
      "<div class='m' title='" + esc(w.path) + "'>" + esc(w.path) + "</div>" +
      "<div class='ops'>" +
      "<button data-act='rename' title='" + uiT("rename") + "'>✎</button>" +
      "<button data-act='delete' title='" + uiT("ws_unregister_title") + "'>🗑</button></div>";
    div.onclick = () => wsSetFilter(wsFilter === w.path ? null : w.path);
    div.querySelectorAll(".ops button").forEach(b => {
      b.onclick = async (e) => {
        e.stopPropagation();
        const u = "/api/workspaces/" + encodeURIComponent(w.id);
        if (b.dataset.act === "rename"){
          const t = prompt(uiT("ws_rename_prompt"), w.title);
          if (t) await api(u + "/rename", {method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({title: t})});
        } else {
          if (!confirm(uiT("ws_unregister_confirm"))) return;
          await api(u + "/delete", {method: "POST"});
          if (wsFilter === w.path) wsFilter = null;
        }
        await loadWorkspaces();
        loadSessions();
      };
    });
    box.appendChild(div);
  }
  // sync the composer workspace pill (options + value)
  const sel = $("#ws-sel");
  if (sel){
    sel.innerHTML = "<option value=''>📁 " + uiT("ws_all") + "</option>" +
      wsList.map(w => "<option value='" + esc(w.path) + "'>📁 " + esc(w.title) + "</option>").join("");
    sel.value = wsFilter || "";
  }
}

async function wsCreate(){
  const p = prompt(uiT("ws_register_prompt"));
  if (!p || !p.trim()) return;
  const r = await api("/api/workspaces", {method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({path: p.trim()})});
  if (r.error){ alert(r.error); return; }
  wsFilter = r.workspace.path;   // Select the new workspace — new chats will be created there
  try { localStorage.setItem("hdh-ws-active", wsFilter); } catch (e) {}
  await loadWorkspaces();
  loadSessions();
}

// -- sessions ----------------------------------------------------------------
async function copyText(t){
  try { await navigator.clipboard.writeText(t); return true; }
  catch (e) {
    // http:// LAN isn't a secure context — fallback to execCommand
    try {
      const ta = document.createElement("textarea");
      ta.value = t; ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch (e2) { return false; }
  }
}
function wireCopySid(){
  const b = $("#btn-copy-sid");
  if (!b) return;
  b.onclick = async () => {
    if (!sid) return;
    const ok = await copyText(sid);
    const old = b.textContent;
    b.textContent = ok ? "✓" : "✗";
    setTimeout(() => { b.textContent = old; }, 1200);
  };
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wireCopySid);
else wireCopySid();
// v0.7.2: poll session status (dsh session-status dots: running/waiting/idle)
setInterval(() => { loadSessions().catch(() => {}); loadWorkspaces().catch(() => {}); }, 5000);

async function loadSessions(){
  const d = await api("/api/sessions");
  if (d.system_tokens) sysTokens = d.system_tokens;
  const rows = d.sessions || [];
  const box = $("#session-list");
  box.innerHTML = "";
  // pass 1: titles + meta map — lineage labels need the parent's title
  sessMeta = {};
  sessDisp = {};
  for (const s of rows){
    sessTitles[s.id] = s.title || s.id;
    sessMeta[s.id] = s;
    sessDisp[s.id] = s.sub_name || s.title || s.id;
  }
  const kids = {};
  for (const s of rows) if (s.parent) (kids[s.parent] = kids[s.parent] || []).push(s.id);
  for (const s of rows){
    if (wsFilter && s.cwd !== wsFilter) continue;   // workspace filter
    if (s.origin === "subagent") continue;          // dsh: sidebar omits subagent chats — header catalog shows them
    const isChild = !!s.parent;
    const depth = Math.min(Math.max(parseInt(s.depth) || (isChild ? 1 : 0), 0), 3);
    const div = document.createElement("div");
    div.className = "sess" + (s.id === sid ? " active" : "") + (isChild ? " child depth" + depth : "");
    const st = s.status || "idle";
    const stTxt = st === "running" ? uiT("status_running") : st === "waiting" ? uiT("status_waiting") : "idle";
    const w = wsByPath[s.cwd];
    const badge = (w && s.cwd !== wsDefault) ?
      " · <span class='ws-badge' title='" + esc(w.path) + "'>📁" + esc(w.title) + "</span>" : "";
    const nk = (kids[s.id] || []).length;
    const kidBadge = nk ? "<span class='kid-badge' title='" + nk + " " + uiT("kid_subs") + "'>🌿" + nk + "</span>" : "";
    const mainTitle = s.sub_name ? "<b>" + esc(s.sub_name) + "</b> " + esc(s.title) : esc(s.title);
    let lin = "";
    if (isChild){
      const pt = sessDisp[s.parent] || String(s.parent).slice(0, 10);
      const how = s.origin === "fork" ? uiT("origin_fork") : uiT("origin_child");
      lin = "<span class='lin' data-parent='" + esc(s.parent) + "' title='" + uiT("open_parent") + "'>" +
            how + esc(pt) + "</span>";
    }
    div.innerHTML = "<div class='t'><span class='sdot " + st + "' title='" + stTxt + "'></span>" + mainTitle + kidBadge + "</div>" +
      "<div class='m'>" + fmtTime(s.updated) + " · " + s.n_events + " events" + badge +
      (lin ? "<br>" + lin : "") + "</div>" +
      "<div class='ops'>" +
      "<button data-act='copy' title='" + uiT("copy_sid") + "'>📋</button>" +
      "<button data-act='rename' title='" + uiT("rename") + "'>✎</button>" +
      "<button data-act='fork' title='fork'>⑂</button>" +
      "<button data-act='delete' title='" + uiT("delete") + "'>🗑</button></div>";
    const linEl = div.querySelector(".lin");
    if (linEl) linEl.onclick = (e) => { e.stopPropagation(); selectSession(linEl.dataset.parent); };
    div.onclick = () => selectSession(s.id);
    div.querySelectorAll(".ops button").forEach(b => {
      b.onclick = async (e) => {
        e.stopPropagation();
        const act = b.dataset.act;
        const u = "/api/sessions/" + encodeURIComponent(s.id);
        if (act === "copy"){
          const ok = await copyText(s.id);
          const old = b.textContent;
          b.textContent = ok ? "✓" : "✗";
          setTimeout(() => { b.textContent = old; }, 1200);
          return;
        }
        if (act === "rename"){
          const t = prompt(uiT("sess_rename_prompt"), s.title);
          if (t) await api(u + "/rename", {method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({title: t})});
        } else if (act === "fork"){
          if (!confirm(uiT("fork_confirm"))) return;
          const r = await api(u + "/fork", {method: "POST",
            headers: {"Content-Type": "application/json"}, body: "{}"});
          if (r.id){ await loadSessions(); selectSession(r.id); }
        } else if (act === "delete"){
          if (!confirm(uiT("delete_confirm"))) return;
          const r = await api(u + "/delete", {method: "POST"});
          if (r.error){ alert(r.error); return; }
          if (s.id === sid){
            sid = null;
            if (es){ es.close(); es = null; }
            $("#messages").innerHTML = "";
            $("#cur-session").textContent = "no session";
          }
        }
        await loadSessions();
      };
    });
    box.appendChild(div);
  }
  updateSubTrigger();
}

// -- subagent header catalog (dsh ui-subagent parity) ------------------------
function subDescendants(rootId){
  const kids = {};
  for (const id in sessMeta){
    const p = sessMeta[id].parent;
    if (p) (kids[p] = kids[p] || []).push(id);
  }
  const out = [];
  const seen = {}; seen[rootId] = 1;
  let frontier = [rootId];
  while (frontier.length){
    const cur = frontier.shift();
    for (const k of (kids[cur] || [])){
      if (seen[k]) continue;
      seen[k] = 1;
      const row = sessMeta[k];
      if (row) out.push(row);
      frontier.push(k);
    }
  }
  return out;
}
function updateSubTrigger(){
  const btn = $("#sub-trigger"), cat = $("#sub-catalog");
  if (!btn || !cat) return;
  if (!sid){ btn.classList.add("hidden"); cat.classList.add("hidden"); return; }
  const descs = subDescendants(sid);
  if (!descs.length){ btn.classList.add("hidden"); cat.classList.add("hidden"); return; }
  btn.classList.remove("hidden");
  $("#sub-count").textContent = descs.length;
  btn.classList.toggle("busy", descs.some(s => (s.status || "idle") === "running"));
  if (cat.classList.contains("hidden")) return;
  cat.innerHTML = "";
  const head = document.createElement("div");
  head.className = "subcat-head muted";
  head.textContent = uiT("sub_catalog_title");
  cat.appendChild(head);
  const rootDepth = parseInt((sessMeta[sid] || {}).depth) || 0;
  for (const s of descs){
    const row = document.createElement("div");
    row.className = "subcat-row";
    const st = s.status || "idle";
    const depth = Math.max(1, (parseInt(s.depth) || 1) - rootDepth);
    row.style.paddingLeft = (12 + (depth - 1) * 16) + "px";
    const nm = s.sub_name || s.title || s.id;
    const sub = (s.sub_name && s.title) ? "<span class='muted sc-title'>" + esc(String(s.title).slice(0, 40)) + "</span>" : "";
    row.innerHTML = "<span class='dot2 " + esc(st) + "'></span><span>" + esc(nm) + "</span>" + sub;
    row.onclick = () => { cat.classList.add("hidden"); selectSession(s.id); };
    cat.appendChild(row);
  }
}
function setupSubCatalog(){
  const btn = $("#sub-trigger"), cat = $("#sub-catalog");
  if (!btn || !cat) return;
  btn.onclick = (e) => {
    e.stopPropagation();
    if (cat.classList.contains("hidden")){
      cat.style.left = btn.offsetLeft + "px";
      cat.classList.remove("hidden");
      updateSubTrigger();
    } else {
      cat.classList.add("hidden");
    }
  };
  document.addEventListener("click", (e) => {
    if (!cat.classList.contains("hidden") && !cat.contains(e.target) && !btn.contains(e.target))
      cat.classList.add("hidden");
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") cat.classList.add("hidden");
  });
}

function selectSession(id){
  sid = id; lastSeq = -1; toolCards = {}; subCards = {}; streamBubble = null;
  $("#messages").innerHTML = "";
  deferHero();
  rbHistory = null; rbFilesDir = ""; if (rbOpen) loadRb(true);
  updateSubTrigger();
  const m = sessMeta[id];
  let head = sessTitles[id] || id;
  if (m && m.parent){
    const pt = sessDisp[m.parent] || String(m.parent).slice(0, 10);
    head = m.origin === "fork"
      ? uiT("origin_fork") + pt
      : "🌿 " + (m.sub_name ? m.sub_name + " · " : "") + uiT("origin_child") + pt;
  }
  $("#cur-session").textContent = head;
  $("#plan-badge").classList.add("hidden");
  setRunning(false);   // clear stale flag; turn/state from the stream re-syncs truth
  userScrolledUp = false;
  streamLive = false;  // replay phase: no thinking indicator until turn/state
  connect(0);
  loadSessions();
  if (!$("#tab-agents").classList.contains("hidden")) loadAgents();
}

async function newChat(){
  // v0.7: UI-only new chat — no server session until the first send/command
  // (dsh New Session pattern), so the session list stays free of empty chats.
  if (es){ es.close(); es = null; }
  sid = null; lastSeq = -1; toolCards = {}; subCards = {}; streamBubble = null;
  $("#messages").innerHTML = "";
  $("#cur-session").textContent = "new chat";
  $("#plan-badge").classList.add("hidden");
  setRunning(false);
  userScrolledUp = false;
  streamLive = false;
  deferHero();
  rbHistory = null; rbFilesDir = ""; if (rbOpen) loadRb(true);
  loadSessions();
}
async function ensureSession(){
  if (sid) return sid;
  const body = wsFilter ? {cwd: wsFilter} : {};
  const d = await api("/api/sessions", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  });
  if (!d.id){ alert(d.error || uiT("create_failed")); return sid; }
  await loadSessions();
  selectSession(d.id);
  return sid;
}

// -- composer: send + attachments ---------------------------------------------
async function send(){
  const input = $("#input");
  const text = input.value.trim();
  if ((!text && !attachments.length) || running) return;
  if (!sid){ await ensureSession(); if (!sid) return; }
  const atts = attachments.slice();
  input.value = ""; input.style.height = "auto";
  attachments = []; renderAttach(); hideMention();
  // the user/message event comes back over SSE (agent logs the full prompt,
  // attachment prefix included) — renderUserContent turns it into chips there
  await api("/api/sessions/" + encodeURIComponent(sid) + "/message", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({text, attachments: atts}),
  });
}

async function uploadFile(file){
  if (file.size > 20 * 1024 * 1024){ alert(file.name + uiT("too_big")); return; }
  const b64 = await new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(String(r.result).split(",")[1] || "");
    r.onerror = rej;
    r.readAsDataURL(file);
  });
  const r = await api("/api/upload", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({name: file.name, data: b64, sid: sid || "inbox"}),
  });
  if (r.ok){ attachments.push(r); renderAttach(); }
  else alert(uiT("upload_failed") + (r.error || "?"));
}

function renderAttach(){
  const row = $("#attach-row");
  row.innerHTML = "";
  row.classList.toggle("hidden", !attachments.length);
  attachments.forEach((a, i) => {
    const chip = document.createElement("span");
    chip.className = "attach-chip" + (a.is_image ? " img" : "");
    chip.innerHTML = (a.is_image ? "🖼️" : "📎") + " " + esc(a.name) +
      " <span class='muted'>" + fmtSize(a.size) + "</span> <b class='rm'>✕</b>";
    chip.querySelector(".rm").onclick = (e) => {
      e.stopPropagation(); attachments.splice(i, 1); renderAttach();
    };
    if (a.is_image) chip.onclick = () => previewFile(a.path);
    row.appendChild(chip);
  });
}

// drag & drop (dsh DropOverlay style)
let dragCount = 0;
function hasFiles(e){
  return e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
}
document.addEventListener("dragenter", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragCount++;
  $("#drop-overlay").classList.remove("hidden");
});
document.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
document.addEventListener("dragleave", (e) => {
  if (!hasFiles(e)) return;
  dragCount = Math.max(0, dragCount - 1);
  if (!dragCount) $("#drop-overlay").classList.add("hidden");
});
document.addEventListener("drop", async (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragCount = 0;
  $("#drop-overlay").classList.add("hidden");
  for (const f of (e.dataTransfer.files || [])) await uploadFile(f);
});

// -- @ file mention picker ------------------------------------------------------
let mentionTimer = null;
function hideMention(){
  $("#mention-box").classList.add("hidden");
  mentionItems = [];
}
function scheduleMention(){
  clearTimeout(mentionTimer);
  mentionTimer = setTimeout(mentionCheck, 150);
}
function mentionCheck(){
  const ta = $("#input"), v = ta.value, caret = ta.selectionStart;
  const before = v.slice(0, caret);
  const at = before.lastIndexOf("@");
  if (at === -1) return hideMention();
  const q = before.slice(at + 1);
  const pre = at === 0 ? "" : before[at - 1];
  if (/[\s@]/.test(q) || q.length > 60 || (pre && !/[\s(]/.test(pre)))
    return hideMention();
  api("/api/files/search?q=" + encodeURIComponent(q) + "&limit=12").then(d => {
    mentionItems = d.results || [];
    const box = $("#mention-box");
    if (!mentionItems.length) return hideMention();
    box.innerHTML = mentionItems.map((r, i) =>
      "<div class='mention-item' data-i='" + i + "'>📄 <b>" + esc(r.name) +
      "</b> <span class='muted'>" + esc(shortPath(r.path)) + "</span></div>").join("");
    box.classList.remove("hidden");
    box.querySelectorAll(".mention-item").forEach(el => {
      el.onmousedown = (e) => { e.preventDefault(); pickMention(+el.dataset.i); };
    });
  });
}
function pickMention(i){
  const r = mentionItems[i];
  if (!r) return;
  const ta = $("#input"), v = ta.value, caret = ta.selectionStart;
  const before = v.slice(0, caret);
  const at = before.lastIndexOf("@");
  ta.value = before.slice(0, at) + "@" + r.path + " " + v.slice(caret);
  hideMention(); ta.focus();
}

// -- / command palette (dsh commands: run without a model message) ----------
let commandItems = [], cmdTimer = null;
async function loadCommands(){
  try { commandItems = (await api("/api/commands")).commands || []; }
  catch (e) { commandItems = []; }
}
function hideCmd(){ $("#command-box").classList.add("hidden"); }
function scheduleCmd(){ clearTimeout(cmdTimer); cmdTimer = setTimeout(cmdCheck, 120); }
function cmdCheck(){
  const ta = $("#input"), v = ta.value, box = $("#command-box");
  if (!v.startsWith("/")) return hideCmd();
  const q = v.slice(1).split(/\s/)[0].toLowerCase();
  const items = commandItems.filter(c => c.name.startsWith(q));
  if (!items.length) return hideCmd();
  box.innerHTML = items.map(c =>
    "<div class='cmd-item' data-n='" + esc(c.name) + "'><b>/" + esc(c.name) + "</b>" +
    (c.input ? " <span class='muted'>" + esc(c.input) + "</span>" : "") +
    " <span class='muted'>" + esc(c.description || "") + "</span></div>").join("");
  box.classList.remove("hidden");
  box.querySelectorAll(".cmd-item").forEach(el => {
    el.onmousedown = (e) => { e.preventDefault(); runCommand(el.dataset.n); };
  });
}
async function runCommand(name){
  hideCmd();
  const ta = $("#input");
  const full = ta.value.replace(/^\//, "");
  const sp = full.indexOf(" ");
  const args = sp === -1 ? "" : full.slice(sp + 1);
  ta.value = ""; ta.style.height = "auto";
  if (!sid) await ensureSession();
  const r = await api("/api/sessions/" + encodeURIComponent(sid) + "/command", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({name, args})});
  if (r.error){ addMsg("error", esc(r.error)); return; }
  if (name === "export")
    window.open("/api/sessions/" + encodeURIComponent(sid) + "/export", "_blank");
}

// -- sidebar tabs: chats / files / agents --------------------------------------
function switchTab(t){
  document.querySelectorAll(".tabs button").forEach(x =>
    x.classList.toggle("active", x.dataset.tab === t));
  $("#tab-chats").classList.toggle("hidden", t !== "chats");
  $("#tab-files").classList.toggle("hidden", t !== "files");
  $("#tab-agents").classList.toggle("hidden", t !== "agents");
  if (t === "files" && !filesLoaded) loadRootDir();
  if (t === "agents") loadAgents();
}

async function loadRootDir(){
  const st = await api("/api/state");
  workdir = st.workdir || "";
  $("#files-root").textContent = shortPath(workdir);
  $("#files-root").title = workdir;
  await renderDir(workdir, $("#file-tree"), 0);
  filesLoaded = true;
}

async function renderDir(dir, container, depth){
  const d = await api("/api/files?dir=" + encodeURIComponent(dir));
  container.innerHTML = "";
  if (d.error){
    container.innerHTML = "<div class='muted pad'>" + esc(d.error) + "</div>";
    return;
  }
  for (const e of (d.entries || [])){
    const row = document.createElement("div");
    row.className = "file-row" + (e.is_dir ? " dir" : "");
    row.style.paddingLeft = (8 + depth * 12) + "px";
    row.innerHTML = (e.is_dir ? "📁 " : "📄 ") + esc(e.name) +
      (e.is_dir ? "" : " <span class='muted'>" + fmtSize(e.size) + "</span>");
    if (e.is_dir){
      row.onclick = async () => {
        const nx = row.nextElementSibling;
        if (nx && nx.classList.contains("file-sub")){ nx.remove(); return; }
        const sub = document.createElement("div");
        sub.className = "file-sub";
        row.after(sub);
        await renderDir(e.path, sub, depth + 1);
      };
    } else {
      row.onclick = () => previewFile(e.path);
    }
    container.appendChild(row);
  }
}

async function loadAgents(){
  const box = $("#agent-tree");
  if (!sid){ box.innerHTML = "<span class='muted pad'>no session</span>"; return; }
  const d = await api("/api/subagents?sid=" + encodeURIComponent(sid));
  box.innerHTML = "";
  if (d.error){
    box.innerHTML = "<span class='muted pad'>" + esc(d.error) + "</span>";
    return;
  }
  const renderNode = (n, depth) => {
    const row = document.createElement("div");
    row.className = "agent-row" + (d.current && n.id === d.current ? " current" : "");
    row.style.paddingLeft = (8 + depth * 14) + "px";
    const st = n.status === "running" ? "<span class='state pending'>running</span>"
      : n.status === "completed" ? "<span class='state done'>completed</span>"
      : "<span class='muted'>" + esc(n.status) + "</span>";
    row.innerHTML = (depth === 0 ? "👑 " : "🤖 ") + "<b>" + esc(n.name) + "</b> " + st +
      (n.id === d.current ? " <span class='lin'>← " + uiT("tree_here") + "</span>" : "") +
      (n.label ? " <span class='muted'>" + esc(n.label) + "</span>" : "");
    row.title = n.id;
    row.onclick = () => { if (n.id && n.id !== sid) selectSession(n.id); };
    box.appendChild(row);
    (n.children || []).forEach(c => renderNode(c, depth + 1));
  };
  if (d.current && d.current !== d.id){
    const hint = document.createElement("div");
    hint.className = "muted pad";
    hint.style.fontSize = "11px";
    hint.textContent = "🌿 showing the ancestor tree — you are a subsession in it (highlighted)";
    box.appendChild(hint);
  }
  renderNode(d, 0);
}

// -- opened files (sidebar) — dsh AttachmentRail/panel close pattern ----------
function markOpened(path){
  if (openedFiles.some(f => f.path === path)) return;
  const name = String(path).split("/").pop() || path;
  openedFiles.push({path, name});
  renderOpened();
}
function closeOpened(path){
  openedFiles = openedFiles.filter(f => f.path !== path);
  if (currentPreviewPath === path) closePreview();
  renderOpened();
}
function renderOpened(){
  const wrap = $("#opened-wrap"), box = $("#opened-files");
  if (!wrap || !box) return;
  wrap.classList.toggle("hidden", !openedFiles.length);
  box.innerHTML = openedFiles.map(f => {
    const ext = String(f.path).toLowerCase().split(".").pop();
    const icon = IMG_EXT.includes(ext) ? "🖼️" : "📄";
    return "<div class='opened-row' data-path='" + esc(f.path) + "' title='" + esc(f.path) + "'>" +
      icon + " <span class='fname'>" + esc(f.name) + "</span>" +
      "<b class='opened-x' title='" + uiT("close") + "'>✕</b></div>";
  }).join("");
  box.querySelectorAll(".opened-row").forEach(row => {
    row.onclick = () => previewFile(row.dataset.path);
    row.querySelector(".opened-x").onclick = (e) => {
      e.stopPropagation(); closeOpened(row.dataset.path);
    };
  });
}

// -- file preview ----------------------------------------------------------------
async function previewFile(path){
  // v0.7: preview opens in the right sidebar pane (dsh documentpreview) — no pop-up
  currentPreviewPath = path;
  markOpened(path);
  if (!rbOpen) setRightbar(true);
  showRbTab("preview");
  const p = String(path);
  const ext = p.toLowerCase().split(".").pop().split("?")[0];
  const name = p.split("/").pop() || p;
  const isRemote = /^(https?:|data:)/i.test(p);
  const icon = IMG_EXT.includes(ext) ? "🖼️"
             : VIDEO_EXT.includes(ext) ? "🎬"
             : AUDIO_EXT.includes(ext) ? "🎵" : "📄";
  const box = $("#rb-preview");
  box.innerHTML =
    "<div class='pv-head'>" + icon + " <span class='fname' title='" + esc(path) + "'>" +
    esc(name) + "</span>" +
    "<button class='pv-btn' id='pv-insert' title='" + uiT("pv_insert") + "'>@</button>" +
    "<button class='pv-btn' id='pv-close' title='" + uiT("pv_close") + "'>✕</button></div>" +
    "<div class='pv-path muted'>" + esc(path) + "</div>" +
    "<div class='pv-body' id='pv-body'><span class='muted'>loading…</span></div>";
  $("#pv-insert").onclick = () => {
    const ta = $("#input");
    ta.value = (ta.value ? ta.value.replace(/\s*$/, " ") : "") + "@" + path + " ";
    ta.focus();
  };
  $("#pv-close").onclick = () => closePreview();
  const wrap = $("#pv-body");
  const src = isRemote ? p : "/api/file?path=" + encodeURIComponent(p);
  const dl = "<div class='pv-dl muted'><a href='" + esc(src) +
    "' target='_blank' rel='noopener'>" + uiT("download_file") + "</a></div>";
  if (VIDEO_EXT.includes(ext)){
    wrap.innerHTML = "<video class='pv-video' controls src='" + esc(src) + "'></video>" + dl;
    return;
  }
  if (AUDIO_EXT.includes(ext)){
    wrap.innerHTML = "<audio class='pv-audio' controls src='" + esc(src) + "'></audio>" + dl;
    return;
  }
  if (IMG_EXT.includes(ext)){
    wrap.innerHTML = "<img class='preview-img' src='" + esc(src) + "'>" + dl;
    return;
  }
  if (isRemote){
    wrap.innerHTML = "<span class='muted'>" + uiT("url_file") + "</span>" + dl;
    return;
  }
  try {
    const r = await fetch("/api/file?path=" + encodeURIComponent(path));
    if (!r.ok){
      wrap.innerHTML = "<span class='muted'>" + uiT("open_failed") + " (" + r.status + ") — " +
        "<a href='/api/file?path=" + encodeURIComponent(path) +
        "' target='_blank'>" + uiT("download") + "</a></span>";
      return;
    }
    const ctype = r.headers.get("content-type") || "";
    if (ctype.indexOf("text/") === -1 && ctype.indexOf("json") === -1){
      wrap.innerHTML = "<span class='muted'>" + uiT("binary_file") +
        "<a href='/api/file?path=" + encodeURIComponent(path) +
        "' target='_blank'>" + uiT("download") + "</a></span>";
      return;
    }
    const t = await r.text();
    wrap.innerHTML = "<pre class='code preview-text'>" + esc(t.slice(0, 100000)) + "</pre>";
  } catch (e) {
    wrap.innerHTML = "<span class='muted'>error: " + esc(e.message) + "</span>";
  }
}
function closePreview(){
  currentPreviewPath = null;
  const box = $("#rb-preview");
  if (box) box.innerHTML = "<div class='rb-empty'>—</div>";
}

// -- modals ----------------------------------------------------------------------
function closeModal(){
  $("#modal").classList.add("hidden");
  $("#modal-body").classList.add("hidden");
  $("#modal-memory-wrap").classList.add("hidden");
  $("#modal-save").classList.add("hidden");
}
async function openSkills(){
  const d = await api("/api/skills");
  $("#modal-title").textContent = "Skills";
  $("#modal-body").classList.remove("hidden");
  $("#modal-memory-wrap").classList.add("hidden");
  $("#modal-save").classList.add("hidden");
  const body = $("#modal-body");
  body.innerHTML = (d.skills || []).map(s =>
    "<div class='skill-item' data-name='" + esc(s.name) + "'><b>" + esc(s.name) +
    "</b><div class='muted'>" + esc(s.description) + "</div></div>").join("")
    || "<span class='muted'>no skills</span>";
  body.querySelectorAll(".skill-item").forEach(el => {
    el.onclick = async () => {
      const r = await api("/api/skills/" + encodeURIComponent(el.dataset.name));
      body.textContent = r.text || r.error || "";
    };
  });
  $("#modal").classList.remove("hidden");
}
let memBudget = 2000;
function memCounts(){
  const m = $("#modal-memory").value.length, u = $("#modal-user").value.length;
  const cm = $("#mem-count-m"), cu = $("#mem-count-u");
  cm.textContent = m + "/" + memBudget;
  cu.textContent = u + "/" + memBudget;
  cm.className = "mem-count" + (m > memBudget ? " over" : "");
  cu.className = "mem-count" + (u > memBudget ? " over" : "");
}
async function openMemory(){
  const d = await api("/api/memory");
  $("#modal-title").textContent = "Memory";
  $("#modal-body").classList.add("hidden");
  $("#modal-memory-wrap").classList.remove("hidden");
  $("#modal-save").classList.remove("hidden");
  memBudget = d.budget || 2000;
  $("#modal-memory").value = d.memory || "";
  $("#modal-user").value = d.user || "";
  memCounts();
  $("#modal").classList.remove("hidden");
}
async function saveMemory(){
  const btn = $("#modal-save");
  btn.disabled = true;
  try {
    for (const [target, sel] of [["memory", "#modal-memory"], ["user", "#modal-user"]]){
      const r = await api("/api/memory", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({target, text: $(sel).value}),
      });
      if (r && r.error) throw new Error(r.error);
    }
    closeModal();
  } catch (e) {
    $("#modal-title").textContent = "Memory — " + (e.message || "save failed");
  } finally {
    btn.disabled = false;
  }
}
$("#modal-memory").oninput = memCounts;
$("#modal-user").oninput = memCounts;

// -- settings ---------------------------------------------------------------------
// model registry + discovery (dsh catalog seam): list/add/remove/select models,
// search models from an arbitrary provider URL
async function renderSubModels(allowed){
  const box = $("#set-sub-models");
  if (!box) return;
  let d = null;
  try { d = await api("/api/models"); } catch (e) { d = null; }
  // clear AFTER the await — two concurrent calls must not interleave
  // (clear/await/append doubled the checkbox rows)
  box.innerHTML = "";
  const ids = [];
  const cur = (d && d.current) || "";
  if (cur) ids.push(cur);
  for (const m of ((d && d.models) || [])) if (m && !ids.includes(m)) ids.push(m);
  for (const e of ((d && d.registry) || [])) if (e && e.id && !ids.includes(e.id)) ids.push(e.id);
  if (!ids.length){
    box.innerHTML = "<div class='muted'>no models available</div>";
    return;
  }
  const allowedSet = new Set(allowed || []);
  for (const id of ids){
    const row = document.createElement("label");
    row.className = "submodel-row";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "submodel-cb";
    cb.value = id;
    cb.checked = allowedSet.has(id);
    row.appendChild(cb);
    const sp = document.createElement("span");
    sp.textContent = id === cur ? id + " (main)" : id;
    row.appendChild(sp);
    box.appendChild(row);
  }
}

function populateModelSel(d){
  const ms = $("#model-sel");
  if (!ms) return;
  const ids = [];
  const cur = d.current || "";
  if (cur) ids.push(cur);
  for (const m of (d.models || [])) if (m && !ids.includes(m)) ids.push(m);
  for (const e of (d.registry || [])) if (e && e.id && !ids.includes(e.id)) ids.push(e.id);
  ms.innerHTML = ids.map(m =>
    "<option value=\"" + esc(m) + "\">" + esc(m) + "</option>").join("");
  ms.value = cur;
}
async function loadModelsSec(){
  const box = $("#model-registry");
  if (!box) return;
  try {
    const d = await api("/api/models");
    const reg = d.registry || [];
    const cur = d.current || "";
    // dsh-style provider card (LLM Provider + capacity readout)
    const pb = $("#mp-base"); if (pb) pb.textContent = d.base_url || "";
    const pchk = $("#mp-keycheck");
    if (pchk && !pchk.__wired){
      pchk.__wired = true;
      pchk.onclick = async () => {
        const st = $("#mp-key-status");
        st.className = "key-status"; st.textContent = uiT("checking") + "…";
        try {
          const r = await api("/api/models/verify", {method: "POST",
            headers: {"Content-Type": "application/json"}, body: JSON.stringify({})});
          if (r.valid){ st.className = "key-status ok";
            st.textContent = "✓ " + uiT("key_valid") + (r.models ? " (" + r.models + " models)" : ""); }
          else { st.className = "key-status bad"; st.textContent = "✗ " + (r.error || uiT("key_bad")); }
        } catch (err){ st.className = "key-status bad"; st.textContent = "✗ " + err; }
      };
    }
    const pp = $("#mp-provider");
    if (pp) pp.innerHTML = "model: <b style='color:var(--text)'>" + esc(cur || "—") +
      "</b> · registry " + reg.length + " entries";
    const pc = $("#mp-caps");
    if (pc){
      const ac = !(Number(d.ctx_cfg) > 0), am = !(Number(d.mt_cfg) > 0);
      pc.textContent = "ctx: " + (d.context_window ?
        Number(d.context_window).toLocaleString() + (ac ? " (auto)" : "") : "—") +
        " · max_tok: " + (d.max_tokens ?
        Number(d.max_tokens).toLocaleString() + (am ? " (auto)" : "") : "—");
    }
    box.innerHTML = "";
    if (!reg.length){
      box.innerHTML = "<span class='muted'>" + uiT("registry_empty") + "</span>";
      return;
    }
    for (const e of reg){
      const mods = String(e.input_modalities || "text").toLowerCase();
      const vision = mods.indexOf("image") >= 0;
      const row = document.createElement("div");
      row.className = "model-row" + (e.id === cur ? " active" : "");
      const head = document.createElement("div");
      head.className = "mrow-head";
      head.innerHTML = "<span class='mid' title='" + esc(e.id) + "'>" +
        esc(e.name ? e.name + " · " + e.id : e.id) + "</span>" +
        "<span class='muted base' title='" + esc(e.base_url || "(default provider)") + "'>" +
        esc(e.base_url || "(default)") + "</span>" +
        (e.api_key_set
          ? "<span class='mbadge ky' title='" + esc(uiT("badge_key_set")) + "'>🔑</span>"
          : "<span class='mbadge nokey' title='" + esc(uiT("badge_key_unset")) + "'>🔑∅</span>") +
        (vision ? "<span class='mbadge vis' title='" + esc(uiT("badge_vision")) + "'>🖼️</span>" : "") +
        (Number(e.context_window) > 0 ? "<span class='mbadge cap' title='context window'>" + Number(e.context_window).toLocaleString() + "</span>" : "") +
        (Number(e.max_tokens) > 0 ? "<span class='mbadge cap' title='max tokens'>" + Number(e.max_tokens).toLocaleString() + "</span>" : "") +
        (e.api_key_set && !e.base_url ? "<span class='mbadge warn' title='" + esc(uiT("badge_key_nobase")) + "'>⚠</span>" : "");
      const use = document.createElement("button");
      use.textContent = "Use";
      use.title = uiT("use_now_title");
      use.onclick = async () => {
        await api("/api/models/select", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({id: e.id, base_url: e.base_url || ""})});
        populateModelSel(await api("/api/models"));
        loadModelsSec();
      };
      const del = document.createElement("button");
      del.textContent = "✕";
      del.className = "danger";
      del.title = uiT("del_registry");
      del.onclick = async () => {
        await api("/api/models/remove", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({id: e.id})});
        loadModelsSec();
        populateModelSel(await api("/api/models"));
      };
      const edit = document.createElement("button");
      edit.textContent = "✎";
      edit.title = uiT("row_edit_title");
      head.appendChild(use); head.appendChild(edit); head.appendChild(del);
      row.appendChild(head);
      // dsh-style editor card — one open at a time, under its own row
      const ed = document.createElement("div");
      ed.className = "model-editor hidden";
      ed.innerHTML =
        "<div class='ed-grid'>" +
        "<label>" + esc(uiT("ed_name")) + "<input class='ed-name' type='text' value='" + esc(e.name || "") + "'></label>" +
        "<label>" + esc(uiT("ed_base")) + "<input class='ed-base' type='text' value='" + esc(e.base_url || "") + "' placeholder='" + esc(uiT("row_base_ph")) + "'></label>" +
        "<label>" + esc(uiT("ed_key")) + "<span class='ed-keywrap'><input class='ed-key' type='password' autocomplete='new-password' placeholder='" + esc(e.api_key_set ? uiT("row_key_set") : uiT("row_key_ph")) + "'><button type='button' class='ed-eye' title='" + esc(uiT("ed_eye_title")) + "'>👁</button><button type='button' class='ed-check' title='" + esc(uiT("ed_check")) + "'>✓</button></span></label>" +
        "<div class='ed-key-status'></div>" +
        "<label>" + esc(uiT("ed_ctx")) + "<input class='ed-ctx' type='number' min='0' step='1024' value='" + (e.context_window || "") + "'></label>" +
        "<label>" + esc(uiT("ed_maxtok")) + "<input class='ed-maxtok' type='number' min='0' step='256' value='" + (e.max_tokens || "") + "'></label>" +
        "<label class='ed-vis'><input class='ed-vision' type='checkbox'" + (vision ? " checked" : "") + "><span>" + esc(uiT("ed_vision")) + "</span></label>" +
        "<label class='ed-clear'><input class='ed-clearkey' type='checkbox'><span>" + esc(uiT("ed_clearkey")) + "</span></label>" +
        "</div>" +
        "<div class='ed-err err hidden'></div>" +
        "<div class='ed-actions'><button type='button' class='ed-cancel'>" + esc(uiT("ed_cancel")) + "</button>" +
        "<button type='button' class='ed-save'>" + esc(uiT("ed_save")) + "</button></div>";
      const keyIn = ed.querySelector(".ed-key");
      ed.querySelector(".ed-eye").onclick = () => {
        keyIn.type = keyIn.type === "password" ? "text" : "password";
      };
      keyIn.oninput = () => { if (keyIn.type === "text" && !keyIn.value) keyIn.type = "password"; };
      const chkBtn = ed.querySelector(".ed-check");
      if (chkBtn) chkBtn.onclick = async () => {
        const st = ed.querySelector(".ed-key-status");
        st.className = "ed-key-status";
        st.textContent = uiT("checking") + "…";
        const pay = {id: e.id};
        const bv = ed.querySelector(".ed-base").value.trim();
        if (bv) pay.base_url = bv;
        const kvv = keyIn.value.trim();
        if (kvv){ const AKJ = "api_" + String.fromCharCode(107) + "ey"; pay[AKJ] = kvv; }
        try {
          const r = await api("/api/models/verify", {method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(pay)});
          if (r.valid){
            st.className = "ed-key-status ok";
            st.textContent = "✓ " + uiT("key_valid") + (r.models ? " (" + r.models + " models)" : "");
          } else {
            st.className = "ed-key-status bad";
            st.textContent = "✗ " + (r.error || uiT("key_bad"));
          }
        } catch (err){ st.className = "ed-key-status bad"; st.textContent = "✗ " + err; }
      };
      ed.querySelector(".ed-cancel").onclick = () => {
        ed.classList.add("hidden");
        keyIn.value = ""; keyIn.type = "password";
      };
      ed.querySelector(".ed-save").onclick = async () => {
        const errEl = ed.querySelector(".ed-err");
        errEl.classList.add("hidden"); errEl.textContent = "";
        const showErr = (msg) => { errEl.textContent = msg; errEl.classList.remove("hidden"); };
        const kv = keyIn.value.trim();
        if (kv && !/^[\x21-\x7E]+$/.test(kv)){
          showErr(uiT("err_key_ascii")); return;
        }
        if (kv && /^[A-Z_][A-Z0-9_]*=[^=]/.test(kv)){
          showErr(uiT("err_key_env")); return;
        }
        const nm = ed.querySelector(".ed-name").value.trim();
        if (!nm){ showErr(uiT("err_name")); return; }
        const payload = {update: true, id: e.id, old_base: e.base_url || "",
          base_url: ed.querySelector(".ed-base").value.trim(),
          name: nm,
          input_modalities: ed.querySelector(".ed-vision").checked ? "text,image" : "text",
          context_window: parseInt(ed.querySelector(".ed-ctx").value) || 0,
          max_tokens: Number(ed.querySelector(".ed-maxtok").value) || 0};
        if (ed.querySelector(".ed-clearkey")?.checked){
          payload["clear_api_" + String.fromCharCode(107) + "ey"] = true;
        } else if (kv){
          const AKJ = "api_" + String.fromCharCode(107) + "ey";
          payload[AKJ] = kv;
        }

        try {
          const r = await api("/api/models", {method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(payload)});
          if (r && r.error){ showErr(r.error); return; }
        } catch (err){ showErr(String(err)); return; }
        keyIn.value = ""; keyIn.type = "password";
        loadModelsSec();
        populateModelSel(await api("/api/models"));
      };
      edit.onclick = () => {
        const was = !ed.classList.contains("hidden");
        document.querySelectorAll("#model-registry .model-editor")
          .forEach(x => x.classList.add("hidden"));
        if (!was) ed.classList.remove("hidden");
      };
      row.appendChild(ed);
      box.appendChild(row);
    }
  } catch (e) { box.textContent = "error: " + e; }
}
async function discoverModels(){
  const url = $("#disc-url").value.trim();
  const res = $("#disc-results");
  if (!url){ res.innerHTML = "<span class='muted'>" + uiT("need_url") + "</span>"; return; }
  res.innerHTML = "<span class='muted'>" + uiT("searching") + "</span>";
  try {
    const d = await api("/api/models/discover", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({base_url: url, api_key: $("#disc-key").value.trim()})});
    res.innerHTML = "";
    if (!d.ok){
      res.innerHTML = "<span class='err'>❌ " + esc(d.error || "discovery failed") + "</span>";
      return;
    }
    const info = document.createElement("div");
    info.className = "muted";
    info.textContent = (d.count || 0) + " " + uiT("models_from") + " " + d.base_url;
    res.appendChild(info);
    const ids = d.models || [];
    if (!ids.length){
      res.innerHTML = "<span class='muted'>" + uiT("no_models") + "</span>";
      return;
    }
    for (const mid of ids){
      const row = document.createElement("div");
      row.className = "model-row disc";
      row.innerHTML = "<span class='mid'>" + esc(mid) + "</span>";
      const add = document.createElement("button");
      add.textContent = "+ Add";
      add.title = uiT("add_registry_title");
      add.onclick = async () => {
        const AKJ = "api_" + String.fromCharCode(107) + "ey";
        const kv = $("#disc-key").value.trim();
        const pay = {id: mid, base_url: url};
        if (kv) pay[AKJ] = kv;
        await api("/api/models", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify(pay)});
        loadModelsSec();
        populateModelSel(await api("/api/models"));
      };
      const use = document.createElement("button");
      use.textContent = "Use";
      use.title = uiT("use_now_title");
      use.onclick = async () => {
        await api("/api/models/select", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({id: mid, base_url: url})});
        populateModelSel(await api("/api/models"));
        loadModelsSec();
      };
      row.appendChild(add);
      row.appendChild(use);
      res.appendChild(row);
    }
  } catch (e){
    res.innerHTML = "<span class='err'>❌ " + esc(String(e)) + "</span>";
  }
}
async function openSettings(){
  const s = await api("/api/settings");
  $("#set-base").value = s.base_url || "";
  $("#set-model").value = s.model || "";
  $("#set-key").value = "";
  $("#set-temp").value = s.temperature ?? "";
  $("#set-mode").value = s.mode || "standard";
  $("#set-think").value = s.think_level || "auto";
  $("#set-lang").value = s.language || "";
  $("#set-comp-trig").value = Math.round((s.compaction_threshold_percent || 0) * 100);
  $("#set-serve-home").checked = !!s.serve_home;
  const wpw = $("#set-webpw");
  if (wpw) { wpw.value = ""; wpw.placeholder = s.web_password_set ? "•••••••• (set)" : "(not set)"; }
  $("#set-steps").value = s.max_steps ?? "";
  $("#set-ctx").value = s.context_window ?? "";
  $("#set-maxtok").value = s.max_tokens ?? "";
  $("#set-appr").value = s.approvals_policy || "auto";
  $("#set-appr-timeout").value = s.approvals_timeout ?? "";
  $("#set-comp-events").value = s.compaction_max_events ?? "";
  $("#set-comp-turns").value = s.compaction_keep_user_turns ?? "";
  $("#set-sub-par").value = s.subagents_max_parallel ?? 4;
  $("#set-sub-depth").value = s.subagents_max_depth ?? 2;
  renderSubModels(s.subagents_allowed_models || []);
  renderSubModels(s.subagents_allowed_models || []);
  const sdm = $("#set-sub-defmodel"); if (sdm) sdm.value = s.subagents_default_model || "";
  $("#set-msg").textContent = "";
  loadModelsSec();
  const first = document.querySelector("#settings-rail .rail-item");
  if (first) first.click();
  $("#modal-settings").classList.remove("hidden");
}
function closeSettings(){ $("#modal-settings").classList.add("hidden"); }
async function saveSettings(){
  const body = {
    base_url: $("#set-base").value.trim(),
    model: $("#set-model").value.trim(),
    temperature: parseFloat($("#set-temp").value),
    mode: $("#set-mode").value,
    think_level: $("#set-think").value,
    language: $("#set-lang").value,
    compaction_threshold_percent: (parseInt($("#set-comp-trig").value, 10) || 0) / 100,
    serve_home: $("#set-serve-home").checked ? 1 : 0,
    max_steps: parseInt($("#set-steps").value),
    context_window: parseInt($("#set-ctx").value) || 0,
    max_tokens: parseInt($("#set-maxtok").value) || 0,
    approvals_policy: $("#set-appr").value,
    approvals_timeout: parseInt($("#set-appr-timeout").value) || undefined,
    compaction_max_events: parseInt($("#set-comp-events").value) || undefined,
    compaction_keep_user_turns: parseInt($("#set-comp-turns").value) || undefined,
    subagents_max_parallel: parseInt($("#set-sub-par").value, 10) || undefined,
    subagents_max_depth: parseInt($("#set-sub-depth").value, 10) || undefined,
    subagents_allowed_models: [...document.querySelectorAll("#set-sub-models .submodel-cb:checked")].map(c => c.value),
    subagents_allowed_models: [...document.querySelectorAll("#set-sub-models .submodel-cb:checked")].map(c => c.value),
    subagents_default_model: ($("#set-sub-defmodel")?.value || "").trim(),
  };
  const webpw = $("#set-webpw")?.value || "";
  if (webpw) body.web_password = webpw;   // empty = leave unchanged
  const pw = $("#set-key").value;
  if (pw) {
    const kf = "api_" + "key";
    body[kf] = pw;
  }
  const r = await api("/api/settings", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  });
  if (r.ok){
    $("#set-msg").textContent = uiT("saved") + (r.saved ? " → " + r.saved : "");
    UII18N.setFromSettings($("#set-lang").value); UII18N.applyI18n();
    const st = await api("/api/state");
    $("#model-badge").textContent =
      (st.model || "?") + " · " + (st.tools || []).length + " tools";
    setTimeout(closeSettings, 900);
  } else {
    $("#set-msg").textContent = "Error: " + (r.error || "save failed");
  }
}

// -- wiring ------------------------------------------------------------------------
$("#btn-new").onclick = newChat;
const _btnWsNew = $("#btn-ws-new");
if (_btnWsNew) _btnWsNew.onclick = wsCreate;
$("#btn-send").onclick = send;
$("#btn-stop").onclick = async () => {
  if (sid) await api("/api/sessions/" + encodeURIComponent(sid) + "/cancel",
                     {method: "POST"});
};
$("#btn-skills").onclick = openSkills;
$("#btn-memory").onclick = openMemory;
$("#btn-settings").onclick = openSettings;
$("#set-save").onclick = saveSettings;
$("#set-close").onclick = closeSettings;
$("#set-close2").onclick = closeSettings;
document.querySelectorAll("#settings-rail .rail-item").forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll("#settings-rail .rail-item").forEach(b =>
      b.classList.toggle("active", b === btn));
    document.querySelectorAll("#modal-settings .settings-pane").forEach(p =>
      p.classList.toggle("hidden", p.dataset.pane !== btn.dataset.sec));
  };
});
$("#disc-btn").onclick = discoverModels;

// -- v0.7: right sidebar (dsh sidebar-right pattern) -------------------------
let rbOpen = localStorage.getItem("hdh-rightbar") === "1";
let rbTab = localStorage.getItem("hdh-rightbar-tab") || "todos";
let rbHistory = null;

function setRightbar(open){
  rbOpen = open;
  localStorage.setItem("hdh-rightbar", open ? "1" : "0");
  $("#rightbar").classList.toggle("hidden", !open);
  $("#btn-rightbar").classList.toggle("active", open);
  if (open) loadRb(true);
}
function showRbTab(t){
  rbTab = t;
  localStorage.setItem("hdh-rightbar-tab", t);
  document.querySelectorAll(".rb-tabs button[data-rb]").forEach(b =>
    b.classList.toggle("active", b.dataset.rb === t));
  document.querySelectorAll(".rb-pane").forEach(p =>
    p.classList.toggle("hidden", p.dataset.rbpane !== t));
  loadRb(true);
}
async function loadRb(force){
  if (!rbOpen) return;
  if (force || rbHistory === null){
    rbHistory = null;
    if (sid){
      try {
        rbHistory = (await api("/api/sessions/" + encodeURIComponent(sid) + "/history")).events || [];
      } catch (e) { rbHistory = []; }
    }
  }
  const evs = rbHistory || [];
  if (rbTab === "todos") renderRbTodos(evs);
  else if (rbTab === "files") await renderRbFiles();
  else if (rbTab === "context") await renderRbContext(evs);
  else if (rbTab === "preview") { /* rendered on demand by previewFile */ }
  else await renderRbSession(evs);
}
function rbKv(k, v){
  return "<div class='rb-kv'><span class='k'>" + k + "</span><span class='v'>" + v + "</span></div>";
}
function renderRbTodos(evs){
  const box = $("#rb-todos");
  let todos = null;
  for (const e of evs) if (e.type === "todo/write") todos = e.todos || [];
  if (!todos || !todos.length){
    box.innerHTML = "<h5>📋 Todos</h5><div class='rb-empty'>" + uiT("todos_empty") +
      "<div class='rb-note'>" + uiT("todos_note") + "</div></div>";
    return;
  }
  const done = todos.filter(t => t.status === "completed").length;
  let h = "<h5>📋 Todos</h5><div class='rb-note'>" + done + "/" + todos.length + " completed</div>" +
    "<div class='rb-bar'><div style='width:" + Math.round(done / todos.length * 100) + "%'></div></div>";
  for (const t of todos){
    const mark = t.status === "completed" ? "✅" : t.status === "in_progress" ? "🔄" : "⬜";
    const cls = t.status === "completed" ? "done" : t.status === "in_progress" ? "prog" : "";
    h += "<div class='rb-item " + cls + "'><span class='st'>" + mark + "</span><span>" + esc(t.content) + "</span></div>";
  }
  box.innerHTML = h;
}
let rbFilesDir = "";   // workspace browser subpath ("" = workdir root)
async function renderRbFiles(){
  const box = $("#rb-files");
  if (!sid){ box.innerHTML = "<h5>📁 Files</h5><div class='rb-empty'>" + uiT("no_session") + "</div>"; return; }
  let h = "<h5>📁 " + uiT("files_title") + "</h5>";
  // Workspace browser (dsh "Workspace files": browse project files, drill into dirs)
  h += "<div class='rb-note' style='margin:10px 0 4px'>Workspace" +
       (rbFilesDir ? " › " + esc(rbFilesDir.split("/").join(" › ")) : "") + "</div>";
  if (rbFilesDir) h += "<div class='rb-item click' data-up='1'><span class='st'>⬆</span><span>..</span></div>";
  const wdir = workdir + (rbFilesDir ? "/" + rbFilesDir : "");
  let ws = [];
  try { ws = (await api("/api/files?dir=" + encodeURIComponent(wdir))).entries || []; }
  catch (e) { ws = []; }
  if (!ws.length) h += "<div class='rb-empty'>" + uiT("empty") + "</div>";
  for (const e of ws){
    if (e.is_dir){
      const sub = rbFilesDir ? rbFilesDir + "/" + e.name : e.name;
      h += "<div class='rb-item click' data-dir='" + esc(sub) + "'><span class='st'>📁</span><span>" +
           esc(e.name) + "</span></div>";
    } else {
      const kb = e.size > 1048576 ? (e.size / 1048576).toFixed(1) + " MB"
                                   : Math.max(1, Math.round(e.size / 1024)) + " KB";
      h += "<div class='rb-item click' data-path='" + esc(e.path) + "'><span class='st'>📄</span><span>" +
           esc(e.name) + " · " + kb + "</span></div>";
    }
  }
  const dirs = [["Uploads", workdir + "/uploads/" + sid],
                ["Outputs", workdir + "/sessions/" + sid + "/outputs"]];
  for (const [label, dir] of dirs){
    h += "<div class='rb-note' style='margin:10px 0 4px'>" + label + "</div>";
    let es = [];
    try { es = (await api("/api/files?dir=" + encodeURIComponent(dir))).entries || []; }
    catch (e) { es = []; }
    if (!es.length) h += "<div class='rb-empty'>" + uiT("empty") + "</div>";
    for (const e of es){
      if (e.is_dir){
        h += "<div class='rb-item'><span class='st'>📁</span><span>" + esc(e.name) + "</span></div>";
      } else {
        const kb = e.size > 1048576 ? (e.size / 1048576).toFixed(1) + " MB"
                                     : Math.max(1, Math.round(e.size / 1024)) + " KB";
        h += "<div class='rb-item click' data-path='" + esc(e.path) + "'><span class='st'>📄</span><span>" +
             esc(e.name) + " · " + kb + "</span></div>";
      }
    }
  }
  box.innerHTML = h;
  box.querySelectorAll(".rb-item.click[data-dir]").forEach(el => {
    el.onclick = () => { rbFilesDir = el.dataset.dir; renderRbFiles(); };
  });
  const up = box.querySelector("[data-up]");
  if (up) up.onclick = () => { rbFilesDir = ""; renderRbFiles(); };
  box.querySelectorAll(".rb-item.click[data-path]").forEach(el => {
    el.onclick = () => previewFile(el.dataset.path);
  });
}
async function renderRbContext(evs){
  const box = $("#rb-context");
  // weighted estimate: non-ASCII (Thai/CJK) ≈ 1 token/char, ASCII ≈ 1/4
  const ttok = (s) => { s = String(s == null ? "" : s); let na = 0;
    for (const ch of s) if (ch.codePointAt(0) > 127) na++;
    return na + Math.floor((s.length - na) / 4); };
  let histTok = 0, uTurns = 0, aMsgs = 0, thinkEv = 0, toolEv = 0;
  const upto = (sessMeta[sid] || {}).shadowed_upto;   // skip events the model no longer sees
  for (const e of evs){
    const t = e.type || "";
    if (t === "compaction/summary"){ histTok += ttok(e.summary); continue; }
    if (typeof upto === "number" && typeof e.seq === "number" && e.seq <= upto) continue;
    if (t === "user/message"){ uTurns++; histTok += ttok(e.content); }
    else if (t === "assistant/message"){ aMsgs++; histTok += ttok(e.content); }
    else if (t === "assistant/reasoning"){ thinkEv++; histTok += ttok(e.content); }
    else if (t.startsWith("tool/")){ toolEv++; histTok += ttok(JSON.stringify(e)); }
  }
  const sys = sysTokens || 0;
  const total = histTok + sys;
  let cw = 131072, cwSrc = uiT("ctx_ref");
  try {
    const mm = await api("/api/models");
    if (mm.context_window > 0){
      cw = mm.context_window;
      cwSrc = mm.context_window.toLocaleString() + " (context window)";
    }
  } catch (e) {}
  let maxEv = 120, keep = 6, trigPct = 0.85;
  try {
    const st = await api("/api/settings");
    if (st.compaction_max_events) maxEv = st.compaction_max_events;
    if (st.compaction_keep_user_turns) keep = st.compaction_keep_user_turns;
    if (st.compaction_trigger_pct) trigPct = st.compaction_trigger_pct;
  } catch (e) {}
  const m = sessMeta[sid] || {};
  const real = (m.usage && m.usage.prompt_tokens) || 0;
  const trig = Math.floor(cw * trigPct);
  const pct = Math.min(100, Math.round(total / cw * 100));
  let h = "<h5>📊 Context</h5>";
  h += "<div class='rb-note'>~" + total.toLocaleString() + " tokens · history ~" +
       histTok.toLocaleString() + " + system ~" + sys.toLocaleString() + "</div>";
  if (real) h += "<div class='rb-note'>✅ " + uiT("ctx_real") + " " + real.toLocaleString() +
       " prompt tokens (" + Math.min(100, Math.round(real / cw * 100)) + "%)</div>";
  h += "<div class='rb-bar'><div style='width:" + pct + "%'></div></div>";
  h += "<div class='rb-note'>" + pct + "% " + uiT("of") + " " + cwSrc + " " + uiT("compact_at") +
       Math.round(trigPct * 100) + "% (~" + trig.toLocaleString() + " tokens) " + uiT("or_events") + " ≥" + maxEv + " events</div>";
  const comps = m.compactions || 0;
  h += comps
    ? "<div class='rb-note'>🗜 compacted " + comps + " " + uiT("compacted_times") + " " +
      (m.last_summary_chars || 0).toLocaleString() + " chars · shadowed " +
      (m.shadowed_count || 0) + " events</div>"
    : "<div class='rb-note'>🗜 " + uiT("not_compacted") + " " + keep + " " + uiT("full_turns") + "</div>";
  h += rbKv("events", String(evs.length));
  h += rbKv("user turns", String(uTurns));
  h += rbKv("assistant msgs", String(aMsgs));
  h += rbKv("reasoning events", String(thinkEv));
  h += rbKv("tool events", String(toolEv));
  box.innerHTML = h;
}
async function renderRbSession(evs){
  const box = $("#rb-session");
  const st = await api("/api/state").catch(() => ({}));
  const fmt = ts => ts ? new Date(ts * 1000).toLocaleString("th-TH",
    {dateStyle: "short", timeStyle: "short"}) : "—";
  let toolEv = 0, asked = 0, decided = 0, policy = null, compact = 0;
  const decList = [];
  for (const e of evs){
    const t = e.type || "";
    if (t.startsWith("tool/")) toolEv++;
    if (t === "approval/policy") policy = e.policy;
    if (t === "approval/asked") asked++;
    if (t === "approval/decided"){ decided++; decList.push(e); }
    if (t.startsWith("compaction")) compact++;
  }
  let h = "<h5>ℹ️ Session</h5>";
  h += rbKv("ID", esc(sid || "—"));
  h += rbKv(uiT("created"), fmt(evs[0] && evs[0].ts));
  h += rbKv(uiT("updated"), fmt(evs[evs.length - 1] && evs[evs.length - 1].ts));
  h += rbKv(uiT("model"), esc(st.model || "?"));
  h += rbKv("base_url", esc(st.base_url || "?"));
  h += rbKv("approval policy", esc(policy || st.approval_policy || "auto"));
  h += rbKv("tool events", String(toolEv));
  h += rbKv("approvals", asked + " asked / " + decided + " decided");
  h += rbKv("compaction events", String(compact));
  if (decList.length){
    h += "<div class='rb-note' style='margin-top:10px'>" + uiT("approvals_recent") + "</div>";
    for (const e of decList.slice(-3).reverse()){
      const ok = String(e.decision || "").indexOf("allowed") === 0;
      h += "<div class='rb-item'><span class='rb-dec " + (ok ? "ok" : "no") + "'>" +
           esc(e.decision || "?") + "</span><span class='muted'>" +
           esc(String(e.reason || "").slice(0, 40)) + "</span></div>";
    }
  }
  box.innerHTML = h;
}
$("#btn-rightbar").onclick = () => setRightbar(!rbOpen);
$("#rb-close").onclick = () => setRightbar(false);
$("#rb-full").onclick = () => {
  const rb = $("#rightbar");
  rb.classList.toggle("fullscreen");
  localStorage.setItem("hdh-rb-full", rb.classList.contains("fullscreen") ? "1" : "0");
};
if (localStorage.getItem("hdh-rb-full") === "1") $("#rightbar").classList.add("fullscreen");
// -- column drag (dsh DragHandle port: pointer capture + rAF-throttled dx) ----
function attachColDrag(handle, getStart, apply, persist){
  let origin = 0, startW = 0, raf = 0, latest = 0, active = false;
  const doApply = () => { raf = 0; if (active) apply(startW, latest - origin); };
  handle.addEventListener("pointerdown", (e) => {
    active = true; origin = e.clientX; startW = getStart(); latest = e.clientX;
    try { handle.setPointerCapture(e.pointerId); } catch (_) {}
    handle.classList.add("dragging");
    document.body.classList.add("col-dragging");
    e.preventDefault();
  });
  handle.addEventListener("pointermove", (e) => {
    if (!active) return;
    latest = e.clientX;
    if (!raf) raf = requestAnimationFrame(doApply);
  });
  const end = (e) => {
    if (!active) return;
    active = false;
    if (raf){ cancelAnimationFrame(raf); raf = 0; }
    apply(startW, (e && typeof e.clientX === "number" ? e.clientX : latest) - origin);
    persist(Math.round(handle.parentElement.getBoundingClientRect().width));
    handle.classList.remove("dragging");
    document.body.classList.remove("col-dragging");
  };
  handle.addEventListener("pointerup", end);
  handle.addEventListener("pointercancel", end);
  handle.addEventListener("lostpointercapture", () => end(null));
}
(function initColDrag(){
  const rb = $("#rightbar"), sb = $("#sidebar");
  // dsh contract: RIGHTBAR_MIN=300, max = min(0.7*frame, frame - sidebar - CENTER_MIN 400)
  const rbMax = () => {
    const vw = window.innerWidth;
    const leftW = sb.offsetWidth || 0;
    return Math.max(300, Math.min(vw * 0.7, vw - leftW - 400));
  };
  attachColDrag($("#rb-handle"), () => rb.offsetWidth,
    (startW, dx) => { rb.style.width = Math.round(Math.min(rbMax(), Math.max(300, startW - dx))) + "px"; },
    (w) => { if (w >= 300) localStorage.setItem("hdh-rightbar-w", String(w)); });
  $("#rb-handle").addEventListener("dblclick", () => {
    rb.style.width = "351px"; localStorage.setItem("hdh-rightbar-w", "351");
  });
  attachColDrag($("#sb-handle"), () => sb.offsetWidth,
    (startW, dx) => {
      const w = Math.round(Math.min(420, Math.max(240, startW + dx)));
      sb.style.width = w + "px"; sb.style.minWidth = w + "px";
    },
    (w) => { if (w >= 240) localStorage.setItem("hdh-sidebar-w", String(w)); });
  $("#sb-handle").addEventListener("dblclick", () => {
    sb.style.width = "250px"; sb.style.minWidth = "250px";
    localStorage.setItem("hdh-sidebar-w", "250");
  });
  // restore persisted widths (clamped to the current viewport)
  const rw = parseInt(localStorage.getItem("hdh-rightbar-w") || "0", 10);
  if (rw >= 300) rb.style.width = Math.min(rbMax(), rw) + "px";
  const sw = parseInt(localStorage.getItem("hdh-sidebar-w") || "0", 10);
  if (sw >= 240){ sb.style.width = sw + "px"; sb.style.minWidth = sw + "px"; }
})();
document.querySelectorAll(".rb-tabs button[data-rb]").forEach(b => {
  b.onclick = () => showRbTab(b.dataset.rb);
});
$("#disc-url").addEventListener("keydown", (e) => { if (e.key === "Enter") discoverModels(); });
$("#modal-save").onclick = saveMemory;
$("#modal-close").onclick = closeModal;
document.querySelectorAll(".tabs button").forEach(b => {
  b.onclick = () => switchTab(b.dataset.tab);
});
$("#btn-attach").onclick = () => $("#file-input").click();
$("#file-input").onchange = async (e) => {
  for (const f of (e.target.files || [])) await uploadFile(f);
  e.target.value = "";
};
$("#input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey){
    e.preventDefault();
    const v = e.target.value;
    if (v.startsWith("/")){
      const name = v.slice(1).split(/\s/)[0].toLowerCase();
      if (commandItems.some(c => c.name === name)) runCommand(name);
      else addMsg("error", "unknown command /" + esc(name) + " — try /help");
    } else send();
  }
  if (e.key === "Escape"){ hideMention(); hideCmd(); }
});
$("#input").addEventListener("input", function(){
  this.style.height = "auto";
  this.style.height = Math.min(this.scrollHeight, 240) + "px";
  scheduleMention();
  scheduleCmd();
});
// file chips + attachment chips anywhere in messages → preview; ✕ closes images;
// chat images/videos (md-img) click → open in the right-sidebar preview pane (dsh)
$("#messages").addEventListener("click", (e) => {
  const x = e.target.closest(".img-x");
  if (x){ x.parentElement.classList.add("closed"); return; }
  const ph = e.target.closest(".img-closed-ph");
  if (ph){ ph.parentElement.classList.remove("closed"); return; }
  const chip = e.target.closest(".file-chip, .attach-chip[data-path]");
  if (chip && chip.dataset.path) {
    const cp = e.target.closest(".chip-copy");
    if (cp) {
      copyText(chip.dataset.path).then(ok => {
        cp.textContent = ok ? "✓" : "✗";
        setTimeout(() => { cp.textContent = "⧉"; }, 1200);
      });
      return;
    }
    previewFile(chip.dataset.path); return;
  }
  const img = e.target.closest(".md-img");
  if (img){
    const p = img.dataset.path || img.getAttribute("src");
    if (p) previewFile(p);
  }
});

(async function init(){
  setupPinning();
  setupSubCatalog();
  try {
    const st = await api("/api/state");
    workdir = st.workdir || "";
    $("#model-badge").textContent = (st.tools || []).length + " tools";
    $("#state-box").textContent = "workdir: " + st.workdir;
    // v0.6: think level (reasoning effort) — live, no restart
    const thSel = $("#think-sel");
    if (thSel){
      thSel.value = st.think_level || "auto";
      thSel.onchange = async () => {
        await api("/api/settings", {method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({think_level: thSel.value})});
      };
    }
    // v0.6/v0.7: model picker — live provider models + registry (dsh catalog)
    try {
      const d = await api("/api/models");
      const ms = $("#model-sel");
      if (ms){
        populateModelSel(d);
        ms.onchange = async () => {
          const r = await api("/api/settings", {method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({model: ms.value})});
          if (r.ok){
            $("#model-badge").textContent = ms.value + " · " +
              ((await api("/api/state")).tools || []).length + " tools";
          }
        };
      }
    } catch (e) {}
    const polSel = $("#policy-sel");
    if (polSel){
      polSel.value = st.approval_policy || "auto";
      polSel.onchange = async () => {
        if (!sid) return;
        await api("/api/sessions/" + encodeURIComponent(sid) + "/policy", {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({policy: polSel.value})});
      };
    }
  } catch (e) {}
  await loadCommands();
  try { wsFilter = localStorage.getItem("hdh-ws-active") || null; } catch (e) {}
  await loadWorkspaces();
  await loadSessions();
  const d = await api("/api/sessions");
  if ((d.sessions || []).length) selectSession(d.sessions[0].id);
  else await newChat();
  if (rbOpen) setRightbar(true);
})();