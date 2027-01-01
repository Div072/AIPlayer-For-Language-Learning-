(() => {
  const $ = (id) => document.getElementById(id);

  const state = {
    view: "login",
    breadcrumbs: [],
    itemId: null,
    mediaSourceId: null,
    deCues: [],
    enCues: [],
    deStarts: [],
    enStarts: [],
    vocabMap: {},
    genderHighlight: false,
    autoResume: false,
    blurEnabled: true,
    enRevealedTemp: false,
    autoPause: false,
    lineLoop: false,
    loopCueIdx: null,
    lastAutoPausedIdx: null,
    activeDeIdx: null,
    activeEnIdx: null,
    subOffsetMs: 0,
    phraseMode: false,
    phraseAnchorIdx: null,
    selectedIndices: new Set(),
    wasPlayingBeforeLookup: false,
    currentLookupCtx: null,
    currentLookupResult: null,
    hls: null,
    lastProgressPush: 0,
    isSeekingBar: false,
    hudTimer: null,
  };

  function toast(msg, ms = 2400) {
    const el = $("statusToast");
    el.textContent = msg || "";
    if (ms > 0 && msg) {
      clearTimeout(toast._t);
      toast._t = setTimeout(() => { if (el.textContent === msg) el.textContent = ""; }, ms);
    }
  }

  function fmtTime(sec) {
    const t = Math.max(0, Math.floor(sec || 0));
    const h = Math.floor(t / 3600);
    const m = Math.floor((t % 3600) / 60);
    const s = t % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  }

  function showView(name) {
    state.view = name;
    $("loginView").classList.toggle("hidden", name !== "login");
    $("browserView").classList.toggle("hidden", name !== "browser");
    $("playerView").classList.toggle("hidden", name !== "player");
    $("btnBack").classList.toggle("hidden", name === "login" || (name === "browser" && state.breadcrumbs.length <= 1));
    $("btnVocabTop").classList.toggle("hidden", name === "login");
  }

  // Fullscreen & Touch HUD helpers
  function isFullscreen() {
    return !!(document.fullscreenElement || document.webkitFullscreenElement);
  }

  function anySheetOpen() {
    return (
      !$("lookupBackdrop").classList.contains("hidden") ||
      !$("transcriptBackdrop").classList.contains("hidden") ||
      !$("vocabBackdrop").classList.contains("hidden")
    );
  }

  function setHudVisible(visible) {
    const hud = $("hudOverlay");
    const stage = $("playerStage");
    hud.classList.toggle("hud-hidden", !visible);
    stage.classList.toggle("hud-visible", visible);
  }

  function resetHudTimer() {
    clearTimeout(state.hudTimer);
    setHudVisible(true);
    const v = $("videoEl");
    if (!v.paused && !anySheetOpen() && !$("playerStage").classList.contains("tools-open")) {
      state.hudTimer = setTimeout(() => {
        if (!v.paused && !anySheetOpen() && !$("playerStage").classList.contains("tools-open")) {
          setHudVisible(false);
        }
      }, 3000);
    }
  }

  async function toggleFullscreen() {
    const stage = $("playerStage");
    try {
      if (isFullscreen()) {
        if (document.exitFullscreen) await document.exitFullscreen();
        else if (document.webkitExitFullscreen) document.webkitExitFullscreen();
        if (screen.orientation && screen.orientation.unlock) screen.orientation.unlock();
      } else {
        if (stage.requestFullscreen) await stage.requestFullscreen();
        else if (stage.webkitRequestFullscreen) stage.webkitRequestFullscreen();
        if (screen.orientation && screen.orientation.lock) {
          screen.orientation.lock("landscape").catch(() => {});
        }
      }
    } catch (_) {}
  }

  function onFullscreenChange() {
    const fs = isFullscreen();
    $("btnFullscreen").textContent = fs ? "⤢" : "⛶";
    $("btnFullscreen").title = fs ? "Exit Fullscreen" : "Fullscreen";
    if (!fs) {
      $("playerStage").classList.remove("tools-open");
      $("btnHudTools").classList.remove("active");
    }
    resetHudTimer();
  }

  // Binary search cue lookup
  function findCueIdx(cues, starts, t) {
    if (!cues.length) return null;
    let lo = 0, hi = starts.length - 1, pos = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (starts[mid] <= t) { pos = mid; lo = mid + 1; } else { hi = mid - 1; }
    }
    while (pos >= 0) {
      const c = cues[pos];
      if (c.start_time <= t && t <= c.end_time) return pos;
      if (t - c.start_time > 60) break;
      pos--;
    }
    return null;
  }

  function effTime() {
    return $("videoEl").currentTime - state.subOffsetMs / 1000;
  }

  function renderSubtitles() {
    const pill = $("subPill");
    const deEl = $("deLine");
    const enEl = $("enLine");
    const deCue = state.activeDeIdx !== null ? state.deCues[state.activeDeIdx] : null;
    const enCue = state.activeEnIdx !== null ? state.enCues[state.activeEnIdx] : null;

    deEl.innerHTML = "";
    if (deCue) {
      let wordIdx = 0;
      const tokens = deCue.tokens || [];
      tokens.forEach((tok) => {
        if (tok.is_word) {
          const span = document.createElement("span");
          span.className = "word-tok";
          span.textContent = tok.text;
          const v = state.vocabMap[tok.clean_word.toLowerCase()];
          if (v) {
            if (v.status === "new") span.classList.add("status-new");
            if (v.status === "learning") span.classList.add("status-learning");
            if (state.genderHighlight && v.gender) span.classList.add(`gender-${v.gender}`);
          }
          if (state.selectedIndices.has(wordIdx)) span.classList.add("selected");
          const idx = wordIdx;
          span.addEventListener("click", (ev) => {
            ev.stopPropagation();
            onWordTap(idx, deCue, enCue);
          });
          deEl.appendChild(span);
          wordIdx++;
        } else {
          deEl.appendChild(document.createTextNode(tok.text));
        }
      });
    }

    const hasEn = !!(enCue && enCue.text);
    if (hasEn) {
      enEl.textContent = enCue.text;
      enEl.classList.remove("hidden");
      enEl.classList.toggle("blurred", state.blurEnabled && !state.enRevealedTemp);
    } else {
      enEl.classList.add("hidden");
    }

    pill.classList.toggle("hidden", !deCue && !hasEn);
  }

  function onWordTap(wordIdx, deCue, enCue) {
    const words = (deCue.tokens || []).filter((t) => t.is_word);
    if (state.phraseMode) {
      if (state.phraseAnchorIdx === null) {
        state.phraseAnchorIdx = wordIdx;
        state.selectedIndices = new Set([wordIdx]);
        $("videoEl").pause();
        renderSubtitles();
        toast(`Phrase start: "${words[wordIdx].clean_word}" — tap end word`, 4000);
        return;
      }
      const lo = Math.min(state.phraseAnchorIdx, wordIdx);
      const hi = Math.max(state.phraseAnchorIdx, wordIdx);
      state.selectedIndices = new Set();
      for (let i = lo; i <= hi; i++) state.selectedIndices.add(i);
      const phrase = words.slice(lo, hi + 1).map((w) => w.clean_word).join(" ");
      state.phraseAnchorIdx = null;
      renderSubtitles();
      openLookup(phrase, deCue.text, enCue ? enCue.text : "");
      return;
    }

    state.selectedIndices = new Set([wordIdx]);
    renderSubtitles();
    openLookup(words[wordIdx].clean_word, deCue.text, enCue ? enCue.text : "");
  }

  function updateSeekUI() {
    const v = $("videoEl");
    const dur = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : 0;
    const cur = v.currentTime || 0;
    $("timeTotal").textContent = fmtTime(dur);
    if (!state.isSeekingBar) {
      $("timeCurrent").textContent = fmtTime(cur);
      $("seekBar").value = dur > 0 ? Math.round((cur / dur) * 1000) : 0;
    }
  }

  function syncTick() {
    if (state.view !== "player") return;
    updateSeekUI();
    const v = $("videoEl");
    const t = effTime();
    const prevIdx = state.activeDeIdx;
    const newDeIdx = findCueIdx(state.deCues, state.deStarts, t);
    const newEnIdx = findCueIdx(state.enCues, state.enStarts, t);

    if (!v.paused && state.deCues.length) {
      if (state.lineLoop && state.loopCueIdx !== null) {
        const lc = state.deCues[state.loopCueIdx];
        if (lc && t >= lc.end_time - 0.05) {
          v.currentTime = Math.max(0, lc.start_time + state.subOffsetMs / 1000);
          return;
        }
      } else if (state.autoPause) {
        if (prevIdx !== null && prevIdx !== newDeIdx && prevIdx !== state.lastAutoPausedIdx) {
          const pc = state.deCues[prevIdx];
          if (pc && t >= pc.end_time - 0.05) {
            state.lastAutoPausedIdx = prevIdx;
            v.pause();
            return;
          }
        }
        if (newDeIdx !== null && newDeIdx !== state.lastAutoPausedIdx) {
          const nc = state.deCues[newDeIdx];
          if (nc && t >= nc.end_time - 0.05) {
            state.lastAutoPausedIdx = newDeIdx;
            state.activeDeIdx = newDeIdx;
            state.activeEnIdx = newEnIdx;
            renderSubtitles();
            v.pause();
            return;
          }
        }
      }
    }

    if (newDeIdx !== prevIdx || newEnIdx !== state.activeEnIdx) {
      if (newDeIdx !== prevIdx) {
        state.selectedIndices.clear();
        state.phraseAnchorIdx = null;
        state.enRevealedTemp = false;
        if (newDeIdx !== null) state.lastAutoPausedIdx = null;
      }
      state.activeDeIdx = newDeIdx;
      state.activeEnIdx = newEnIdx;
      renderSubtitles();
    }

    // Periodic progress sync to Jellyfin every 10s
    const now = Date.now();
    if (state.itemId && now - state.lastProgressPush > 10000 && !v.paused) {
      state.lastProgressPush = now;
      api(`/api/jellyfin/item/${state.itemId}/progress`, {
        method: "POST",
        body: JSON.stringify({ position_seconds: v.currentTime, is_paused: false }),
      }).catch(() => {});
    }
  }

  function jumpCue(delta) {
    if (!state.deCues.length) return;
    const t = effTime();
    const cur = findCueIdx(state.deCues, state.deStarts, t);
    let targetIdx = 0;
    if (delta < 0) {
      if (cur !== null) targetIdx = Math.max(0, cur - 1);
      else targetIdx = Math.max(0, state.deStarts.findIndex((s) => s > t) - 1);
    } else if (delta === 0) {
      if (cur !== null) targetIdx = cur;
      else {
        const next = state.deStarts.findIndex((s) => s > t);
        targetIdx = next > 0 ? next - 1 : 0;
      }
    } else {
      if (cur !== null) targetIdx = Math.min(state.deCues.length - 1, cur + 1);
      else {
        const next = state.deStarts.findIndex((s) => s > t);
        targetIdx = next >= 0 ? next : state.deCues.length - 1;
      }
    }
    const cue = state.deCues[targetIdx];
    state.lastAutoPausedIdx = null;
    if (state.lineLoop) state.loopCueIdx = targetIdx;
    $("videoEl").currentTime = Math.max(0, cue.start_time + state.subOffsetMs / 1000);
    state.activeDeIdx = targetIdx;
    state.activeEnIdx = findCueIdx(state.enCues, state.enStarts, cue.start_time + 0.05);
    renderSubtitles();
    resetHudTimer();
  }

  // Lookup sheet
  async function openLookup(word, germanSentence, englishSentence, forceRefresh = false) {
    const v = $("videoEl");
    if (!forceRefresh && $("lookupBackdrop").classList.contains("hidden")) {
      state.wasPlayingBeforeLookup = !v.paused;
    }
    v.pause();
    state.currentLookupCtx = { word, germanSentence, englishSentence };
    state.currentLookupResult = null;

    $("lookupLemma").textContent = word;
    $("lookupLemma").style.color = "var(--text)";
    $("lookupBadges").innerHTML = "";
    $("lookupBody").innerHTML = `<div class="note">Looking up in context...</div>`;
    $("lookupStatusBtns").classList.add("hidden");
    $("btnAnkiExport").classList.add("hidden");
    $("btnLookupRefresh").classList.add("hidden");
    $("lookupBackdrop").classList.remove("hidden");
    setHudVisible(true);

    try {
      const data = await api("/api/lookup", {
        method: "POST",
        body: JSON.stringify({
          word,
          german_sentence: germanSentence,
          english_sentence: englishSentence,
          force_refresh: forceRefresh,
        }),
      });
      state.currentLookupResult = data;
      renderLookupResult(data);
    } catch (err) {
      $("lookupBody").innerHTML = `<div class="error-msg">${err.message}</div>`;
      $("btnLookupRefresh").classList.remove("hidden");
    }
  }

  function renderLookupResult(d) {
    const colors = { masculine: "var(--blue)", feminine: "var(--red)", neuter: "var(--green)" };
    $("lookupLemma").textContent = d.lemma || d.word;
    $("lookupLemma").style.color = colors[d.gender] || "var(--text)";

    const badges = [];
    if (d.part_of_speech) {
      let label = d.part_of_speech;
      if (d.gender) label += ` · ${d.gender}`;
      if (d.verb_type) label += ` · ${d.verb_type}`;
      badges.push(`<span class="badge">${label}</span>`);
    }
    if (d.from_cache) badges.push(`<span class="badge cache">Cached</span>`);
    $("lookupBadges").innerHTML = badges.join("");

    let html = `<div class="meaning">${d.contextual_meaning || ""}</div>`;
    if (d.plural) html += `<div class="plural">Plural: ${d.plural}</div>`;
    if (d.irregular_forms) html += `<div class="forms">Forms: ${d.irregular_forms}</div>`;
    if (d.compound_breakdown) html += `<div class="plural">Breakdown: ${d.compound_breakdown}</div>`;
    if (d.grammar_note) html += `<div class="note">${d.grammar_note}</div>`;
    $("lookupBody").innerHTML = html;

    $("btnLookupRefresh").classList.remove("hidden");
    $("lookupStatusBtns").classList.remove("hidden");
    $("btnAnkiExport").classList.remove("hidden");
    $("btnAnkiExport").disabled = false;
    $("btnAnkiExport").textContent = "Export to Anki";

    document.querySelectorAll("#lookupStatusBtns button").forEach((btn) => {
      const st = btn.dataset.status;
      btn.className = d.vocab_status === st ? `active-${st}` : "";
    });
  }

  function closeLookup() {
    $("lookupBackdrop").classList.add("hidden");
    state.selectedIndices.clear();
    state.phraseAnchorIdx = null;
    renderSubtitles();
    if (state.autoResume && state.wasPlayingBeforeLookup) {
      $("videoEl").play().catch(() => {});
    }
    state.wasPlayingBeforeLookup = false;
    resetHudTimer();
  }

  // Library browsing
  async function loadLibraries() {
    const data = await api("/api/jellyfin/libraries");
    state.breadcrumbs = [{ id: null, name: "Libraries" }];
    renderBrowser(data.items.map((i) => ({ ...i, type: "Library" })));
  }

  async function openFolder(id, name) {
    const data = await api(`/api/jellyfin/items?parent_id=${encodeURIComponent(id)}`);
    state.breadcrumbs.push({ id, name });
    renderBrowser(data.items);
  }

  function renderBrowser(items) {
    showView("browser");
    $("topTitle").textContent = state.breadcrumbs[state.breadcrumbs.length - 1].name;

    const bc = $("breadcrumbs");
    bc.innerHTML = "";
    state.breadcrumbs.forEach((crumb, idx) => {
      const btn = document.createElement("button");
      btn.className = "chip" + (idx === state.breadcrumbs.length - 1 ? " active" : "");
      btn.textContent = crumb.name;
      btn.onclick = () => {
        if (idx === state.breadcrumbs.length - 1) return;
        state.breadcrumbs = state.breadcrumbs.slice(0, idx + 1);
        if (crumb.id === null) loadLibraries();
        else api(`/api/jellyfin/items?parent_id=${encodeURIComponent(crumb.id)}`).then((d) => renderBrowser(d.items));
      };
      bc.appendChild(btn);
    });

    const grid = $("itemGrid");
    grid.innerHTML = "";
    items.forEach((item) => {
      const card = document.createElement("div");
      card.className = "card";
      const thumb = item.has_image
        ? `<img class="card-thumb" loading="lazy" src="/api/jellyfin/image/${item.id}" alt="" />`
        : `<div class="card-thumb">${item.type}</div>`;
      const pct = item.duration_seconds > 0 ? Math.min(100, (item.resume_seconds / item.duration_seconds) * 100) : 0;
      const prefix = item.index_number ? `${item.index_number}. ` : "";
      const sub = item.played ? "Watched" : item.resume_seconds > 5 ? `Resume ${fmtTime(item.resume_seconds)}` : item.type;
      card.innerHTML = `
        ${thumb}
        ${pct > 0 ? `<div class="progress-bar"><div class="progress-fill" style="width:${pct}%"></div></div>` : ""}
        <div class="card-body">
          <div class="card-title">${prefix}${item.name}</div>
          <div class="card-sub">${sub}</div>
        </div>`;
      card.onclick = () => {
        if (item.type === "Episode" || item.type === "Movie" || item.type === "Video") {
          openVideo(item.id);
        } else {
          openFolder(item.id, item.name);
        }
      };
      grid.appendChild(card);
    });
  }

  async function openVideo(itemId, audioStreamIndex = null) {
    toast("Loading episode & subtitles...", 0);
    const qs = audioStreamIndex !== null ? `?audio_stream_index=${audioStreamIndex}` : "";
    const data = await api(`/api/jellyfin/item/${itemId}/playback${qs}`);
    state.itemId = itemId;
    state.mediaSourceId = data.media_source_id;
    state.deCues = data.german_cues || [];
    state.enCues = data.english_cues || [];
    state.deStarts = state.deCues.map((c) => c.start_time);
    state.enStarts = state.enCues.map((c) => c.start_time);
    state.vocabMap = data.vocab_map || {};
    state.genderHighlight = !!data.gender_highlight_enabled;
    state.autoResume = !!data.auto_resume_on_lookup_close;
    state.activeDeIdx = null;
    state.activeEnIdx = null;
    state.lastAutoPausedIdx = null;

    const fullTitle = data.series_name ? `${data.series_name} — ${data.name}` : data.name;
    $("topTitle").textContent = fullTitle;
    $("hudTitle").textContent = fullTitle;
    showView("player");

    // Audio tracks
    const audioRow = $("audioTrackRow");
    const audioSel = $("audioSelect");
    audioSel.innerHTML = "";
    if ((data.audio_streams || []).length > 1) {
      audioRow.style.display = "flex";
      data.audio_streams.forEach((a) => {
        const opt = document.createElement("option");
        opt.value = a.index;
        opt.textContent = `${(a.language || "").toUpperCase()} ${a.title}`.trim();
        if (audioStreamIndex !== null ? Number(audioStreamIndex) === a.index : a.is_default) opt.selected = true;
        audioSel.appendChild(opt);
      });
    } else {
      audioRow.style.display = "none";
    }

    const video = $("videoEl");
    if (state.hls) { state.hls.destroy(); state.hls = null; }

    const startAt = audioStreamIndex !== null ? video.currentTime : (data.resume_seconds || 0);
    if (window.Hls && window.Hls.isSupported()) {
      const hls = new window.Hls();
      hls.loadSource(data.hls_url);
      hls.attachMedia(video);
      hls.on(window.Hls.Events.MANIFEST_PARSED, () => {
        if (startAt > 1) video.currentTime = startAt;
        video.play().catch(() => {});
      });
      state.hls = hls;
    } else {
      video.src = data.hls_url;
      video.onloadedmetadata = () => {
        if (startAt > 1) video.currentTime = startAt;
        video.play().catch(() => {});
      };
    }

    toast(`Loaded ${state.deCues.length} DE / ${state.enCues.length} EN cues`);
    renderSubtitles();
    resetHudTimer();
  }

  // Transcript & Vocab drawers
  function renderTranscript() {
    const q = $("transcriptSearch").value.trim().toLowerCase();
    const list = $("transcriptList");
    list.innerHTML = "";
    state.deCues.forEach((c) => {
      const line = c.text.replace(/\s+/g, " ");
      if (q && !line.toLowerCase().includes(q)) return;
      const div = document.createElement("div");
      div.className = "list-item clickable" + (c.index === state.activeDeIdx ? " active" : "");
      div.innerHTML = `<div><span class="list-time">[${fmtTime(c.start_time)}]</span>${line}</div>`;
      div.onclick = () => {
        $("videoEl").currentTime = Math.max(0, c.start_time + state.subOffsetMs / 1000);
        $("transcriptBackdrop").classList.add("hidden");
        resetHudTimer();
      };
      list.appendChild(div);
    });
  }

  async function renderVocab() {
    const q = encodeURIComponent($("vocabSearch").value.trim());
    const st = encodeURIComponent($("vocabFilter").value);
    const data = await api(`/api/vocab?status=${st}&q=${q}`);
    state.vocabMap = data.vocab_map || state.vocabMap;
    const list = $("vocabList");
    list.innerHTML = "";
    data.items.forEach((entry) => {
      const div = document.createElement("div");
      div.className = "list-item";
      const color = entry.gender === "masculine" ? "var(--blue)" : entry.gender === "feminine" ? "var(--red)" : entry.gender === "neuter" ? "var(--green)" : "var(--text)";
      div.innerHTML = `
        <div style="min-width:0;">
          <div style="font-weight:600;color:${color};">${entry.lemma}</div>
          <div style="font-size:11px;color:var(--muted);">${entry.part_of_speech || ""} · seen ${entry.times_seen}×</div>
        </div>
        <div style="display:flex;gap:4px;align-items:center;">
          <select class="chip" style="width:92px;">
            <option value="new" ${entry.status === "new" ? "selected" : ""}>New</option>
            <option value="learning" ${entry.status === "learning" ? "selected" : ""}>Learning</option>
            <option value="known" ${entry.status === "known" ? "selected" : ""}>Known</option>
          </select>
          <button class="icon-btn" style="color:var(--red);">×</button>
        </div>`;
      div.querySelector("select").onchange = async (e) => {
        const res = await api("/api/vocab", {
          method: "POST",
          body: JSON.stringify({ lemma: entry.lemma, status: e.target.value }),
        });
        state.vocabMap = res.vocab_map;
        renderSubtitles();
      };
      div.querySelector("button").onclick = async () => {
        const res = await api(`/api/vocab/${encodeURIComponent(entry.lemma)}`, { method: "DELETE" });
        state.vocabMap = res.vocab_map;
        renderSubtitles();
        renderVocab();
      };
      list.appendChild(div);
    });
  }

  function togglePlayPause() {
    const v = $("videoEl");
    if (v.paused) v.play().catch(() => {}); else v.pause();
  }

  // Event wiring
  $("btnLogin").onclick = async () => {
    $("loginError").textContent = "";
    try {
      await api("/api/jellyfin/login", {
        method: "POST",
        body: JSON.stringify({
          server_url: $("jfUrl").value.trim(),
          username: $("jfUser").value.trim(),
          password: $("jfPass").value,
        }),
      });
      await loadLibraries();
    } catch (err) {
      $("loginError").textContent = err.message;
    }
  };

  $("btnBack").onclick = () => {
    if (state.view === "player") {
      if (isFullscreen()) toggleFullscreen();
      const v = $("videoEl");
      if (state.itemId) {
        api(`/api/jellyfin/item/${state.itemId}/progress`, {
          method: "POST",
          body: JSON.stringify({ position_seconds: v.currentTime, stopped: true }),
        }).catch(() => {});
      }
      v.pause();
      if (state.hls) { state.hls.destroy(); state.hls = null; }
      const last = state.breadcrumbs[state.breadcrumbs.length - 1];
      if (last && last.id) {
        api(`/api/jellyfin/items?parent_id=${encodeURIComponent(last.id)}`).then((d) => renderBrowser(d.items));
      } else {
        loadLibraries();
      }
    } else if (state.breadcrumbs.length > 1) {
      state.breadcrumbs.pop();
      const last = state.breadcrumbs[state.breadcrumbs.length - 1];
      if (last.id === null) loadLibraries();
      else api(`/api/jellyfin/items?parent_id=${encodeURIComponent(last.id)}`).then((d) => renderBrowser(d.items));
    }
  };

  const videoEl = $("videoEl");
  videoEl.addEventListener("timeupdate", syncTick);
  videoEl.addEventListener("loadedmetadata", updateSeekUI);
  videoEl.addEventListener("play", () => {
    $("btnHudPlay").textContent = "⏸";
    $("btnPlayPause").textContent = "Pause";
    resetHudTimer();
  });
  videoEl.addEventListener("pause", () => {
    $("btnHudPlay").textContent = "▶";
    $("btnPlayPause").textContent = "Play";
    clearTimeout(state.hudTimer);
    setHudVisible(true);
    if (state.itemId) {
      api(`/api/jellyfin/item/${state.itemId}/progress`, {
        method: "POST",
        body: JSON.stringify({ position_seconds: videoEl.currentTime, is_paused: true }),
      }).catch(() => {});
    }
  });

  // Tap video to show/hide HUD (keeps fullscreen interactive!)
  videoEl.addEventListener("click", () => {
    if ($("hudOverlay").classList.contains("hud-hidden")) {
      resetHudTimer();
    } else if (!videoEl.paused) {
      clearTimeout(state.hudTimer);
      setHudVisible(false);
    } else {
      resetHudTimer();
    }
  });

  // Custom seek slider
  $("seekBar").addEventListener("input", (e) => {
    state.isSeekingBar = true;
    const dur = Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : 0;
    $("timeCurrent").textContent = fmtTime((Number(e.target.value) / 1000) * dur);
    resetHudTimer();
  });
  $("seekBar").addEventListener("change", (e) => {
    const dur = Number.isFinite(videoEl.duration) && videoEl.duration > 0 ? videoEl.duration : 0;
    if (dur > 0) videoEl.currentTime = (Number(e.target.value) / 1000) * dur;
    state.isSeekingBar = false;
    resetHudTimer();
  });

  // Fullscreen & HUD actions
  $("btnFullscreen").onclick = (e) => { e.stopPropagation(); toggleFullscreen(); };
  document.addEventListener("fullscreenchange", onFullscreenChange);
  document.addEventListener("webkitfullscreenchange", onFullscreenChange);

  $("btnHudPlay").onclick = (e) => { e.stopPropagation(); togglePlayPause(); resetHudTimer(); };
  $("btnHudPrev").onclick = (e) => { e.stopPropagation(); jumpCue(-1); };
  $("btnHudRepeat").onclick = (e) => { e.stopPropagation(); jumpCue(0); };
  $("btnHudNext").onclick = (e) => { e.stopPropagation(); jumpCue(1); };
  $("btnHudTools").onclick = (e) => {
    e.stopPropagation();
    const open = $("playerStage").classList.toggle("tools-open");
    $("btnHudTools").classList.toggle("active", open);
    resetHudTimer();
  };
  $("btnHudTranscript").onclick = (e) => {
    e.stopPropagation();
    renderTranscript();
    $("transcriptBackdrop").classList.remove("hidden");
    clearTimeout(state.hudTimer);
  };
  $("btnHudVocab").onclick = (e) => {
    e.stopPropagation();
    renderVocab();
    $("vocabBackdrop").classList.remove("hidden");
    clearTimeout(state.hudTimer);
  };

  $("enLine").onclick = (e) => {
    e.stopPropagation();
    state.enRevealedTemp = !state.enRevealedTemp;
    renderSubtitles();
  };

  $("btnPlayPause").onclick = togglePlayPause;
  $("btnPrevCue").onclick = () => jumpCue(-1);
  $("btnRepeatCue").onclick = () => jumpCue(0);
  $("btnNextCue").onclick = () => jumpCue(1);

  $("btnPhrase").onclick = () => {
    state.phraseMode = !state.phraseMode;
    state.phraseAnchorIdx = null;
    state.selectedIndices.clear();
    $("btnPhrase").classList.toggle("active", state.phraseMode);
    renderSubtitles();
    toast(state.phraseMode ? "Phrase mode ON: tap start & end words" : "Phrase mode OFF");
  };
  $("btnBlur").onclick = () => {
    state.blurEnabled = !state.blurEnabled;
    $("btnBlur").classList.toggle("active", state.blurEnabled);
    renderSubtitles();
  };
  $("btnAutoPause").onclick = () => {
    state.autoPause = !state.autoPause;
    state.lastAutoPausedIdx = null;
    $("btnAutoPause").classList.toggle("active", state.autoPause);
    toast(`Auto-Pause: ${state.autoPause ? "ON" : "OFF"}`);
  };
  $("btnLoop").onclick = () => {
    state.lineLoop = !state.lineLoop;
    state.loopCueIdx = state.lineLoop ? state.activeDeIdx : null;
    $("btnLoop").classList.toggle("active", state.lineLoop);
    toast(`Line Loop: ${state.lineLoop ? "ON" : "OFF"}`);
  };

  document.querySelectorAll(".speed-btn").forEach((btn) => {
    btn.onclick = () => {
      const spd = Number(btn.dataset.speed);
      videoEl.playbackRate = spd;
      document.querySelectorAll(".speed-btn").forEach((b) => b.classList.toggle("active", b === btn));
      toast(`Speed: ${spd}x`);
    };
  });

  $("btnOffsetMinus").onclick = () => {
    state.subOffsetMs -= 100;
    $("offsetBadge").textContent = `${state.subOffsetMs > 0 ? "+" : ""}${state.subOffsetMs}ms`;
  };
  $("btnOffsetPlus").onclick = () => {
    state.subOffsetMs += 100;
    $("offsetBadge").textContent = `${state.subOffsetMs > 0 ? "+" : ""}${state.subOffsetMs}ms`;
  };
  $("audioSelect").onchange = (e) => {
    if (state.itemId) openVideo(state.itemId, Number(e.target.value));
  };

  $("btnLookupClose").onclick = closeLookup;
  $("lookupBackdrop").onclick = (e) => { if (e.target === $("lookupBackdrop")) closeLookup(); };
  $("btnLookupRefresh").onclick = () => {
    if (!state.currentLookupCtx) return;
    const { word, germanSentence, englishSentence } = state.currentLookupCtx;
    openLookup(word, germanSentence, englishSentence, true);
  };

  document.querySelectorAll("#lookupStatusBtns button").forEach((btn) => {
    btn.onclick = async () => {
      const d = state.currentLookupResult;
      if (!d) return;
      const st = btn.dataset.status;
      const res = await api("/api/vocab", {
        method: "POST",
        body: JSON.stringify({
          lemma: d.lemma || d.word,
          status: st,
          part_of_speech: d.part_of_speech || null,
          gender: d.gender || null,
        }),
      });
      state.vocabMap = res.vocab_map;
      d.vocab_status = st;
      renderLookupResult(d);
      renderSubtitles();
      toast(`Saved "${d.lemma || d.word}" as ${st}`);
    };
  });

  $("btnAnkiExport").onclick = async () => {
    const d = state.currentLookupResult;
    const ctx = state.currentLookupCtx;
    if (!d || !ctx) return;
    const btn = $("btnAnkiExport");
    btn.disabled = true;
    btn.textContent = "Exporting...";
    const cue = state.activeDeIdx !== null ? state.deCues[state.activeDeIdx] : null;
    try {
      const res = await api("/api/anki/export", {
        method: "POST",
        body: JSON.stringify({
          result: d,
          german_sentence: ctx.germanSentence,
          english_sentence: ctx.englishSentence,
          item_id: state.itemId,
          media_source_id: state.mediaSourceId,
          cue_start: cue ? cue.start_time : null,
          cue_end: cue ? cue.end_time : null,
        }),
      });
      btn.textContent = `Exported to ${res.deck} ✓`;
      toast(`Exported to ${res.deck}`);
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "Export to Anki";
      toast(`Anki error: ${err.message}`, 4000);
    }
  };

  const triggerAnkiSync = async () => {
    const btns = [$("btnAnkiSyncTop"), $("btnAnkiSync")].filter(Boolean);
    btns.forEach((b) => {
      b.disabled = true;
      b.textContent = "Syncing...";
    });
    toast("Syncing Anki library...", 0);
    try {
      await api("/api/anki/sync", { method: "POST" });
      toast("Anki synced ✓");
    } catch (err) {
      toast(`Anki sync failed: ${err.message}`, 4000);
    } finally {
      btns.forEach((b) => {
        b.disabled = false;
        b.textContent = "Sync Anki";
      });
    }
  };
  $("btnAnkiSyncTop").onclick = triggerAnkiSync;
  $("btnAnkiSync").onclick = triggerAnkiSync;

  const openTranscript = () => { renderTranscript(); $("transcriptBackdrop").classList.remove("hidden"); clearTimeout(state.hudTimer); };
  $("btnTranscript").onclick = openTranscript;
  $("btnTranscriptClose").onclick = () => { $("transcriptBackdrop").classList.add("hidden"); resetHudTimer(); };
  $("transcriptBackdrop").onclick = (e) => { if (e.target === $("transcriptBackdrop")) { $("transcriptBackdrop").classList.add("hidden"); resetHudTimer(); } };
  $("transcriptSearch").oninput = renderTranscript;

  const openVocab = () => { renderVocab(); $("vocabBackdrop").classList.remove("hidden"); clearTimeout(state.hudTimer); };
  $("btnVocab").onclick = openVocab;
  $("btnVocabTop").onclick = openVocab;
  $("btnVocabClose").onclick = () => { $("vocabBackdrop").classList.add("hidden"); resetHudTimer(); };
  $("vocabBackdrop").onclick = (e) => { if (e.target === $("vocabBackdrop")) { $("vocabBackdrop").classList.add("hidden"); resetHudTimer(); } };
  $("vocabSearch").oninput = renderVocab;
  $("vocabFilter").onchange = renderVocab;

  $("btnSettingsTop").onclick = async () => {
    const s = await api("/api/settings");
    $("setProvider").value = s.llm_provider;
    $("setModel").value = s.llm_model;
    $("setApiKey").value = s.llm_api_key;
    $("setBaseUrl").value = s.llm_base_url;
    $("setAnkiDeck").value = s.anki_deck;
    $("setGenderColors").checked = !!s.gender_highlight_enabled;
    $("setAutoResume").checked = !!s.auto_resume_on_lookup_close;
    $("settingsBackdrop").classList.remove("hidden");
  };
  $("btnSettingsClose").onclick = () => $("settingsBackdrop").classList.add("hidden");
  $("settingsBackdrop").onclick = (e) => { if (e.target === $("settingsBackdrop")) $("settingsBackdrop").classList.add("hidden"); };
  $("btnSaveSettings").onclick = async () => {
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        llm_provider: $("setProvider").value,
        llm_model: $("setModel").value,
        llm_api_key: $("setApiKey").value,
        llm_base_url: $("setBaseUrl").value,
        anki_deck: $("setAnkiDeck").value,
        gender_highlight_enabled: $("setGenderColors").checked,
        auto_resume_on_lookup_close: $("setAutoResume").checked,
      }),
    });
    state.genderHighlight = $("setGenderColors").checked;
    state.autoResume = $("setAutoResume").checked;
    $("settingsBackdrop").classList.add("hidden");
    renderSubtitles();
    toast("Settings saved");
  };

  // Init
  api("/api/jellyfin/status").then((st) => {
    if (st.connected) loadLibraries().catch(() => showView("login"));
    else showView("login");
  }).catch(() => showView("login"));
})();
