(() => {
  "use strict";

  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");
  const uploadsPanel = document.getElementById("uploads-panel");
  const uploadList = document.getElementById("upload-list");
  const fileList = document.getElementById("file-list");
  const emptyState = document.getElementById("empty-state");
  const fileCount = document.getElementById("file-count");
  const refreshBtn = document.getElementById("refresh-btn");
  const clearFinishedBtn = document.getElementById("clear-finished");
  const toast = document.getElementById("toast");
  const accessInfo = document.getElementById("access-info");
  const lanUrlBtn = document.getElementById("lan-url");
  const copyLanUrlBtn = document.getElementById("copy-lan-url");
  const dzHint = document.getElementById("dz-hint");

  const MAX_CONCURRENT = 2;
  const REFRESH_INTERVAL_MS = 4000;

  let maxBytes = 0;
  let currentLanUrl = "";
  let uploadQueue = [];
  let activeUploads = 0;
  let toastTimer = null;
  let lastFilesSignature = "";
  const uploadItems = [];

  function formatSize(bytes) {
    if (!Number.isFinite(bytes)) return "--";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let value = bytes;
    let idx = 0;
    while (value >= 1024 && idx < units.length - 1) {
      value /= 1024;
      idx += 1;
    }
    return (idx === 0 ? value.toFixed(0) : value.toFixed(1)) + " " + units[idx];
  }

  function formatTime(iso) {
    if (!iso) return "";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso;
    const pad = (n) => String(n).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function showToast(message, isError = false) {
    toast.textContent = message;
    toast.classList.toggle("error", isError);
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toast.hidden = true;
    }, 3000);
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (err) {
      // 回退到 execCommand
    }
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch (err) {
      ok = false;
    }
    document.body.removeChild(area);
    return ok;
  }

  function fileIcon(name) {
    const ext = (name.split(".").pop() || "").toLowerCase();
    if (["png", "jpg", "jpeg", "gif", "bmp", "webp", "svg"].includes(ext)) return "\uD83D\uDDBC";
    if (["zip", "rar", "7z", "tar", "gz", "tgz", "bz2", "xz"].includes(ext)) return "\uD83D\uDCE6";
    if (["doc", "docx", "xls", "xlsx", "ppt", "pptx", "pdf", "txt", "md", "csv"].includes(ext)) return "\uD83D\uDCC4";
    if (["mp4", "mov", "avi", "mkv", "wmv", "webm"].includes(ext)) return "\uD83C\uDFAC";
    if (["mp3", "wav", "flac", "aac", "ogg", "m4a"].includes(ext)) return "\uD83C\uDFB5";
    if (["exe", "msi", "bat", "cmd", "sh", "py", "js", "go", "jar"].includes(ext)) return "\u2699";
    return "\uD83D\uDCCE";
  }

  async function loadInfo() {
    try {
      const res = await fetch("/api/info");
      if (!res.ok) return;
      const info = await res.json();
      maxBytes = info.max_bytes || 0;
      const hintBits = ["支持多文件同时上传"];
      if (maxBytes > 0) hintBits.push("单文件最大 " + formatSize(maxBytes));
      if (info.ttl_hours > 0) hintBits.push("文件保留 " + info.ttl_hours + " 小时");
      dzHint.textContent = hintBits.join(" · ");
      const lanUrl = (info.urls || []).find(
        (u) => !u.includes("127.0.0.1") && !u.includes("localhost")
      );
      if (lanUrl) {
        currentLanUrl = lanUrl;
        lanUrlBtn.textContent = lanUrl;
        accessInfo.hidden = false;
      }
    } catch (err) {
      // 忽略：页面仍可手动输入地址
    }
  }

  async function loadFiles() {
    try {
      const res = await fetch("/api/files");
      if (!res.ok) return;
      const data = await res.json();
      renderFiles(data.files || []);
    } catch (err) {
      // 下一次轮询重试
    }
  }

  function renderFiles(files) {
    const signature = JSON.stringify(files);
    if (signature === lastFilesSignature) return;
    lastFilesSignature = signature;

    fileCount.textContent = String(files.length);
    fileList.innerHTML = "";
    emptyState.hidden = files.length > 0;

    for (const file of files) {
      const row = document.createElement("div");
      row.className = "file-row";

      const icon = document.createElement("div");
      icon.className = "file-icon";
      icon.textContent = fileIcon(file.name);

      const meta = document.createElement("div");
      meta.className = "file-meta";
      const name = document.createElement("div");
      name.className = "file-name";
      name.textContent = file.name;
      name.title = file.name;
      const sub = document.createElement("div");
      sub.className = "file-sub";
      sub.textContent = `${formatSize(file.size)} · ${formatTime(file.uploaded_at)}`;
      meta.append(name, sub);

      const actions = document.createElement("div");
      actions.className = "file-actions";

      const download = document.createElement("a");
      download.className = "btn primary small";
      download.href = file.download_url;
      download.setAttribute("download", file.name);
      download.textContent = "下载";

      const copy = document.createElement("button");
      copy.className = "btn ghost small";
      copy.type = "button";
      copy.textContent = "复制链接";
      copy.addEventListener("click", async () => {
        const url = new URL(file.download_url, location.origin).href;
        const ok = await copyText(url);
        showToast(ok ? "下载链接已复制" : "复制失败，请手动复制", !ok);
      });

      const del = document.createElement("button");
      del.className = "btn danger small";
      del.type = "button";
      del.textContent = "删除";
      del.addEventListener("click", async () => {
        if (!confirm(`确定删除「${file.name}」？`)) return;
        try {
          const res = await fetch(`/api/files/${file.id}`, { method: "DELETE" });
          if (!res.ok) throw new Error("delete failed");
          showToast("已删除");
          lastFilesSignature = "";
          loadFiles();
        } catch (err) {
          showToast("删除失败", true);
        }
      });

      actions.append(download, copy, del);
      row.append(icon, meta, actions);
      fileList.appendChild(row);
    }
  }

  function enqueueFiles(fileArray) {
    const files = Array.from(fileArray || []);
    if (!files.length) return;
    uploadsPanel.hidden = false;
    for (const file of files) {
      const item = {
        id: "u" + Math.random().toString(36).slice(2),
        file,
        xhr: null,
        status: "pending",
        progress: 0,
        error: "",
        el: null,
      };
      uploadItems.push(item);
      uploadQueue.push(item);
      renderUploadItem(item);
    }
    pumpQueue();
  }

  function pumpQueue() {
    while (activeUploads < MAX_CONCURRENT && uploadQueue.length) {
      const item = uploadQueue.shift();
      startUpload(item);
    }
  }

  function startUpload(item) {
    activeUploads += 1;
    item.status = "uploading";
    updateUploadItem(item);

    const xhr = new XMLHttpRequest();
    item.xhr = xhr;
    xhr.open("POST", `/api/upload?name=${encodeURIComponent(item.file.name)}`);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        item.progress = event.loaded / event.total;
        updateUploadItem(item);
      }
    };

    const finish = (status, error) => {
      if (item.status === "done" || item.status === "canceled") return;
      item.status = status;
      item.error = error || "";
      activeUploads -= 1;
      item.xhr = null;
      updateUploadItem(item);
      if (status === "done") {
        lastFilesSignature = "";
        loadFiles();
      }
      pumpQueue();
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        item.progress = 1;
        finish("done");
        return;
      }
      let message = `上传失败 (${xhr.status})`;
      try {
        const data = JSON.parse(xhr.responseText);
        if (data && data.error) message = data.error;
      } catch (err) {
        // 保留默认错误信息
      }
      finish("error", message);
    };
    xhr.onerror = () => finish("error", "网络错误或被中断（文件可能超过大小限制）");
    xhr.onabort = () => finish("canceled");

    xhr.send(item.file);
  }

  function renderUploadItem(item) {
    const row = document.createElement("div");
    row.className = "upload-row";

    const info = document.createElement("div");
    info.className = "upload-info";
    const nameEl = document.createElement("div");
    nameEl.className = "upload-name";
    nameEl.textContent = item.file.name;
    nameEl.title = item.file.name;
    const subEl = document.createElement("div");
    subEl.className = "upload-sub";
    info.append(nameEl, subEl);

    const barWrap = document.createElement("div");
    barWrap.className = "progress";
    const bar = document.createElement("div");
    bar.className = "progress-bar";
    barWrap.appendChild(bar);

    const statusEl = document.createElement("div");
    statusEl.className = "upload-status";

    const cancelBtn = document.createElement("button");
    cancelBtn.className = "btn ghost small";
    cancelBtn.type = "button";
    cancelBtn.textContent = "取消";
    cancelBtn.addEventListener("click", () => {
      if (item.status === "uploading" && item.xhr) {
        item.xhr.abort();
      } else if (item.status === "pending") {
        uploadQueue = uploadQueue.filter((q) => q !== item);
        item.status = "canceled";
        updateUploadItem(item);
      } else {
        removeUploadItem(item);
      }
    });

    row.append(info, barWrap, statusEl, cancelBtn);
    item.el = { row, bar, subEl, statusEl, cancelBtn };
    uploadList.appendChild(row);
    updateUploadItem(item);
  }

  function updateUploadItem(item) {
    if (!item.el) return;
    const { row, bar, subEl, statusEl, cancelBtn } = item.el;
    const pct = Math.round((item.progress || 0) * 100);
    const total = formatSize(item.file.size);

    row.classList.remove("done", "error", "canceled");
    bar.style.width = pct + "%";

    switch (item.status) {
      case "pending":
        subEl.textContent = `${total} · 等待上传`;
        statusEl.textContent = "排队中";
        cancelBtn.textContent = "取消";
        break;
      case "uploading":
        subEl.textContent = `${total} · 上传中 ${pct}%`;
        statusEl.textContent = pct + "%";
        cancelBtn.textContent = "取消";
        cancelBtn.hidden = false;
        break;
      case "done":
        row.classList.add("done");
        bar.style.width = "100%";
        subEl.textContent = `${total} · 上传完成`;
        statusEl.textContent = "完成";
        cancelBtn.textContent = "移除";
        break;
      case "error":
        row.classList.add("error");
        subEl.textContent = `${total} · ${item.error || "上传失败"}`;
        statusEl.textContent = "失败";
        cancelBtn.textContent = "移除";
        break;
      default:
        row.classList.add("canceled");
        subEl.textContent = `${total} · 已取消`;
        statusEl.textContent = "已取消";
        cancelBtn.textContent = "移除";
        break;
    }
  }

  function removeUploadItem(item) {
    if (item.el && item.el.row.parentNode) {
      item.el.row.parentNode.removeChild(item.el.row);
    }
    const idx = uploadItems.indexOf(item);
    if (idx >= 0) uploadItems.splice(idx, 1);
    if (!uploadItems.length) uploadsPanel.hidden = true;
  }

  function clearFinishedUploads() {
    for (const item of [...uploadItems]) {
      if (item.status !== "uploading" && item.status !== "pending") {
        removeUploadItem(item);
      }
    }
  }

  // 拖拽与选择文件
  ["dragenter", "dragover"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      e.stopPropagation();
      dropzone.classList.add("dragging");
    });
  });

  ["dragleave", "drop"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (evt === "dragleave" && dropzone.contains(e.relatedTarget)) return;
      dropzone.classList.remove("dragging");
    });
  });

  dropzone.addEventListener("drop", (e) => {
    const files = e.dataTransfer ? e.dataTransfer.files : null;
    if (files && files.length) enqueueFiles(files);
  });

  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });

  fileInput.addEventListener("change", () => {
    if (fileInput.files && fileInput.files.length) enqueueFiles(fileInput.files);
    fileInput.value = "";
  });

  // 防止把文件拖到页面空白处时浏览器直接打开文件
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => e.preventDefault());

  // 复制局域网地址
  const copyLanUrl = async () => {
    if (!currentLanUrl) return;
    const ok = await copyText(currentLanUrl);
    showToast(ok ? "局域网地址已复制" : "复制失败，请手动复制", !ok);
  };
  lanUrlBtn.addEventListener("click", copyLanUrl);
  copyLanUrlBtn.addEventListener("click", copyLanUrl);

  refreshBtn.addEventListener("click", () => {
    lastFilesSignature = "";
    loadFiles();
  });

  clearFinishedBtn.addEventListener("click", clearFinishedUploads);

  loadInfo();
  loadFiles();
  setInterval(() => {
    if (!document.hidden) loadFiles();
  }, REFRESH_INTERVAL_MS);
})();
