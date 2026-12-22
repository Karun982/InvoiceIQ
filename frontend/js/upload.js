document.addEventListener("DOMContentLoaded", function () {
    const host = window.location.hostname || "127.0.0.1";
    const isSeparateDevServer =
        window.location.protocol === "file:" ||
        window.location.port === "5500" ||
        window.location.port === "5501" ||
        window.location.port === "3000";
    const API_URL = window.INVOICEIQ_API_URL || (isSeparateDevServer ? `http://${host}:8000` : window.location.origin);
    const MAX_FILE_BYTES = 10 * 1024 * 1024;
    const ALLOWED_EXTENSIONS = new Set(["pdf", "png", "jpg", "jpeg"]);

    const input = document.getElementById("file-input");
    const chooseBtn = document.getElementById("choose-btn");
    const uploadBtn = document.getElementById("upload-btn");
    const fileNameBox = document.getElementById("file-name");
    const filesList = document.getElementById("selected-files-list");
    const result = document.getElementById("result");
    const dropzone = document.getElementById("dropzone");

    if (!input || !chooseBtn || !uploadBtn || !fileNameBox || !filesList || !result) {
        console.error("InvoiceIQ upload elements are missing.");
        return;
    }

    // Queue entries: { file: File, documentType: "SALES" | "PURCHASE" }
    let selectedQueue = [];

    // =====================================================
    // INVOICE TYPE SELECTION (DEFAULT FOR NEW FILES ONLY)
    // =====================================================

    const typeCards = document.querySelectorAll(".type-option-card");

    function getActiveInvoiceType() {
        const checked = document.querySelector('input[name="invoice-type-radio"]:checked');
        return checked ? checked.value : "SALES";
    }

    typeCards.forEach(function (card) {
        card.addEventListener("click", function () {
            typeCards.forEach(function (c) {
                c.classList.remove("active");
            });
            card.classList.add("active");

            const radio = card.querySelector('input[type="radio"]');
            if (radio) {
                radio.checked = true;
            }
            // Intentionally preserves existing queued files' per-file types
        });
    });

    // =====================================================
    // FILE VALIDATION & QUEUING
    // =====================================================

    function queueFiles(files) {
        const errors = [];
        const defaultType = getActiveInvoiceType();

        files.forEach(function (file) {
            const ext = getFileExtensionRaw(file.name);
            if (!ALLOWED_EXTENSIONS.has(ext)) {
                errors.push(`${file.name}: unsupported file type (only PDF, PNG, JPG, JPEG allowed).`);
                return;
            }
            if (file.size === 0) {
                errors.push(`${file.name}: file is empty.`);
                return;
            }
            if (file.size > MAX_FILE_BYTES) {
                errors.push(`${file.name}: exceeds 10 MB limit (${formatFileSize(file.size)}).`);
                return;
            }

            const alreadyExists = selectedQueue.some(function (entry) {
                return (
                    entry.file.name === file.name &&
                    entry.file.size === file.size &&
                    entry.file.lastModified === file.lastModified
                );
            });

            if (!alreadyExists) {
                selectedQueue.push({
                    file: file,
                    documentType: defaultType
                });
            }
        });

        if (errors.length > 0) {
            showError(errors.join(" "));
        }
        renderSelectedFiles();
    }

    chooseBtn.addEventListener("click", function (event) {
        event.preventDefault();
        input.value = "";
        input.click();
    });

    input.addEventListener("change", function () {
        const newlySelected = Array.from(input.files || []);
        if (!newlySelected.length) return;
        queueFiles(newlySelected);
    });

    // =====================================================
    // DRAG & DROP
    // =====================================================

    if (dropzone) {
        ["dragenter", "dragover"].forEach(function (eventName) {
            dropzone.addEventListener(eventName, function (event) {
                event.preventDefault();
                event.stopPropagation();
                dropzone.classList.add("dragover");
            });
        });

        ["dragleave", "drop"].forEach(function (eventName) {
            dropzone.addEventListener(eventName, function (event) {
                event.preventDefault();
                event.stopPropagation();
                dropzone.classList.remove("dragover");
            });
        });

        dropzone.addEventListener("drop", function (event) {
            const droppedFiles = Array.from(event.dataTransfer.files || []);
            if (!droppedFiles.length) return;
            queueFiles(droppedFiles);
        });
    }

    // =====================================================
    // RENDER FILE QUEUE
    // =====================================================

    function renderSelectedFiles() {
        if (!selectedQueue.length) {
            fileNameBox.style.display = "none";
            filesList.innerHTML = "";
            uploadBtn.style.display = "none";
            return;
        }

        fileNameBox.style.display = "block";
        uploadBtn.style.display = "inline-flex";
        uploadBtn.disabled = false;
        uploadBtn.textContent = `Process ${selectedQueue.length} document${selectedQueue.length === 1 ? "" : "s"} →`;

        filesList.innerHTML = "";

        selectedQueue.forEach(function (entry, index) {
            const file = entry.file;
            const row = document.createElement("div");
            row.className = "selected-file-row";

            row.innerHTML = `
                <div class="selected-file-info">
                    <div class="selected-file-icon">${escapeHtml(getDisplayExtension(file.name))}</div>
                    <div>
                        <strong>${escapeHtml(file.name)}</strong>
                        <span>${escapeHtml(formatFileSize(file.size))}</span>
                    </div>
                </div>
                <div class="selected-file-actions">
                    <select class="file-type-select" data-index="${index}" title="Change invoice type for this document">
                        <option value="SALES" ${entry.documentType === "SALES" ? "selected" : ""}>Sales</option>
                        <option value="PURCHASE" ${entry.documentType === "PURCHASE" ? "selected" : ""}>Purchase</option>
                    </select>
                    <button type="button" class="remove-file-btn" data-index="${index}" title="Remove document">×</button>
                </div>
            `;

            filesList.appendChild(row);
        });

        filesList.querySelectorAll(".file-type-select").forEach(function (select) {
            select.addEventListener("change", function () {
                const index = Number(select.dataset.index);
                if (selectedQueue[index]) {
                    selectedQueue[index].documentType = select.value;
                }
            });
        });

        filesList.querySelectorAll(".remove-file-btn").forEach(function (button) {
            button.addEventListener("click", function () {
                const index = Number(button.dataset.index);
                selectedQueue.splice(index, 1);
                renderSelectedFiles();
            });
        });
    }

    // =====================================================
    // PROCESS ALL DOCUMENTS
    // =====================================================

    uploadBtn.addEventListener("click", async function (event) {
        event.preventDefault();

        if (!selectedQueue.length) {
            showError("Please select at least one document.");
            return;
        }

        uploadBtn.disabled = true;
        chooseBtn.disabled = true;
        result.style.display = "block";

        const queueSnapshot = selectedQueue.slice();
        const totalFiles = queueSnapshot.length;
        const results = [];
        const remainingQueue = [];

        for (let i = 0; i < totalFiles; i++) {
            const entry = queueSnapshot[i];
            const file = entry.file;
            const docType = entry.documentType || getActiveInvoiceType() || "SALES";

            result.innerHTML = `
                <div>
                    <strong>Processing document ${i + 1} of ${totalFiles}</strong>
                    <p style="margin-top:6px; color: var(--text-muted);">${escapeHtml(file.name)}</p>
                </div>
            `;

            try {
                const formData = new FormData();
                formData.append("file", file);
                formData.append("document_type", docType);

                const headers = {};
                if (typeof window.getInvoiceIQSessionId === "function") {
                    headers["X-Session-Id"] = window.getInvoiceIQSessionId();
                }

                const response = await fetch(`${API_URL}/api/documents/upload`, {
                    method: "POST",
                    headers: headers,
                    body: formData
                });

                let data;
                try {
                    data = await response.json();
                } catch {
                    throw new Error("Server returned an invalid response.");
                }

                if (!response.ok) {
                    throw new Error(data.detail || "Document processing failed.");
                }

                const uploadedDocument = data.document || data;
                results.push({
                    success: true,
                    file: file.name,
                    duplicate: Boolean(data.duplicate),
                    document: uploadedDocument,
                    documentType: docType
                });
            } catch (error) {
                console.error("InvoiceIQ processing error:", file.name, error);
                remainingQueue.push(entry);
                results.push({
                    success: false,
                    file: file.name,
                    error: error.message || "Processing failed.",
                    documentType: docType
                });
            }
        }

        selectedQueue = remainingQueue;
        renderSelectedFiles();
        showResults(results);

        uploadBtn.disabled = false;
        chooseBtn.disabled = false;
    });

    function showResults(results) {
        const successful = results.filter(item => item.success);
        const failed = results.filter(item => !item.success);

        result.style.display = "block";
        result.innerHTML = `
            <div>
                <h3 style="margin-bottom:16px;font-weight:800;color:var(--forest);">
                    ${failed.length === 0 ? "✓ All documents processed" : "Processing completed"}
                </h3>

                <div class="upload-results-list">
                    ${results.map(function (item) {
                        if (item.success) {
                            const doc = item.document;
                            const typeCode = (doc.document_type || item.documentType || "OTHER").toLowerCase();
                            const partyLabel = doc.party_name ? ` · ${escapeHtml(doc.party_name)}` : "";

                            return `
                                <div class="upload-result-item success">
                                    <strong>✓ ${escapeHtml(item.file)}${partyLabel}</strong>
                                    <span>
                                        <span class="result-type-badge badge-${escapeHtml(typeCode)}">
                                            ${escapeHtml(doc.document_type || item.documentType || "OTHER")}
                                        </span>
                                        · ${escapeHtml(formatMoney(doc.total_amount, doc.currency))}
                                    </span>
                                </div>
                            `;
                        }

                        const failType = (item.documentType || "other").toLowerCase();
                        return `
                            <div class="upload-result-item failed">
                                <strong>✕ ${escapeHtml(item.file)}</strong>
                                <span>
                                    <span class="result-type-badge badge-${escapeHtml(failType)}">
                                        ${escapeHtml(item.documentType || "OTHER")}
                                    </span>
                                    · ${escapeHtml(item.error)}
                                </span>
                            </div>
                        `;
                    }).join("")}
                </div>

                <p style="margin-top:14px;color:var(--text-muted);font-size:12px;">
                    ${successful.length} of ${results.length} documents processed successfully.
                </p>

                ${successful.length > 0 ? `
                    <a href="chat.html" class="btn btn-primary" style="margin-top:12px;">
                        Open AI Assistant (${successful.length} ${successful.length === 1 ? "Invoice" : "Invoices"} Ready) →
                    </a>
                ` : ""}
            </div>
        `;
    }

    function showError(message) {
        result.style.display = "block";
        result.innerHTML = `
            <div>
                <strong style="color:var(--danger);">Upload error</strong>
                <p style="margin-top:7px;color:var(--text-muted);">${escapeHtml(message)}</p>
            </div>
        `;
    }

    // =====================================================
    // HELPERS
    // =====================================================

    function getFileExtensionRaw(name) {
        const parts = String(name || "").split(".");
        return parts.length > 1 ? parts.pop().toLowerCase() : "";
    }

    function getDisplayExtension(name) {
        const ext = getFileExtensionRaw(name).toUpperCase();
        return ext === "JPEG" ? "JPG" : (ext || "FILE");
    }

    function formatFileSize(bytes) {
        if (!bytes) return "0 KB";
        const kb = bytes / 1024;
        if (kb < 1024) return `${kb.toFixed(1)} KB`;
        return `${(kb / 1024).toFixed(1)} MB`;
    }

    function formatMoney(value, currency) {
        if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
        const cur = (currency || "INR").toUpperCase();
        const locale = cur === "INR" ? "en-IN" : "en-US";
        try {
            return new Intl.NumberFormat(locale, {
                style: "currency",
                currency: cur,
                maximumFractionDigits: 2
            }).format(Number(value));
        } catch {
            return `${cur} ${Number(value).toLocaleString("en-US", { maximumFractionDigits: 2 })}`;
        }
    }

    function escapeHtml(value) {
        return String(value ?? "")
            .replaceAll("&", "&amp;")
            .replaceAll("<", "&lt;")
            .replaceAll(">", "&gt;")
            .replaceAll('"', "&quot;")
            .replaceAll("'", "&#039;");
    }
});
