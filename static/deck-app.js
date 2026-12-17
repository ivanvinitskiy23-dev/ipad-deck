/* Qwiqly Deck — Pistachio Luxury Edition (v117) — Strict ES5 for iPad 2 (iOS 9 Safari) */
(function () {
  var APP_VER = 118;
  var GC = window.GadgetCore;

  var SVG_NS = "http://www.w3.org/2000/svg";
  var ICON_PLAY = "M8 5v14l11-7z";
  var ICON_PAUSE = "M7 5h4v14H7zM13 5h4v14h-4z";
  var RADIO_FREQS = ["98.4 MHz", "100.2 MHz", "102.6 MHz", "104.8 MHz", "106.5 MHz", "107.9 MHz"];
  var DEFAULT_APP_SUBS = {
    telegram: "мессенджер",
    discord: "войс-чат",
    chrome: "браузер",
    steam: "библиотека",
    faceit: "платформа",
    cs2: "быстрый старт",
    pubg: "Battlegrounds"
  };

  var lastVolume = 50;
  var isMuted = false;
  var failCount = 0;
  var hubQuietUntil = 0;
  var hubDownNoted = false;
  var HUB_HOLD_KEY = "kissaten_hub_hold";

  function readHubHold() {
    try { return localStorage.getItem(HUB_HOLD_KEY) === "1"; } catch (e) { return false; }
  }
  function writeHubHold(on) {
    try {
      if (on) localStorage.setItem(HUB_HOLD_KEY, "1");
      else localStorage.removeItem(HUB_HOLD_KEY);
    } catch (e) {}
  }

  var hubHeld = readHubHold();
  if (hubHeld) hubQuietUntil = 8640000000000000;
  var mode = hubHeld ? "solo" : ((GC && (GC.getHubBase() || GC.isLikelyHubOrigin())) ? "deck" : "solo");
  var modeLock = null;
  var artRev = -1;
  var livingGen = 0;
  var alarmFiredKey = "";
  var alarmUnlocked = false;
  var alarmCtx = null;
  var alarmOsc = null;
  var alarmPulse = null;
  var radioAudio = null;
  var alarmAudio = null;
  var soloFace = (GC && GC.getSoloFace) ? GC.getSoloFace() : "radio";
  var musicTvPlaying = false;
  var musicTvPlayGen = 0;
  var tvSource = "music";
  var csNowLabel = "";
  var csNowLogin = "";
  var csNowId = "";
  var csLiveList = [];
  var csStatusGen = 0;
  var powerGen = 0;
  var POWER_WARN_KEY = "kissaten_power_warn_key";
  var powerWarnKey = "";
  try { powerWarnKey = localStorage.getItem(POWER_WARN_KEY) || ""; } catch (ePW) { powerWarnKey = ""; }
  var powerWarnUntil = 0;
  var powerWarnActive = false;
  var powerWarnTimer = null;
  var POWER_WARN_MS = 18000;
  var lastPower = null;
  var powerDayTab = "today"; /* today | tomorrow */

  var toastEl = document.getElementById("toast");
  var metaEl = document.getElementById("meta");
  var hubStatsEl = document.getElementById("hubStats");
  var tipEl = document.getElementById("tip");
  var drawerEl = document.getElementById("drawer");
  var nowArt = document.getElementById("nowArt");
  var nowApp = document.getElementById("nowApp");
  var modeBadge = document.getElementById("modeBadge");

  function localPath(path) {
    if (!path) path = "/";
    if (path.charAt(0) === "/") path = path.substring(1);
    return path;
  }

  function hubPath(path) {
    if (path.indexOf("/api/") === 0 || path.indexOf("api/") === 0) {
      return GC ? GC.apiUrl(path.charAt(0) === "/" ? path : "/" + path) : path;
    }
    return localPath(path);
  }

  var toastTimer = null;
  function toast(msg) {
    if (!toastEl) return;
    toastEl.textContent = msg || "";
    if (!msg) {
      toastEl.className = "";
      return;
    }
    toastEl.className = "on";
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      toastEl.className = "";
      toastEl.textContent = "";
    }, 2100);
  }

  function fmtKbps(v) {
    if (v >= 1024) return (v / 1024).toFixed(1) + " MB/s";
    return Math.round(v) + " KB/s";
  }

  function buildSparkPoints(arr, minV, maxV) {
    if (!arr || !arr.length) return "0,9 36,9";
    var n = arr.length;
    if (n === 1) return "0,7 36,7";
    var pts = [];
    var span = (maxV - minV) || 1;
    for (var i = 0; i < n; i++) {
      var x = ((i / (n - 1)) * 36).toFixed(1);
      var norm = (Number(arr[i]) - minV) / span;
      if (norm < 0) norm = 0;
      if (norm > 1) norm = 1;
      var y = (10.5 - norm * 9.0).toFixed(1);
      pts.push(x + "," + y);
    }
    return pts.join(" ");
  }

  function syncVitalsUI(st) {
    if (!st) return;
    var hw = st.hw || {};
    var cpuEl = document.getElementById("vCpuVal");
    var gpuEl = document.getElementById("vGpuVal");
    var ramEl = document.getElementById("vRamVal");
    var netEl = document.getElementById("vNetVal");
    var diskLbl = document.getElementById("vDiskLbl");
    var diskVal = document.getElementById("vDiskVal");
    var cpuPill = document.getElementById("vCpuPill");
    var gpuPill = document.getElementById("vGpuPill");

    if (cpuEl) {
      if (hw.cpu_temp_c != null) cpuEl.textContent = Math.round(hw.cpu_temp_c) + "°";
      else if (hw.cpu_load != null) cpuEl.textContent = Math.round(hw.cpu_load) + "%";
      else cpuEl.textContent = "—";
    }
    if (gpuEl) {
      if (hw.gpu_temp_c != null) gpuEl.textContent = Math.round(hw.gpu_temp_c) + "°";
      else if (hw.gpu_load != null) gpuEl.textContent = Math.round(hw.gpu_load) + "%";
      else gpuEl.textContent = "—";
    }
    if (ramEl) {
      ramEl.textContent = hw.ram_pct != null ? (Math.round(hw.ram_pct) + "%") : "—";
    }
    if (cpuPill) {
      var cHot = hw.cpu_temp_c != null && hw.cpu_temp_c >= 85;
      var cWarn = hw.cpu_temp_c != null && hw.cpu_temp_c >= 75;
      cpuPill.className = "v-pill" + (cHot ? " hot" : (cWarn ? " warn" : ""));
    }
    if (gpuPill) {
      var gHot = hw.gpu_temp_c != null && hw.gpu_temp_c >= 83;
      var gWarn = hw.gpu_temp_c != null && hw.gpu_temp_c >= 74;
      gpuPill.className = "v-pill" + (gHot ? " hot" : (gWarn ? " warn" : ""));
    }

    var cpuSp = document.getElementById("vCpuSpark");
    var gpuSp = document.getElementById("vGpuSpark");
    if (cpuSp && hw.cpu_hist && hw.cpu_hist.length) {
      var cMax = hw.cpu_temp_c != null ? 90 : 100;
      var cMin = hw.cpu_temp_c != null ? 30 : 0;
      cpuSp.setAttribute("points", buildSparkPoints(hw.cpu_hist, cMin, cMax));
    }
    if (gpuSp && hw.gpu_hist && hw.gpu_hist.length) {
      gpuSp.setAttribute("points", buildSparkPoints(hw.gpu_hist, 28, 88));
    }

    if (netEl) {
      var n = st.net || {};
      netEl.textContent = "\u2193 " + fmtKbps(n.down_kbps || 0);
    }
    if (diskVal) {
      var disks = st.disks || [];
      if (disks.length) {
        if (diskLbl) diskLbl.textContent = disks[0].drive || "C:";
        diskVal.textContent = disks[0].free_gb + " GB";
      } else if (st.disk_free_gb != null) {
        if (diskLbl) diskLbl.textContent = "C:";
        diskVal.textContent = st.disk_free_gb + " GB";
      }
    }

    var tgBadge = document.getElementById("tgBadge");
    if (tgBadge) {
      var tgOn = st.tg_bot !== false;
      tgBadge.className = "status-chip deck-only" + (tgOn ? "" : " off");
    }
  }

  function syncRunningAppsUI(list) {
    var map = {};
    var arr = list || [];
    for (var i = 0; i < arr.length; i++) map[arr[i]] = true;
    var pads = document.querySelectorAll(".app-key[data-app-key]");
    var activeCount = 0;
    var seen = {};
    for (var j = 0; j < pads.length; j++) {
      var pad = pads[j];
      var key = pad.getAttribute("data-app-key") || "";
      var isHero = pad.className.indexOf("hero") >= 0;
      var on = !!map[key];
      if (on && !seen[key]) { seen[key] = true; activeCount++; }
      var cls = "tkey pad app-key" + (isHero ? " hero" : "") + (on ? " running" : "");
      pad.className = cls;
      var stEl = pad.querySelector(".app-st");
      if (stEl && !isHero) {
        stEl.textContent = on ? "открыто" : (DEFAULT_APP_SUBS[key] || "");
      }
    }
    var cntEl = document.getElementById("runningCount");
    if (cntEl) {
      if (activeCount === 0) cntEl.textContent = "готово к запуску";
      else if (activeCount === 1) cntEl.textContent = "1 процесс активен";
      else if (activeCount < 5) cntEl.textContent = activeCount + " процесса активно";
      else cntEl.textContent = activeCount + " процессов активно";
    }
  }

  function setMeta(html) {
    if (metaEl) metaEl.innerHTML = html || "";
    if (hubStatsEl && html) {
      hubStatsEl.textContent = String(html || "").replace(/<[^>]+>/g, " ");
    }
  }

  function isStandalone() {
    return window.navigator.standalone === true ||
      (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches);
  }

  function syncBodyClass() {
    var cls = "";
    if (isStandalone()) cls += "standalone ";
    cls += mode === "solo" ? "mode-solo" : "mode-deck";
    if (mode === "solo" && soloFace === "tv") cls += " solo-face-tv";
    document.body.className = cls;

    var fsBtn = document.getElementById("fsBtn");
    if (fsBtn) {
      fsBtn.textContent = isStandalone() ? "Полный экран активен ✓" : "Полный экран на iPad";
    }
    if (modeBadge) {
      modeBadge.textContent = (mode === "solo" ? "SOLO" : "DECK") + (modeLock ? " · LOCK" : "");
    }
    var subBrand = document.getElementById("soloBrandSub");
    if (subBrand) subBrand.textContent = soloFace === "tv" ? "TV" : "Solo";

    var modePills = document.querySelectorAll(".mode-pill");
    for (var mi = 0; mi < modePills.length; mi++) {
      var mp = modePills[mi];
      var isOn = mp.getAttribute("data-mode") === mode;
      mp.className = "tkey mode-pill" + (isOn ? " active" : "");
    }
  }

  function setMode(next, opts) {
    opts = opts || {};
    if (opts.auto && modeLock === "solo" && next === "deck") return;
    if (next === mode) {
      syncBodyClass();
      return;
    }
    mode = next;
    syncBodyClass();
    if (mode === "solo") {
      syncSoloFaceUI();
      setMeta("<b>SOLO · автономно</b><br>ожидание включения ПК");
      setTimeout(positionFreqNeedle, 40);
    } else {
      try { if (radioPlaying) stopRadio({ quiet: true }); } catch (eStop) {}
      try { if (musicTvPlaying) stopMusicTv({ quiet: true }); } catch (eTv) {}
      toast("ПК подключён");
    }
  }

  /* ── Drawer & Fullscreen Tip ─────────────────────────────────── */
  var drawerArm = 0;
  function openDrawer() {
    drawerArm = (new Date()).getTime() + 450;
    if (drawerEl) drawerEl.className = "on";
    syncBodyClass();
    var hubInput = document.getElementById("hubInput");
    if (hubInput) hubInput.value = GC ? (GC.getHubBase() || location.origin) : location.origin;
    var bm = document.getElementById("buildMeta");
    if (bm) bm.textContent = "build v" + APP_VER + " · pistachio luxury";
  }

  function closeDrawer() {
    if (drawerEl) drawerEl.className = "";
  }

  function drawerTapOk() {
    return (new Date()).getTime() >= drawerArm;
  }

  function hideChrome() {
    window.scrollTo(0, 1);
    setTimeout(function () { window.scrollTo(0, 1); }, 50);
  }

  function appBaseUrl() {
    var path = location.pathname || "/";
    if (path.charAt(path.length - 1) !== "/") {
      path = path.replace(/\/[^\/]*$/, "/");
      if (!path) path = "/";
    }
    return location.protocol + "//" + location.host + path;
  }

  function goFullscreenTip() {
    hideChrome();
    var el = document.documentElement;
    var req = el.requestFullscreen || el.webkitRequestFullscreen || el.webkitRequestFullScreen;
    if (req) {
      try { req.call(el); toast("полный экран"); return; } catch (e) {}
    }
    if (isStandalone()) { toast("уже полный экран"); return; }
    var tipUrl = document.getElementById("tipUrl");
    if (tipUrl) tipUrl.textContent = appBaseUrl() + "?v=" + APP_VER;
    if (tipEl) tipEl.className = "on";
  }

  var fsBtnEl = document.getElementById("fsBtn");
  if (fsBtnEl) fsBtnEl.onclick = goFullscreenTip;

  var infoChipEl = document.getElementById("infoChip");
  if (infoChipEl) {
    infoChipEl.ontouchend = function (e) {
      if (e && e.preventDefault) e.preventDefault();
      openDrawer();
    };
    infoChipEl.onclick = function () { openDrawer(); };
  }

  var drawerBackEl = document.getElementById("drawerBack");
  if (drawerBackEl) drawerBackEl.onclick = closeDrawer;

  var tipOkEl = document.getElementById("tipOk");
  if (tipOkEl) tipOkEl.onclick = function () { if (tipEl) tipEl.className = ""; };

  var hubSaveEl = document.getElementById("hubSave");
  if (hubSaveEl) {
    hubSaveEl.onclick = function () {
      var inp = document.getElementById("hubInput");
      var v = inp ? inp.value.replace(/^\s+|\s+$/g, "") : "";
      if (GC) GC.setHubBase(v);
      syncHubOpenLink();
      toast("адрес сохранён");
      failCount = 0;
      if (GC && GC.isMixedContentHub()) {
        setMeta("<b>адрес сохранён</b><br>нажми DECK · ПК для перехода в LAN");
        return;
      }
      heartbeat();
      refreshStatus();
    };
  }

  var DEFAULT_HUB = "http://192.168.0.247:8787";

  function hubDeckUrl() {
    var base = (GC && GC.getHubBase()) || DEFAULT_HUB;
    base = String(base || "").replace(/^\s+|\s+$/g, "").replace(/\/$/, "");
    if (!base) return "";
    if (!/^https?:\/\//i.test(base)) base = "http://" + base;
    return base + "/?v=" + APP_VER;
  }

  function syncHubOpenLink() {
    var a = document.getElementById("hubOpen");
    if (!a) return;
    var url = hubDeckUrl();
    if (url) a.href = url;
    /* Home-screen icon and HTTPS page cannot leave via location.href on iOS 9. */
    if (isStandalone() || location.protocol === "https:") a.target = "_blank";
    else a.target = "_self";
  }

  function goToHubDeck() {
    var url = hubDeckUrl();
    if (!url) {
      toast("укажи адрес хаба");
      setMeta("<b>нет адреса хаба</b><br>SYS → Сохранить подключение");
      return false;
    }
    syncHubOpenLink();
    var a = document.getElementById("hubOpen");
    toast("открываю DECK…");
    if (a && a.click) {
      a.click();
      return true;
    }
    location.href = url;
    return true;
  }

  function pickMode(next) {
    modeLock = next;
    failCount = 0;
    hubDownNoted = false;
    var pcSt = document.getElementById("soloPcState");
    if (next === "deck") {
      if (GC && GC.isMixedContentHub()) {
        goToHubDeck();
        return;
      }
      writeHubHold(false);
      hubQuietUntil = 0;
      hubHeld = false;
      setMode("deck");
      closeDrawer();
      heartbeat();
      refreshStatus();
    } else {
      writeHubHold(true);
      hubQuietUntil = 8640000000000000;
      hubHeld = true;
      stopEventLoop();
      setMode("solo");
      closeDrawer();
      toast("SOLO · автономно");
      if (pcSt) pcSt.innerHTML = "<span>автономный режим</span>";
      setMeta("<b>SOLO · автономно</b><br>подключение к ПК отключено вручную");
    }
  }

  var modeDeckBtn = document.getElementById("modeDeckBtn");
  if (modeDeckBtn) {
    modeDeckBtn.onclick = function () {
      pickMode("deck");
    };
  }
  var modeSoloBtn = document.getElementById("modeSoloBtn");
  if (modeSoloBtn) {
    modeSoloBtn.onclick = function () {
      pickMode("solo");
    };
  }

  /* ── Segmented Equalizer Bars (Now Playing + Radio) ──────────── */
  var nowPlaying = false;
  var nowBars = document.getElementById("nowBars");
  var barNodes = [];
  if (nowBars) {
    for (var bi = 0; bi < 16; bi++) {
      var sp = document.createElement("span");
      nowBars.appendChild(sp);
      barNodes.push(sp);
    }
  }
  var radioEqWrap = document.getElementById("radioEqBars");
  var radioEqNodes = radioEqWrap ? radioEqWrap.getElementsByTagName("span") : [];

  setInterval(function () {
    for (var i = 0; i < barNodes.length; i++) {
      var h = nowPlaying ? (2 + Math.floor(Math.random() * 7)) : 2;
      barNodes[i].style.height = h + "px";
    }
    for (var r = 0; r < radioEqNodes.length; r++) {
      var rh = radioPlaying ? (4 + Math.floor(Math.random() * 18)) : (3 + (r % 2) * 2);
      radioEqNodes[r].style.height = rh + "px";
    }
  }, 150);

  function setSvgPath(svgId, dPath) {
    var svg = document.getElementById(svgId);
    if (!svg) return;
    var p = svg.getElementsByTagName("path")[0];
    if (p) p.setAttribute("d", dPath);
  }

  function updateNowPlaying(np) {
    if (!np) np = {};
    var title = np.title || "";
    var artist = np.artist || "";
    nowPlaying = !!np.playing && !!title;
    var nt = document.getElementById("nowTitle");
    var na = document.getElementById("nowArtist");
    if (nt) nt.textContent = title || "Нет сигнала";
    if (na) na.textContent = artist || (title ? "Воспроизведение" : "Ожидание медиа с ПК");
    setSvgPath("deckPlayIcon", nowPlaying ? ICON_PAUSE : ICON_PLAY);

    var label = np.app_label || np.app || "";
    if (nowApp) {
      if (label) {
        nowApp.textContent = label;
        nowApp.className = "src-tag media-app on";
      } else {
        nowApp.textContent = "";
        nowApp.className = "src-tag media-app";
      }
    }
    if (nowArt) {
      if (np.has_art && np.art_rev && !hubIsQuiet()) {
        if (artRev !== np.art_rev) {
          artRev = np.art_rev;
          nowArt.src = hubPath("/api/cover?r=" + artRev);
        }
        nowArt.className = "now-art on";
      } else {
        artRev = -1;
        nowArt.removeAttribute("src");
        nowArt.className = "now-art";
      }
    }
  }

  function syncAudioUI(audio) {
    if (!audio || !audio.scenes) return;
    var hp = audio.scenes.headphones || {};
    var bt = audio.scenes.bluetooth || audio.scenes.speakers || {};
    var hpBtn = document.getElementById("sceneHp");
    var spBtn = document.getElementById("sceneSp");
    var hpSub = document.getElementById("sceneHpSub");
    var spSub = document.getElementById("sceneSpSub");
    if (hpSub) hpSub.textContent = hp.available ? (hp.name || "Наушники") : "недоступно";
    if (spSub) spSub.textContent = bt.available ? (bt.name || "Bluetooth") : "не подключён";
    var kind = audio.default_kind || "";
    if (kind === "speakers") kind = "bluetooth";
    if (hpBtn) {
      hpBtn.className = "tkey out-btn scene-btn" + (hp.available ? "" : " off") +
        (kind === "headphones" ? " tint" : "");
    }
    if (spBtn) {
      spBtn.className = "tkey out-btn scene-btn" + (bt.available ? "" : " off") +
        (kind === "bluetooth" ? " tint" : "");
    }
  }

  /* ── Precision SVG Rotary Volume Dial ────────────────────────── */
  var TOTAL_DIAL_TICKS = 28;
  var dialTickNodes = [];
  (function initDialTicks() {
    var g = document.getElementById("dialTicks");
    if (!g) return;
    for (var i = 0; i <= TOTAL_DIAL_TICKS; i++) {
      var deg = -135 + (i / TOTAL_DIAL_TICKS) * 270;
      var rad = (deg - 90) * Math.PI / 180;
      var r1 = (i % 7 === 0) ? 80 : 81.5;
      var r2 = 85.5;
      var line = document.createElementNS(SVG_NS, "line");
      line.setAttribute("x1", (98 + r1 * Math.cos(rad)).toFixed(1));
      line.setAttribute("y1", (98 + r1 * Math.sin(rad)).toFixed(1));
      line.setAttribute("x2", (98 + r2 * Math.cos(rad)).toFixed(1));
      line.setAttribute("y2", (98 + r2 * Math.sin(rad)).toFixed(1));
      line.setAttribute("stroke", "#2a3029");
      line.setAttribute("stroke-width", (i % 7 === 0) ? "2" : "1.3");
      line.setAttribute("stroke-linecap", "round");
      g.appendChild(line);
      dialTickNodes.push(line);
    }
  })();

  function renderDialVisual(v, muted) {
    var eff = muted ? 0 : v;
    var activeTicks = Math.round((eff / 100) * TOTAL_DIAL_TICKS);
    for (var i = 0; i < dialTickNodes.length; i++) {
      var lit = !muted && eff > 0 && i <= activeTicks;
      dialTickNodes[i].setAttribute("stroke", lit ? "#b8dc9f" : "#2a3029");
    }
    var arc = document.getElementById("dialArc");
    var ptr = document.getElementById("dialPointer");
    var dot = document.getElementById("dialPointerDot");
    var valEl = document.getElementById("volValue");
    var subEl = document.getElementById("volSubText");
    var curArc = Math.max(0, Math.round((eff / 100) * 344));
    if (arc) {
      arc.setAttribute("stroke-dasharray", curArc + " 459");
      arc.setAttribute("stroke", muted ? "#e06d5a" : "#b8dc9f");
    }
    var deg = -135 + (eff / 100) * 270;
    if (ptr) ptr.setAttribute("transform", "rotate(" + deg.toFixed(1) + " 98 98)");
    if (dot) dot.setAttribute("fill", muted ? "#e06d5a" : "#b8dc9f");
    if (valEl) valEl.textContent = String(v);
    if (subEl) subEl.textContent = muted ? "звук выключен" : "мастер-уровень";
  }

  /* Touch/Drag directly on Rotary Dial */
  (function bindDialTouch() {
    var dialEl = document.getElementById("volDialTouch");
    if (!dialEl) return;
    var dragging = false;
    var pendingVol = 50;

    function angleToVol(clientX, clientY) {
      var rect = dialEl.getBoundingClientRect();
      var cx = rect.left + rect.width / 2;
      var cy = rect.top + rect.height / 2;
      var dx = clientX - cx;
      var dy = clientY - cy;
      var dist = Math.sqrt(dx * dx + dy * dy);
      if (dist < 18) return null;
      var deg = Math.atan2(dy, dx) * 180 / Math.PI + 90;
      if (deg > 180) deg -= 360;
      if (deg < -150 || deg > 150) {
        deg = deg < 0 ? -135 : 135;
      }
      if (deg < -135) deg = -135;
      if (deg > 135) deg = 135;
      return Math.max(0, Math.min(100, Math.round(((deg + 135) / 270) * 100)));
    }

    function onMovePoint(x, y) {
      var v = angleToVol(x, y);
      if (v === null) return;
      pendingVol = v;
      renderDialVisual(v, v === 0);
    }

    dialEl.addEventListener("touchstart", function (e) {
      if (mode !== "deck" || !e.touches || !e.touches[0]) return;
      if (e.preventDefault) e.preventDefault();
      dragging = true;
      pendingVol = lastVolume;
      onMovePoint(e.touches[0].clientX, e.touches[0].clientY);
    }, false);

    dialEl.addEventListener("touchmove", function (e) {
      if (!dragging || !e.touches || !e.touches[0]) return;
      if (e.preventDefault) e.preventDefault();
      onMovePoint(e.touches[0].clientX, e.touches[0].clientY);
    }, false);

    dialEl.addEventListener("touchend", function () {
      if (!dragging) return;
      dragging = false;
      sendVolume(pendingVol);
    }, false);

    dialEl.addEventListener("mousedown", function (e) {
      if (mode !== "deck") return;
      dragging = true;
      pendingVol = lastVolume;
      onMovePoint(e.clientX, e.clientY);
    }, false);

    window.addEventListener("mousemove", function (e) {
      if (!dragging) return;
      onMovePoint(e.clientX, e.clientY);
    }, false);

    window.addEventListener("mouseup", function () {
      if (!dragging) return;
      dragging = false;
      sendVolume(pendingVol);
    }, false);
  })();

  /* ── Full-Width News Ticker ──────────────────────────────────── */
  var tickerSig = "";
  var tickerOffset = 0;
  var tickerHalf = 0;
  var tickerTimer = null;

  function escHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatNewsItem(rawText, kind) {
    var s = String(rawText || "");
    if (!s) return "";
    if (kind === "weather") {
      return '<span class="wx">' + escHtml(s) + "</span>";
    }
    var colon = s.indexOf(":");
    if (colon > 0 && colon <= 10) {
      var src = escHtml(s.substring(0, colon));
      var rest = escHtml(s.substring(colon + 1).replace(/^\s+/, ""));
      return '<span><b class="src-pill">' + src + "</b>" + rest + "</span>";
    }
    return "<span>" + escHtml(s) + "</span>";
  }

  function tickScroll() {
    var track = document.getElementById("tickerTrack");
    if (!track) return;
    if (tickerHalf < 20) {
      tickerHalf = Math.floor(track.offsetWidth / 2);
      if (tickerHalf < 20) return;
    }
    tickerOffset -= 1;
    if (-tickerOffset >= tickerHalf) tickerOffset = 0;
    var shift = "translate3d(" + tickerOffset + "px, 0, 0)";
    track.style.webkitTransform = shift;
    track.style.transform = shift;
  }

  function startTickerScroll() {
    if (tickerTimer) return;
    tickerTimer = setInterval(tickScroll, 30);
  }

  function renderTicker(ticker) {
    if (!ticker || !ticker.items || !ticker.items.length) return;
    var parts = [];
    for (var i = 0; i < ticker.items.length; i++) {
      var it = ticker.items[i];
      var htmlItem = formatNewsItem(it.text || "", it.kind);
      if (htmlItem) parts.push(htmlItem);
    }
    if (!parts.length) return;
    var sig = parts.join("|");
    if (sig === tickerSig) {
      startTickerScroll();
      return;
    }
    tickerSig = sig;
    var html = parts.join('<span class="sep"> · </span>');
    var doubled = html + '<span class="sep"> · </span>' + html;
    var track = document.getElementById("tickerTrack");
    if (!track) return;
    track.innerHTML = doubled;
    tickerOffset = 0;
    tickerHalf = 0;
    track.style.webkitTransform = "translate3d(0, 0, 0)";
    track.style.transform = "translate3d(0, 0, 0)";
    setTimeout(function () {
      tickerHalf = Math.floor(track.offsetWidth / 2);
      startTickerScroll();
    }, 60);
  }

  /* ── Living City Stack: Weather, Air Alert, Power 46.1 ───────── */
  function renderLiving(living) {
    if (!living) return;
    var w = living.weather;
    var a = living.alert;
    var tEl = document.getElementById("lvWeatherTemp");
    var wEl = document.getElementById("lvWeatherVal");
    var wSub = document.getElementById("lvWeatherSub");
    var aEl = document.getElementById("lvAlert");
    var aVal = document.getElementById("lvAlertVal");
    var aBadge = document.getElementById("lvAlertBadge");
    var aSub = document.getElementById("lvAlertSub");

    if (w && w.temp_c != null) {
      if (tEl) tEl.textContent = String(Math.round(Number(w.temp_c)));
      if (wEl) {
        var lbl = String(w.label || "Киев");
        wEl.textContent = lbl.charAt(0).toUpperCase() + lbl.substring(1);
      }
      if (wSub) wSub.textContent = w.wind_kmh != null ? ("ветер " + Math.round(w.wind_kmh / 3.6) + " м/с") : "Киев";
    } else if (w && w.text) {
      if (tEl) tEl.textContent = "—";
      if (wEl) wEl.textContent = w.text;
    }

    if (aEl && aVal) {
      if (a && a.ok) {
        var isAlert = !!a.alert;
        aVal.textContent = isAlert ? "ТРЕВОГА" : "Отбой";
        if (aBadge) aBadge.textContent = isAlert ? "● активна" : "спокойно";
        if (aSub) aSub.textContent = isAlert ? ((a.place || "Киев") + " · в укрытие") : ((a.place || "Киев") + " · без угроз");
        aEl.className = isAlert ? "card alert-card on" : "card alert-card";
      } else {
        aVal.textContent = "Нет данных";
        if (aBadge) aBadge.textContent = "офлайн";
        aEl.className = "card alert-card";
      }
    }
  }

  function compactSlotLabel(label) {
    var s = String(label || "");
    s = s.replace(/[–—-]/g, " – ").replace(/\s+/g, " ");
    return s;
  }

  function parsePowerLabelRange(label) {
    var s = String(label || "").replace(/[–—]/g, "-");
    var m = s.match(/(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})/);
    if (!m) return null;
    var a = (parseInt(m[1], 10) * 60) + parseInt(m[2], 10);
    var b = (parseInt(m[3], 10) * 60) + parseInt(m[4], 10);
    if (b <= a) b += 24 * 60;
    return [a, b];
  }

  function formatDurationHours(mins) {
    var hrs = mins / 60;
    var rounded = Math.round(hrs * 10) / 10;
    if (rounded === 1) return "1 час";
    if (rounded > 1 && rounded < 5 && Math.floor(rounded) === rounded) return rounded + " часа";
    return rounded + " ч";
  }

  function parseHHMMToMins(hhmm) {
    var m = String(hhmm || "").match(/^(\d{1,2}):(\d{2})$/);
    if (!m) return -1;
    return parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
  }

  function pad2(n) { return (n < 10 ? "0" : "") + n; }

  function calcCountdownChip(p) {
    if (!p || !p.ok) return "—";
    var now = new Date();
    var nowM = now.getHours() * 60 + now.getMinutes();
    var target = p.offNow ? (p.nextOn || p.restore || "") : (p.nextOff || "");
    var tMins = parseHHMMToMins(target);
    if (tMins >= 0) {
      var diff = tMins - nowM;
      if (diff < 0) diff += 24 * 60;
      return "−" + pad2(Math.floor(diff / 60)) + ":" + pad2(diff % 60);
    }
    if (p.emergency) return "экстр.";
    return p.group || "46.1";
  }

  function renderPowerTimeline(el, day, isToday) {
    if (!el) return;
    el.innerHTML = "";
    var ranges = [];
    var labels = (day && day.labels) ? day.labels : [];
    var i, r, h, start, end, offMins, overlap, cls, span;
    for (i = 0; i < labels.length; i++) {
      r = parsePowerLabelRange(labels[i]);
      if (r) ranges.push(r);
    }
    var nowH = (new Date()).getHours();
    for (h = 0; h < 24; h++) {
      start = h * 60;
      end = start + 60;
      offMins = 0;
      for (i = 0; i < ranges.length; i++) {
        overlap = Math.min(end, ranges[i][1]) - Math.max(start, ranges[i][0]);
        if (overlap > 0) offMins += overlap;
      }
      if (offMins >= 45) cls = "pw-seg h-off";
      else if (offMins >= 15) cls = "pw-seg h-half";
      else cls = "pw-seg h-on";
      if (isToday && h === nowH) cls += " h-now";
      span = document.createElement("span");
      span.className = cls;
      el.appendChild(span);
    }
  }

  function fillPowerSlots(el, day) {
    if (!el) return;
    el.innerHTML = "";
    var labels = (day && day.labels) ? day.labels : [];
    if (labels.length) {
      for (var i = 0; i < labels.length && i < 3; i++) {
        var row = document.createElement("div");
        row.className = "pw-slot-row";
        var b = document.createElement("b");
        b.textContent = compactSlotLabel(labels[i]);
        var sp = document.createElement("span");
        var rng = parsePowerLabelRange(labels[i]);
        sp.textContent = rng ? formatDurationHours(rng[1] - rng[0]) : "слот";
        row.appendChild(b);
        row.appendChild(sp);
        el.appendChild(row);
      }
      return;
    }
    var emp = document.createElement("div");
    emp.className = "pw-slot-empty";
    if (day && day.text === "без відключень") emp.textContent = "Без отключений по графику";
    else if (day && day.emergency) emp.textContent = "Экстренные · графики не действуют";
    else emp.textContent = "График ещё не опубликован";
    el.appendChild(emp);
  }

  function friendlyPowerState(p) {
    if (!p || !p.ok) return "Нет данных";
    if (p.level === "emergency") return "Экстренные";
    if (p.level === "off") return "Нет света";
    if (p.level === "soon") return "Скоро выкл";
    return "Свет есть";
  }

  function friendlyPowerSub(p, activeDay, isToday) {
    if (!p || !p.ok) return "ожидание данных Yasno / ДТЭК";
    if (!isToday) {
      var cnt = (activeDay && activeDay.labels) ? activeDay.labels.length : 0;
      return cnt ? ("завтра слотов отключения: " + cnt) : "прогноз на завтра";
    }
    if (p.offNow) {
      var until = p.nextOn || p.restore || "";
      return until ? ("включение ориентировочно в " + until) : "отключение по графику";
    }
    if (p.nextOff) return "следующее отключение в " + p.nextOff;
    return "сегодня без плановых отключений";
  }

  function setPowerCardClass(p) {
    var el = document.getElementById("lvPower");
    if (!el) return;
    var level = (p && p.level) ? p.level : "unknown";
    var cls = "card power-card";
    if (level === "on" || level === "soon" || level === "off" || level === "emergency") {
      cls += " " + level;
    }
    if (powerWarnActive) cls += " blink";
    el.className = cls;
  }

  function dismissPowerWarn(silent) {
    powerWarnActive = false;
    powerWarnUntil = 0;
    if (powerWarnTimer) {
      clearTimeout(powerWarnTimer);
      powerWarnTimer = null;
    }
    stopAlarmTone();
    setPowerCardClass(lastPower);
    if (!silent) toast("уведомление света закрыто");
  }

  function renderPower(p) {
    lastPower = p || null;
    var el = document.getElementById("lvPower");
    var titleEl = document.getElementById("lvPowerTitle");
    var srcEl = document.getElementById("lvPowerSource");
    var valEl = document.getElementById("lvPowerVal");
    var timerEl = document.getElementById("lvPowerTimer");
    var subEl = document.getElementById("lvPowerSub");
    var tab1 = document.getElementById("pwTabToday");
    var tab2 = document.getElementById("pwTabTomorrow");
    if (!el || !valEl) return;

    if (powerWarnActive && (new Date()).getTime() >= powerWarnUntil) {
      dismissPowerWarn(true);
    }
    setPowerCardClass(p);

    var grp = (p && p.group) ? p.group : "46.1";
    if (titleEl) titleEl.textContent = "Электросеть · " + grp;
    if (srcEl) srcEl.textContent = (p && p.source) ? p.source.replace("+", " · ") : "Yasno · ДТЭК";
    valEl.textContent = friendlyPowerState(p);
    if (timerEl) timerEl.textContent = calcCountdownChip(p);

    var isToday = powerDayTab !== "tomorrow";
    var dayObj = p ? (isToday ? p.todaySched : p.tomorrowSched) : null;
    if (subEl) subEl.textContent = friendlyPowerSub(p, dayObj, isToday);
    if (tab1) tab1.className = isToday ? "pw-tab on" : "pw-tab";
    if (tab2) tab2.className = !isToday ? "pw-tab on" : "pw-tab";

    renderPowerTimeline(document.getElementById("lvPowerBar"), dayObj, isToday);
    fillPowerSlots(document.getElementById("lvPowerSlots"), dayObj);
    maybePowerWarn(p);
  }

  function maybePowerWarn(p) {
    if (!p) return;
    var now = (new Date()).getTime();
    if (powerWarnActive) {
      if (now >= powerWarnUntil) dismissPowerWarn(true);
      return;
    }
    var d = new Date();
    var key = "";
    if (p.soon && p.nextOff) {
      key = "soon-" + d.getFullYear() + "-" + d.getMonth() + "-" + d.getDate() + "-" + p.nextOff;
    } else if (p.emergency) {
      key = "emg-" + d.getFullYear() + "-" + d.getMonth() + "-" + d.getDate();
    } else {
      return;
    }
    if (powerWarnKey === key) return;
    powerWarnKey = key;
    try { localStorage.setItem(POWER_WARN_KEY, key); } catch (eW) {}
    powerWarnActive = true;
    powerWarnUntil = now + POWER_WARN_MS;
    unlockAlarmAudio();
    playAlarmTone();
    setPowerCardClass(p);
    toast(p.emergency ? "Свет · экстренные (тап = стоп)" : ("Свет · скоро отключение в " + (p.nextOff || "")));
    if (powerWarnTimer) clearTimeout(powerWarnTimer);
    powerWarnTimer = setTimeout(function () {
      dismissPowerWarn(true);
    }, POWER_WARN_MS + 200);
  }

  function refreshPowerClient() {
    if (!GC || !GC.fetchPowerBundle) return;
    var gen = ++powerGen;
    var cached = GC.readPowerCache ? GC.readPowerCache() : null;
    if (cached) renderPower(cached);
    GC.fetchPowerBundle(function (bundle) {
      if (gen !== powerGen) return;
      renderPower(bundle);
    });
    setTimeout(function () {
      if (gen !== powerGen) return;
      var v = document.getElementById("lvPowerVal");
      if (v && (v.textContent === "…" || !v.textContent)) {
        renderPower(cached || { ok: false, level: "unknown" });
      }
    }, 13000);
  }

  /* ── Hub Connection & Long-Polling (/api/events) ─────────────── */
  function hubIsQuiet() {
    return (new Date()).getTime() < hubQuietUntil;
  }

  var statusRev = 0;
  var eventLoopArmed = false;
  var eventLoopTimer = null;
  var eventXhr = null;

  function markHubDown() {
    failCount++;
    stopEventLoop();
    setMode("solo", { auto: true });
    writeHubHold(true);
    hubHeld = true;
    hubQuietUntil = 8640000000000000;
    var pcSt = document.getElementById("soloPcState");
    if (pcSt) pcSt.innerHTML = "<span>ПК выключен</span>";
    if (!hubDownNoted) {
      hubDownNoted = true;
      setMeta("<b>ПК выключен</b><br>SOLO · автономный режим");
    }
  }

  function markHubUp() {
    var wasQuiet = hubIsQuiet() || failCount > 0 || mode === "solo";
    failCount = 0;
    writeHubHold(false);
    hubHeld = false;
    hubQuietUntil = 0;
    hubDownNoted = false;
    setMode("deck", { auto: true });
    startEventLoop();
    return wasQuiet;
  }

  function applyStatusPayload(s) {
    if (!s) return;
    if (typeof s.rev === "number" && s.rev > 0) statusRev = s.rev;
    var disk = s.disk_free_gb != null ? s.disk_free_gb + " GB свободно" : "?";
    var ip = (s.ips && s.ips[0]) ? s.ips[0] : "—";
    var shortHost = (s.hostname || "").replace(/^DESKTOP-/, "");
    setMeta("<b>" + shortHost + " · онлайн</b><br>" + disk + " · " + ip);
    syncVitalsUI(s);
    syncRunningAppsUI(s.running_apps || []);
    if (typeof s.volume === "number") syncVolumeUI(s.volume, s.muted);
    if (typeof s.muted === "boolean") isMuted = s.muted;
    if (s.now_playing) updateNowPlaying(s.now_playing);
    if (s.audio) syncAudioUI(s.audio);
  }

  function stopEventLoop() {
    eventLoopArmed = false;
    if (eventLoopTimer) {
      clearTimeout(eventLoopTimer);
      eventLoopTimer = null;
    }
    if (eventXhr) {
      try { eventXhr.abort(); } catch (eAb) {}
      eventXhr = null;
    }
  }

  function scheduleEventLoop(ms) {
    if (eventLoopTimer) clearTimeout(eventLoopTimer);
    eventLoopTimer = setTimeout(function () {
      eventLoopTimer = null;
      pollEvents();
    }, ms || 80);
  }

  function startEventLoop() {
    if (eventLoopArmed) return;
    if (mode !== "deck" || hubIsQuiet() || modeLock === "solo") return;
    eventLoopArmed = true;
    scheduleEventLoop(40);
  }

  function pollEvents() {
    if (!eventLoopArmed) return;
    if (mode !== "deck" || hubIsQuiet() || modeLock === "solo") {
      stopEventLoop();
      return;
    }
    if (GC && GC.isMixedContentHub()) return;
    if (GC && GC.canUseHubApi && !GC.canUseHubApi()) return;
    var xhr = new XMLHttpRequest();
    eventXhr = xhr;
    xhr.open("GET", hubPath("/api/events?rev=" + encodeURIComponent(String(statusRev)) + "&wait=15"), true);
    xhr.timeout = 20000;
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      if (eventXhr === xhr) eventXhr = null;
      if (!eventLoopArmed) return;
      if (xhr.status !== 200) {
        markHubDown();
        return;
      }
      markHubUp();
      try {
        applyStatusPayload(JSON.parse(xhr.responseText));
      } catch (eParse) {
        setMeta("ошибка чтения статуса");
      }
      scheduleEventLoop(80);
    };
    xhr.onerror = function () {
      if (eventXhr === xhr) eventXhr = null;
      if (!eventLoopArmed) return;
      markHubDown();
    };
    xhr.ontimeout = function () {
      if (eventXhr === xhr) eventXhr = null;
      if (!eventLoopArmed) return;
      scheduleEventLoop(300);
    };
    try { xhr.send(null); } catch (eSend) { markHubDown(); }
  }

  function refreshStatus() {
    if (GC && GC.isMixedContentHub()) {
      setMeta("<b>GitHub Pages · SOLO</b><br>DECK · ПК = открыть локальный хаб");
      return;
    }
    if (GC && GC.canUseHubApi && !GC.canUseHubApi()) {
      setMeta("<b>SOLO · автономно</b><br>без локального хаба");
      return;
    }
    if (modeLock === "solo" || hubIsQuiet()) return;
    if (mode !== "deck" && failCount >= 2) return;
    var xhr = new XMLHttpRequest();
    xhr.open("GET", hubPath("/api/status"), true);
    xhr.timeout = 6000;
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      if (xhr.status !== 200) {
        markHubDown();
        return;
      }
      markHubUp();
      try { applyStatusPayload(JSON.parse(xhr.responseText)); } catch (e) {}
    };
    xhr.onerror = function () { markHubDown(); };
    xhr.ontimeout = function () { markHubDown(); };
    try { xhr.send(null); } catch (e) { markHubDown(); }
  }

  function heartbeat() {
    if (GC && GC.isMixedContentHub()) {
      if (mode !== "solo" && modeLock !== "deck") setMode("solo", { auto: true });
      return;
    }
    if (GC && GC.canUseHubApi && !GC.canUseHubApi()) {
      if (mode !== "solo" && modeLock !== "deck") setMode("solo", { auto: true });
      return;
    }
    if (modeLock === "solo" || hubIsQuiet()) return;
    var xhr = new XMLHttpRequest();
    xhr.open("GET", hubPath("/api/ping"), true);
    xhr.timeout = 2500;
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      if (xhr.status === 200) {
        var woke = markHubUp();
        if (woke) refreshStatus();
      } else {
        markHubDown();
      }
    };
    xhr.onerror = function () { markHubDown(); };
    xhr.ontimeout = function () { markHubDown(); };
    try { xhr.send(null); } catch (e) { markHubDown(); }
  }

  function refreshLivingClient() {
    if (!GC) return;
    var gen = ++livingGen;
    var cached = GC.readLivingCache ? GC.readLivingCache() : null;
    if (cached) renderLiving(cached);
    GC.fetchLivingBundle(function (living) {
      if (gen !== livingGen) return;
      renderLiving(living);
    });
    GC.fetchNews(function (ticker) {
      if (gen !== livingGen) return;
      renderTicker(ticker);
    });
  }

  /* ── Clock & Alarm Module ────────────────────────────────────── */
  var DAYS_FULL = ["Воскресенье", "Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота"];
  var MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];

  function tickClock() {
    var d = new Date();
    var hh = pad2(d.getHours());
    var mm = pad2(d.getMinutes());
    var railCl = document.getElementById("railClock");
    if (railCl) railCl.textContent = hh + ":" + mm;

    var soloCl = document.getElementById("soloClock");
    if (soloCl) soloCl.innerHTML = hh + "<em>:</em>" + mm;

    var dayEl = document.getElementById("soloDayName");
    if (dayEl) dayEl.textContent = DAYS_FULL[d.getDay()];

    var dateEl = document.getElementById("soloDate");
    if (dateEl) dateEl.textContent = d.getDate() + " " + MONTHS_RU[d.getMonth()] + " · Киев";

    if (lastPower && d.getSeconds() === 0) {
      var timerEl = document.getElementById("lvPowerTimer");
      if (timerEl) timerEl.textContent = calcCountdownChip(lastPower);
    }
    checkAlarm(d);
  }

  function alarmDayKey(d, hh, mm) {
    return d.getFullYear() + "-" + d.getMonth() + "-" + d.getDate() + "-" + hh + "-" + mm;
  }

  function syncAlarmUI() {
    if (!GC) return;
    var a = GC.getAlarm();
    var inp = document.getElementById("alarmTime");
    var btn = document.getElementById("alarmToggle");
    var stLbl = document.getElementById("alarmStateLbl");
    var st = document.getElementById("alarmStatus");
    var chip = document.getElementById("soloAlarmChip");
    var chipTxt = document.getElementById("soloAlarmChipTxt");
    var timeStr = pad2(a.hh || 0) + ":" + pad2(a.mm || 0);

    if (inp) inp.value = timeStr;
    if (btn) btn.className = a.enabled ? "toggle-pill on" : "toggle-pill";
    if (stLbl) {
      stLbl.textContent = a.enabled ? "Активен" : "Выключен";
      stLbl.className = a.enabled ? "on" : "";
    }
    if (st) {
      st.textContent = a.enabled ? ("звонок в " + timeStr) : "будильник выкл";
    }
    if (chip && chipTxt) {
      chipTxt.textContent = "Будильник " + timeStr;
      chip.style.display = a.enabled ? "" : "none";
    }
  }

  function ensureAlarmAudio() {
    if (!alarmAudio) {
      alarmAudio = new Audio("alarm-beep.wav?v=" + APP_VER);
      alarmAudio.loop = true;
      try { alarmAudio.setAttribute("playsinline", "true"); } catch (e0) {}
      try { alarmAudio.preload = "auto"; } catch (e1) {}
    }
    return alarmAudio;
  }

  function unlockAlarmAudio() {
    ensureAlarmAudio();
    try {
      var p = alarmAudio.play();
      if (p && typeof p.then === "function") {
        p.then(function () {
          try { alarmAudio.pause(); alarmAudio.currentTime = 0; } catch (eP) {}
          alarmUnlocked = true;
        }).catch(function () { alarmUnlocked = false; });
      } else {
        alarmAudio.pause();
        alarmAudio.currentTime = 0;
        alarmUnlocked = true;
      }
    } catch (e) { alarmUnlocked = false; }
    try {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (AC) {
        if (!alarmCtx) alarmCtx = new AC();
        if (alarmCtx.state === "suspended" && alarmCtx.resume) alarmCtx.resume();
        alarmUnlocked = true;
      }
    } catch (e2) {}
  }

  function startAlarmOscPulse() {
    if (!alarmCtx) return false;
    try {
      if (alarmCtx.state === "suspended" && alarmCtx.resume) alarmCtx.resume();
      stopAlarmOscPulse();
      function beepOnce() {
        try {
          var o = alarmCtx.createOscillator();
          var g = alarmCtx.createGain();
          o.type = "square";
          o.frequency.value = 880;
          g.gain.value = 0.7;
          o.connect(g);
          g.connect(alarmCtx.destination);
          o.start(0);
          if (g.gain.exponentialRampToValueAtTime) {
            g.gain.setValueAtTime(0.7, alarmCtx.currentTime);
            g.gain.exponentialRampToValueAtTime(0.01, alarmCtx.currentTime + 0.35);
          }
          o.stop(alarmCtx.currentTime + 0.4);
          alarmOsc = o;
        } catch (eB) {}
      }
      beepOnce();
      alarmPulse = setInterval(beepOnce, 500);
      return true;
    } catch (e) { return false; }
  }

  function stopAlarmOscPulse() {
    if (alarmPulse) { clearInterval(alarmPulse); alarmPulse = null; }
    try { if (alarmOsc) { alarmOsc.stop(0); alarmOsc.disconnect(); } } catch (e) {}
    alarmOsc = null;
  }

  function playAlarmTone() {
    try { startAlarmOscPulse(); } catch (e0) {}
    try {
      ensureAlarmAudio();
      alarmAudio.volume = 1;
      alarmAudio.muted = false;
      var p = alarmAudio.play();
      if (p && typeof p.then === "function") p.catch(function () {});
    } catch (e) {}
    toast("БУДИЛЬНИК");
  }

  function stopAlarmTone() {
    try {
      if (alarmAudio) {
        alarmAudio.pause();
        alarmAudio.currentTime = 0;
      }
    } catch (e) {}
    stopAlarmOscPulse();
  }

  function checkAlarm(d) {
    if (!GC) return;
    var a = GC.getAlarm();
    if (!a || !a.enabled) return;
    var hh = a.hh | 0;
    var mm = a.mm | 0;
    var nowT = d.getHours() * 60 + d.getMinutes();
    var alarmT = hh * 60 + mm;
    var key = alarmDayKey(d, hh, mm);
    if (alarmFiredKey === key) return;
    if (nowT === alarmT || (nowT > alarmT && nowT <= alarmT + 2)) {
      alarmFiredKey = key;
      playAlarmTone();
    }
  }

  function armAlarmForToday() {
    if (!GC) return;
    var a = GC.getAlarm();
    if (!a || !a.enabled) return;
    var d = new Date();
    var nowT = d.getHours() * 60 + d.getMinutes();
    var alarmT = (a.hh | 0) * 60 + (a.mm | 0);
    alarmFiredKey = (nowT >= alarmT) ? alarmDayKey(d, a.hh | 0, a.mm | 0) : "";
  }

  /* ── SOLO Backlit FM Tuner & Sliding Needle ──────────────────── */
  var radioPlaying = false;

  function ensureRadioAudio() {
    var el = document.getElementById("radioNative");
    if (!el) {
      el = document.createElement("audio");
      el.id = "radioNative";
      document.body.appendChild(el);
    }
    el.setAttribute("playsinline", "true");
    el.setAttribute("webkit-playsinline", "true");
    el.setAttribute("controls", "controls");
    try { el.preload = "auto"; } catch (eP) {}
    try { el.removeAttribute("crossorigin"); } catch (eC) {}
    try { el.style.setProperty("display", "block", "important"); } catch (eD) { el.style.display = "block"; }
    el.style.position = "fixed";
    el.style.left = "0";
    el.style.top = "0";
    el.style.width = "1px";
    el.style.height = "1px";
    el.style.opacity = "0.02";
    el.style.margin = "0";
    el.style.zIndex = "0";
    el.style.pointerEvents = "none";
    try { el.volume = 1; el.muted = false; } catch (eV) {}
    radioAudio = el;
    return el;
  }

  function unlockRadioAudio() {
    ensureRadioAudio();
    try {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (AC) {
        if (!window._radioCtx) window._radioCtx = new AC();
        if (window._radioCtx.state === "suspended" && window._radioCtx.resume) {
          window._radioCtx.resume();
        }
      }
    } catch (e1) {}
  }

  function positionFreqNeedle() {
    if (!GC) return;
    var needle = document.getElementById("freqNeedle");
    var wrap = document.getElementById("radioChipBar");
    var win = document.getElementById("freqWindow");
    if (!needle || !wrap || !win) return;
    var cur = GC.getRadioId();
    var btns = wrap.getElementsByTagName("button");
    var activeBtn = null;
    for (var i = 0; i < btns.length; i++) {
      if (btns[i].getAttribute("data-id") === cur) { activeBtn = btns[i]; break; }
    }
    if (!activeBtn) return;
    var winRect = win.getBoundingClientRect();
    var btnRect = activeBtn.getBoundingClientRect();
    if (!winRect.width) return;
    var x = Math.round(btnRect.left - winRect.left + btnRect.width / 2);
    var tr = "translate3d(" + x + "px, 0, 0)";
    needle.style.webkitTransform = tr;
    needle.style.transform = tr;
  }

  function syncRadioUI() {
    if (!GC) return;
    var cur = GC.getRadioId();
    var st = GC.stationById(cur);
    var idx = GC.stationIndex ? GC.stationIndex(cur) : 0;
    if (idx < 0) idx = 0;

    var freqEl = document.getElementById("radioFreqNum");
    var titleEl = document.getElementById("radioStTitle");
    var subEl = document.getElementById("radioStSub");
    if (freqEl) freqEl.textContent = "FM STREAM · " + (RADIO_FREQS[idx % RADIO_FREQS.length] || "101.5 MHz");
    if (titleEl) titleEl.textContent = st.name;
    if (subEl) subEl.textContent = radioPlaying ? "0nlineradio · прямой эфир" : "0nlineradio · готов к эфиру";
    setSvgPath("radioPlayIcon", radioPlaying ? ICON_PAUSE : ICON_PLAY);

    var wrap = document.getElementById("radioChipBar");
    if (wrap) {
      var buttons = wrap.getElementsByTagName("button");
      for (var i = 0; i < buttons.length; i++) {
        var b = buttons[i];
        b.className = b.getAttribute("data-id") === cur ? "radio-chip on" : "radio-chip";
      }
    }
    positionFreqNeedle();
    if (GC.publishRadioNow) {
      GC.publishRadioNow({ playing: radioPlaying, id: st.id, name: st.name, t: new Date().getTime() });
    }
  }

  function initRadioUI() {
    if (!GC) return;
    var wrap = document.getElementById("radioChipBar");
    if (!wrap) return;
    wrap.innerHTML = "";
    var cur = GC.getRadioId();
    var count = GC.RADIO_STATIONS.length || 1;
    var pct = (100 / count).toFixed(3) + "%";
    for (var i = 0; i < GC.RADIO_STATIONS.length; i++) {
      (function (st) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.style.width = pct;
        btn.className = st.id === cur ? "radio-chip on" : "radio-chip";
        btn.setAttribute("data-id", st.id);
        btn.textContent = st.name;
        btn.onclick = function () {
          GC.setRadioId(st.id);
          syncRadioUI();
          unlockRadioAudio();
          playRadio();
        };
        wrap.appendChild(btn);
      })(GC.RADIO_STATIONS[i]);
    }
    syncRadioUI();
    setTimeout(positionFreqNeedle, 60);
  }

  var radioTryList = [];
  var radioTryIdx = 0;
  var radioPlayGen = 0;

  function playRadioUrl(url) {
    var old = document.getElementById("radioNative");
    if (old && old.parentNode) {
      try { old.pause(); } catch (eP) {}
      try { old.removeAttribute("src"); } catch (eS) {}
      try { old.onerror = null; old.onplaying = null; } catch (eH) {}
      try { old.parentNode.removeChild(old); } catch (eR) {}
    }
    radioAudio = null;
    var el = ensureRadioAudio();
    var gen = ++radioPlayGen;
    var st0 = GC && GC.stationById(GC.getRadioId());
    var stName = (st0 && st0.name) ? st0.name : "";
    el.onerror = null;
    el.onplaying = null;
    el.src = url;
    try { el.load(); } catch (eL) {}
    el.onerror = function () {
      if (gen !== radioPlayGen) return;
      radioTryIdx++;
      if (radioTryIdx < radioTryList.length) {
        playRadioUrl(radioTryList[radioTryIdx]);
      } else {
        radioPlaying = false;
        syncRadioUI();
        toast("ошибка радио · " + stName);
      }
    };
    el.onplaying = function () {
      if (gen !== radioPlayGen) return;
      radioPlaying = true;
      syncRadioUI();
      toast("эфир · " + (stName || "FM"));
    };
    var p = null;
    try {
      el.muted = false;
      el.volume = 1;
      p = el.play();
    } catch (e2) { p = null; }
    if (p && typeof p.then === "function") {
      p.then(function () {
        if (gen !== radioPlayGen) return;
        radioPlaying = true;
        syncRadioUI();
      }).catch(function () {
        if (gen !== radioPlayGen) return;
        radioTryIdx++;
        if (radioTryIdx < radioTryList.length) playRadioUrl(radioTryList[radioTryIdx]);
        else {
          radioPlaying = false;
          syncRadioUI();
          toast("нажми Play ещё раз");
        }
      });
    } else {
      radioPlaying = true;
      syncRadioUI();
    }
  }

  function playRadio() {
    if (!GC || mode !== "solo") return;
    try { if (musicTvPlaying) stopMusicTv({ quiet: true }); } catch (eTv) {}
    unlockRadioAudio();
    var st = GC.stationById(GC.getRadioId());
    radioTryList = [];
    if (st.url) radioTryList.push(st.url);
    if (st.url2 && st.url2 !== st.url) radioTryList.push(st.url2);
    if (st.url3 && st.url3 !== st.url && st.url3 !== st.url2) radioTryList.push(st.url3);
    if (!radioTryList.length) return;
    radioTryIdx = 0;
    playRadioUrl(radioTryList[0]);
  }

  function stopRadio(opts) {
    opts = opts || {};
    try {
      var el = ensureRadioAudio();
      el.pause();
      el.removeAttribute("src");
      try { el.load(); } catch (e2) {}
    } catch (e) {}
    radioPlaying = false;
    syncRadioUI();
    if (!opts.quiet) toast("радио остановлено");
  }

  function toggleRadio() {
    if (radioPlaying) stopRadio();
    else playRadio();
  }

  function stepRadio(delta) {
    if (!GC) return;
    var next = GC.nextStationId(GC.getRadioId(), delta);
    GC.setRadioId(next);
    syncRadioUI();
    if (radioPlaying) playRadio();
  }

  /* ── SOLO Faces (Radio ↔ TV) & Music TV / CS LIVE ────────────── */
  function syncSoloFaceUI() {
    var faceRadio = document.getElementById("soloFaceRadio");
    var faceTv = document.getElementById("soloFaceTv");
    var btnR = document.getElementById("soloFaceRadioBtn");
    var btnTv = document.getElementById("soloFaceTvBtn");
    if (faceRadio) faceRadio.className = soloFace === "radio" ? "solo-face on" : "solo-face";
    if (faceTv) faceTv.className = soloFace === "tv" ? "solo-face on" : "solo-face";
    if (btnR) btnR.className = soloFace === "radio" ? "solo-face-btn on" : "solo-face-btn";
    if (btnTv) btnTv.className = soloFace === "tv" ? "solo-face-btn on" : "solo-face-btn";
    syncBodyClass();
    if (soloFace === "radio") setTimeout(positionFreqNeedle, 30);
  }

  function setSoloFaceMode(face) {
    if (!GC) return;
    var next = face === "tv" ? "tv" : "radio";
    soloFace = next;
    GC.setSoloFace(soloFace);
    if (soloFace === "tv") {
      try { if (radioPlaying) stopRadio({ quiet: true }); } catch (e1) {}
    } else {
      try { if (musicTvPlaying) stopMusicTv({ quiet: true }); } catch (e2) {}
      try { clearCsLiveBar(); } catch (e3) {}
    }
    syncSoloFaceUI();
  }

  function musicTvVideo() {
    return document.getElementById("musicTvVideo");
  }

  function syncMusicTvStage() {
    var stage = document.getElementById("musicTvStage");
    if (stage) stage.className = musicTvPlaying ? "tv-stage playing" : "tv-stage";
  }

  function syncCsLiveBar() {
    var bar = document.getElementById("csLiveBar");
    if (!bar) return;
    var buttons = bar.getElementsByTagName("button");
    for (var i = 0; i < buttons.length; i++) {
      var b = buttons[i];
      var id = b.getAttribute("data-cs-id");
      b.className = (tvSource === "cs" && id && id === csNowId) ? "radio-chip on" : "radio-chip";
    }
  }

  function clearCsLiveBar() {
    var bar = document.getElementById("csLiveBar");
    if (bar) bar.innerHTML = "";
    csLiveList = [];
  }

  function syncMusicTvChips() {
    if (!GC) return;
    var wrap = document.getElementById("musicTvChipBar");
    if (!wrap) return;
    var curMusic = GC.getMusicTvId();
    var curCs = GC.getCsGroup();
    var buttons = wrap.getElementsByTagName("button");
    for (var i = 0; i < buttons.length; i++) {
      var b = buttons[i];
      var kind = b.getAttribute("data-kind") || "music";
      if (kind === "cs") {
        var gid = b.getAttribute("data-group");
        b.className = (tvSource === "cs" && gid === curCs) ? "radio-chip on" : "radio-chip";
      } else {
        var mid = b.getAttribute("data-id");
        b.className = (tvSource === "music" && mid === curMusic) ? "radio-chip on" : "radio-chip";
      }
    }
    syncCsLiveBar();
    syncMusicTvStage();
  }

  function renderCsLiveRow(group, channels) {
    var bar = document.getElementById("csLiveBar");
    if (!bar) return;
    bar.innerHTML = "";
    csLiveList = channels || [];
    if (!csLiveList.length) {
      var empty = document.createElement("span");
      empty.className = "cs-live-empty";
      empty.textContent = "сейчас нет активных трансляций CS2";
      bar.appendChild(empty);
      return;
    }
    for (var i = 0; i < csLiveList.length; i++) {
      (function (ch) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = (ch.id === csNowId) ? "radio-chip on" : "radio-chip";
        btn.setAttribute("data-cs-id", ch.id);
        btn.textContent = "● " + (ch.label || ch.login || ch.id);
        btn.onclick = function () { playCsTv(group, ch.id); };
        bar.appendChild(btn);
      })(csLiveList[i]);
    }
  }

  function loadCsLiveRow(group) {
    if (!GC) return;
    var g = group || GC.getCsGroup() || "live";
    GC.setCsGroup(g);
    tvSource = "cs";
    syncMusicTvChips();
    if (!GC.canUseHubApi || !GC.canUseHubApi()) {
      clearCsLiveBar();
      toast("для CS LIVE нужен включённый ПК-хаб");
      return;
    }
    var bar = document.getElementById("csLiveBar");
    if (bar) {
      bar.innerHTML = '<span class="cs-live-empty">проверяем, кто сейчас в эфире…</span>';
    }
    var gen = ++csStatusGen;
    var url = GC.apiUrl("/api/cs/status?group=" + encodeURIComponent(g) + "&refresh=1");
    GC.xhrGet(url, 20000, function (txt) {
      if (gen !== csStatusGen) return;
      var data = null;
      try { data = JSON.parse(txt); } catch (eJ) { data = null; }
      var live = [];
      var list = (data && data.channels) ? data.channels : [];
      for (var i = 0; i < list.length; i++) {
        if (list[i] && list[i].live) live.push(list[i]);
      }
      renderCsLiveRow(g, live);
      toast(live.length ? ("CS LIVE · в эфире: " + live.length) : "сейчас нет стримов");
    }, function () {
      if (gen !== csStatusGen) return;
      clearCsLiveBar();
      toast("CS LIVE · хаб недоступен");
    });
  }

  function initMusicTvUI() {
    if (!GC) return;
    var wrap = document.getElementById("musicTvChipBar");
    if (!wrap) return;
    wrap.innerHTML = "";
    var cur = GC.getMusicTvId();
    for (var i = 0; i < GC.MUSIC_TV_CHANNELS.length; i++) {
      (function (ch) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = (tvSource === "music" && ch.id === cur) ? "radio-chip on" : "radio-chip";
        btn.setAttribute("data-kind", "music");
        btn.setAttribute("data-id", ch.id);
        btn.textContent = ch.name;
        btn.onclick = function () {
          tvSource = "music";
          csNowLabel = "";
          csNowLogin = "";
          csNowId = "";
          clearCsLiveBar();
          GC.setMusicTvId(ch.id);
          syncMusicTvChips();
          playMusicTv();
        };
        wrap.appendChild(btn);
      })(GC.MUSIC_TV_CHANNELS[i]);
    }
    var groups = GC.CS_GROUPS || [];
    for (var g = 0; g < groups.length; g++) {
      (function (grp) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "radio-chip";
        btn.setAttribute("data-kind", "cs");
        btn.setAttribute("data-group", grp.id);
        btn.textContent = "CS · " + grp.name;
        btn.onclick = function () { loadCsLiveRow(grp.id); };
        wrap.appendChild(btn);
      })(groups[g]);
    }
    syncMusicTvChips();
  }

  function playVideoUrl(url, label, opts) {
    opts = opts || {};
    var el = musicTvVideo();
    if (!el || !url) { toast(opts.failToast || "ошибка потока"); return; }
    var gen = ++musicTvPlayGen;
    try { el.pause(); } catch (eP) {}
    try { el.removeAttribute("src"); } catch (eS) {}
    try { el.load(); } catch (eL0) {}
    el.onerror = null;
    el.onplaying = null;
    el.setAttribute("playsinline", "true");
    el.setAttribute("webkit-playsinline", "true");
    el.setAttribute("controls", "controls");
    try { el.removeAttribute("crossorigin"); } catch (eC) {}
    el.src = url;
    try { el.load(); } catch (eL) {}
    el.onerror = function () {
      if (gen !== musicTvPlayGen) return;
      musicTvPlaying = false;
      syncMusicTvChips();
      toast(opts.failToast || ("ошибка TV · " + (label || "")));
    };
    el.onplaying = function () {
      if (gen !== musicTvPlayGen) return;
      musicTvPlaying = true;
      syncMusicTvChips();
      toast(opts.okToast || ("TV · " + (label || "эфир")));
    };
    var p = null;
    try { el.muted = false; el.volume = 1; p = el.play(); } catch (e2) { p = null; }
    if (p && typeof p.then === "function") {
      p.then(function () {
        if (gen !== musicTvPlayGen) return;
        musicTvPlaying = true;
        syncMusicTvChips();
      }).catch(function () {
        if (gen !== musicTvPlayGen) return;
        musicTvPlaying = false;
        syncMusicTvChips();
        toast("нажми канал ещё раз");
      });
    } else {
      musicTvPlaying = true;
      syncMusicTvChips();
    }
  }

  function playMusicTv() {
    if (!GC || mode !== "solo") return;
    if (soloFace !== "tv") setSoloFaceMode("tv");
    try { if (radioPlaying) stopRadio({ quiet: true }); } catch (eR) {}
    tvSource = "music";
    csNowId = "";
    clearCsLiveBar();
    var ch = GC.musicChannelById(GC.getMusicTvId());
    if (!ch || !ch.url) return;
    var useHub = !!(ch.proxy && GC.canUseHubApi && GC.canUseHubApi() && GC.b64UrlEncode);
    var urls = [];
    if (useHub) {
      urls.push(GC.apiUrl("/api/cs/fetch?u=" + encodeURIComponent(GC.b64UrlEncode(ch.url))));
    } else if (!ch.proxy) {
      urls.push(ch.url);
    }
    if (ch.url2 && ch.url2 !== ch.url) {
      if (useHub && ch.url2.indexOf("http://") === 0) {
        urls.push(GC.apiUrl("/api/cs/fetch?u=" + encodeURIComponent(GC.b64UrlEncode(ch.url2))));
      } else {
        urls.push(ch.url2);
      }
    }
    if (!urls.length) urls.push(ch.url);
    var tryIdx = 0;
    var gen = ++musicTvPlayGen;
    function tryOne() {
      if (gen !== musicTvPlayGen) return;
      if (tryIdx >= urls.length) {
        musicTvPlaying = false;
        syncMusicTvChips();
        toast("канал недоступен · " + ch.name);
        return;
      }
      var el = musicTvVideo();
      if (!el) return;
      try { el.pause(); } catch (eP) {}
      try { el.removeAttribute("src"); } catch (eS) {}
      try { el.load(); } catch (eL0) {}
      el.onerror = function () {
        if (gen !== musicTvPlayGen) return;
        tryIdx++;
        tryOne();
      };
      el.onplaying = function () {
        if (gen !== musicTvPlayGen) return;
        musicTvPlaying = true;
        syncMusicTvChips();
        toast("TV · " + ch.name);
      };
      el.src = urls[tryIdx];
      try { el.load(); } catch (eL) {}
      var p = null;
      try { el.muted = false; el.volume = 1; p = el.play(); } catch (e2) { p = null; }
      if (p && typeof p.then === "function") {
        p.then(function () {
          if (gen !== musicTvPlayGen) return;
          musicTvPlaying = true;
          syncMusicTvChips();
        }).catch(function () {
          if (gen !== musicTvPlayGen) return;
          tryIdx++;
          tryOne();
        });
      } else {
        musicTvPlaying = true;
        syncMusicTvChips();
      }
    }
    tryOne();
  }

  function playCsTv(group, presetId) {
    if (!GC || mode !== "solo") return;
    if (soloFace !== "tv") setSoloFaceMode("tv");
    try { if (radioPlaying) stopRadio({ quiet: true }); } catch (eR) {}
    if (!GC.canUseHubApi || !GC.canUseHubApi()) {
      toast("для CS LIVE нужен хаб на ПК");
      return;
    }
    var g = group || GC.getCsGroup() || "live";
    var pid = presetId || csNowId || "";
    if (!pid) { loadCsLiveRow(g); return; }
    GC.setCsGroup(g);
    tvSource = "cs";
    csNowId = pid;
    syncMusicTvChips();
    toast("подключаю поток CS2…");
    var gen = ++musicTvPlayGen;
    var url = GC.apiUrl("/api/cs/play?group=" + encodeURIComponent(g) + "&id=" + encodeURIComponent(pid));
    GC.xhrGet(url, 45000, function (txt) {
      if (gen !== musicTvPlayGen) return;
      var data = null;
      try { data = JSON.parse(txt); } catch (eJ) { data = null; }
      if (!data || !data.ok || !data.url) {
        musicTvPlaying = false;
        syncMusicTvChips();
        toast("CS · " + ((data && data.error) ? data.error : "нет эфира"));
        return;
      }
      csNowId = data.id || pid;
      csNowLabel = data.label || data.login || "CS LIVE";
      var playUrl = data.url;
      if (playUrl.charAt(0) === "/") playUrl = GC.apiUrl(playUrl);
      syncCsLiveBar();
      playVideoUrl(playUrl, csNowLabel, {
        okToast: "CS · " + csNowLabel,
        failToast: "ошибка потока · " + csNowLabel
      });
    }, function () {
      if (gen !== musicTvPlayGen) return;
      musicTvPlaying = false;
      syncMusicTvChips();
      toast("CS · хаб недоступен");
    });
  }

  function stopMusicTv(opts) {
    opts = opts || {};
    musicTvPlayGen++;
    var el = musicTvVideo();
    if (el) {
      try { el.pause(); } catch (eP) {}
      try { el.removeAttribute("src"); } catch (eS) {}
      try { el.load(); } catch (eL) {}
      el.onerror = null;
      el.onplaying = null;
    }
    musicTvPlaying = false;
    syncMusicTvChips();
    if (!opts.quiet) toast("поток остановлен");
  }

  /* ── DECK Actions, Volume Presets, Output Routing & Macros ───── */
  function doAction(name) {
    if (mode !== "deck") { toast("ПК выключен"); return; }
    var xhr = new XMLHttpRequest();
    xhr.open("POST", hubPath("/api/action"), true);
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.timeout = 8000;
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      try {
        var r = JSON.parse(xhr.responseText || "{}");
        toast(r.ok ? (r.result || "выполнено") : (r.error || "ошибка"));
        if (typeof r.volume === "number") syncVolumeUI(r.volume, r.muted);
        if (typeof r.muted === "boolean") isMuted = r.muted;
        setTimeout(refreshStatus, 350);
      } catch (e) { toast("ошибка"); }
    };
    xhr.send(JSON.stringify({ name: name }));
  }

  function sendAudioScene(scene) {
    if (mode !== "deck") { toast("ПК выключен"); return; }
    var xhr = new XMLHttpRequest();
    xhr.open("POST", hubPath("/api/action"), true);
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.timeout = 8000;
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      try {
        var r = JSON.parse(xhr.responseText || "{}");
        toast(r.ok ? (r.result || "выход переключён") : (r.error || "ошибка"));
        if (r.audio) syncAudioUI(r.audio);
        setTimeout(refreshStatus, 350);
      } catch (e) { toast("ошибка"); }
    };
    xhr.send(JSON.stringify({ name: "audio_scene", value: scene }));
  }

  function nearestPreset(v) {
    var presets = [15, 30, 50, 75, 100];
    var best = -1, bestD = 999;
    for (var i = 0; i < presets.length; i++) {
      var d = Math.abs(presets[i] - v);
      if (d < bestD) { bestD = d; best = presets[i]; }
    }
    return bestD <= 2 ? best : -1;
  }

  function syncVolumeUI(v, mutedFlag) {
    v = Math.max(0, Math.min(100, v | 0));
    lastVolume = v;
    if (typeof mutedFlag === "boolean") isMuted = mutedFlag;
    else if (v === 0) isMuted = true;

    var muteOn = isMuted || v === 0;
    renderDialVisual(v, muteOn);

    var presets = document.querySelectorAll(".vol-preset");
    var hit = muteOn ? -1 : nearestPreset(v);
    for (var i = 0; i < presets.length; i++) {
      var btn = presets[i];
      var isMuteBtn = btn.getAttribute("data-action") === "mute";
      if (isMuteBtn) {
        btn.className = muteOn ? "tkey active vol-preset" : "tkey coral vol-preset";
      } else {
        var pv = parseInt(btn.getAttribute("data-vol"), 10);
        btn.className = (!muteOn && pv === hit) ? "tkey tint vol-preset" : "tkey vol-preset";
      }
    }
  }

  function sendVolume(v) {
    if (mode !== "deck") { toast("ПК выключен"); return; }
    isMuted = (v === 0);
    syncVolumeUI(v, isMuted);
    var xhr = new XMLHttpRequest();
    xhr.open("POST", hubPath("/api/action"), true);
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.timeout = 8000;
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      try {
        var r = JSON.parse(xhr.responseText || "{}");
        if (typeof r.volume === "number") syncVolumeUI(r.volume, r.muted);
        if (typeof r.muted === "boolean") isMuted = r.muted;
      } catch (e) {}
    };
    xhr.send(JSON.stringify({ name: "vol_set", value: v }));
  }

  function doMacro(name) {
    if (mode !== "deck" || !GC || !GC.canUseHubApi()) { toast("ПК выключен"); return; }
    var xhr = new XMLHttpRequest();
    xhr.open("POST", hubPath("/api/action"), true);
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.timeout = 8000;
    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4) return;
      try {
        var r = JSON.parse(xhr.responseText || "{}");
        toast(r.ok ? (r.result || "выполнено") : (r.error || "ошибка"));
      } catch (e) { toast("ошибка"); }
    };
    xhr.send(JSON.stringify({ name: "macro", value: name }));
  }

  /* ── Event Bindings ──────────────────────────────────────────── */
  var presetBtns = document.querySelectorAll(".vol-preset");
  for (var pi = 0; pi < presetBtns.length; pi++) {
    (function (btn) {
      btn.onclick = function () {
        if (btn.getAttribute("data-action") === "mute") {
          doAction("mute");
          return;
        }
        sendVolume(parseInt(btn.getAttribute("data-vol"), 10));
      };
    })(presetBtns[pi]);
  }

  var sceneHpEl = document.getElementById("sceneHp");
  if (sceneHpEl) sceneHpEl.onclick = function () { sendAudioScene("headphones"); };
  var sceneSpEl = document.getElementById("sceneSp");
  if (sceneSpEl) sceneSpEl.onclick = function () { sendAudioScene("bluetooth"); };

  var actionBtns = document.querySelectorAll("button.pad, #mediaControlsDeck button.media-btn");
  for (var ai = 0; ai < actionBtns.length; ai++) {
    (function (btn) {
      btn.onclick = function () {
        var m = btn.getAttribute("data-macro");
        if (m) { doMacro(m); return; }
        doAction(btn.getAttribute("data-action"));
      };
    })(actionBtns[ai]);
  }

  /* Alarm controls */
  var alarmToggleEl = document.getElementById("alarmToggle");
  if (alarmToggleEl) {
    alarmToggleEl.onclick = function () {
      if (!GC) return;
      var a = GC.getAlarm();
      var inp = document.getElementById("alarmTime");
      var parts = ((inp && inp.value) || "07:00").split(":");
      a.hh = parseInt(parts[0], 10) || 0;
      a.mm = parseInt(parts[1], 10) || 0;
      a.enabled = !a.enabled;
      GC.setAlarm(a);
      if (a.enabled) {
        unlockAlarmAudio();
        armAlarmForToday();
        toast("будильник включён");
      } else {
        stopAlarmTone();
        toast("будильник выключен");
      }
      syncAlarmUI();
    };
  }

  var alarmStopEl = document.getElementById("alarmStop");
  if (alarmStopEl) {
    alarmStopEl.onclick = function () {
      stopAlarmTone();
      toast("сигнал остановлен");
    };
  }

  var alarmTimeEl = document.getElementById("alarmTime");
  if (alarmTimeEl) {
    alarmTimeEl.onchange = function () {
      if (!GC) return;
      var a = GC.getAlarm();
      var parts = (alarmTimeEl.value || "07:00").split(":");
      a.hh = parseInt(parts[0], 10) || 0;
      a.mm = parseInt(parts[1], 10) || 0;
      GC.setAlarm(a);
      if (a.enabled) armAlarmForToday();
      syncAlarmUI();
    };
  }

  /* Radio & Quick TV controls */
  function bindRadioBtn(id, fn) {
    var el = document.getElementById(id);
    if (!el) return;
    el.onclick = function () {
      unlockRadioAudio();
      fn();
    };
  }
  bindRadioBtn("radioPlayBtn", toggleRadio);
  bindRadioBtn("radioPrevBtn", function () { stepRadio(-1); });
  bindRadioBtn("radioNextBtn", function () { stepRadio(1); });

  var btnR = document.getElementById("soloFaceRadioBtn");
  var btnTv = document.getElementById("soloFaceTvBtn");
  if (btnR) btnR.onclick = function () { setSoloFaceMode("radio"); };
  if (btnTv) btnTv.onclick = function () { setSoloFaceMode("tv"); };

  var tvStopBtn = document.getElementById("tvStopBtn");
  if (tvStopBtn) tvStopBtn.onclick = function () { stopMusicTv(); };

  var quickTvWrap = document.getElementById("soloQuickTv");
  if (quickTvWrap) {
    var qBtns = quickTvWrap.getElementsByTagName("button");
    for (var qi = 0; qi < qBtns.length; qi++) {
      (function (qb) {
        qb.onclick = function () {
          var mId = qb.getAttribute("data-tv-music");
          var csG = qb.getAttribute("data-tv-cs");
          setSoloFaceMode("tv");
          if (csG) {
            loadCsLiveRow(csG);
          } else if (mId && GC) {
            tvSource = "music";
            GC.setMusicTvId(mId);
            syncMusicTvChips();
            playMusicTv();
          }
        };
      })(qBtns[qi]);
    }
  }

  /* Power Today / Tomorrow tabs + card tap */
  var pwTabToday = document.getElementById("pwTabToday");
  var pwTabTomorrow = document.getElementById("pwTabTomorrow");
  if (pwTabToday) {
    pwTabToday.onclick = function (e) {
      if (e && e.stopPropagation) e.stopPropagation();
      powerDayTab = "today";
      renderPower(lastPower);
    };
  }
  if (pwTabTomorrow) {
    pwTabTomorrow.onclick = function (e) {
      if (e && e.stopPropagation) e.stopPropagation();
      powerDayTab = "tomorrow";
      renderPower(lastPower);
    };
  }
  var pwCard = document.getElementById("lvPower");
  if (pwCard) {
    pwCard.onclick = function () {
      unlockAlarmAudio();
      if (powerWarnActive) {
        dismissPowerWarn(false);
        return;
      }
      powerDayTab = (powerDayTab === "today") ? "tomorrow" : "today";
      renderPower(lastPower);
    };
  }

  window.addEventListener("resize", function () {
    positionFreqNeedle();
  }, false);

  /* ── Boot Sequence ───────────────────────────────────────────── */
  hideChrome();
  syncHubOpenLink();
  syncVolumeUI(50, false);
  initRadioUI();
  initMusicTvUI();
  syncBodyClass();
  syncSoloFaceUI();
  syncAlarmUI();
  armAlarmForToday();
  tickClock();
  setInterval(tickClock, 1000);

  refreshLivingClient();
  setInterval(refreshLivingClient, 30000);
  setTimeout(refreshLivingClient, 3000);
  refreshPowerClient();
  setInterval(refreshPowerClient, 45000);
  setTimeout(refreshPowerClient, 2500);

  if (!hubHeld) {
    heartbeat();
    refreshStatus();
    startEventLoop();
  } else {
    setMode("solo", { auto: true });
    setMeta("<b>SOLO · автономно</b><br>ПК был выключен · включится автоматически");
  }
  setInterval(heartbeat, 8000);
  setInterval(function () {
    if (!eventLoopArmed && mode === "deck" && !hubIsQuiet()) {
      refreshStatus();
      startEventLoop();
    }
  }, 20000);
})();
