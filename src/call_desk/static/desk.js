// call-desk: small page helpers. Plain JS, no libraries.

// Copy buttons: <button data-copy="#some-id"> copies that element's exact text (for an
// input or textarea, what is typed in it now, not the text it loaded with).
async function copyText(button, text) {
  const label = button.dataset.label || button.textContent;
  button.dataset.label = label;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
  } catch (error) {
    button.textContent = "Copy failed: select the text and copy by hand";
  }
  setTimeout(() => {
    button.textContent = label;
  }, 2000);
}

document.querySelectorAll("[data-copy]").forEach((button) => {
  button.addEventListener("click", () => {
    const source = document.querySelector(button.dataset.copy);
    if (!source) return;
    const isField = source.tagName === "INPUT" || source.tagName === "TEXTAREA";
    copyText(button, isField ? source.value : source.textContent);
  });
});

// Email draft (SPEC §5.4). The guard uses the server's marker pattern, so a draft that
// still holds [missing: …], [unknown: …], [edit: …] or {{ can't be opened in Thunderbird.
(() => {
  const form = document.getElementById("email-draft");
  const picker = document.getElementById("template-select");
  if (picker) picker.addEventListener("change", () => picker.form.submit());
  if (!form) return;

  const subject = document.getElementById("draft-subject");
  const body = document.getElementById("draft-body");
  const signature = document.getElementById("draft-signature");
  const guard = document.getElementById("draft-guard");
  const longWarning = document.getElementById("draft-long");
  const openButton = document.getElementById("open-mail");
  const markSent = document.getElementById("mark-sent");
  const address = form.dataset.address; // "" unless the server found it safe for a link
  const markerPattern = new RegExp(form.dataset.markerPattern, "g");
  const MAX_URL = 8000;

  const fullBody = () =>
    signature && signature.textContent ? `${body.value}\n\n${signature.textContent}` : body.value;

  const mailto = () => {
    const crlf = (text) => text.replace(/\r?\n/g, "\r\n"); // mailto: line breaks are CRLF
    // The address only holds [A-Za-z0-9._%+-@] (checked on the server); "%" must be escaped.
    const to = address.replace(/%/g, "%25");
    return (
      `mailto:${to}?subject=${encodeURIComponent(subject.value)}` +
      `&body=${encodeURIComponent(crlf(fullBody()))}`
    );
  };

  const update = () => {
    const markers = [...new Set(`${subject.value}\n${fullBody()}`.match(markerPattern) || [])];
    const reasons = [];
    if (!address) reasons.push("No email address that can go in a link.");
    if (!subject.value.trim()) reasons.push("The subject is empty.");
    if (markers.length) reasons.push(`Fill in before sending: ${markers.join(", ")}`);
    guard.textContent = reasons.join(" ");
    guard.hidden = reasons.length === 0;
    openButton.disabled = reasons.length > 0;
    longWarning.hidden = reasons.length > 0 || mailto().length <= MAX_URL;
  };

  subject.addEventListener("input", update);
  body.addEventListener("input", update);
  update();

  openButton.addEventListener("click", () => {
    update();
    if (!openButton.disabled) window.location.href = mailto();
  });
  document.getElementById("copy-full").addEventListener("click", (event) => {
    copyText(event.currentTarget, fullBody());
  });

  form.addEventListener("submit", (event) => {
    if (!window.confirm(markSent.dataset.confirm)) {
      event.preventDefault();
      return;
    }
    markSent.disabled = true; // the server also refuses a second log of the same step
  });
})();

// Notes autosave (SPEC §5.6). The file on disk is the truth: every save sends the hash
// of the version this page was based on, and the server refuses (409) if the file has
// changed since. Every keystroke is also backed up to localStorage until it is saved.
(() => {
  const editor = document.getElementById("notes-editor");
  if (!editor) return;

  const placeId = editor.dataset.placeId;
  const backupKey = `call-desk:notes:${placeId}`;
  const statusEl = document.getElementById("notes-status");
  const conflictEl = document.getElementById("notes-conflict");
  const keptEl = document.getElementById("notes-kept");
  const keptText = document.getElementById("notes-kept-text");
  const baseHashInput = document.getElementById("notes-base-hash");
  const outcomeForm = document.getElementById("outcome-form");
  const DEBOUNCE_MS = 2000;

  let baseHash = editor.dataset.baseHash;
  let savedContent = editor.value;
  let timer = null;
  let saving = false;
  let saveAgain = false;
  let conflict = false;
  let inFlight = null; // the running save, so the outcome form can wait for it

  const setBaseHash = (hash) => {
    baseHash = hash;
    if (baseHashInput) baseHashInput.value = hash;
  };

  const setStatus = (text) => {
    statusEl.textContent = text;
  };

  const readBackup = () => {
    try {
      return JSON.parse(localStorage.getItem(backupKey));
    } catch (error) {
      return null;
    }
  };
  const writeBackup = () => {
    try {
      localStorage.setItem(backupKey, JSON.stringify({ content: editor.value, base_hash: baseHash }));
    } catch (error) {
      // Storage full or disabled: the server save still works.
    }
  };
  const clearBackup = () => {
    try {
      localStorage.removeItem(backupKey);
    } catch (error) {}
  };

  const showConflict = () => {
    conflict = true;
    clearTimeout(timer);
    conflictEl.hidden = false;
    setStatus("Conflict");
  };

  async function save({ keepalive = false } = {}) {
    clearTimeout(timer);
    if (conflict || editor.value === savedContent) return;
    if (saving) {
      saveAgain = true;
      return;
    }
    saving = true;
    const content = editor.value;
    setStatus("Saving…");
    let finished;
    inFlight = new Promise((resolve) => {
      finished = resolve;
    });
    try {
      const response = await fetch(`/p/${placeId}/notes`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content, base_hash: baseHash }),
        keepalive,
      });
      if (response.status === 409) {
        showConflict();
      } else if (response.ok) {
        const result = await response.json();
        setBaseHash(result.hash);
        savedContent = content;
        if (editor.value === content) {
          clearBackup();
          setStatus(`Saved ${result.saved_at}`);
        } else {
          writeBackup();
          setStatus("Unsaved changes");
        }
      } else {
        setStatus(`Not saved (error ${response.status}), kept in this browser`);
      }
    } catch (error) {
      setStatus("Server unreachable, kept in this browser");
    } finally {
      saving = false;
      finished();
      inFlight = null;
      if (saveAgain && !conflict) {
        saveAgain = false;
        save();
      }
    }
  }

  editor.addEventListener("input", () => {
    writeBackup();
    if (conflict) return;
    setStatus("Unsaved changes");
    clearTimeout(timer);
    timer = setTimeout(save, DEBOUNCE_MS);
  });
  editor.addEventListener("blur", () => save());
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") save({ keepalive: true });
  });
  window.addEventListener("beforeunload", (event) => {
    if (editor.value !== savedContent && !conflict) save({ keepalive: true });
  });

  document.getElementById("notes-reload").addEventListener("click", () => {
    writeBackup();
    window.location.reload();
  });
  document.getElementById("notes-kept-discard").addEventListener("click", () => {
    clearBackup();
    keptEl.hidden = true;
  });

  // Outcome form: wait for a running autosave (its new hash must go with the form, or
  // the server would see a false conflict), confirm stop events, block double submits.
  if (outcomeForm) {
    const submitButton = document.getElementById("outcome-submit");
    const eventSelect = document.getElementById("outcome-event");
    const confirmEvents = (eventSelect.dataset.confirm || "").split(" ");
    outcomeForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const chosen = eventSelect.value;
      if (confirmEvents.includes(chosen) && !window.confirm(`Log "${chosen}"? Are you sure?`)) {
        return;
      }
      submitButton.disabled = true;
      clearTimeout(timer);
      saveAgain = false;
      if (inFlight) await inFlight;
      writeBackup();
      outcomeForm.submit(); // a plain form post: the server redirects back with a banner
    });
  }

  // After a successful outcome the notes were saved by the form: drop the backup.
  if (editor.dataset.clearBackup) {
    clearBackup();
    return;
  }

  // A backup left from earlier (server was down, tab closed, or a conflict).
  const backup = readBackup();
  if (backup && typeof backup.content === "string" && backup.content !== editor.value) {
    if (backup.base_hash === baseHash) {
      // Based on the file as it is now: nothing else changed it, so restore and save.
      editor.value = backup.content;
      setStatus("Restored from this browser, saving…");
      save();
    } else {
      // The file changed since: show the file, and keep the typed text beside it.
      keptText.value = backup.content;
      keptEl.hidden = false;
      setStatus("Saved (older unsaved text below)");
    }
  } else if (backup) {
    clearBackup();
  }
})();
