"use strict";

const $ = id => document.getElementById(id);
const isLive = new URLSearchParams(location.search).get("live") === "1";
const scenes = ["拍摄邀约", "广告授权", "署名展出"];
const feedback = { "-1": "后悔", "0": "未知", "1": "满意" };
const seconds = ms => (ms / 1000).toFixed(1) + " 秒";

const tokenCount = n => n.toLocaleString("zh-CN");
const clone = value => JSON.parse(JSON.stringify(value));
let sample;

function add(parent, tag, text = "", cls = "") {
  const node = document.createElement(tag);
  node.className = cls;
  node.textContent = text;
  parent.append(node);
  return node;
}

function avatar(parent, index) {
  const svgNS = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(svgNS, "svg");
  icon.setAttribute("class", "avatar tone" + index);
  icon.setAttribute("viewBox", "0 0 100 100");
  icon.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(svgNS, "use");
  use.setAttribute("href", "#person");
  icon.append(use);
  parent.append(icon);
}

function readProfile(card, person) {
  const details = add(card, "details", "", "profile");
  add(details, "summary", "人物设定 · 画像与经历");
  add(details, "h4", "小传");
  add(details, "p", person.bio);
  if (person.priorities) {
    add(details, "h4", "看重的事");
    add(details, "p", person.priorities);
  }
  if (person.voice) {
    add(details, "h4", "说话习惯或原话");
    add(details, "p", person.voice);
  }
  add(details, "h4", "六维偏好");
  add(details, "p", "每项从 0 到 100，数值越高越重视。", "sub");
  sample.axes.forEach((axis, i) => {
    const row = add(details, "div", axis, "axis");
    const bar = add(row, "progress");
    bar.max = 100;
    bar.value = person.weights[i];
    bar.setAttribute("aria-label", axis);
    add(row, "span", bar.value);
  });
  add(details, "h4", "过往经历 · " + person.memories.length + " 条");
  for (const m of person.memories) {
    add(details, "p", [m.topic, m.choice, m.feedback ? "事后" + feedback[m.feedback] : "感受未知"].filter(Boolean).join(" · "), "sub");
    add(details, "p", m.text);
  }
}

function rawData(card, label, value, cls) {
  const details = add(card, "details");
  add(details, "summary", label);
  add(details, "pre", JSON.stringify(value, null, 2), cls);
}

function renderTurn(container, turn, people, round) {
  const message = add(container, "div", "", "message");
  let label = "第 " + round + " 轮 · " + (isLive ? "你发给三人的消息" : "朋友发来的消息");
  if (turn.run) label += " · 用时 " + seconds(turn.run.ms);
  add(message, "p", label, "byline");
  add(message, "p", turn.text, "question");
  if (isLive && turn.usage) {
    const u = turn.usage;
    const quantity = u.unreported || u.input == null || u.output == null
      ? "本轮未返回 token 用量"
      : "输入 " + tokenCount(u.input) + " ＋ 输出 " + tokenCount(u.output) + " token";
    add(message, "p", quantity, "sub usage");
  }
  const heading = add(container, "div", "", "line voice-heading");
  add(heading, "h2", "三人的模拟原话");
  add(heading, "p", isLive
    ? "每个人只收到本人的资料、自己的发言和你的消息。"
    : "虚构人物分别作答。展开人物设定，看看他们各自在意什么。", "sub");
  const voices = add(container, "div", "", "voices");
  for (const answer of turn.answers) {
    const person = people.find(p => p.id === answer.id);
    const card = add(voices, "article", "", "voice tone" + answer.avatar);
    const speaker = add(card, "div", "", "speaker");
    avatar(speaker, answer.avatar);
    const identity = add(speaker, "div");
    add(identity, "h3", answer.name);
    if (answer.role) add(identity, "p", answer.role, "role");
    if (turn.run?.calls?.[answer.id]) add(speaker, "span", seconds(turn.run.calls[answer.id].ms), "duration");
    add(card, "blockquote", answer.speech, "speech");
    readProfile(card, person);
    if (turn.materials && turn.reply) {
      rawData(card, "本轮独立输入资料（JSON）", turn.materials[answer.id], "raw-input");
      rawData(card, "模型返回的原文（JSON）", turn.reply[answer.id], "raw-reply");
    }
  }
}

function startReplay() {
  const buttons = [...$("steps").children];
  let index = 0;
  function select(i, move = false) {
    index = i;
    buttons.forEach((button, j) => {
      if (j === i) button.setAttribute("aria-current", "step");
      else button.removeAttribute("aria-current");
    });
    $("playback").replaceChildren();
    renderTurn($("playback"), sample.turns[i], sample.people, i + 1);
    $("previous").disabled = !i;
    $("next").hidden = i === buttons.length - 1;
    $("own").hidden = !$("next").hidden;
    if (move) {
      buttons[i].focus({ preventScroll: true });
      $("steps").scrollIntoView({ block: "start" });
    }
  }
  buttons.forEach((button, i) => {
    button.onclick = () => select(i);
  });
  $("previous").onclick = () => select(index - 1, true);
  $("next").onclick = () => select(index + 1, true);
  select(0);
  $("replay").hidden = false;
}

// Keep the draft separate from the people used in earlier turns.
let people, current = null;
function edited() {
  $("error").textContent = "";
  updateControls();
}

function textField(parent, item, key, title, max, rows, hint, refresh) {
  const label = add(parent, "label", title);
  const field = add(label, rows === 1 ? "input" : "textarea");
  if (rows === 1) field.type = "text";
  else field.rows = rows;
  field.autocomplete = "off";
  field.maxLength = max;
  field.placeholder = hint;
  field.value = item[key] || "";
  field.required = ["name", "bio", "text"].includes(key);
  field.oninput = () => {
    item[key] = field.value;
    if (refresh) refresh();
    edited();
  };
  return field;
}

function choice(parent, item, key, title, options) {
  const label = add(parent, "label", title);
  const select = add(label, "select");
  select.autocomplete = "off";
  options.forEach(([value, name]) => add(select, "option", name).value = value);
  select.value = item[key];
  select.onchange = () => {
    item[key] = key === "feedback" ? Number(select.value) : select.value;
    edited();
  };
}

function preferenceEditor(parent, person) {
  const prefs = add(parent, "div", "", "preferences");
  add(prefs, "b", "六维偏好");
  add(prefs, "p", "各项独立，0 最低、100 最高。数值只表示重视程度。", "sub");
  sample.axes.forEach((axis, i) => {
    const row = add(prefs, "label", axis, "axis slide");
    const range = add(row, "input");
    const value = add(row, "span", person.weights[i]);
    range.type = "range";
    range.autocomplete = "off";
    range.min = 0;
    range.max = 100;
    range.step = 1;
    range.value = person.weights[i];
    range.setAttribute("aria-label", axis);
    range.oninput = () => {
      person.weights[i] = range.valueAsNumber;
      value.textContent = range.value;
      edited();
    };
  });
}

function memoryEditor(parent, person, refresh) {
  const list = add(parent, "div");
  const button = add(parent, "button", "", "add");
  function render() {
    list.replaceChildren();
    person.memories.forEach((memory, i) => {
      const box = add(list, "div", "", "memory");
      const row = add(box, "div", "", "line");
      add(row, "b", "经历 " + (i + 1));
      add(row, "button", "移除").onclick = () => {
        person.memories.splice(i, 1);
        render();
        edited();
        button.focus();
      };
      const meta = add(box, "div", "", "identity");
      choice(meta, memory, "topic", "领域", sample.topics.map(t => [t, t]));
      choice(meta, memory, "feedback", "事后感受", [[0, "未知"], [1, "满意"], [-1, "后悔"]]);
      textField(box, memory, "text", "经历与结果", 400, 3, "发生了什么？后来怎样了？");
      textField(box, memory, "choice", "当时的行动（可选）", 80, 1, "那一次做了什么选择？");
    });
    button.disabled = person.memories.length >= 12;
    button.textContent = button.disabled ? "最多 12 条经历" : "＋ 补充经历";
    refresh();
  }
  button.onclick = () => {
    person.memories.push({ topic: sample.topics[0], text: "", choice: "", feedback: 0 });
    render();
    edited();
    list.lastElementChild.querySelector("textarea").focus();
  };
  render();
}

function drawPeople() {
  $("cast").replaceChildren();
  for (const person of people) {
    const details = add($("cast"), "details");
    const title = add(details, "summary");
    const refresh = () => {
      title.textContent = [person.name.trim() || "未命名", person.role, person.memories.length + " 条经历"]
        .filter(Boolean).join(" · ");
    };
    const identity = add(details, "div", "", "identity");
    textField(identity, person, "name", "姓名", 24, 1, "人物称呼", refresh);
    textField(identity, person, "role", "身份或特点", 40, 1, "可留空", refresh);
    textField(details, person, "bio", "小传", 450, 4, "做什么工作？最近生活里发生了什么？");
    textField(details, person, "priorities", "看重的事（可选）", 240, 2, "什么值得多花时间？什么情况会例外？");
    textField(details, person, "voice", "说话习惯或原话（可选）", 240, 2, "写一句这个人常说的话。");
    preferenceEditor(details, person);
    memoryEditor(details, person, refresh);
  }
}

function useSample() {
  people = clone(sample.people);
  current = null;
  $("scene").value = sample.samples[0];
  $("consent").checked = false;
  $("results").replaceChildren();
  $("status").textContent = "";
  $("error").textContent = "";
  drawPeople();
}

function showResult(result) {
  const history = document.createDocumentFragment();
  for (let i = result.turns.length - 1; i >= 0; i--) {
    renderTurn(add(history, "section"), result.turns[i], result.people, i + 1);
  }
  current = result;
  people = clone(result.people);
  drawPeople();
  $("scene").value = "";
  $("results").replaceChildren(history);
  $("status").textContent = "已完成 " + result.turns.length + " 轮，最新回答在下方。";
  $("results").firstElementChild.scrollIntoView({ block: "start" });
}

let config = null;
let busy = false;

function apiDraft() {
  const base = $("apiBase").value.trim();
  const model = $("apiModel").value.trim();
  const key = $("apiKey").value.trim();
  let url;
  try { url = new URL(base); } catch { /* incomplete input */ }
  if (!url || !/^https:\/\/[^/]/i.test(base) || url.protocol !== "https:" || url.port ||
      url.username || url.password || !/^[!-~]{9,512}$/.test(base) || /[\\?#@%]/.test(base) ||
      (!url.hostname.includes(".") && !url.hostname.startsWith("[")) ||
      /(^|\.)(localhost|local|internal)\.?$/i.test(url.hostname) ||
      /^\[::1?\]$/.test(url.hostname) ||
      (/^\d+\.\d+\.\d+\.\d+$/.test(url.hostname) &&
        /^(?:127\.|0\.|10\.|169\.254\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)/.test(url.hostname))) {
    return { problem: "请填写公网 HTTPS 地址，使用 443 端口，不含用户名、参数或片段。" };
  }
  if (!model || [...model].length > 192 || /[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(model)) {
    return { problem: "请填写有效的模型名称。" };
  }
  if (key.length >= 8 && (base.includes(key) || model.includes(key))) {
    return { problem: "地址或模型名称中不能包含密钥。" };
  }
  const target = "密钥接收域名 " + url.hostname + " · 模型 " + model;
  if (!/^[A-Za-z0-9_.~+/=-]{8,512}$/.test(key)) return { target, problem: "请填写 8 至 512 个字符的 API Key，不能含空格。" };
  if (location.protocol !== "https:" && !["127.0.0.1", "localhost", "[::1]"].includes(location.hostname)) {
    return { problem: "请使用本机提供的网址打开此页。" };
  }
  return { target, api: { base, model } };
}

function selectedModel() {
  if ($("useApi").checked) return apiDraft();
  if (!config?.configured) return { problem: "请先配置默认模型，或展开「自定义 API」填写接口。" };
  return { target: config.host + " · 模型 " + config.model };
}

function resetApiInput(clearKey) {
  if (clearKey) $("apiKey").value = "";
  $("consent").checked = false;
  $("apiTestStatus").textContent = "";
  $("apiTestStatus").classList.remove("error");
  $("error").textContent = "";
  updateControls();
}

function updateControls() {
  const custom = $("useApi").checked;
  const model = selectedModel();
  const changed = current && JSON.stringify(current.people) !== JSON.stringify(people);
  const n = current?.turns.length || 0;
  const canContinue = !!current && !changed && n < 8;
  const canRun = !busy && !model.problem && $("consent").checked;

  $("apiFields").hidden = !custom;
  $("refresh").disabled = $("useApi").disabled = busy;
  $("apiBase").disabled = $("apiModel").disabled = $("apiKey").disabled = busy || !custom;
  $("clearApi").disabled = busy || !$("apiKey").value;
  $("apiTarget").textContent = custom ? [model.target, model.problem].filter(Boolean).join("。") : "";
  $("testApi").disabled = busy || !!model.problem;
  $("billing").textContent = model.target ? model.target + "。每轮请求 3 次，可能产生费用。" : "";
  $("cast").disabled = $("scene").disabled = $("consent").disabled = busy;
  $("reset").disabled = busy;
  for (const chip of $("chips").children) chip.disabled = busy;
  $("count").textContent = $("scene").value.length + " / 500";
  $("run").disabled = !canRun;
  $("follow").disabled = !canRun || !canContinue;
  $("follow").classList.toggle("primary", canContinue);
  $("run").classList.toggle("primary", !canContinue);

  let hint = "";
  if (!busy) {
    if (model.problem) hint = model.problem;
    else if (changed) hint = "人物资料已改动，请开始新模拟。下方保留此前的回答。";
    else if (n >= 8) hint = "对话已满 8 轮，请开始新模拟。";
    else if (!$("consent").checked) hint = "请核对模型并勾选上方确认。";
    else if (n) hint = "追加对话会带上前 " + n + " 轮记录。开始新模拟会重新提问。";
  }
  $("hint").textContent = hint;
}

async function fetchLocal(path, body) {
  const options = {
    mode: "same-origin", redirect: "error", cache: "no-store", credentials: "omit",
    referrerPolicy: "same-origin"
  };
  if (body) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json", "X-PersonaLab": "1" };
    // The key is never part of the JSON data or the request URL.
    if (body.api) options.headers["X-Portrait-Api-Key"] = $("apiKey").value.trim();
    options.body = JSON.stringify(body);
  }
  let response, data;
  try {
    response = await fetch(path, options);
    data = await response.json();
  } catch {
    throw new Error("无法读取本机服务的响应，请检查运行窗口。");
  }
  if (!response.ok) throw new Error(data.message || "请求未完成，请检查模型设置。");
  return data;
}

function safeMessage(message, fallback) {
  const key = $("apiKey").value.trim();
  return typeof message === "string" && message && !(key && message.includes(key)) ? message : fallback;
}

async function readConfig() {
  if (busy) return;
  busy = true;
  resetApiInput(false);
  $("configStatus").textContent = "正在读取本机配置…";
  $("modelInfo").textContent = "";
  try {
    config = await fetchLocal("./api/config");
    $("configStatus").textContent = config.configured ? "默认模型" : "尚未配置默认模型";
    $("modelInfo").textContent = config.configured
      ? config.model + " · " + config.host
      : "可直接填写下方 API。若使用 config.local.json 或环境变量，请配置后重启程序。";
  } catch (error) {
    config = null;
    $("configStatus").textContent = "无法读取默认模型";
    $("modelInfo").textContent = safeMessage(error.message, "请检查本机配置。");
  } finally {
    if (!config?.configured) $("apiSettings").open = true;
    busy = false;
    updateControls();
  }
}

async function testApi() {
  const model = selectedModel();
  if (busy || model.problem) return;
  busy = true;
  updateControls();
  const status = $("apiTestStatus");
  status.classList.remove("error");
  status.textContent = "正在测试连接…";
  try {
    const test = await fetchLocal("./api/test", model.api ? { api: model.api } : {});
    const time = Number.isFinite(test.ms) ? " · " + test.ms + " 毫秒" : "";
    status.textContent = safeMessage(test.message, "连接成功") + time;
  } catch (error) {
    status.textContent = safeMessage(error.message, "请检查 API 地址、模型名称和密钥。");
    status.classList.add("error");
  } finally {
    busy = false;
    updateControls();
  }
}

async function submit(append) {
  updateControls();
  if ($(append ? "follow" : "run").disabled) return;
  if (!$("scene").value.trim()) {
    $("error").textContent = "请输入情境、问题或补充消息。";
    $("scene").focus();
    return;
  }
  const invalid = [...$("cast").querySelectorAll("[required]")].find(field => !field.value.trim());
  if (invalid) {
    invalid.closest("details").open = true;
    invalid.focus();
    $("error").textContent = "请补全人物姓名、小传和已添加的经历，或移除空白经历。";
    return;
  }
  const model = selectedModel();
  const body = {
    people,
    text: $("scene").value,
    prev: append ? current.receipt : "",
    consent: $("consent").checked
  };
  if (model.api) body.api = model.api;
  busy = true;
  updateControls();
  $("error").textContent = "";
  $("status").textContent = "三个人正在分别作答，请保持页面打开…";
  try {
    const result = await fetchLocal("./api/turn", body);
    showResult(result);
  } catch (error) {
    $("status").textContent = current ? "已保留上次的回答。" : "";
    $("error").textContent = safeMessage(error.message, "本轮未完成，请核对设置。");
  } finally {
    busy = false;
    updateControls();
  }
}

function startLive() {
  document.title = "自由模拟 · PersonaLab 人物模拟";
  $("useApi").checked = false;
  $("apiBase").value = $("apiModel").value = $("apiKey").value = "";
  useSample();
  $("live").hidden = false;
  sample.samples.forEach((text, index) => {
    add($("chips"), "button", scenes[index]).onclick = () => {
      $("scene").value = text;
      edited();
      $("scene").focus();
    };
  });
  $("scene").oninput = edited;
  $("consent").onchange = updateControls;
  $("run").onclick = () => submit(false);
  $("follow").onclick = () => submit(true);
  $("refresh").onclick = readConfig;
  $("testApi").onclick = testApi;
  $("useApi").onchange = $("apiBase").oninput = $("clearApi").onclick = () => resetApiInput(true);
  $("apiKey").oninput = $("apiModel").oninput = () => resetApiInput(false);
  $("reset").onclick = () => {
    useSample();
    $("status").textContent = "已恢复三位示例人物和第一轮消息。";
    updateControls();
  };
  window.addEventListener("pagehide", () => {
    $("apiKey").value = "";
    $("consent").checked = false;
  });
  window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
  readConfig();
}

async function start() {
  const navigation = $(isLive ? "liveLink" : "replayLink");
  navigation.setAttribute("aria-current", "page");
  navigation.removeAttribute("href");
  try {
    sample = await fetchLocal("./sample.json");
    if (isLive) startLive();
    else startReplay();
    $("loading").hidden = true;
  } catch {
    $("loading").textContent = "无法载入人物。请从本机服务打开页面，再刷新重试。";
  }
}
start();
