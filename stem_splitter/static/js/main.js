(() => {
  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");
  const dropzoneTitle = document.getElementById("dropzone-title");
  const stemButtons = [...document.querySelectorAll(".stems-options .option")];
  const qualityToggle = document.getElementById("quality-toggle");
  const submitBtn = document.getElementById("submit-btn");
  const statusPanel = document.getElementById("status-panel");
  const statusMessage = document.getElementById("status-message");
  const progressFill = document.getElementById("progress-fill");
  const results = document.getElementById("results");
  const stemList = document.getElementById("stem-list");
  const downloadZipBtn = document.getElementById("download-zip-btn");
  const deviceLabel = document.getElementById("device-label");

  const MAX_BYTES = 100 * 1024 * 1024;
  const ALLOWED_EXT = [".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac"];

  let selectedFile = null;
  let stems = 4;
  let highQuality = false;
  let pollTimer = null;

  fetch("/api/system")
    .then((r) => r.json())
    .then((data) => {
      deviceLabel.textContent = data.device === "cuda" ? "Usando GPU" : "Usando CPU";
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
  }

  submitBtn.addEventListener("click", () => {
    if (!selectedFile) return;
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
