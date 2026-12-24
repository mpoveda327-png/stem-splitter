(() => {
  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");
  const dropzoneTitle = document.getElementById("dropzone-title");
  const stemButtons = [...document.querySelectorAll(".stems-options .option")];
  const qualityToggle = document.getElementById("quality-toggle");
  const cleanVocalsToggle = document.getElementById("clean-vocals-toggle");
  const submitBtn = document.getElementById("submit-btn");
  const statusPanel = document.getElementById("status-panel");
  const statusMessage = document.getElementById("status-message");
  const progressFill = document.getElementById("progress-fill");
  const results = document.getElementById("results");
  const stemList = document.getElementById("stem-list");
  const downloadZipBtn = document.getElementById("download-zip-btn");
  const deviceLabel = document.getElementById("device-label");
  const mixerTracks = document.getElementById("mixer-tracks");
  const previewBtn = document.getElementById("preview-btn");
  const downloadMixBtn = document.getElementById("download-mix-btn");

  const MAX_BYTES = 100 * 1024 * 1024;
  const ALLOWED_EXT = [".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac"];

  let selectedFile = null;
  let stems = 4;
  let highQuality = false;
  let cleanVocals = false;
  let pollTimer = null;

  // --- Volume mixer / live preview state ---
  let audioCtx = null;
  const bufferCache = {}; // jobId -> { stemName -> AudioBuffer }
  let gainNodes = {}; // stemName -> GainNode, only while playing
  let sourceNodes = [];
  let isPlaying = false;
  let currentJobId = null;
  let currentStemNames = [];
  let mixVolumes = {}; // stemName -> 0..2

  fetch("/api/system")
    .then((r) => r.json())
    .then((data) => {
      deviceLabel.textContent = data.device === "cuda" || data.device === "mps" ? "Usando GPU" : "Usando CPU";
    })
    .catch(() => {});

  function hasValidExtension(name) {
    const lower = name.toLowerCase();
    return ALLOWED_EXT.some((ext) => lower.endsWith(ext));
  }

  function pickFile(file) {
    if (!file) return;
    if (!hasValidExtension(file.name)) {
      alert("Formato no soportado. Usa MP3, WAV, FLAC, M4A, OGG o AAC.");
      return;
    }
    if (file.size > MAX_BYTES) {
      alert("El archivo supera el límite de 100 MB.");
      return;
    }
    selectedFile = file;
    dropzoneTitle.textContent = file.name;
    submitBtn.disabled = false;
  }

  dropzone.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => pickFile(fileInput.files[0]));

  ["dragenter", "dragover"].forEach((evt) =>
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      dropzone.classList.add("dragover");
    })
  );
  ["dragleave", "drop"].forEach((evt) =>
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      dropzone.classList.remove("dragover");
    })
  );
  dropzone.addEventListener("drop", (e) => pickFile(e.dataTransfer.files[0]));

  stemButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      stemButtons.forEach((b) => b.classList.remove("selected"));
      btn.classList.add("selected");
      stems = Number(btn.dataset.stems);
    });
  });

  qualityToggle.addEventListener("click", () => {
    highQuality = !highQuality;
    qualityToggle.classList.toggle("selected", highQuality);
  });

  cleanVocalsToggle.addEventListener("click", () => {
    cleanVocals = !cleanVocals;
    cleanVocalsToggle.classList.toggle("selected", cleanVocals);
  });

  function setStatus(message, isError) {
    statusMessage.textContent = message;
    statusMessage.classList.toggle("error", Boolean(isError));
  }

  function stopPolling() {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  function pollJob(jobId) {
    fetch(`/api/jobs/${jobId}`)
      .then((r) => r.json())
      .then((job) => {
        if (job.error && job.status !== "error") {
          // defensive: unexpected shape
          setStatus("Error inesperado.", true);
          return;
        }
        if (job.status === "error") {
          setStatus(job.message || "Ha ocurrido un error.", true);
          progressFill.style.animationPlayState = "paused";
          submitBtn.disabled = false;
          submitBtn.textContent = "Separar stems";
          return;
        }
        setStatus(job.message || job.status);
        if (job.status === "done") {
          stopPolling();
          progressFill.style.animationPlayState = "paused";
          submitBtn.disabled = false;
          submitBtn.textContent = "Separar stems";
          showResults(jobId, job.stems);
          return;
        }
        pollTimer = setTimeout(() => pollJob(jobId), 1500);
      })
      .catch(() => {
        pollTimer = setTimeout(() => pollJob(jobId), 3000);
      });
  }

  function showResults(jobId, stemNames) {
    stopPreview();
    currentJobId = jobId;
    currentStemNames = stemNames;
    mixVolumes = {};
    stemNames.forEach((name) => (mixVolumes[name] = 1));

    results.hidden = false;
    stemList.innerHTML = "";
    stemNames.forEach((name) => {
      const row = document.createElement("div");
      row.className = "stem-row";
      row.innerHTML = `<span>${name}</span><a href="/api/jobs/${jobId}/download/${encodeURIComponent(name)}">Descargar</a>`;
      stemList.appendChild(row);
    });
    downloadZipBtn.onclick = () => {
      window.location.href = `/api/jobs/${jobId}/download-zip`;
    };

    buildMixer(stemNames);
  }

  function buildMixer(stemNames) {
    mixerTracks.innerHTML = "";
    stemNames.forEach((name) => {
      const row = document.createElement("div");
      row.className = "mixer-track";
      row.innerHTML = `
        <div class="mixer-track-name">${name}</div>
        <input type="range" min="0" max="200" value="100" data-stem="${name}">
        <div class="mixer-track-value">100%</div>
        <button type="button" class="mixer-track-download" title="Descargar esta pista con este volumen" data-stem="${name}">⬇</button>
      `;
      const input = row.querySelector("input");
      const valueLabel = row.querySelector(".mixer-track-value");
      const downloadBtn = row.querySelector(".mixer-track-download");
      input.addEventListener("input", () => {
        const pct = Number(input.value);
        mixVolumes[name] = pct / 100;
        valueLabel.textContent = `${pct}%`;
        if (gainNodes[name]) {
          gainNodes[name].gain.value = mixVolumes[name];
        }
      });
      downloadBtn.addEventListener("click", () => downloadSingleStem(name, downloadBtn));

      if (name === "vocals") {
        const enhanceBtn = document.createElement("button");
        enhanceBtn.type = "button";
        enhanceBtn.className = "mixer-track-enhance";
        enhanceBtn.title = "Mejorar voz con IA (reduce ruido/respiraciones, como Adobe Podcast)";
        enhanceBtn.textContent = "✨ Mejorar voz";
        enhanceBtn.addEventListener("click", () => enhanceVocals(enhanceBtn));
        row.appendChild(enhanceBtn);
      }

      mixerTracks.appendChild(row);
    });
  }

  function enhanceVocals(btn) {
    if (!currentJobId) return;
    btn.disabled = true;
    const originalLabel = btn.textContent;
    btn.textContent = "Mejorando voz (puede tardar)...";
    fetch(`/api/jobs/${currentJobId}/enhance-vocals`, { method: "POST" })
      .then(async (r) => {
        if (!r.ok) {
          const data = await r.json().catch(() => ({}));
          throw new Error(data.error || "No se pudo mejorar la voz.");
        }
        return r.json();
      })
      .then((data) => {
        const name = data.stem;
        if (!currentStemNames.includes(name)) {
          currentStemNames = [...currentStemNames, name];
          mixVolumes[name] = 1;
          buildMixer(currentStemNames);
          const row = document.createElement("div");
          row.className = "stem-row";
          row.innerHTML = `<span>${name}</span><a href="/api/jobs/${currentJobId}/download/${encodeURIComponent(name)}">Descargar</a>`;
          stemList.appendChild(row);
        }
        btn.textContent = "✓ Voz mejorada";
      })
      .catch((err) => {
        alert(err.message);
        btn.textContent = originalLabel;
        btn.disabled = false;
      });
  }

  function downloadSingleStem(name, btn) {
    if (!currentJobId) return;
    const originalLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = "…";
    fetch(`/api/jobs/${currentJobId}/mix`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ volumes: mixVolumes, stems: [name] }),
    })
      .then(async (r) => {
        if (!r.ok) {
          const data = await r.json().catch(() => ({}));
          throw new Error(data.error || "No se pudo descargar esta pista.");
        }
        return r.blob();
      })
      .then((blob) => {
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        const pct = Math.round((mixVolumes[name] ?? 1) * 100);
        a.download = `${name}_${pct}pct.wav`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
      })
      .catch((err) => alert(err.message))
      .finally(() => {
        btn.disabled = false;
        btn.textContent = originalLabel;
      });
  }

  async function ensureAudioContext() {
    if (!audioCtx) {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    if (audioCtx.state === "suspended") {
      await audioCtx.resume();
    }
    return audioCtx;
  }

  async function loadStemBuffer(jobId, name) {
    bufferCache[jobId] = bufferCache[jobId] || {};
    if (bufferCache[jobId][name]) return bufferCache[jobId][name];
    const ctx = await ensureAudioContext();
    const res = await fetch(`/api/jobs/${jobId}/download/${encodeURIComponent(name)}`);
    if (!res.ok) throw new Error("No se pudo cargar una de las pistas.");
    const arrayBuffer = await res.arrayBuffer();
    const audioBuffer = await ctx.decodeAudioData(arrayBuffer);
    bufferCache[jobId][name] = audioBuffer;
    return audioBuffer;
  }

  function stopPreview() {
    sourceNodes.forEach((src) => {
      try {
        src.onended = null;
        src.stop();
      } catch (e) {
        /* already stopped */
      }
    });
    sourceNodes = [];
    gainNodes = {};
    isPlaying = false;
    previewBtn.disabled = false;
    previewBtn.textContent = "▶ Escuchar mezcla";
  }

  async function startPreview() {
    if (!currentJobId || currentStemNames.length === 0) return;
    previewBtn.disabled = true;
    previewBtn.textContent = "Cargando...";
    try {
      const ctx = await ensureAudioContext();
      const buffers = await Promise.all(
        currentStemNames.map((name) => loadStemBuffer(currentJobId, name))
      );
      const startAt = ctx.currentTime + 0.15;
      sourceNodes = [];
      gainNodes = {};
      currentStemNames.forEach((name, i) => {
        const source = ctx.createBufferSource();
        source.buffer = buffers[i];
        const gain = ctx.createGain();
        gain.gain.value = mixVolumes[name] ?? 1;
        source.connect(gain).connect(ctx.destination);
        source.start(startAt);
        sourceNodes.push(source);
        gainNodes[name] = gain;
      });
      isPlaying = true;
      previewBtn.disabled = false;
      previewBtn.textContent = "⏹ Detener";
      sourceNodes[0].onended = () => {
        if (isPlaying) stopPreview();
      };
    } catch (err) {
      previewBtn.disabled = false;
      previewBtn.textContent = "▶ Escuchar mezcla";
      alert(err.message || "No se pudo previsualizar la mezcla.");
    }
  }

  previewBtn.addEventListener("click", () => {
    if (isPlaying) {
      stopPreview();
    } else {
      startPreview();
    }
  });

  downloadMixBtn.addEventListener("click", () => {
    if (!currentJobId) return;
    downloadMixBtn.disabled = true;
    downloadMixBtn.textContent = "Generando...";
    fetch(`/api/jobs/${currentJobId}/mix`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ volumes: mixVolumes }),
    })
      .then(async (r) => {
        if (!r.ok) {
          const data = await r.json().catch(() => ({}));
          throw new Error(data.error || "No se pudo generar la mezcla.");
        }
        return r.blob();
      })
      .then((blob) => {
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = "mezcla.wav";
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
      })
      .catch((err) => alert(err.message))
      .finally(() => {
        downloadMixBtn.disabled = false;
        downloadMixBtn.textContent = "Descargar mezcla personalizada";
      });
  });

  submitBtn.addEventListener("click", () => {
    if (!selectedFile) return;
    stopPreview();
    submitBtn.disabled = true;
    submitBtn.textContent = "Procesando...";
    statusPanel.hidden = false;
    results.hidden = true;
    progressFill.style.animationPlayState = "running";
    setStatus("Subiendo archivo...");

    const formData = new FormData();
    formData.append("file", selectedFile);
    formData.append("stems", String(stems));
    formData.append("high_quality", String(highQuality));
    formData.append("clean_vocals", String(cleanVocals));

    fetch("/api/separate", { method: "POST", body: formData })
      .then(async (r) => {
        const data = await r.json();
        if (!r.ok) throw new Error(data.error || "Error al subir el archivo.");
        return data;
      })
      .then((job) => {
        setStatus(job.message || "En cola...");
        pollJob(job.id);
      })
      .catch((err) => {
        setStatus(err.message, true);
        submitBtn.disabled = false;
        submitBtn.textContent = "Separar stems";
      });
  });
})();
