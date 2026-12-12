/*
 * 発表タイマー 埋め込み部品（右上に固定表示）
 * 使い方: <script src="embed.js" data-min="5" data-label="WORK B"></script>
 * 属性: data-label=時計の下に出す名前 / data-sec=秒(data-minに足す) / data-min=分(既定5) / data-size=幅px(既定150) / data-pos="left"(既定は右上) / data-hidden="1"(最初は隠す)
 * 操作: 時計クリックで開始/停止、ダブルクリックでリセット、T キーで表示/非表示、Shift+R でリセット
 */
(function () {
  "use strict";
  var me = document.currentScript;
  var min = parseFloat(me && me.getAttribute("data-min")) || (sec0 ? 0 : 5);
  var sec0 = parseFloat(me && me.getAttribute("data-sec")) || 0;
  var lab = (me && me.getAttribute("data-label")) || "";
  var size = parseInt(me && me.getAttribute("data-size"), 10) || 150;
  var left = !!me && me.getAttribute("data-pos") === "left";
  var NS = "http://www.w3.org/2000/svg";
  var C = 2 * Math.PI * 80;
  var tot = Math.max(1000, Math.round((min * 60 + sec0) * 1000));
  var s = { total: tot, rem: tot, running: false, endAt: 0, done: false };

  var host = document.createElement("div");
  host.style.cssText = "position:fixed;top:12px;" + (left ? "left" : "right") + ":12px;z-index:2147483647;";
  if (me && me.getAttribute("data-hidden") === "1") host.style.display = "none";
  var root = host.attachShadow ? host.attachShadow({ mode: "open" }) : host;
  root.innerHTML =
    '<style>' +
    ':host{all:initial}' +
    '.w{--ring:#2f6fed;width:' + size + 'px;background:#fff;border-radius:16px;padding:8px 8px 6px;text-align:center;' +
    'box-shadow:0 6px 18px rgba(20,40,70,.25),0 1px 3px rgba(20,40,70,.15);font-family:-apple-system,"Hiragino Sans","Yu Gothic",sans-serif;cursor:pointer;user-select:none}' +
    '.w.warn{--ring:#f08c00}.w.warn .d{color:#f08c00}' +
    '.w.done{--ring:#e03131;animation:b .8s steps(2,jump-none) infinite}.w.done .d{color:#e03131}' +
    '@keyframes b{0%{background:#fff}100%{background:#ffd9d9}}' +
    '.l{font-size:' + Math.max(10, Math.round(size * 0.085)) + 'px;font-weight:700;color:#6b7785;min-height:1.3em;line-height:1.3;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' +
    '.d{font-variant-numeric:tabular-nums;font-size:' + Math.round(size * 0.15) + 'px;font-weight:700;line-height:1.2;color:#1f2933}' +
    'svg{display:block;width:100%;height:auto}' +
    '</style>' +
    '<div class="w" title="クリック:開始/停止  ダブルクリック:リセット">' +
    '<svg viewBox="0 0 200 200">' +
    '<circle cx="100" cy="100" r="96" fill="#fff" stroke="#d7dde4" stroke-width="2"/>' +
    '<circle cx="100" cy="100" r="80" fill="none" stroke="#e8edf3" stroke-width="12"/>' +
    '<circle class="arc" cx="100" cy="100" r="80" fill="none" stroke="var(--ring)" stroke-width="12" transform="rotate(-90 100 100)" stroke-dasharray="' + C + '" stroke-dashoffset="0"/>' +
    '<g class="ticks" transform="translate(100 100) scale(.74) translate(-100 -100)"></g>' +
    '<line class="mh" x1="100" y1="100" x2="100" y2="52" stroke="#1f2933" stroke-width="5" stroke-linecap="round"/>' +
    '<line class="sh" x1="100" y1="112" x2="100" y2="38" stroke="#e03131" stroke-width="2.5" stroke-linecap="round"/>' +
    '<circle cx="100" cy="100" r="5.5" fill="#e03131"/></svg>' +
    '<div class="l"></div><div class="d">00:00</div></div>';

  var $ = function (c) { return root.querySelector(c); };
  var w = $(".w"), arc = $(".arc"), mh = $(".mh"), sh = $(".sh"), dg = $(".d"), lb = $(".l");
  lb.textContent = lab;
  for (var i = 0; i < 12; i++) {
    var l = document.createElementNS(NS, "line"), major = i % 3 === 0;
    l.setAttribute("x1", 100); l.setAttribute("x2", 100);
    l.setAttribute("y1", major ? 16 : 18); l.setAttribute("y2", major ? 30 : 26);
    l.setAttribute("stroke", major ? "#1f2933" : "#8a95a1");
    l.setAttribute("stroke-width", major ? 3 : 2);
    l.setAttribute("transform", "rotate(" + i * 30 + " 100 100)");
    $(".ticks").appendChild(l);
  }

  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function render() {
    var sec = s.rem / 1000, shown = Math.max(0, Math.ceil(sec - 1e-6));
    dg.textContent = pad(Math.floor(shown / 60)) + ":" + pad(shown % 60);
    arc.setAttribute("stroke-dashoffset", (C * (1 - s.rem / s.total)).toFixed(2));
    sh.setAttribute("transform", "rotate(" + ((sec % 60) * 6).toFixed(2) + " 100 100)");
    mh.setAttribute("transform", "rotate(" + (((sec / 60) % 60) * 6).toFixed(2) + " 100 100)");
    w.classList.toggle("done", s.done);
    w.classList.toggle("warn", !s.done && s.rem <= 60000 && (s.running || s.rem < s.total));
  }

  var actx = null;
  function audio() {
    try {
      if (!actx) { var A = window.AudioContext || window.webkitAudioContext; if (A) actx = new A(); }
      if (actx && actx.state === "suspended") actx.resume();
    } catch (e) {}
  }
  function beep(f, at, d) {
    var o = actx.createOscillator(), g = actx.createGain();
    o.frequency.value = f; g.gain.setValueAtTime(0.0001, at);
    g.gain.exponentialRampToValueAtTime(0.12, at + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, at + d);
    o.connect(g); g.connect(actx.destination); o.start(at); o.stop(at + d + 0.05);
  }
  function chime() {
    audio(); if (!actx) return;
    var t = actx.currentTime + 0.05; beep(784, t, 0.5); beep(988, t + 0.28, 0.5); beep(1319, t + 0.56, 0.9);
  }

  function reset() { s.running = false; s.done = false; s.rem = s.total; render(); }
  function toggle() {
    if (s.running) { s.rem = Math.max(0, s.endAt - Date.now()); s.running = false; render(); return; }
    if (s.done) reset();
    if (s.rem <= 0) return;
    audio(); s.running = true; s.endAt = Date.now() + s.rem;
  }

  setInterval(function () {
    if (!s.running) return;
    s.rem = Math.max(0, s.endAt - Date.now());
    if (s.rem <= 0) { s.running = false; s.done = true; chime(); }
    render();
  }, 200);

  w.addEventListener("click", toggle);
  w.addEventListener("dblclick", reset);
  document.addEventListener("keydown", function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    var t = e.target; if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable)) return;
    if (e.key === "t" || e.key === "T") host.style.display = host.style.display === "none" ? "" : "none";
    else if (e.key === "R") reset();
  });

  render();
  (document.body || document.documentElement).appendChild(host);
})();
