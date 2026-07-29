let currentVods = [];
let currentJobId = null;
let pollTimer = null;

const $ = (id) => document.getElementById(id);

$("btnList").addEventListener("click", async () => {
  const channel = $("channel").value.trim();
  if (!channel) return;
  $("btnList").disabled = true;
  $("btnList").textContent = "buscando...";
  try {
    const res = await fetch(`/api/vods?channel=${encodeURIComponent(channel)}`);
    const data = await res.json();
    if (data.error) { alert(data.error); return; }
    currentVods = data.vods;
    renderVods();
    $("optionsPanel").style.display = currentVods.length ? "block" : "none";
  } finally {
    $("btnList").disabled = false;
    $("btnList").textContent = "listar vods";
  }
});

function renderVods() {
  const el = $("vodList");
  el.innerHTML = "";
  currentVods.forEach((v, i) => {
    const dur = v.duration ? `${Math.floor(v.duration / 60)}m` : "?";
    const div = document.createElement("div");
    div.className = "vod-item";
    div.innerHTML = `
      <input type="checkbox" value="${i}" class="vod-check">
      <span>${v.title}</span>
      <span class="dur">${dur}</span>
    `;
    el.appendChild(div);
  });
}

$("btnProcess").addEventListener("click", async () => {
  const indices = Array.from(document.querySelectorAll(".vod-check:checked")).map(c => c.value);
  if (!indices.length) { alert("elegi al menos un vod"); return; }

  const payload = {
    channel: $("channel").value.trim(),
    indices,
    clip_count: parseInt($("clipCount").value),
    min_len: parseFloat($("minLen").value),
    max_len: parseFloat($("maxLen").value),
    model: $("model").value,
    language: $("language").value,
  };

  const res = await fetch("/api/process", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (data.error) { alert(data.error); return; }

  currentJobId = data.job_id;
  $("jobPanel").style.display = "block";
  $("clipsPanel").style.display = "block";
  $("jobLog").textContent = "";
  $("clipGrid").innerHTML = "";
  startPolling();
});

function startPolling() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    const res = await fetch(`/api/status/${currentJobId}`);
    const job = await res.json();
    if (job.error) return;

    $("jobStatus").textContent = `estado: ${job.status}`;
    $("jobStatus").className = "job-status" + (job.status === "error" ? " error" : "");
    $("jobLog").textContent = job.log.join("\n");
    $("jobLog").scrollTop = $("jobLog").scrollHeight;

    renderClips(job.clips);

    if (job.status === "done" || job.status === "error") {
      clearInterval(pollTimer);
    }
  }, 1500);
}

function renderClips(clips) {
  const grid = $("clipGrid");
  const existing = new Set(Array.from(grid.children).map(c => c.dataset.key));
  clips.forEach((c) => {
    const key = `${c.vod_idx}-${c.index}`;
    if (existing.has(key)) return;
    const url = `/clip/${currentJobId}/${c.vod_idx}/clip_${String(c.index).padStart(2, "0")}.mp4`;
    const signals = (c.signals || []).filter(s => !s.startsWith("signals="));
    const signalBadge = signals.length > 0
      ? `<div class="signals">${signals.map(s => `<span class="signal-tag">${s}</span>`).join("")}</div>`
      : "";
    const card = document.createElement("div");
    card.className = "clip-card";
    card.dataset.key = key;
    card.innerHTML = `
      <video controls preload="none" src="${url}"></video>
      <div class="meta"><span>vod ${c.vod_idx} · clip ${c.index}</span><span>${c.start}s-${c.end}s · score ${c.score}</span></div>
      ${signalBadge}
      <div class="text">${c.text || ""}</div>
    `;
    grid.appendChild(card);
  });
}

let liveJobId = null;
let livePollTimer = null;

$("btnCheckLive").addEventListener("click", async () => {
  const channel = $("liveChannel").value.trim();
  if (!channel) return;
  $("btnCheckLive").disabled = true;
  $("btnCheckLive").textContent = "chequeando...";
  try {
    const res = await fetch(`/api/live/check?channel=${encodeURIComponent(channel)}`);
    const data = await res.json();
    $("liveStatus").style.display = "block";
    if (data.live) {
      $("liveStatus").textContent = `LIVE! ${data.viewer_count} viewers - ${data.title}`;
      $("liveStatus").className = "job-status live";
    } else {
      $("liveStatus").textContent = "offline";
      $("liveStatus").className = "job-status";
    }
  } finally {
    $("btnCheckLive").disabled = false;
    $("btnCheckLive").textContent = "check live";
  }
});

$("btnStartLive").addEventListener("click", async () => {
  const channel = $("liveChannel").value.trim();
  if (!channel) return;

  const payload = {
    channel,
    clip_count: parseInt($("liveClipCount").value),
    max_clips: parseInt($("liveMaxClips").value),
    min_len: parseFloat($("minLen").value),
    max_len: parseFloat($("maxLen").value),
    model: $("liveModel").value,
    language: $("language").value,
    poll_interval: 30,
    segment_duration: 120,
  };

  $("btnStartLive").disabled = true;
  $("btnStartLive").textContent = "iniciando...";

  try {
    const res = await fetch("/api/live/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (data.error) { alert(data.error); $("btnStartLive").disabled = false; return; }

    liveJobId = data.job_id;
    $("btnStartLive").style.display = "none";
    $("btnStopLive").style.display = "inline-block";
    $("liveStatus").style.display = "block";
    $("liveStatus").textContent = "monitoreando...";
    $("liveStatus").className = "job-status live";
    startLivePolling(data.channel);
  } finally {
    $("btnStartLive").disabled = false;
    $("btnStartLive").textContent = "iniciar captura";
  }
});

$("btnStopLive").addEventListener("click", async () => {
  const channel = $("liveChannel").value.trim();
  if (!channel) return;
  await fetch("/api/live/stop", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ channel }),
  });
  $("btnStartLive").style.display = "inline-block";
  $("btnStopLive").style.display = "none";
  if (livePollTimer) clearInterval(livePollTimer);
});

function startLivePolling(channel) {
  if (livePollTimer) clearInterval(livePollTimer);
  livePollTimer = setInterval(async () => {
    if (liveJobId) {
      const res = await fetch(`/api/status/${liveJobId}`);
      const job = await res.json();
      if (!job.error && job.clips) {
        renderLiveClips(job.clips);
      }
    }
  }, 3000);
}

function renderLiveClips(clips) {
  const grid = $("liveClips");
  const existing = new Set(Array.from(grid.children).map(c => c.dataset.key));
  clips.forEach((c) => {
    const key = `${c.segment}-${c.index}`;
    if (existing.has(key)) return;
    const signals = (c.signals || []).filter(s => !s.startsWith("signals="));
    const signalBadge = signals.length > 0
      ? `<div class="signals">${signals.map(s => `<span class="signal-tag">${s}</span>`).join("")}</div>`
      : "";
    const card = document.createElement("div");
    card.className = "clip-card";
    card.dataset.key = key;
    card.innerHTML = `
      <video controls preload="none" src="/clip/${liveJobId}/live/${c.name || 'clip_' + String(c.index).padStart(2,'0') + '.mp4'}"></video>
      <div class="meta"><span>seg ${c.segment} · clip ${c.index}</span><span>${c.start}s-${c.end}s · score ${c.score}</span></div>
      ${signalBadge}
      <div class="text">${c.text || ""}</div>
    `;
    grid.appendChild(card);
  });
}
