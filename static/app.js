const $ = id => document.getElementById(id);
const POINTS = 120;  // how many readings the app keeps
const BAND = 12.7;  // "Agrees" is this wide on each side of the line, in percent
let me, state, machines = [], selected = 0, view = "live", builtFor = "", rows = {}, marks = {};
let testError = "", showTruth = false, picked = "", lastSensor = null, sanadUrl = "";

function el(tag, text = "", parent, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;  // what people type never runs as HTML
  if (className) node.className = className;
  if (parent) parent.append(node);
  return node;
}

function svg(tag, attrs, parent, text = "") {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  node.textContent = text;
  parent.append(node);
  return node;
}

function setText(node, text) { if (node.textContent !== text) node.textContent = text; }
function setIcon(use, name) { if (use.dataset.name !== name) { use.dataset.name = name; use.setAttribute("href", "/static/icons.svg#" + name); } }
function icon(name, parent) {
  const use = svg("use", {}, svg("svg", {class: "icon", "aria-hidden": "true"}, parent));
  setIcon(use, name);
  return use;
}
const isManager = () => ["engineer", "supervisor"].includes(me.role);
const show = (sensor, value) => `${value.toFixed(sensor.digits)} ${sensor.unit}`.trim();
const isNarrow = () => matchMedia("(max-width:760px)").matches;  // here the numbers are a list, not part of the picture
const inSentence = name => name.slice(1) === name.slice(1).toLowerCase() ? name[0].toLowerCase() + name.slice(1) : name;

// The first match wins. The names can be English or Arabic, and the unit helps when the name does not.
const SENSOR_ICONS = [["temperature", /temp|heat|حرار|°[cf]/i], ["pressure", /press|ضغط|^(bar|psi|kpa|mpa)$/i], ["vibration", /vibr|اهتزاز|^mm\/s$/i],
  ["air", /\bair\b|هواء/i], ["flow", /flow|تدفق|^(m³|l)\//i], ["speed", /speed|سرع|^rpm$/i],
  ["electric", /current|volt|power|تيار|جهد|كهرب|^(m?a|k?v|k?w)$/i], ["level", /level|مستوى|منسوب/i]];
const MACHINE_ICONS = [["pump", /pump|مضخ/i], ["compressor", /compressor|ضاغط|كمبر/i], ["saw", /\bsaw|منشار/i], ["lathe", /lathe|مخرط/i], ["conveyor", /conveyor|belt|سير/i]];
const sensorIcon = (name, unit) => SENSOR_ICONS.find(([, words]) => words.test(name) || words.test(unit))?.[0] || "sensor";
const machineIcon = name => MACHINE_ICONS.find(([, words]) => words.test(name))?.[0] || "machine";

// Number fields show Arabic digits on some computers, so these are text fields. Both kinds of digits work.
function readNumber(node) {
  const text = node.value.trim().replace(/[٠-٩]/g, digit => "٠١٢٣٤٥٦٧٨٩".indexOf(digit)).replace(/[٫,]/, ".");
  if (text !== "" && !Number.isFinite(Number(text))) throw new Error(`${node.value} is not a number.`);
  return text === "" ? null : Number(text);
}

// --- Talking to the app ---
async function api(url, method = "GET", body, type = "application/json") {
  const res = await fetch(url, {method, headers: body === undefined ? {} : {"Content-Type": type},
    body: body === undefined ? undefined : type === "application/json" ? JSON.stringify(body) : body});
  if (res.status === 401) { location.href = "/login"; throw new Error("Please log in"); }
  const data = await res.json().catch(() => ({}));
  if (res.ok) return data;
  const detail = data.detail, first = Array.isArray(detail) && detail[0];
  const error = new Error(typeof detail === "string" ? detail : first ? first.msg.replace("Value error, ", "") : "This did not work. Try again.");
  error.answered = true;
  error.status = res.status;
  throw error;
}

function ask(title, text, yes, canCancel = true) {
  $("askTitle").textContent = title;
  $("askText").textContent = text;
  $("askYes").textContent = yes;
  $("askNo").hidden = !canCancel;
  $("ask").returnValue = "";
  $("ask").showModal();
  return new Promise(done => $("ask").addEventListener("close", () => done($("ask").returnValue === "yes"), {once: true}));
}

// --- The machines, and the pages of the chosen one ---
function drawMachines() {
  const cards = [...document.querySelectorAll("#machines .machine")];
  for (const card of cards.splice(machines.length)) card.remove();
  machines.forEach((m, i) => {
    let card = cards[i];
    if (!card) {
      card = el("button", "", null, "machine");
      el("i", "", card);
      const words = el("span", "", card);
      for (const tag of ["b", "small"]) el(tag, "", words).dir = "auto";
      $("add").before(card);
    }
    card.className = "machine " + (m.status === "machine" ? "machine-fault" : m.status);
    card.setAttribute("aria-pressed", m.id === selected);
    card.title = [m.name, m.location, m.title].filter(Boolean).join(", ");
    card.onclick = () => choose(m.id);
    setText(card.querySelector("b"), m.name);
    setText(card.querySelector("small"), m.title);
  });
}

function choose(id) {
  selected = id;
  testError = "";
  lastSensor = null;
  drawMachines();
  refresh();
}

function go(next) {
  view = next;
  for (const part of document.querySelectorAll("[data-for]")) part.hidden = part.dataset.for !== view;
  for (const tab of $("tabs").children) {
    if (tab.dataset.view === view) tab.setAttribute("aria-current", "page"); else tab.removeAttribute("aria-current");
  }
  $("machines").hidden = view === "add";
  if (state) draw();
  scrollTo(0, 0);
}
for (const tab of $("tabs").children) tab.onclick = () => go(tab.dataset.view);
$("seeLive").onclick = () => go("live");
$("goTest").onclick = () => go("tests");

// --- Parts that are made once for each machine ---
function build() {
  picked = (state.sensors.find(s => s.name === "Temperature") || state.sensors[0]).name;
  rows = {};
  for (const id of ["rows", "values", "abilities"]) $(id).replaceChildren();
  for (const sensor of state.sensors) {
    const {name} = sensor, picture = sensorIcon(name, sensor.unit);
    const row = el("tr", "", $("rows"));
    const head = el("th", "", row), button = el("button", "", head);
    head.scope = "row";
    icon(picture, button);
    el("span", name, button).dir = "auto";
    row.onclick = () => {
      picked = name;
      drawReadings();
      if (matchMedia("(max-width:1180px)").matches) $("evidence").scrollIntoView({behavior: "smooth"});
    };
    const trend = svg("svg", {viewBox: "0 0 300 50", preserveAspectRatio: "none", "aria-hidden": "true"}, el("td", "", row, "trend"));
    svg("path", {d: "M150 0V50"}, trend);
    const lane = el("div", "", el("td", "", row), "lane");
    const value = el("div", "", $("values"));
    el("dt", name, value).dir = "auto";
    rows[name] = {row, button, meant: svg("polyline", {class: "meant"}, trend), said: svg("polyline", {class: "said"}, trend),
      away: el("s", "", lane), dot: el("i", "", lane), value, number: el("dd", "–", value)};
    if (name in state.error_noticed) {
      const item = el("li", "", $("abilities"));
      icon(picture, item);
      const words = el("div", "", item);
      el("span", name, words).dir = "auto";
      el("b", show(sensor, state.error_noticed[name]), words);
    }
  }
  buildDrawing();
  buildLimits();
  $("testSensor").replaceChildren(...state.sensors.map(s => new Option(s.name, s.name)));
  $("testSensor").value = state.sensors.at(-1).name;
  suggestSize();
  for (const node of document.querySelectorAll(".sample")) {
    node.textContent = `import requests\n\nrequests.post("${location.origin}/readings",\n    headers={"X-Machine-Key": "the key"},\n    json={"readings": [{\n`;
    for (const {name} of state.sensors) {
      node.append("        ");
      el("bdi", JSON.stringify(name), node);  // keeps an Arabic name from turning the line around
      node.append(": 0.0,\n");
    }
    node.append("    }]})");
  }
}

// Where each sensor sits on the pump, and where its name goes
const PUMP = {
  Flow: {dot: [198, 112], stem: "V34", label: [210, 26], left: true},
  Current: {dot: [532, 128], stem: "V34", label: [544, 26], left: true},
  Temperature: {dot: [618, 240], stem: "L656 100H770", label: [713, 58]},
  Pressure: {dot: [110, 240], stem: "V452", label: [110, 476]},
  Vibration: {dot: [294, 240], stem: "V426L268 452", label: [268, 476]},
  Speed: {dot: [376, 240], stem: "V426L402 452", label: [402, 476]},
};

function buildDrawing() {
  const drawing = $("drawing"), {sensors, simulated} = state;
  drawing.replaceChildren();
  marks = {};
  const top = sensors.length > 6 ? Math.ceil(sensors.length / 2) : sensors.length, both = top < sensors.length, step = top > 5 ? 56 : 40;
  let places;
  if (simulated) {
    drawing.setAttribute("viewBox", isNarrow() ? "62 56 690 360" : "62 4 726 516");
    svg("image", {href: "/static/pump.svg", x: 62, y: 4, width: 726, height: 516}, drawing);
    places = sensors.map(s => PUMP[s.name]);
  } else {  // any other machine: a cabinet, with its sensors in a line
    drawing.setAttribute("viewBox", isNarrow() ? "40 204 620 196" : both ? "0 20 700 490" : "0 20 700 384");
    svg("rect", {class: "body", x: 50, y: 214, width: 600, height: 152, rx: 14}, drawing);
    svg("path", {class: "body", d: "M50 250H650" + (both ? "M50 330H650" : "")}, drawing);
    if (!both) {
      svg("path", {class: "foot", d: "M100 366v16M600 366v16"}, drawing);
      svg("path", {class: "floor", d: "M50 390H650"}, drawing);
    }
    const size = both ? 50 : 72;
    svg("use", {href: "/static/icons.svg#" + machineIcon(state.name), x: 350 - size / 2, y: (both ? 290 : 308) - size / 2, width: size, height: size}, drawing);
    places = sensors.map((_, i) => {
      const up = i < top, place = up ? i : i - top, x = 50 + (place + 0.5) * 600 / (up ? top : sensors.length - top), y = up ? 100 - step + place % 2 * step : 470 - place % 2 * step;
      return {dot: [x, up ? 250 : 330], stem: "V" + (up ? y + 40 : y - 24), label: [x, y]};
    });
  }
  sensors.forEach((sensor, i) => {
    const {dot: [x, y], stem, label, left} = places[i], {name} = sensor;
    const group = svg("g", left ? {class: "left"} : {}, drawing);
    svg("path", {class: "stem", d: `M${x} ${y}${stem}`}, group);
    svg("circle", {class: "halo", cx: x, cy: y, r: 25}, group);
    svg("circle", {class: "dot", cx: x, cy: y, r: 8}, group);
    const pill = svg("rect", {class: "pill", rx: 11}, group);
    const text = svg("text", {class: "name", x: label[0], y: label[1]}, group, name.length > 15 ? name.slice(0, 14) + "…" : name);
    marks[name] = {group, pill, text, left, value: svg("text", {class: "value", x: label[0], y: label[1] + 27}, group, "–")};
  });
}

function buildLimits() {
  const box = $("limits"), canChange = !state.simulated && isManager();
  $("saveLimits").hidden = !canChange;
  $("limitsHelp").textContent = "If a reading stays past its alarm for three readings in a row, Thiqa opens an urgent order in Sanad." + (canChange ? " Leave a box empty for no alarm." : "");
  box.replaceChildren();
  if (!canChange) {
    const list = el("ul", "", box, "facts");
    for (const sensor of state.sensors) {
      const item = el("li", "", list), low = sensor.low_limit, high = sensor.high_limit;
      el("b", sensor.name, item).dir = "auto";
      el("span", [low !== null && "below " + show(sensor, low), high !== null && "above " + show(sensor, high)].filter(Boolean).join(", ") || "No alarm", item);
    }
    return;
  }
  const head = el("div", "", box);
  for (const text of ["Sensor", "Low alarm", "High alarm"]) el("span", text, head);
  for (const sensor of state.sensors) {
    const row = el("div", "", box);
    const title = el("b", "", row);
    el("bdi", sensor.name, title);
    if (sensor.unit) title.append(` (${sensor.unit})`);
    for (const [text, key] of [["Low alarm", "low"], ["High alarm", "high"]]) {
      const input = el("input", "", row);
      Object.assign(input, {inputMode: "decimal", autocomplete: "off", value: sensor[key + "_limit"] ?? ""});
      input.setAttribute("aria-label", `${text} of ${sensor.name}`);
      input.dataset.sensor = sensor.name;
      input.dataset.key = key;
    }
  }
}

// --- Drawing ---
function draw() {
  const {status, simulated, learning} = state, live = state.history.length > 0;
  const key = [state.id, state.name, learning, isNarrow(), state.sensors.map(s => [s.name, s.digits, s.full, s.low_limit, s.high_limit])].join();
  if (key !== builtFor) { build(); builtFor = key; }
  // This page is read from the disk each time, but the app only when it starts
  const cannotTest = state.cannot_test ?? "Thiqa was updated, but it is still running the old version. Stop it with Ctrl+C, then start it again.";
  const summary = machines.find(m => m.id === state.id);

  // Live
  for (const node of document.querySelectorAll(".title")) setText(node, state.name);
  for (const node of document.querySelectorAll(".place")) setText(node, [state.location, simulated && "simulation"].filter(Boolean).join(", "));
  $("room").hidden = $("finder").hidden = !live;
  $("learning").hidden = !learning;
  $("waiting").hidden = status !== "waiting";
  $("watch").hidden = view !== "live" || !live;
  $("connect").hidden = view !== "live" || live || simulated;
  $("fileBox").hidden = !learning || !isManager();
  $("goTest").hidden = !live || !isManager() || (!simulated && Boolean(cannotTest));
  setText($("goTest").querySelector("span"), simulated ? "Test this pump" : "Test this machine");
  $("testing").hidden = !state.test;
  $("stopTest").hidden = !isManager();
  if (state.test) setText($("testingTitle"), `Test by ${state.test.user}: Thiqa is changing the ${state.test.sensor} readings`);
  if (learning) {
    $("progress").value = state.learned / state.needed;
    setText($("progressText"), state.learned ? `${state.learned} of ${state.needed} readings` : "No readings yet. The machine sends them with its key.");
    setText($("learnError"), status === "alarm" ? [...state.words, state.sanad].join(" ") : state.problem);
    setText($("fileHelp"), `Send a CSV file of at least ${state.file_needs} readings from a healthy machine, one line a second. The first line has the sensor names: ${state.sensors.map(s => s.name).join(", ")}`);
  }

  // Tests
  $("pumpTest").hidden = view !== "tests" || !simulated;
  $("ownTest").hidden = view !== "tests" || simulated;
  setText($("testLead"), simulated ? `${state.name} is a simulation. Break it, and see what Thiqa says.`
    : `Thiqa changes the readings of one sensor of ${state.name}, to see if it finds the lie.`);
  if (summary) {
    setText($("findsNow"), summary.title);
    $("findsNow").parentNode.parentNode.className = "finds " + (summary.status === "machine" ? "machine-fault" : summary.status);
  }
  $("startTest").disabled = Boolean(cannotTest);
  setText($("testError"), cannotTest || testError);

  // Settings
  setText($("addedBy"), simulated ? `${state.name} is a simulation, so its settings are fixed.` : `${state.name}, added by ${state.added_by}.`);
  $("abilityBox").hidden = learning;
  for (const node of document.querySelectorAll(".ownOnly")) node.hidden = simulated;
  $("manage").hidden = simulated || !isManager();

  $("pulse").hidden = !live || !["live", "tests"].includes(view);
  if (live) drawReadings();
  else for (const id of ["why", "todo", "sanad"]) setText($(id), "");
  if (!live) $("order").hidden = true;
}

function drawReadings() {
  const {verdict, history} = state, now = history.at(-1), old = state.status === "no_signal";
  const over = state.sensors.filter(s => now.reported[s.name] > (s.high_limit ?? Infinity) || now.reported[s.name] < (s.low_limit ?? -Infinity)).map(s => s.name);
  setText($("roomState"), old ? "No signal" : over.length ? "Alarm: " + over.join(", ") : "Everything is normal");
  setIcon($("roomIcon"), old ? "silent" : over.length ? "warning" : "check");
  $("room").className = "says" + (over.length || old ? " bad" : "");
  // The alarm is real: the reading is over its limit, and Thiqa does not doubt it
  const alarm = state.status === "alarm", quiet = ["ok", "starting"].includes(verdict.state) && !alarm;
  $("finder").className = "says " + (old ? "no_signal" : alarm ? "unsure" : verdict.state === "machine" ? "machine-fault" : verdict.state);
  setIcon($("finderIcon"), old ? "silent" : quiet ? {ok: "check", starting: "live"}[verdict.state] : "warning");
  const [title, why, todo] = old ? ["No signal", "The machine stopped sending readings. These are the last ones.", ""] : state.words;
  setText($("verdict"), title);
  setText($("why"), why);
  setText($("todo"), todo);
  const order = !quiet && !old && state.sanad.match(/order #(\d+)/);
  $("order").hidden = !order;
  if (order && $("order").dataset.order !== order[1]) {
    $("order").dataset.order = order[1];
    $("order").textContent = `Order #${order[1]} in Sanad`;
    $("order").href = `${sanadUrl}#order-${order[1]}`;
    icon("out", $("order"));
  }
  setText($("sanad"), quiet || old || order ? "" : state.sanad);
  $("watch").classList.toggle("old", old);
  $("watch").classList.toggle("tall", state.sensors.length > 7);

  if (verdict.sensor && verdict.sensor !== lastSensor) picked = verdict.sensor;
  lastSensor = verdict.sensor;
  for (const sensor of state.sensors) {
    const {name} = sensor, row = rows[name], far = verdict.distance[name], size = Math.abs(far);
    const doubted = verdict.sensor === name ? verdict.state : "";  // "sensor" is a lie, "unsure" may be the machine
    const bad = doubted === "sensor", warn = !bad && (doubted || over.includes(name) || verdict.state === "machine" && size > 1);
    const value = show(sensor, now.reported[name]);
    setText(row.number, value);
    row.value.className = bad ? "bad" : warn ? "warn" : "";
    row.row.className = [doubted || (verdict.state === "machine" ? "machine" : ""), size > 1 && "out", name === picked && "picked"].filter(Boolean).join(" ");
    row.button.setAttribute("aria-pressed", name === picked);
    // Inside the limit the distance is exact. Past it the dot slows down, so it never leaves the picture.
    const x = 50 + Math.sign(far) * (size < 1 ? size * BAND : BAND + (38 - BAND) * (1 - Math.exp((1 - size) / 2)));
    row.dot.style.left = x + "%";
    row.away.style.left = Math.min(x, 50) + "%";
    row.away.style.right = 100 - Math.max(x, 50) + "%";
    trend(row, sensor, Boolean(doubted));
    mark(marks[name], value, bad ? "bad" : warn ? "warn" : "");
  }
  if (state.simulated) {
    for (const id of ["speed", "valve"]) {
      if (document.activeElement !== $(id)) $(id).value = state[id];
      setText($(id + "Text"), Math.round($(id).value * 100) + "%");
    }
  }
  if (view === "live") evidence();
  if (!$("pulse").hidden) pulse(verdict);
}

function mark({group, pill, text, value, left}, number, className) {
  const wanted = [left && "left", className].filter(Boolean).join(" ");
  if (value.textContent === number && group.getAttribute("class") === wanted) return;
  value.textContent = number;
  group.setAttribute("class", wanted);
  value.setAttribute("y", +text.getAttribute("y") + (className === "bad" ? 34 : 27));  // its number is larger
  if (!className) return;
  group.parentNode.append(group);  // on top of the others
  const a = text.getBBox(), b = value.getBBox(), x = Math.min(a.x, b.x), y = a.y;
  for (const [key, n] of Object.entries({x: x - 12, y: y - 6, width: Math.max(a.x + a.width, b.x + b.width) - x + 24, height: b.y + b.height - y + 12})) pill.setAttribute(key, n);
}

// Small changes must not look big, so the picture always covers at least the error that Thiqa can notice
function limitsOf(values, sensor) {
  const low = Math.min(...values), high = Math.max(...values), least = state.error_noticed[sensor.name] || Math.abs(high) * 0.02 || 0.001;
  const half = Math.max((high - low) / 2, least * 1.1) * 1.08, middle = (low + high) / 2;
  return [middle - half, middle + half];
}

function trend(row, sensor, doubted) {
  const {history} = state, values = key => history.map(point => point[key][sensor.name]);
  const said = values("reported"), meant = doubted ? values("expected") : [];
  const [low, high] = limitsOf([...said, ...meant], sensor);
  const line = list => list.map((v, i) => `${((i + POINTS - history.length) * 300 / (POINTS - 1)).toFixed(1)},${(48 - (v - low) / (high - low) * 46).toFixed(1)}`).join(" ");
  row.said.setAttribute("points", line(said));
  row.meant.setAttribute("points", line(meant));
}

// One sensor up close: what it says, and what the others say it should be
function evidence() {
  const {history, verdict} = state, sensor = state.sensors.find(s => s.name === picked), now = history.at(-1);
  const doubted = verdict.sensor === picked, hasTruth = state.simulated || Boolean(state.test);
  // The expected values of the honest sensors were made with the doubted one, so they are not shown
  const compare = !verdict.sensor || doubted, truth = hasTruth && showTruth;
  const ink = doubted ? verdict.state === "sensor" ? "var(--lie)" : "#a87900" : "var(--ink)";
  setText($("pickedName"), picked);
  setIcon($("pickedIcon"), sensorIcon(picked, sensor.unit));
  $("pickedIcon").parentNode.style.color = doubted ? ink : "";
  $("truth").hidden = !hasTruth;

  const numbers = [["The sensor says", show(sensor, now.reported[picked]), ink, "solid"]];
  if (compare) {
    const difference = now.reported[picked].toFixed(sensor.digits) - now.expected[picked].toFixed(sensor.digits);
    numbers.push(["The others expect", show(sensor, now.expected[picked]), "var(--blue)", "dashed"],
      ["Difference", (difference < 0 ? "−" : "+") + show(sensor, Math.abs(difference)), "var(--ink)"]);
  }
  if (truth) numbers.push([state.simulated ? "The truth" : "What the machine sent", show(sensor, now.true[picked]), "var(--true)", "dotted"]);
  const box = $("numbers");
  if (box.children.length !== numbers.length) {
    box.replaceChildren(...numbers.map(() => { const pair = el("div"); el("dt", "", pair); el("dd", "", pair); return pair; }));
  }
  numbers.forEach(([text, value, color, dash], i) => {
    const pair = box.children[i], [name, number] = pair.children;
    setText(name, text);
    setText(number, value);
    name.className = dash ? "" : "plain";
    pair.style.setProperty("--k", color);
    pair.style.setProperty("--dash", dash || "solid");
  });
  setText($("chartNote"), compare ? "" : `The line of the others is hidden for now. It would include the ${inSentence(verdict.sensor)} sensor, which may be wrong.`);

  const lines = [["reported", ink, ""]];
  if (compare) lines.unshift(["expected", "var(--blue)", "9 5"]);
  if (truth) lines.push(["true", "var(--true)", "2 5"]);
  chart(sensor, lines, doubted);
}

function chart(sensor, lines, doubted) {
  const box = $("chart"), {history} = state, width = box.clientWidth, height = box.clientHeight, bottom = height - 34;
  if (!width) return;
  let [low, high] = limitsOf(lines.flatMap(([key]) => history.map(point => point[key][picked])), sensor);
  // Round numbers on the side
  const rough = (high - low) / 4, power = 10 ** Math.floor(Math.log10(rough)), step = [1, 2, 5, 10].find(n => n * power >= rough) * power;
  const digits = Math.max(0, -Math.floor(Math.log10(step) + 1e-9)), marks = [];
  low = Math.floor(low / step + 1e-9) * step;
  for (let v = low; v < high + step * 0.999; v += step) marks.push(v);
  high = marks.at(-1);
  const left = 14 + 9.5 * Math.max(...marks.map(v => v.toFixed(digits).length));
  const x = i => left + (i + POINTS - history.length) * (width - left - 10) / (POINTS - 1), y = v => 10 + (high - v) / (high - low) * (bottom - 20);
  const points = key => history.map((point, i) => `${x(i).toFixed(1)},${y(point[key][picked]).toFixed(1)}`);

  box.setAttribute("viewBox", `0 0 ${width} ${height}`);
  box.replaceChildren();
  for (const v of marks) {
    svg("path", {class: "rule", d: `M${left} ${y(v)}H${width - 10}`}, box);
    svg("text", {x: left - 10, y: y(v) + 5, "text-anchor": "end"}, box, v.toFixed(digits));
  }
  const labels = [];
  for (const [text, limit] of [["Low alarm", sensor.low_limit], ["High alarm", sensor.high_limit]]) {
    if (limit === null || limit < low || limit > high) continue;
    svg("path", {class: "limit", d: `M${left} ${y(limit)}H${width - 10}`}, box);
    labels.push([{class: "limit", x: left + 8, y: y(limit) - 8}, `${text}, ${show(sensor, limit)}`]);
  }
  if (doubted) svg("polygon", {points: [...points("expected"), ...points("reported").reverse()].join(" ")}, box);
  for (const [key, color, dash] of lines) {
    svg("polyline", {points: points(key).join(" "), "stroke-dasharray": dash, style: "stroke:" + color}, box);
    svg("circle", {cx: x(history.length - 1), cy: y(history.at(-1)[key][picked]), r: 5, style: "fill:" + color}, box);
  }
  for (const [place, text] of labels) svg("text", place, box, text);  // last, so no line crosses the words
  for (const [text, at, anchor] of [[`${POINTS} readings ago`, left, "start"], [`${POINTS / 2}`, (left + width - 10) / 2, "middle"], ["Now", width - 10, "end"]]) {
    if (anchor === "middle" && width < 420) continue;  // no room for it on a phone
    svg("text", {x: at, y: height - 6, "text-anchor": anchor}, box, text);
  }
}

// The line under the machine: how far the doubtful sensor is from what the others expect
function pulse(verdict) {
  const canvas = $("pulse"), w = canvas.width = canvas.clientWidth * devicePixelRatio, h = canvas.height = canvas.clientHeight * devicePixelRatio;
  const c = canvas.getContext("2d"), name = verdict.sensor || state.sensors.at(-1).name, count = state.history.length;
  const {full} = state.sensors.find(s => s.name === name);
  c.strokeStyle = {ok: "#6fe3a1", starting: "#3cc3f5", sensor: "#ff9489"}[verdict.state] || "#ffd257";
  c.lineWidth = 3 * devicePixelRatio;
  c.lineJoin = "round";
  c.beginPath();
  state.history.forEach((point, i) => {
    const off = (point.reported[name] - point.expected[name]) / full * 5;
    c.lineTo(i * w / Math.max(1, count - 1), h / 2 - Math.max(-0.8, Math.min(0.8, off)) * h / 2);
  });
  c.stroke();
}

// --- Keeping the page up to date ---
function problem(error) {
  $("offline").textContent = error.answered ? error.message : "Thiqa is not running. Start it with: uvicorn main:app --port 8001";
  $("offline").hidden = false;
}
async function refresh() {
  const id = selected;
  try {
    const [list, details] = await Promise.all([api("/machines"), api("/machines/" + id)]);
    machines = list;
    drawMachines();
    if (id !== selected) return;  // another machine was chosen while waiting
    state = details;
    $("offline").hidden = true;
    draw();
  } catch (error) {
    if (error.status === 404) selected = 0;  // someone removed this machine
    else problem(error);
  }
}
async function act(url, method = "POST", body = {}) {
  try { return await api(url, method, body); } catch (error) { ask("This did not work", error.message, "Close", false); } finally { refresh(); }
}

// --- Testing on the pump ---
for (const name of ["Speed", "Flow", "Pressure", "Current", "Temperature", "Vibration"]) $("sensor").add(new Option(name, name.toLowerCase()));
$("sensor").value = "temperature";
const breakIt = async (url, body) => { if (await act(url, "POST", body) !== undefined) go("live"); };
$("attack").onclick = () => breakIt("/test/attack");
$("breakSensor").onclick = () => breakIt("/test/break-sensor", {sensor: $("sensor").value, kind: $("kind").value});
$("breakMachine").onclick = () => breakIt("/test/break-machine", {kind: $("machine").value});
$("reset").onclick = () => act("/test/repair");
for (const id of ["speed", "valve"]) $(id).oninput = () => act("/test/controls", "POST", {speed: +$("speed").value, valve: +$("valve").value});
$("truth").onclick = () => {
  showTruth = !showTruth;
  $("truth").querySelector("span").textContent = showTruth ? "Hide the truth" : "Show the truth";
  $("truth").setAttribute("aria-pressed", showTruth);
  drawReadings();
};

// --- Testing on a machine that people added ---
$("testKind").append(...[...$("kind").options].map(option => option.cloneNode(true)));

// Twice the smallest error Thiqa can notice. A smaller number shows what can pass.
function suggestSize() {
  const sensor = state.sensors.find(s => s.name === $("testSensor").value), least = state.error_noticed[sensor.name];
  $("sizeLabel").hidden = !["offset_low", "offset_high", "drift"].includes($("testKind").value);
  $("sizeText").textContent = "Wrong by" + (sensor.unit ? ` (${sensor.unit})` : "");
  if (least) $("testSize").value = (2 * least).toFixed(sensor.digits);
}
$("testSensor").onchange = $("testKind").onchange = suggestSize;
$("startTest").onclick = async () => {
  testError = "";
  try {
    await api(`/machines/${selected}/test`, "POST", {sensor: $("testSensor").value, kind: $("testKind").value, size: readNumber($("testSize")) ?? 0});
    go("live");
  } catch (error) { testError = error.message; }
  refresh();
};
$("stopTest").onclick = () => act(`/machines/${selected}/test`, "DELETE");

// --- Adding a machine ---
const EXAMPLE = [["Speed", "rpm", "none", "", ""], ["Air flow", "m³/min", "too_low", "", ""], ["Pressure", "bar", "too_high", "", "9"],
  ["Current", "A", "too_high", "", "50"], ["Oil temperature", "°C", "too_high", "", "95"]];

function addRow([name, unit, danger, low, high] = ["", "", "too_high", "", ""]) {
  if ($("sensorRows").children.length >= 12) { $("addError").textContent = "A machine can have up to 12 sensors."; return; }
  const row = el("div", "", $("sensorRows"), "sensorRow");
  const field = (text, tag, key) => {
    const label = el("label", "", row);
    el("span", text, label, "sr");
    const node = el(tag, "", label);
    node.dataset.key = key;
    return node;
  };
  const input = field("Sensor", "input", "name");
  input.maxLength = 24; input.required = true; input.dir = "auto"; input.value = name;
  const picture = icon("sensor", input.parentNode);
  const unitInput = field("Unit", "input", "unit");
  unitInput.maxLength = 10; unitInput.value = unit;
  input.oninput = unitInput.oninput = () => setIcon(picture, sensorIcon(input.value, unitInput.value));
  input.oninput();
  const side = field("Dangerous when", "select", "danger");
  for (const [value, text] of [["too_high", "Too high"], ["too_low", "Too low"], ["both", "Both"], ["none", "Neither"]]) side.add(new Option(text, value));
  side.value = danger;
  for (const [text, key, value] of [["Low alarm", "low_limit", low], ["High alarm", "high_limit", high]]) {
    const limit = field(text, "input", key);
    limit.inputMode = "decimal"; limit.autocomplete = "off"; limit.value = value;
  }
  const remove = el("button", "", row);
  icon("trash", remove);
  remove.append("Remove");
  remove.type = "button";
  remove.onclick = () => { if ($("sensorRows").children.length > 3) row.remove(); else $("addError").textContent = "At least 3 sensors are needed."; };
  return input;
}

$("add").onclick = () => {
  $("addForm").reset();
  $("addError").textContent = "";
  $("sensorRows").replaceChildren();
  for (let i = 0; i < 3; i++) addRow();
  go("add");
  $("addForm").elements.name.focus();
};
$("addSensor").onclick = () => addRow()?.focus();
$("example").onclick = () => {
  $("addForm").elements.name.value = "Compressor 2";
  $("addForm").elements.location.value = "Hall A";
  $("sensorRows").replaceChildren();
  EXAMPLE.forEach(addRow);
};
$("cancelAdd").onclick = () => go("live");
$("addForm").onsubmit = async (e) => {
  e.preventDefault();
  $("addError").textContent = "";
  const read = row => {
    const sensor = {};
    for (const node of row.querySelectorAll("[data-key]")) {
      sensor[node.dataset.key] = node.dataset.key.endsWith("_limit") ? readNumber(node) : node.value;
    }
    return sensor;
  };
  try {
    const {name, location: place} = $("addForm").elements, sensors = [...$("sensorRows").children].map(read);
    const answer = await api("/machines", "POST", {name: name.value, location: place.value, sensors});
    choose(answer.id);
    go("live");
    showKey(answer.key);
  } catch (error) { $("addError").textContent = error.message; }
};

function showKey(key) {
  $("key").textContent = key;
  $("copyKey").textContent = "Copy the key";
  $("keyDialog").showModal();
}
$("copyKey").onclick = async () => {
  try { await navigator.clipboard.writeText($("key").textContent); $("copyKey").textContent = "Copied"; }
  catch { getSelection().selectAllChildren($("key")); $("copyKey").textContent = "Press Ctrl+C"; }
};
$("closeKey").onclick = () => $("keyDialog").close();
$("keyDialog").onclose = () => { $("key").textContent = ""; };

// --- Settings of a machine ---
$("sendFile").onclick = async () => {
  const file = $("file").files[0];
  $("fileError").textContent = file ? "" : "Choose a file first.";
  if (!file) return;
  $("sendFile").disabled = true;
  try { await api(`/machines/${selected}/normal-readings`, "POST", await file.text(), "text/csv"); $("file").value = ""; }
  catch (error) { $("fileError").textContent = error.message; }
  $("sendFile").disabled = false;
  refresh();
};
$("saveLimits").onclick = async () => {
  $("limitsError").textContent = "";
  try {
    const limits = {};
    for (const input of $("limits").querySelectorAll("input")) (limits[input.dataset.sensor] ??= {})[input.dataset.key] = readNumber(input);
    await api(`/machines/${selected}/limits`, "PUT", limits);
    $("saveLimits").textContent = "Saved";
    setTimeout(() => { $("saveLimits").textContent = "Save the limits"; }, 2000);
  } catch (error) { $("limitsError").textContent = error.message; }
  refresh();
};
$("newKey").onclick = async () => {
  if (!await ask("Make a new key?", "The old key will stop working at once.", "Make a new key")) return;
  const answer = await act(`/machines/${selected}/key`);
  if (answer) showKey(answer.key);
};
$("learnAgain").onclick = async () => {
  if (await ask("Learn again?", "Thiqa will forget this machine, and stop watching it until it has learned again.", "Learn again")) breakIt(`/machines/${selected}/learn-again`);
};
$("remove").onclick = async () => {
  if (!await ask(`Remove ${state.name}?`, "This cannot be undone.", "Remove")) return;
  if (await act("/machines/" + selected, "DELETE")) { choose(0); go("live"); }
};
$("logout").onclick = async () => {
  try { await api("/logout", "POST"); location.href = "/login"; } catch (error) { ask("This did not work", error.message, "Close", false); }
};
addEventListener("resize", () => { if (state?.history.length) drawReadings(); });

(async function start() {
  try { me = await api("/me"); } catch (error) { problem(error); return setTimeout(start, 3000); }
  $("user").textContent = me.username;
  $("initials").textContent = me.username.slice(0, 2).toUpperCase();
  $("role").textContent = me.role[0].toUpperCase() + me.role.slice(1);
  // The same host as this page, so that the login is shared
  const link = new URL(me.sanad);
  if (["127.0.0.1", "localhost"].includes(link.hostname)) link.hostname = location.hostname;
  $("sanadLink").href = sanadUrl = link.href;
  $("add").hidden = document.querySelector("[data-view=tests]").hidden = !isManager();
  go("live");
  (async function loop() { await refresh(); setTimeout(loop, 400); })();
})();
