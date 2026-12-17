const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(
  path.join(__dirname, "static/training/physical_session_form.js"),
  "utf8",
);

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function createElement(attributes = {}) {
  const listeners = {};
  return {
    attributes,
    dataset: attributes,
    disabled: false,
    listeners,
    replaceChildren(...children) {
      this.children = children;
    },
    addEventListener(name, callback) {
      (listeners[name] ??= []).push(callback);
    },
    emit(name) {
      return Promise.all(
        (listeners[name] ?? []).map((callback) => callback()),
      );
    },
  };
}

function createUi(fetchImpl) {
  const form = createElement({
    trainerOptionsUrl: "http://example.test/training/physical-sessions/trainer-options/",
    trainerLoading: "Loading",
    trainerPlaceholder: "Select",
    trainerEmpty: "Empty",
    trainerError: "Failed",
    trainerUnselected: "Choose version",
  });
  const version = createElement();
  version.value = "";
  const trainer = createElement();
  trainer.value = "";
  const help = createElement();
  help.textContent = "Initial";
  form.querySelector = (selector) => {
    if (selector === "#id_version") return version;
    if (selector === "#id_trainer") return trainer;
    return null;
  };
  const document = {
    querySelector: (selector) => selector === "form[data-trainer-options-url]" ? form : null,
    getElementById: (id) => id === "id_trainer_helptext" ? help : null,
  };

  class Option {
    constructor(label, value) {
      this.text = label;
      this.value = value;
    }
  }
  class AbortController {
    constructor() {
      this.signal = {};
    }
    abort() {
      this.aborted = true;
    }
  }

  vm.runInNewContext(source, {
    document,
    window: { location: { href: "http://example.test/physical-sessions/new/" } },
    URL,
    Option,
    AbortController,
    fetch: fetchImpl,
  });

  return { form, version, trainer, help };
}

test("version change refreshes trainer choices successfully", async () => {
  const ui = createUi(async (url) => {
    assert.equal(url.searchParams.get("version_id"), "12");
    return {
      ok: true,
      json: async () => ({ results: [{ id: 7, label: "Trainer Seven" }] }),
    };
  });
  ui.version.value = "12";
  await ui.version.emit("change");
  assert.equal(ui.trainer.disabled, false);
  assert.equal(ui.trainer.children.length, 2);
  assert.equal(ui.trainer.children[1].value, "7");
  assert.equal(ui.help.textContent, "");
});

test("version change renders an empty result safely", async () => {
  const ui = createUi(async () => ({
    ok: true,
    json: async () => ({ results: [] }),
  }));
  ui.version.value = "12";
  await ui.version.emit("change");
  assert.equal(ui.trainer.disabled, true);
  assert.equal(ui.trainer.children.length, 1);
  assert.equal(ui.help.textContent, "Empty");
});

test("failed trainer refresh preserves an actionable status", async () => {
  const ui = createUi(async () => ({ ok: false }));
  ui.version.value = "12";
  await ui.version.emit("change");
  assert.equal(ui.trainer.disabled, true);
  assert.equal(ui.help.textContent, "Failed");
});

test("an older stale response cannot overwrite a newer version response", async () => {
  const older = deferred();
  let call = 0;
  const ui = createUi(async () => {
    call++;
    if (call === 1) return older.promise;
    return {
      ok: true,
      json: async () => ({ results: [{ id: 22, label: "New Trainer" }] }),
    };
  });

  ui.version.value = "12";
  const olderChange = ui.version.emit("change");
  ui.version.value = "13";
  await ui.version.emit("change");
  assert.equal(ui.trainer.children[1].value, "22");

  older.resolve({
    ok: true,
    json: async () => ({ results: [{ id: 11, label: "Old Trainer" }] }),
  });
  await olderChange;
  assert.equal(ui.trainer.children[1].value, "22");
});
