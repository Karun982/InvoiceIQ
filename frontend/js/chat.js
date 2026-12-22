const host = window.location.hostname || "127.0.0.1";
const isSeparateDevServer =
    window.location.protocol === "file:" ||
    window.location.port === "5500" ||
    window.location.port === "5501" ||
    window.location.port === "3000";
const API_URL = window.INVOICEIQ_API_URL || (isSeparateDevServer ? `http://${host}:8000` : window.location.origin);

const form = document.getElementById("chat-form");
const input = document.getElementById("chat-input");
const sendBtn = document.getElementById("chat-send-btn");
const clearChatBtn = document.getElementById("clear-chat-btn");
const clearInvoicesBtn = document.getElementById("clear-invoices-btn");
const messages = document.getElementById("messages");

function getSessionHeaders(extraHeaders) {
  const headers = Object.assign({}, extraHeaders || {});
  let sessionId = null;
  if (typeof window.getInvoiceIQSessionId === "function") {
    sessionId = window.getInvoiceIQSessionId();
  } else {
    sessionId = localStorage.getItem("invoiceiq-session-id");
    if (!sessionId) {
      sessionId = "sess-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
      localStorage.setItem("invoiceiq-session-id", sessionId);
    }
  }
  headers["X-Session-Id"] = sessionId;
  return headers;
}
const contextEl = document.getElementById("invoice-context");
const badgeEl = document.getElementById("chat-context-badge");

let allDocuments = [];
let chatHistory = [];
let isSending = false;

function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

function formatInlineMarkdown(escapedText) {
  const codeTokens = [];
  let text = escapedText.replace(/`([^`]+)`/g, function (_m, code) {
    const idx = codeTokens.length;
    codeTokens.push(`<code class="chat-code">${code}</code>`);
    return `\u0000CODE${idx}\u0000`;
  });

  text = text.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/__(.+?)__/g, "<strong>$1</strong>");
  text = text.replace(/(^|[^\*])\*([^\*\n]+)\*([^\*]|$)/g, "$1<em>$2</em>$3");
  text = text.replace(/\s*-&gt;\s*/g, " → ");

  text = text.replace(/\u0000CODE(\d+)\u0000/g, function (_m, idx) {
    return codeTokens[Number(idx)] || "";
  });

  return text;
}

function isTableSeparator(line) {
  return /^\|?(\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?$/.test(line.trim());
}

function splitTableRow(line) {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
  return trimmed.split("|").map(cell => cell.trim());
}

function formatMarkdown(raw) {
  if (!raw) return "";

  const normalized = String(raw).replace(/\r\n/g, "\n");
  const codeBlocks = [];

  // Extract fenced code blocks before escaping & inline parsing
  const withPlaceholders = normalized.replace(/```[^\n]*\n([\s\S]*?)```/g, function (_m, code) {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre class="chat-pre"><code>${escapeHtml(code.trimEnd())}</code></pre>`);
    return `\n\u0000BLOCK${idx}\u0000\n`;
  });

  const lines = escapeHtml(withPlaceholders).split("\n");
  const out = [];
  let inUl = false;
  let inOl = false;

  function closeLists() {
    if (inUl) { out.push("</ul>"); inUl = false; }
    if (inOl) { out.push("</ol>"); inOl = false; }
  }

  for (let i = 0; i < lines.length; i++) {
    const trimmed = lines[i].trim();

    if (!trimmed) {
      closeLists();
      continue;
    }

    const blockMatch = trimmed.match(/^\u0000BLOCK(\d+)\u0000$/);
    if (blockMatch) {
      closeLists();
      out.push(codeBlocks[Number(blockMatch[1])] || "");
      continue;
    }

    // Markdown table detection
    if (trimmed.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      closeLists();
      const headers = splitTableRow(trimmed);
      i += 1; // skip separator
      const rows = [];
      while (i + 1 < lines.length && lines[i + 1].trim().includes("|") && lines[i + 1].trim() !== "") {
        i += 1;
        rows.push(splitTableRow(lines[i]));
      }
      const thead = `<thead><tr>${headers.map(h => `<th>${formatInlineMarkdown(h)}</th>`).join("")}</tr></thead>`;
      const tbody = `<tbody>${rows.map(r => `<tr>${headers.map((_, idx) => `<td>${formatInlineMarkdown(r[idx] || "")}</td>`).join("")}</tr>`).join("")}</tbody>`;
      out.push(`<div class="chat-table-wrap"><table class="chat-table">${thead}${tbody}</table></div>`);
      continue;
    }

    const hMatch = trimmed.match(/^(#{1,3})\s+(.*)$/);
    if (hMatch) {
      closeLists();
      const tag = hMatch[1].length === 3 ? "h4" : "h3";
      out.push(`<${tag} class="chat-heading">${formatInlineMarkdown(hMatch[2])}</${tag}>`);
      continue;
    }

    const ulMatch = trimmed.match(/^[-*•]\s+(.*)$/);
    if (ulMatch) {
      if (inOl) { out.push("</ol>"); inOl = false; }
      if (!inUl) { out.push('<ul class="chat-list">'); inUl = true; }
      out.push(`<li>${formatInlineMarkdown(ulMatch[1])}</li>`);
      continue;
    }

    const olMatch = trimmed.match(/^(\d+)[\.\)]\s+(.*)$/);
    if (olMatch) {
      if (inUl) { out.push("</ul>"); inUl = false; }
      if (!inOl) { out.push('<ol class="chat-list">'); inOl = true; }
      out.push(`<li>${formatInlineMarkdown(olMatch[2])}</li>`);
      continue;
    }

    closeLists();
    let formatted = formatInlineMarkdown(trimmed).replace(
      /^(Invoice|Party|Transaction date|Due date|Currency|Subtotal|GST|Tax|Total|Net Balance|Estimated Profit|Status|Discrepancies|Verification|Line items):/i,
      "<strong>$1:</strong>"
    );
    out.push(`<p class="chat-p">${formatted}</p>`);
  }

  closeLists();
  return out.join("");
}

// -------------------------------------------------------------
// CHAT MESSAGE RENDERING
// -------------------------------------------------------------

function addMessage(text, type) {
  const el = document.createElement("div");
  el.className = `message ${type}`;

  if (type === "ai") {
    el.innerHTML = `
      <div class="message-meta">
        <span class="message-badge">IQ</span>
        <span class="message-label">InvoiceIQ AI</span>
      </div>
      <div class="message-content">
        <div class="message-body">${formatMarkdown(text)}</div>
      </div>
    `;
  } else {
    el.innerHTML = `
      <div class="message-content">
        <div class="message-body">${formatMarkdown(text)}</div>
      </div>
    `;
  }

  messages.appendChild(el);

  requestAnimationFrame(() => {
    if (type === "user") {
      messages.scrollTo({ top: messages.scrollHeight, behavior: "smooth" });
    } else {
      const containerHeight = messages.clientHeight;
      const elHeight = el.clientHeight;
      if (elHeight > containerHeight * 0.6) {
        const targetTop = el.offsetTop - messages.offsetTop - 12;
        messages.scrollTo({ top: targetTop > 0 ? targetTop : 0, behavior: "smooth" });
      } else {
        messages.scrollTo({ top: messages.scrollHeight, behavior: "smooth" });
      }
    }
  });
}

function showTypingIndicator() {
  removeTypingIndicator();
  const el = document.createElement("div");
  el.className = "message ai typing-indicator";
  el.id = "chat-typing-indicator";
  el.innerHTML = `
    <div class="message-meta">
      <span class="message-badge">IQ</span>
      <span class="message-label">InvoiceIQ AI</span>
    </div>
    <div class="message-content">
      <div class="typing-dots">
        <span></span><span></span><span></span>
      </div>
    </div>
  `;
  messages.appendChild(el);
  requestAnimationFrame(() => {
    messages.scrollTo({ top: messages.scrollHeight, behavior: "smooth" });
  });
}

function removeTypingIndicator() {
  const el = document.getElementById("chat-typing-indicator");
  if (el) el.remove();
}

function setComposerBusy(busy) {
  isSending = busy;
  if (sendBtn) sendBtn.disabled = busy;
  document.querySelectorAll(".suggestions button").forEach(btn => {
    btn.disabled = busy;
  });
}

// -------------------------------------------------------------
// LOAD UPLOADED INVOICES CONTEXT
// -------------------------------------------------------------

async function loadLedgerContext() {
  try {
    const res = await fetch(`${API_URL}/api/documents?limit=200`, {
      headers: getSessionHeaders()
    });
    if (!res.ok) {
      renderEmptyState();
      return;
    }

    const data = await res.json();
    allDocuments = Array.isArray(data) ? data : data.documents || [];

    if (allDocuments.length === 0) {
      renderEmptyState();
      return;
    }

    renderActiveContext();
  } catch (err) {
    console.warn("Could not load ledger context:", err);
    renderEmptyState();
  }
}

function renderActiveContext() {
  const salesInvoices = allDocuments.filter(d => (d.document_type || "").toUpperCase() === "SALES");
  const purchaseInvoices = allDocuments.filter(d => (d.document_type || "").toUpperCase() === "PURCHASE");
  const expenseInvoices = allDocuments.filter(d => (d.document_type || "").toUpperCase() === "EXPENSE");

  if (badgeEl) {
    badgeEl.className = "badge badge-sales";
    badgeEl.textContent = "● Live Context (All Invoices)";
  }

  if (contextEl) {
    const parts = [];
    if (salesInvoices.length) {
      parts.push(`${salesInvoices.length} Sales (${escapeHtml(salesInvoices.map(d => d.party_name || d.transaction_id || `#${d.id}`).join(", "))})`);
    }
    if (purchaseInvoices.length) {
      parts.push(`${purchaseInvoices.length} Purchase (${escapeHtml(purchaseInvoices.map(d => d.party_name || d.transaction_id || `#${d.id}`).join(", "))})`);
    }
    if (expenseInvoices.length) {
      parts.push(`${expenseInvoices.length} Expense (${escapeHtml(expenseInvoices.map(d => d.party_name || d.transaction_id || `#${d.id}`).join(", "))})`);
    }
    const summaryText = parts.length
      ? `<strong>${allDocuments.length} Invoices Loaded:</strong> ${parts.join(", ")}`
      : `<strong>${allDocuments.length} Invoices Loaded:</strong> Answering across all uploaded documents`;

    contextEl.innerHTML = `
      <span class="invoice-context-dot"></span>
      <span>${summaryText}</span>
    `;
  }
}

function renderEmptyState() {
  allDocuments = [];

  if (badgeEl) {
    badgeEl.className = "badge badge-neutral";
    badgeEl.textContent = "○ Standby";
  }

  if (contextEl) {
    contextEl.innerHTML = `
      <span>No invoices loaded yet. <a href="upload.html" style="color:var(--terracotta);text-decoration:underline;font-weight:600;">Upload documents</a> or send a message to check live backend status.</span>
    `;
  }
}

// -------------------------------------------------------------
// SEND MESSAGE ACROSS ALL UPLOADED INVOICES
// -------------------------------------------------------------

async function sendMessage(q) {
  const trimmed = (q || "").trim();
  if (!trimmed || isSending) return;

  setComposerBusy(true);
  addMessage(trimmed, "user");
  showTypingIndicator();

  try {
    const res = await fetch(`${API_URL}/api/chat`, {
      method: "POST",
      headers: getSessionHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        message: trimmed,
        history: chatHistory.slice(-10)
      })
    });

    const data = await res.json();
    removeTypingIndicator();

    if (!res.ok) {
      throw new Error(typeof data.detail === "string" ? data.detail : "AI request failed");
    }

    const answer = data.answer || "No answer returned.";
    chatHistory.push({ role: "user", content: trimmed });
    chatHistory.push({ role: "assistant", content: answer });
    addMessage(answer, "ai");

    if (allDocuments.length === 0) {
      loadLedgerContext();
    }
  } catch (e) {
    removeTypingIndicator();
    addMessage(`Unable to connect to InvoiceIQ AI: ${e.message}`, "ai");
  } finally {
    setComposerBusy(false);
    if (input) input.focus();
  }
}

window.useSuggestion = function (text) {
  if (isSending) return;
  if (input) input.value = "";
  sendMessage(text);
};

// -------------------------------------------------------------
// EVENT LISTENERS
// -------------------------------------------------------------

if (form) {
  form.addEventListener("submit", e => {
    e.preventDefault();
    if (!input) return;
    const q = input.value.trim();
    if (!q || isSending) return;
    input.value = "";
    sendMessage(q);
  });
}

if (clearChatBtn) {
  clearChatBtn.addEventListener("click", () => {
    chatHistory = [];
    messages.innerHTML = "";
    addMessage("Chat history cleared. Ask any question across your uploaded invoices.", "ai");
  });
}

if (clearInvoicesBtn) {
  clearInvoicesBtn.addEventListener("click", async () => {
    if (isSending) return;
    if (!window.confirm("Remove all uploaded invoices for this browser session?")) {
      return;
    }

    clearInvoicesBtn.disabled = true;
    try {
      const res = await fetch(`${API_URL}/api/documents`, {
        method: "DELETE",
        headers: getSessionHeaders()
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(typeof data.detail === "string" ? data.detail : "Failed to clear invoices.");
      }

      chatHistory = [];
      messages.innerHTML = "";
      renderEmptyState();
      addMessage("All uploaded invoices for your session have been cleared. Upload new documents anytime.", "ai");
      window.alert("Invoices cleared.");
    } catch (e) {
      addMessage(`Could not clear invoices: ${e.message}`, "ai");
      window.alert(`Could not clear invoices: ${e.message}`);
    } finally {
      clearInvoicesBtn.disabled = false;
    }
  });
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", loadLedgerContext);
} else {
  loadLedgerContext();
}
