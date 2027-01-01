// Runs the unchanged production script with a small isolated DOM test double.
// Part 01. Test inputs and template
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const path = require("node:path");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const rootPath = path.resolve(__dirname, "..");
const template = input.template;

// Part 02. Simulated page elements
let focused = null;
class Element {
  constructor(tag = "div") {
    this.tagName = tag;
    this.attrs = {};
    this.children = [];
    this.listeners = {};
    this.style = {};
    this.className = "";
    this.disabled = false;
  }
  get classList() {
    return {
      contains: (c) => this.className.split(/\s+/).includes(c),
      toggle: (c, force) => {
        const set = new Set(this.className.split(/\s+/).filter(Boolean));
        if (force) set.add(c);
        else set.delete(c);
        this.className = [...set].join(" ");
      },
    };
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
  }
  getAttribute(k) {
    return this.attrs[k] ?? null;
  }
  hasAttribute(k) {
    return Object.hasOwn(this.attrs, k);
  }
  removeAttribute(k) {
    delete this.attrs[k];
  }
  appendChild(e) {
    e.parent = this;
    this.children.push(e);
    return e;
  }
  remove() {
    this.parent.children = this.parent.children.filter((e) => e !== this);
  }
  focus() {
    focused = this;
  }
  addEventListener(k, f) {
    (this.listeners[k] ??= []).push(f);
  }
  querySelector(selector) {
    if (selector === "button") return this.children.find((e) => e.tagName === "button");
    return this.children.find((e) => e.classList.contains(selector.slice(1))) || null;
  }
  emit(event, details = {}) {
    if (this.disabled) return;
    for (const fn of this.listeners[event] || []) fn({ target: this, ...details });
  }
}
const elements = {};
// Read initial IDs, attributes from the actual template.
for (const match of template.matchAll(/<([a-z0-9]+)\b([^>]*\bid="([^"]+)"[^>]*)>/g)) {
  const e = new Element(match[1]);
  for (const a of match[2].matchAll(/([\w-]+)="([^"]*)"/g)) e.setAttribute(a[1], a[2]);
  e.className = e.getAttribute("class") || "";
  if (/\binert\b/.test(match[2])) e.setAttribute("inert", "");
  e.disabled = /\bdisabled\b/.test(match[2]);
  elements[match[3]] = e;
}
const get = (id) => elements["ph-chatbot-" + id];
const root = elements["ph-chatbot"];
assert.equal(root.getAttribute("data-ph-chat-url"), "/chatbot/message");
assert.match(template, /<form[^>]*id="ph-chatbot-form"[^>]*>[^]*?<button[^>]*type="submit"/);
assert.equal(get("input").getAttribute("maxlength"), "1000");
get("form").appendChild(new Element("button"));
const document = new Element();
document.querySelector = (selector) => (selector === "[data-ph-chatbot]" ? root : null);
document.getElementById = (id) => elements[id] || null;
document.createTextNode = (textContent) => ({ tagName: "#text", textContent });
document.createElement = (tag) => new Element(tag);
// Part 03. Mock browser and server responses
const calls = [];
const window = {
  innerWidth: 1200,
  innerHeight: 900,
  setTimeout: (fn, ms) => {
    if (ms === 200) fn();
    return 1;
  },
  clearTimeout: () => {},
};
// Supply one simulated server response per submission. No model calls are made.
let mockReply;
const fetch = async (url, options) => {
  assert.equal(url, "/chatbot/message");
  assert.equal(options.method, "POST");
  calls.push(JSON.parse(options.body));
  if (mockReply instanceof Error) throw mockReply;
  return { ok: true, json: async () => ({ reply: mockReply }) };
};
vm.runInNewContext(fs.readFileSync(path.join(rootPath, "static/js/chatbot.js"), "utf8"), {
  document,
  window,
  fetch,
  AbortController,
  setTimeout,
  clearTimeout,
  localStorage: { getItem: () => null, setItem: () => {} },
});
// Part 04. Chat interactions and assertions
async function ask(value, reply) {
  mockReply = reply;
  get("input").value = value;
  await get("form").listeners.submit[0]({ preventDefault() {} });
}
(async () => {
  get("toggle").emit("click");
  assert.equal(get("panel").getAttribute("aria-hidden"), "false");
  assert.equal(focused, get("input"));
  await ask("   ");
  assert.equal(calls.length, 0);
  const question = "How often should I brush my cat’s fur?";
  const careReply = "What type of coat does your cat have?";
  await ask(question, careReply);
  assert.deepEqual(calls, [{ message: question }]);
  const sitterQuestion = "How do I find a sitter?";
  const sitterReply = "1. Open Services.\n2. Click Create service.";
  await ask(sitterQuestion, sitterReply);
  const steps = get("messages").children[3].children[0].children;
  assert.equal(steps[0].textContent, "1. Open Services.");
  assert.equal(steps[1].tagName, "br");
  assert.equal(steps[2].textContent, "2. Click Create service.");
  assert.deepEqual(calls[1], { message: sitterQuestion });

  const markup = "<script>bad</script>";
  await ask("Show a sample", markup);
  const text = get("messages").children[5].children[0].children[0];
  assert.equal(text.tagName, "#text");
  assert.equal(text.textContent, markup);

  await ask("Where do I check applications?", "1. Open Applications.");
  await ask("Retry me", new Error("offline"));
  assert.deepEqual(calls[4], { message: "Retry me" });
  assert.equal(get("input").value, "Retry me");
  assert.equal(get("form").querySelector("button").disabled, false);
  get("close").emit("click");
  assert.equal(get("panel").getAttribute("aria-hidden"), "true");
  assert.equal(focused, get("toggle"));
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
