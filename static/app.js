(() => {
  "use strict";

  const input = document.getElementById("search");
  const releaseSelect = document.getElementById("release");
  const latestCheckbox = document.getElementById("latest");
  const count = document.getElementById("count");
  const results = document.getElementById("results");
  const message = document.getElementById("message");
  const status = document.getElementById("status");
  const fetchForm = document.getElementById("fetch-form");
  const fetchDocs = document.getElementById("fetch-docs");
  const fetchStatus = document.getElementById("fetch-status");
  const fetchButton = fetchForm.querySelector("button");

  const params = new URLSearchParams(window.location.search);
  const state = {
    query: params.get("q") ?? params.get("search_input") ?? "",
    release: params.get("release") ?? "",
    latestOnly: params.get("latest") === "1",
    controller: null,
    timer: null,
    lastRevision: null,
    loaded: false,
  };

  input.value = state.query;
  latestCheckbox.checked = state.latestOnly;

  function setMessage(text, isError = false) {
    message.textContent = text;
    message.hidden = !text;
    message.classList.toggle("error", isError);
  }

  function updateUrl() {
    const next = new URLSearchParams();
    if (state.query) next.set("q", state.query);
    if (state.release) next.set("release", state.release);
    if (state.latestOnly) next.set("latest", "1");
    const query = next.toString();
    window.history.replaceState(null, "", query ? `?${query}` : window.location.pathname);
  }

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes < 1024) return `${bytes || 0} B`;
    const units = ["KB", "MB", "GB"];
    let value = bytes / 1024;
    let unit = units[0];
    for (let i = 1; i < units.length && value >= 1024; i += 1) {
      value /= 1024;
      unit = units[i];
    }
    return `${value >= 10 ? value.toFixed(0) : value.toFixed(1)} ${unit}`;
  }

  function renderStatus(data) {
    if (!data) return;
    const parts = [];
    if (data.scanning) {
      parts.push("Scanning archive…");
    } else {
      parts.push(`${data.count} document${data.count === 1 ? "" : "s"} indexed`);
    }
    if (data.last_scan_epoch) {
      const scanned = new Date(data.last_scan_epoch * 1000);
      parts.push(`last scan ${scanned.toLocaleTimeString()}`);
    }
    if (data.catalog && data.catalog.count) {
      parts.push(`${data.catalog.count} titles`);
    } else if (data.catalog) {
      parts.push("metadata catalog missing");
    }
    if (data.last_error) parts.push(data.last_error);
    status.textContent = parts.join(" · ");
  }

  function populateReleases(releases) {
    const selected = state.release;
    releaseSelect.replaceChildren();
    const all = document.createElement("option");
    all.value = "";
    all.textContent = "All releases";
    releaseSelect.append(all);

    for (const release of releases || []) {
      const option = document.createElement("option");
      option.value = String(release);
      option.textContent = `Rel-${release}`;
      releaseSelect.append(option);
    }
    if (selected && [...releaseSelect.options].some((option) => option.value === selected)) {
      releaseSelect.value = selected;
    } else if (selected) {
      state.release = "";
      releaseSelect.value = "";
    }
  }

  function badge(text, className) {
    const span = document.createElement("span");
    span.className = `badge ${className}`;
    span.textContent = text;
    return span;
  }

  function render(data) {
    results.replaceChildren();
    populateReleases(data.status?.releases);
    renderStatus(data.status);

    const shown = data.count;
    const total = data.total;
    count.textContent = `${shown} shown · ${total} indexed`;
    if (!shown) {
      setMessage(
        data.query
          ? `No specifications match “${data.query}”.`
          : "No PDF specifications are indexed yet.",
      );
      return;
    }
    setMessage("");

    for (const spec of data.specs) {
      const link = document.createElement("a");
      link.className = "spec";
      link.href = spec.url || `/static/${encodeURIComponent(spec.filename)}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";

      const line = document.createElement("span");
      line.className = "spec-line";

      const doc = document.createElement("span");
      doc.className = "doc";
      doc.textContent = spec.doc_number || spec.filename;
      line.append(doc);

      if (spec.latest) line.append(badge("latest", "latest"));
      if (spec.duplicate) line.append(badge("duplicate", "duplicate"));

      const title = document.createElement("span");
      title.className = "title";
      title.textContent = spec.title || spec.display_title || spec.filename;
      line.append(title);

      const meta = document.createElement("span");
      meta.className = "meta";
      meta.textContent = [
        spec.release_label,
        spec.version_label,
        formatBytes(spec.size),
        spec.duplicate ? spec.filename : "",
      ]
        .filter(Boolean)
        .join(" · ");

      link.append(line, meta);
      results.append(link);
    }
  }

  async function runSearch() {
    if (state.controller) state.controller.abort();
    const controller = new AbortController();
    state.controller = controller;

    const query = new URLSearchParams();
    if (state.query.trim()) query.set("q", state.query.trim());
    if (state.release) query.set("release", state.release);
    if (state.latestOnly) query.set("latest", "1");

    try {
      const response = await fetch(`/api/search?${query.toString()}`, {
        signal: controller.signal,
        cache: "no-store",
      });
      if (!response.ok) throw new Error(`Search failed (${response.status})`);
      const data = await response.json();
      state.loaded = true;
      state.lastRevision = data.status?.revision ?? null;
      render(data);
    } catch (error) {
      if (error.name !== "AbortError") {
        setMessage(error.message || "Search failed.", true);
      }
    } finally {
      if (state.controller === controller) state.controller = null;
    }
  }

  function scheduleSearch() {
    window.clearTimeout(state.timer);
    state.timer = window.setTimeout(runSearch, 250);
  }

  async function pollStatus() {
    try {
      const response = await fetch("/api/status", { cache: "no-store" });
      if (!response.ok) return;
      const data = await response.json();
      renderStatus(data);
      if (state.loaded && state.lastRevision !== data.revision) {
        runSearch();
      }
    } catch {
      // The next poll will retry.  Search requests report their own errors.
    }
  }

  function setFetchMessage(text, isError = false) {
    fetchStatus.textContent = text;
    fetchStatus.hidden = !text;
    fetchStatus.classList.toggle("error", isError);
  }

  function renderFetch(data) {
    if (!data || data.status === "idle") {
      fetchButton.disabled = false;
      return;
    }
    fetchButton.disabled = data.status === "running";
    if (data.status === "running") {
      setFetchMessage(`Fetching ${data.documents.join(", ")}…`);
      return;
    }
    if (data.status === "ok") {
      setFetchMessage(`Fetched ${data.documents.join(", ")}. The archive is being rescanned.`);
      runSearch();
      pollStatus();
    } else {
      setFetchMessage(data.error || "Fetch failed.", true);
    }
  }

  async function pollFetch() {
    try {
      const response = await fetch("/api/fetch/status", { cache: "no-store" });
      if (!response.ok) return;
      const data = await response.json();
      renderFetch(data);
      if (data.status === "running") {
        window.setTimeout(pollFetch, 2000);
      }
    } catch {
      // The status endpoint reports the job; retry on the next user action.
    }
  }

  fetchForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const documents = fetchDocs.value.trim();
    if (!documents) return;
    fetchButton.disabled = true;
    setFetchMessage("Starting fetch…");
    try {
      const response = await fetch("/api/fetch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ documents }),
      });
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || `Fetch failed (${response.status})`);
      }
      renderFetch(data);
      pollFetch();
      if (data.status === "running") fetchDocs.value = "";
    } catch (error) {
      setFetchMessage(error.message || "Fetch failed.", true);
      fetchButton.disabled = false;
    }
  });

  input.addEventListener("input", () => {
    state.query = input.value;
    updateUrl();
    scheduleSearch();
  });

  releaseSelect.addEventListener("change", () => {
    state.release = releaseSelect.value;
    updateUrl();
    runSearch();
  });

  latestCheckbox.addEventListener("change", () => {
    state.latestOnly = latestCheckbox.checked;
    updateUrl();
    runSearch();
  });

  document.getElementById("search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    state.query = input.value;
    updateUrl();
    runSearch();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "/" && document.activeElement !== input) {
      event.preventDefault();
      input.focus();
      input.select();
    }
  });

  runSearch();
  pollFetch();
  window.setInterval(pollStatus, 5000);
})();
