// Dashboard for the reconciler. Talks to /graphql only, and builds every node with textContent,
// so nothing that comes from a file or the server is ever parsed as HTML.

const KIND_LABELS = {
  AMOUNT_MISMATCH: "Amount mismatch",
  MISSING_IN_SETTLEMENT: "Not paid by bank",
  UNEXPECTED_IN_SETTLEMENT: "Not in our records",
  DUPLICATE_IN_SETTLEMENT: "Paid twice",
};
const MAX_FILE_BYTES = 1_000_000;

const BATCH_FIELDS = `id acquirer businessDate batchNumber fileName recordCount matchedCount
  discrepancyCount openCount counts { kind total open }`;
const Q_BATCHES = `query { batches { ${BATCH_FIELDS} } }`;
const Q_DISCREPANCIES = `query($batchId: Int!, $kind: DiscrepancyKind, $openOnly: Boolean!) {
  discrepancies(batchId: $batchId, kind: $kind, openOnly: $openOnly) {
    id kind reference expectedAmount settledAmount note resolved resolutionNote } }`;
const M_IMPORT = `mutation($fileName: String!, $content: String!) {
  importSettlement(fileName: $fileName, content: $content) { alreadyImported batch { ${BATCH_FIELDS} } } }`;
const M_RESOLVE = `mutation($id: Int!, $note: String!) {
  resolveDiscrepancy(id: $id, note: $note) { id resolved resolutionNote } }`;

const state = { batches: [], selectedId: null, kind: null, openOnly: false, rows: [] };
const $ = (id) => document.getElementById(id);

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

async function gql(query, variables = {}) {
  let response;
  try {
    response = await fetch("/graphql", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ query, variables }),
    });
  } catch {
    throw new Error("Cannot reach the server. Check that it is running, then try again.");
  }
  const body = await response.json().catch(() => null);
  if (!body) throw new Error(`The server answered with an error (${response.status}).`);
  if (body.errors?.length) throw new Error(body.errors[0].message);
  return body.data;
}

function showStatus(message, tone = "", action = null) {
  const box = $("status");
  box.className = `status ${tone}`;
  box.replaceChildren(...[h("span", {}, message), action].filter(Boolean));
  box.hidden = false;
}

function formatDate(iso) {
  return new Date(`${iso}T00:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

// ---------- batches list ----------

async function loadBatches(selectId = state.selectedId) {
  const list = $("batch-list");
  list.setAttribute("aria-busy", "true");
  try {
    const data = await gql(Q_BATCHES);
    state.batches = data.batches;
  } catch (error) {
    list.replaceChildren(h("li", { class: "muted" }, "Could not load settlement files."));
    showStatus(error.message, "error", h("button", { class: "button small", type: "button", onclick: () => loadBatches() }, "Try again"));
    return;
  } finally {
    list.setAttribute("aria-busy", "false");
  }
  // With no choice yet, open the newest file that still needs work, else the newest file.
  if (!state.batches.some((b) => b.id === selectId)) {
    selectId = (state.batches.find((b) => b.openCount > 0) ?? state.batches[0])?.id ?? null;
  }
  state.selectedId = selectId;
  renderBatchList();
  await renderDetail();
}

function renderBatchList() {
  const list = $("batch-list");
  if (!state.batches.length) {
    list.replaceChildren(h("li", { class: "muted" }, "No files imported yet."));
    return;
  }
  list.replaceChildren(
    ...state.batches.map((b) =>
      h("li", {},
        h("button", {
          type: "button",
          "aria-current": b.id === state.selectedId ? "true" : null,
          onclick: () => selectBatch(b.id),
        },
          h("span", { class: "title" }, `${b.acquirer}, ${formatDate(b.businessDate)}`),
          h("span", { class: "sub" }, `Batch ${b.batchNumber}, ${b.recordCount} records`),
          b.openCount
            ? h("span", { class: "badge open" }, `${b.openCount} open`)
            : h("span", { class: "badge clear" }, "All clear"),
        ),
      ),
    ),
  );
}

async function selectBatch(id) {
  state.selectedId = id;
  state.kind = null;
  state.openOnly = false;
  renderBatchList();
  await renderDetail();
}

// ---------- detail ----------

async function renderDetail() {
  const detail = $("detail");
  const batch = state.batches.find((b) => b.id === state.selectedId);
  const title = h("h2", { id: "detail-title", class: "visually-hidden" }, "Batch detail");
  if (!batch) {
    detail.replaceChildren(title, h("div", { class: "panel empty" },
      h("h3", {}, "No settlement files yet"),
      h("p", {}, "Import the file your acquiring bank sends each day. The tool matches every record against the payments we captured and lists anything that needs a person."),
    ));
    return;
  }

  let rows;
  try {
    const data = await gql(Q_DISCREPANCIES, { batchId: batch.id, kind: state.kind, openOnly: state.openOnly });
    rows = data.discrepancies;
  } catch (error) {
    showStatus(error.message, "error", h("button", { class: "button small", type: "button", onclick: () => renderDetail() }, "Try again"));
    return;
  }
  state.rows = rows;

  const tiles = h("div", { class: "tiles" },
    h("div", { class: "tile matched" },
      h("span", { class: "value num" }, batch.matchedCount),
      h("span", { class: "label" }, "Matched"),
    ),
    ...batch.counts.map((c) =>
      h("button", {
        type: "button",
        class: "tile",
        "aria-pressed": state.kind === c.kind ? "true" : "false",
        onclick: () => { state.kind = state.kind === c.kind ? null : c.kind; renderDetail(); },
      },
        h("span", { class: "value num" }, c.total),
        h("span", { class: "label" }, KIND_LABELS[c.kind]),
        h("span", { class: c.open ? "open" : "open muted" }, c.open ? `${c.open} open` : "none open"),
      ),
    ),
  );

  const toolbar = h("div", { class: "toolbar" },
    h("label", {},
      h("input", {
        type: "checkbox",
        checked: state.openOnly,
        onchange: (e) => { state.openOnly = e.target.checked; renderDetail(); },
      }),
      "Show open items only",
    ),
    h("a", { class: "button small", href: `/api/batches/${batch.id}/discrepancies.csv` }, "Export CSV"),
  );

  detail.replaceChildren(title, h("div", { class: "panel" },
    h("div", { class: "detail-head" },
      h("div", {},
        h("h3", {}, `${batch.acquirer}, ${formatDate(batch.businessDate)}`),
        h("p", {}, `Batch ${batch.batchNumber} from ${batch.fileName}. ${batch.matchedCount} of ${batch.recordCount} records matched.`),
      ),
    ),
    tiles,
    toolbar,
    rows.length ? table(rows) : emptyRows(batch),
  ));
}

function emptyRows(batch) {
  if (!batch.discrepancyCount) {
    return h("div", { class: "empty" },
      h("h3", {}, "Everything matched"),
      h("p", {}, "Every record in this file agrees with our books. Nothing to do."));
  }
  return h("div", { class: "empty" },
    h("h3", {}, "Nothing here"),
    h("p", {}, state.openOnly ? "No open items for this filter. Everything shown here is resolved." : "No discrepancies of this kind."));
}

function table(rows) {
  return h("table", {},
    h("thead", {}, h("tr", {},
      ["Kind", "Reference", "We recorded", "Bank settled", "Note", "Status"].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, rows.map(row)),
  );
}

function row(d) {
  const status = h("td", { "data-label": "Status" });
  if (d.resolved) {
    status.append(h("span", { class: "done" }, "Resolved"), h("div", { class: "resolution" }, d.resolutionNote));
  } else {
    status.append(h("button", { class: "button small", type: "button", onclick: () => openResolve(status, d) }, "Resolve"));
  }
  return h("tr", { class: d.resolved ? "resolved" : null },
    h("td", { "data-label": "Kind" }, h("span", { class: `kind ${d.kind}` }, KIND_LABELS[d.kind])),
    h("td", { "data-label": "Reference" }, h("code", {}, d.reference)),
    h("td", { "data-label": "We recorded", class: "amount num" }, d.expectedAmount ?? "None"),
    h("td", { "data-label": "Bank settled", class: "amount num" }, d.settledAmount ?? "None"),
    h("td", { "data-label": "Note" }, d.note),
    status,
  );
}

function openResolve(cell, d) {
  const inputId = `note-${d.id}`;
  const errorId = `note-error-${d.id}`;
  const input = h("input", { id: inputId, type: "text", maxlength: "500", placeholder: "What was done?", "aria-describedby": errorId });
  const error = h("span", { id: errorId, class: "field-error", "aria-live": "polite" });
  const save = h("button", { class: "button small primary", type: "submit" }, "Save");
  const form = h("form", {
    class: "resolve-form",
    onsubmit: async (event) => {
      event.preventDefault();
      const note = input.value.trim();
      if (note.length < 3) { error.textContent = "Write at least 3 characters."; input.focus(); return; }
      save.disabled = true;
      save.textContent = "Saving...";
      try {
        await gql(M_RESOLVE, { id: d.id, note });
        showStatus(`${d.reference} resolved.`, "ok");
        await loadBatches(state.selectedId);
      } catch (e) {
        error.textContent = e.message;
        save.disabled = false;
        save.textContent = "Save";
      }
    },
  },
    h("label", { class: "visually-hidden", for: inputId }, `Resolution note for ${d.reference}`),
    input, save,
    h("button", { class: "button small", type: "button", onclick: () => renderDetail() }, "Cancel"),
    error,
  );
  cell.replaceChildren(form);
  input.focus();
}

// ---------- import ----------

$("file-input").addEventListener("change", async (event) => {
  const input = event.target;
  const file = input.files[0];
  input.value = "";
  if (!file) return;
  if (file.size > MAX_FILE_BYTES) {
    showStatus(`${file.name} is larger than 1 MB. Settlement files are plain text and much smaller.`, "error");
    return;
  }
  const label = document.querySelector('label[for="file-input"]');
  label.setAttribute("aria-disabled", "true");
  input.disabled = true;
  showStatus(`Importing ${file.name}...`);
  try {
    const data = await gql(M_IMPORT, { fileName: file.name, content: await file.text() });
    const { batch, alreadyImported } = data.importSettlement;
    showStatus(
      alreadyImported
        ? `${file.name} was already imported. Showing the existing batch.`
        : `${file.name} imported: ${batch.matchedCount} matched, ${batch.discrepancyCount} to review.`,
      "ok",
    );
    state.kind = null;
    state.openOnly = false;
    await loadBatches(batch.id);
  } catch (error) {
    showStatus(`${file.name} was not imported: ${error.message}`, "error");
  } finally {
    input.disabled = false;
    label.removeAttribute("aria-disabled");
  }
});

loadBatches();
