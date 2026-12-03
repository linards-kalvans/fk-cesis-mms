/* Minimal DOM harness for static/admin_hub/agreement_pdf.js.
 *
 * stdin:  {"tree": <DOM tree>, "actions": [...], "responses": [...]}
 * argv[2]: path to agreement_pdf.js
 * stdout: JSON snapshot after the actions.
 *
 * No npm dependency. It implements only the DOM/fetch/timer surface the
 * shipped script uses, so the regression exercises real submit/poll handling
 * rather than matching source strings.
 */
"use strict";

const fs = require("fs");
const vm = require("vm");

const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const VOID = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"]);

function decode(value) {
  return String(value)
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, "&");
}

class ClassList {
  constructor(element) { this.element = element; }
  tokens() {
    return (this.element.getAttribute("class") || "").split(/\s+/).filter(Boolean);
  }
  contains(token) { return this.tokens().includes(token); }
}

class Element {
  constructor(tag, attrs) {
    this.tagName = String(tag || "").toUpperCase();
    this.attrs = Object.assign({}, attrs || {});
    this.children = [];
    this.parentNode = null;
    this.listeners = Object.create(null);
    this.classList = new ClassList(this);
    this.disabled = this.hasAttribute("disabled");
  }

  getAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
  }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  hasAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name); }
  removeAttribute(name) { delete this.attrs[name]; }

  get hidden() { return this.hasAttribute("hidden"); }
  set hidden(value) {
    if (value) this.setAttribute("hidden", "");
    else this.removeAttribute("hidden");
  }

  get href() { return this.getAttribute("href") || ""; }
  set href(value) { this.setAttribute("href", value); }

  get action() { return this.getAttribute("action") || ""; }

  get textContent() {
    return this.children.map((child) => (child.text !== undefined ? child.text : child.textContent)).join("");
  }
  set textContent(value) { this.children = [{ text: String(value) }]; }

  appendChild(child) {
    child.parentNode = this;
    this.children.push(child);
    return child;
  }

  addEventListener(type, handler) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(handler);
  }
  dispatch(type, event) {
    (this.listeners[type] || []).forEach((handler) => handler(event));
  }

  descendants() {
    const out = [];
    const walk = (node) => {
      node.children.forEach((child) => {
        if (child instanceof Element) {
          out.push(child);
          walk(child);
        }
      });
    };
    walk(this);
    return out;
  }

  querySelectorAll(selector) {
    return this.descendants().filter((node) => matches(node, selector));
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

class Root extends Element {
  constructor() {
    super("#root", {});
  }
}

function matchesSimple(element, selector) {
  let rest = selector.trim();
  const tag = rest.match(/^[a-zA-Z][\w-]*/);
  if (tag) {
    if (element.tagName !== tag[0].toUpperCase()) return false;
    rest = rest.slice(tag[0].length);
  }
  while (rest.length) {
    if (rest[0] === ".") {
      const token = rest.match(/^\.([\w-]+)/);
      if (!token || !element.classList.contains(token[1])) return false;
      rest = rest.slice(token[0].length);
      continue;
    }
    if (rest[0] === "[") {
      const token = rest.match(/^\[([\w-]+)(?:=(?:"([^"]*)"|'([^']*)'))?\]/);
      if (!token || !element.hasAttribute(token[1])) return false;
      const expected = token[2] !== undefined ? token[2] : token[3];
      if (expected !== undefined && element.getAttribute(token[1]) !== expected) return false;
      rest = rest.slice(token[0].length);
      continue;
    }
    return false;
  }
  return true;
}

function matches(element, selector) {
  return String(selector)
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean)
    .some((complex) => {
      const parts = complex.split(/\s+/).filter(Boolean);
      if (!parts.length || !matchesSimple(element, parts[parts.length - 1])) return false;
      let index = parts.length - 2;
      let node = element.parentNode;
      while (index >= 0) {
        if (!(node instanceof Element)) return false;
        if (matchesSimple(node, parts[index])) index -= 1;
        node = node.parentNode;
      }
      return true;
    });
}

function parseAttrs(raw) {
  const attrs = {};
  const re = /([\w-]+)(?:\s*=\s*"([^"]*)")?/g;
  let match;
  while ((match = re.exec(raw || ""))) {
    attrs[match[1]] = match[2] === undefined ? "" : decode(match[2]);
  }
  return attrs;
}

function appendText(parent, text) {
  if (text) parent.children.push({ text: decode(text) });
}

function parseFragment(html) {
  const container = new Element("#fragment", {});
  const stack = [container];
  const re = /<(\/)?([a-zA-Z][\w-]*)((?:\s+[^>]*?)?)(\/)?>/g;
  let last = 0;
  let match;
  while ((match = re.exec(html))) {
    appendText(stack[stack.length - 1], html.slice(last, match.index));
    const closing = Boolean(match[1]);
    const tag = match[2].toLowerCase();
    if (closing) {
      for (let index = stack.length - 1; index > 0; index -= 1) {
        if (stack[index].tagName === tag.toUpperCase()) {
          stack.length = index;
          break;
        }
      }
    } else {
      const element = new Element(tag, parseAttrs(match[3] || ""));
      stack[stack.length - 1].appendChild(element);
      if (!VOID.has(tag) && !match[4]) stack.push(element);
    }
    last = re.lastIndex;
  }
  appendText(stack[stack.length - 1], html.slice(last));
  return container;
}

function build(node) {
  if (node.text !== undefined) return { text: node.text };
  const element = new Element(node.tag, node.attrs);
  (node.children || []).forEach((child) => element.appendChild(build(child)));
  return element;
}

const root = new Root();
(payload.tree.children || []).forEach((node) => root.appendChild(build(node)));

const fetchCalls = [];
let responseIndex = 0;
const responses = payload.responses || [];
const timers = [];
let timerId = 0;

function nextResponse() {
  const spec = responses[Math.min(responseIndex, responses.length - 1)] || {
    ok: true,
    status: 200,
    json: {},
  };
  responseIndex += 1;
  return spec;
}

const sandbox = {
  console,
  document: root,
  FormData: function FormData(form) {
    this.form = form;
    this.entries = {};
  },
  parseInt,
  Promise,
  window: {
    fetch(url, options) {
      const method = (options && options.method) || "GET";
      fetchCalls.push({
        url: String(url),
        method: String(method).toUpperCase(),
        headers: (options && options.headers) || {},
      });
      const spec = nextResponse();
      const body = spec.json !== undefined ? spec.json : spec;
      return Promise.resolve({
        ok: spec.ok !== false,
        status: spec.status || 200,
        json() { return Promise.resolve(body); },
      });
    },
    setTimeout(callback, delay) {
      timerId += 1;
      timers.push({ id: timerId, callback, delay });
      return timerId;
    },
    clearTimeout(id) {
      const index = timers.findIndex((timer) => timer.id === id);
      if (index >= 0) timers.splice(index, 1);
    },
  },
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), sandbox, {
  filename: "agreement_pdf.js",
});

function submit(form) {
  const event = {
    target: form,
    defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; },
  };
  form.dispatch("submit", event);
  return event;
}

function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

async function tick() {
  const timer = timers.shift();
  if (timer) timer.callback();
  await flush();
  await flush();
}

(async function main() {
  const state = { lastSubmitDefaultPrevented: null };
  for (const action of payload.actions || []) {
    if (action.type === "submit") {
      const form = root.querySelector(action.selector);
      if (!form) throw new Error(`no form for ${action.selector}`);
      const event = submit(form);
      state.lastSubmitDefaultPrevented = event.defaultPrevented;
      await flush();
      await flush();
    } else if (action.type === "tick") {
      await tick();
    } else if (action.type === "flush") {
      await flush();
    } else {
      throw new Error(`unknown action ${action.type}`);
    }
  }

  function attr(selector, name) {
    const element = root.querySelector(selector);
    return element ? element.getAttribute(name) : null;
  }
  function hidden(selector) {
    const element = root.querySelector(selector);
    return element ? element.hidden : null;
  }
  function text(selector) {
    const element = root.querySelector(selector);
    return element ? element.textContent : null;
  }

  process.stdout.write(
    JSON.stringify({
      fetchCalls,
      fetchCount: fetchCalls.length,
      postCount: fetchCalls.filter((call) => call.method === "POST").length,
      getCount: fetchCalls.filter((call) => call.method === "GET").length,
      spinnerHidden: hidden("[data-pdf-spinner]"),
      downloadHidden: hidden("[data-pdf-download]"),
      downloadHref: attr("[data-pdf-download]", "href"),
      disabledDownloadHidden: hidden("[data-pdf-download-disabled]"),
      retryHidden: hidden('[data-pdf-action-form][data-pdf-action="retry_pdf"]'),
      generateHidden: hidden('[data-pdf-action-form][data-pdf-action="generate_pdf"]'),
      errorHidden: hidden("[data-pdf-error]"),
      errorText: text("[data-pdf-error]"),
      timeoutHidden: hidden("[data-pdf-timeout]"),
      timeoutText: text("[data-pdf-timeout]"),
      statusText: text("[data-pdf-status-label]"),
      statusRole: attr("[data-pdf-status]", "role"),
      statusAriaLive: attr("[data-pdf-status]", "aria-live"),
      signingDisabled: root
        .querySelectorAll("[data-signing-submit]")
        .map((button) => button.disabled),
      pendingCalloutHidden: hidden("[data-pdf-pending-callout]"),
      lastSubmitDefaultPrevented: state.lastSubmitDefaultPrevented,
      pendingTimers: timers.length,
    })
  );
})().catch((error) => {
  process.stderr.write(String(error && error.stack ? error.stack : error));
  process.exit(1);
});
