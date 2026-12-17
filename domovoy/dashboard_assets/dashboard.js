const $ = id => document.getElementById(id);
let data;
let selectedName;
let panel = "configuration";
let saving = false;
const changes = new Map();

function title(name) {
  return name.replaceAll("_", " ").replace(/\b\w/g, letter => letter.toUpperCase());
}

function node(tag, value) {
  const element = document.createElement(tag);
  if (value !== undefined) element.textContent = value;
  return element;
}

function selectedApp() {
  return data?.apps.find(app => app.name === selectedName);
}

function renderApps() {
  $("apps").replaceChildren(...data.apps.map(app => {
    const button = node("button", title(app.name));
    button.type = "button";
    button.setAttribute("aria-current", String(app.name === selectedName));
    button.addEventListener("click", () => {
      if (app.name === selectedName || saving) return;
      if (changes.size && !window.confirm("Discard your unsaved changes?")) return;
      changes.clear();
      selectedName = app.name;
      $("status").textContent = "";
      renderApps();
      renderFields();
      renderStates();
    });
    return button;
  }));
}

function renderFields() {
  const app = selectedApp();
  $("title").textContent = app ? title(app.name) : "App configuration";
  $("fields").replaceChildren();
  const groups = new Map();
  for (const field of app?.fields ?? []) {
    const group = field.group ?? "App settings";
    if (!groups.has(group)) {
      const fieldset = node("fieldset");
      fieldset.append(node("legend", group));
      $("fields").append(fieldset);
      groups.set(group, fieldset);
    }

    const caption = field.label ?? title(field.path.join(" / "));
    const groupFields = groups.get(group);
    function record(value) {
      if (JSON.stringify(value) === JSON.stringify(field.value)) changes.delete(field.key);
      else changes.set(field.key, value);
      $("save").disabled = !changes.size || saving;
    }

    if (field.control) {
      const label = node("label");
      const input = node("input");
      const value = changes.get(field.key) ?? field.value;
      if (field.control === "interval") {
        input.type = "number";
        input.min = "1";
        input.step = "any";
        input.required = true;
        input.value = value / 60;
        input.addEventListener("input", () => {
          if (input.validity.valid) record(Math.round(input.valueAsNumber * 60));
        });
      } else {
        input.type = "checkbox";
        input.checked = value;
        input.addEventListener("change", () => record(input.checked));
      }
      label.append(node("span", caption), input);
      groupFields.append(label);
      continue;
    }

    const candidates = data.entities.filter(entity => entity.id.startsWith(field.domain + "."));
    candidates.sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));

    function picker(placeholder, choices) {
      const select = node("select");
      select.add(new Option(placeholder, ""));
      select.options[0].disabled = true;
      for (const entity of choices) {
        select.add(new Option(entity.name + " · " + entity.id, entity.id));
      }
      return select;
    }

    if (field.multiple) {
      const list = node("div");
      let values = changes.get(field.key) ?? field.value;
      function updateList(focus = false) {
        const rows = node("ul");
        rows.className = "recipients";
        for (const entity of values) {
          const row = node("li");
          const remove = node("button", "Remove");
          remove.type = "button";
          remove.setAttribute("aria-label", "Remove " + entity);
          remove.addEventListener("click", () => {
            values = values.filter(value => value !== entity);
            record(values);
            updateList(true);
          });
          const label = node("span", candidates.find(candidate => candidate.id === entity)?.name ?? entity);
          label.append(node("small", entity));
          row.append(label, remove);
          rows.append(row);
        }
        const label = node("label");
        const select = picker("Add an entity…", candidates.filter(entity => !values.includes(entity.id)));
        select.addEventListener("change", () => {
          values = [...values, select.value];
          record(values);
          updateList(true);
        });
        label.append(node("span", caption), select);
        list.replaceChildren(label, rows);
        if (focus) select.focus();
      }
      updateList();
      groupFields.append(list);
      continue;
    }

    const label = node("label");
    const select = picker("Choose an entity…", candidates);
    if (field.value && !candidates.some(entity => entity.id === field.value)) {
      select.add(new Option(field.value + " · unavailable", field.value));
    }
    select.value = changes.get(field.key) ?? field.value ?? "";
    select.addEventListener("change", () => record(select.value));
    label.append(node("span", caption), select);
    groupFields.append(label);
  }
  if (!groups.size) $("fields").append(node("p", "This app has no configurable settings."));
  $("save").disabled = !changes.size || saving;
}

function renderArtifacts() {
  const artifacts = selectedApp()?.artifacts ?? [];
  const container = $("artifacts");
  container.hidden = !artifacts.length;
  container.replaceChildren(node("h2", "App artifacts"));
  const entities = new Map((data?.entities ?? []).map(entity => [entity.id, entity]));
  const list = node("dl");
  for (const artifact of artifacts) {
    const name = node("dt", artifact.label);
    name.append(node("small", artifact.entity_id));
    list.append(name, node("dd", entities.get(artifact.entity_id)?.state ?? "Unavailable"));
  }
  container.append(list);
}

function renderStates() {
  renderArtifacts();
  const app = selectedApp();
  const ids = new Set([
    ...(app?.artifacts ?? []).map(artifact => artifact.entity_id),
    ...(app?.fields ?? []).filter(field => field.domain)
      .flatMap(field => field.multiple ? field.value : [field.value]).filter(Boolean),
  ]);
  const entities = new Map((data?.entities ?? []).map(entity => [entity.id, entity]));
  $("states").replaceChildren(...[...ids].map(id => {
    const entity = entities.get(id);
    const row = node("tr");
    const name = node("td", entity?.name ?? id);
    if (entity && entity.name !== id) name.append(node("small", id));
    row.append(name, node("td", entity ? [entity.state, entity.unit].filter(Boolean).join(" ") : "Unavailable"),
               node("td", entity?.updated ? new Date(entity.updated).toLocaleString() : "—"));
    return row;
  }));
}

async function refresh(rebuild = false) {
  const response = await fetch("/api/overview");
  if (!response.ok) throw new Error("Dashboard unavailable");
  data = await response.json();
  $("connection").textContent = "Home Assistant connected";
  if (!selectedApp()) {
    selectedName = data.apps[0]?.name;
    rebuild = true;
  }
  if (rebuild) {
    renderApps();
    renderFields();
  }
  renderStates();
  if (panel === "activity") {
    const response = await fetch("/api/activity");
    if (response.ok) {
      const {lines} = await response.json();
      $("logs").textContent = lines.join("\n") || "No activity recorded.";
    }
  }
}

for (const button of document.querySelectorAll("[data-panel]")) {
  button.addEventListener("click", () => {
    panel = button.dataset.panel;
    for (const tab of document.querySelectorAll("[data-panel]")) {
      const active = tab.dataset.panel === panel;
      tab.setAttribute("aria-pressed", String(active));
      $(tab.dataset.panel).hidden = !active;
    }
    refresh().catch(() => { $("connection").textContent = "Reconnecting"; });
  });
}

$("form").addEventListener("submit", async event => {
  event.preventDefault();
  if (saving || !changes.size) return;
  saving = true;
  $("save").disabled = true;
  const csrf = data.csrf;
  let accepted = false;
  try {
    const response = await fetch("/api/apps/" + encodeURIComponent(selectedName), {
      method: "PUT",
      headers: {"Content-Type": "application/json", "X-Domovoy-CSRF": csrf},
      body: JSON.stringify(Object.fromEntries(changes)),
    });
    if (!response.ok) throw new Error(await response.text());
    accepted = true;
    changes.clear();
    $("status").textContent = "Saved. Waiting for Domovoy to reload…";
    for (let attempt = 0; attempt < 30; attempt++) {
      await new Promise(resolve => setTimeout(resolve, 1000));
      try {
        await refresh(true);
        if (data.csrf !== csrf) {
          $("status").textContent = "Configuration applied.";
          return;
        }
      } catch {
        $("connection").textContent = "Reconnecting";
      }
    }
    $("status").textContent = "Saved. Domovoy has yet to reconnect.";
  } catch (error) {
    $("status").textContent = error.message;
  } finally {
    saving = false;
    $("save").disabled = !changes.size || accepted;
  }
});

refresh(true).catch(() => { $("connection").textContent = "Reconnecting"; });
setInterval(() => {
  if (!saving) refresh().catch(() => { $("connection").textContent = "Reconnecting"; });
}, 5000);
