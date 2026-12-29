const { rules, games, rows, total, base, increment, created } = tournament;
const el = (id) => document.getElementById(id);
function append(parent, tag, text = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}
function put(id, value) {
  el(id).textContent = value;
}

document.title = rules.name + " · Chess Eval";
put("title", rules.name);
const mode = rules.mode[0].toUpperCase() + rules.mode.slice(1);
const control = base ? mode + " " + base / 60 + "+" + increment : mode;
put("subtitle", [control, rows.length + " players", "Paired round robin", created].join("  ·  "));
put("progress", games.length + " / " + total + " games");

const byName = new Map(rules.players.map((p) => [p.name, p]));
let rank = 0;
rows.forEach((row, i) => {
  if (!i || rows[i - 1].points !== row.points) rank = i + 1;
  const tr = append(el("rows"), "tr");
  const name = append(tr, "td");
  append(name, "span", rank);
  name.append(row.name);
  const legal = row.turns ? Math.round((1000 * row.first_legal) / row.turns) / 10 + "%" : "—";
  for (const v of [row.wins, row.draws, row.losses, legal, row.points]) append(tr, "td", v);
  const player = byName.get(row.name);
  const spec =
    player.revision ||
    player.model ||
    (player.kind === "stockfish" ? "skill " + player.skill + ", " + player.nodes + " nodes" : "");
  const metrics = [row.invalid + " invalid / " + row.attempts + " attempts"];
  if (row.forfeits) metrics.push(row.forfeits + " forfeited");
  if (row.time_losses) metrics.push(row.time_losses + " lost on time");
  if (row.mean_ms !== null) metrics.push(row.mean_ms + " ms avg");
  if (row.reported) metrics.push(row.tokens + " tokens (" + row.reported + " responses)");
  if (row.reasoning_reported)
    metrics.push(row.reasoning_tokens.toLocaleString() + " reasoning tokens");
  if (row.cost_reported)
    metrics.push(
      "$" +
        row.cost_usd.toFixed(4) +
        " reported on " +
        row.cost_reported +
        "/" +
        row.attempts +
        " replies",
    );
  if (row.truncated) metrics.push(row.truncated + " truncated");
  append(el("rules"), "p", [row.name, player.kind, spec].filter(Boolean).join(" · "));
  append(el("rules"), "small", metrics.join(" · "));
});
append(
  el("rules"),
  "p",
  [
    rules.max_plies + " plies after opening",
    rules.attempts + (rules.attempts === 1 ? " attempt" : " attempts") + " per turn",
    "seed " + rules.seed,
    rules.reasoning_effort && rules.reasoning_effort + " reasoning",
    rules.temperature != null && "temperature " + rules.temperature,
    rules.max_tokens.toLocaleString() + " output token cap",
  ]
    .filter(Boolean)
    .join(" · "),
);
const pairs = new Map(rows.map((row) => [row.name, new Map()]));
function record(name, opponent, won, draw) {
  const opponents = pairs.get(name);
  if (!opponents.has(opponent)) opponents.set(opponent, { wins: 0, draws: 0, losses: 0 });
  const result = opponents.get(opponent);
  if (draw) result.draws++;
  else if (won) result.wins++;
  else result.losses++;
}
for (const g of games) {
  record(g.white, g.black, g.result === "1-0", g.result === "1/2-1/2");
  record(g.black, g.white, g.result === "0-1", g.result === "1/2-1/2");
}
for (const row of rows) append(el("focus"), "option", row.name).value = row.name;
function compare() {
  const list = el("pairs");
  list.replaceChildren();
  const opponents = pairs.get(el("focus").value);
  for (const row of rows) {
    if (!opponents.has(row.name)) continue;
    const { wins, draws, losses } = opponents.get(row.name);
    const tr = append(list, "tr");
    for (const value of [row.name, wins, draws, losses, wins + draws / 2]) append(tr, "td", value);
  }
  if (!opponents.size) append(append(list, "tr"), "td", "No completed games");
}
el("focus").onchange = compare;
compare();
const count = (reason) => games.filter((g) => g.reason === reason).length;
const otherDraws = games.filter((g) => g.result === "1/2-1/2" && g.reason !== "ply_limit").length;
const tally = (n, label) => n + " " + label + (n === 1 ? "" : "s");
put(
  "summary",
  [
    tally(count("checkmate"), "checkmate"),
    tally(count("ply_limit"), "draw") + " at the ply limit",
    tally(otherDraws, "other draw"),
    tally(count("forfeit"), "forfeit"),
    count("time") + " on time",
  ].join(" · "),
);

const svgNS = "http://www.w3.org/2000/svg";
function svg(parent, tag, attributes) {
  const node = document.createElementNS(svgNS, tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  parent.append(node);
  return node;
}
function icon(id, path) {
  const button = el(id);
  button.replaceChildren();
  const image = svg(button, "svg", { viewBox: "0 0 24 24", "aria-hidden": true });
  svg(image, "path", {
    d: path,
    stroke: "currentColor",
    "stroke-width": 2,
    fill: "none",
    "stroke-linejoin": "round",
    "stroke-linecap": "round",
  });
}
icon("flip", "M4 9h15l-4-4M20 15H5l4 4");
icon("first", "M6 5v14M18 5l-8 7 8 7");
icon("prev", "M16 5l-8 7 8 7");
icon("next", "M8 5l8 7-8 7");
icon("last", "M18 5v14M6 5l8 7-8 7");

const board = el("board");
let game,
  ply,
  timer,
  flipped = false;
const last = () => game.moves.length - 1;
const seconds = (ms) => (ms / 1000).toFixed(2) + "s";
function clock(ms) {
  if (!base) return "∞";
  const tenths = Math.ceil(ms / 100);
  return (
    Math.floor(tenths / 600) +
    ":" +
    String(Math.floor(tenths / 10) % 60).padStart(2, "0") +
    "." +
    (tenths % 10)
  );
}
function player(id, color, frame, turn) {
  const row = el(id);
  row.classList.toggle("white", color === "white");
  row.classList.toggle("turn", ply < last() && turn === color);
  row.querySelector("b").textContent = game[color];
  row.querySelector("small").textContent = color;
  const time = row.querySelector("time");
  time.textContent = clock(frame[color]);
  time.classList.toggle("expired", !!base && frame[color] === 0);
}
function draw(frame) {
  const [placement, side] = frame.fen.split(" ");
  const turn = side === "w" ? "white" : "black";
  player("north", flipped ? "white" : "black", frame, turn);
  player("south", flipped ? "black" : "white", frame, turn);
  const pieces = placement.replaceAll("/", "").replace(/\d/g, (n) => " ".repeat(Number(n)));
  board.replaceChildren();
  board.setAttribute("aria-label", "Position at ply " + ply + ", " + frame.fen);
  for (let i = 0; i < 64; i++) {
    const index = flipped ? 63 - i : i;
    const file = "abcdefgh"[index % 8];
    const rank = 8 - Math.floor(index / 8);
    const square = file + rank;
    const cell = append(board, "div");
    cell.className = "square";
    cell.classList.toggle("dark", ((index % 8) + rank) % 2 === 1);
    cell.classList.toggle(
      "mark",
      frame.uci.slice(0, 2) === square || frame.uci.slice(2, 4) === square,
    );
    cell.classList.toggle("check", frame.check === square);
    if (pieces[index] !== " ") cell.append(el("piece-" + pieces[index]).content.cloneNode(true));
    if (i % 8 === 0) append(cell, "b", rank);
    if (i >= 56) append(cell, "em", file);
  }
  svg(board, "svg", { id: "arrows", viewBox: "0 0 800 800" });
}
function point(event) {
  const bounds = board.getBoundingClientRect();
  const snap = (n) => Math.floor((n * 8) / bounds.width) * 100 + 50;
  return [snap(event.clientX - bounds.left), snap(event.clientY - bounds.top)];
}
board.oncontextmenu = (event) => event.preventDefault();
board.onpointerdown = (event) => {
  if (event.button !== 2) {
    el("arrows").replaceChildren();
    return;
  }
  pause();
  const [x, y] = point(event);
  board.setPointerCapture(event.pointerId);
  board.onpointercancel = () => (board.onpointerup = null);
  board.onpointerup = (end) => {
    board.onpointerup = null;
    const [u, v] = point(end);
    const length = Math.hypot(u - x, v - y);
    const group = svg(el("arrows"), "g", {
      opacity: 0.8,
      fill: "#248043",
      transform:
        "translate(" + x + " " + y + ") rotate(" + (Math.atan2(v - y, u - x) * 180) / Math.PI + ")",
    });
    if (length) {
      svg(group, "path", { d: "M0 -9H" + (length - 45) + "v-19l45 28-45 28v-19H0z" });
    } else {
      svg(group, "circle", { r: 43, stroke: "#248043", "stroke-width": 9, fill: "none" });
    }
  };
};

function pause() {
  clearInterval(timer);
  timer = null;
  icon("play", "M6 4l13 8-13 8z");
  el("play").setAttribute("aria-label", "Play");
}
function play() {
  pause();
  if (ply === last()) seek(0);
  icon("play", "M8 5v14M16 5v14");
  el("play").setAttribute("aria-label", "Pause");
  timer = setInterval(() => seek(ply + 1, true), Number(el("speed").value));
}
function seek(index, playing = false) {
  ply = Math.max(0, Math.min(index, last()));
  if (!playing || ply === last()) pause();
  const frame = game.moves[ply];
  draw(frame);
  el("slider").value = ply;
  el("first").disabled = el("prev").disabled = !ply;
  el("last").disabled = el("next").disabled = ply === last();
  el("play").disabled = !last();
  const list = el("moves");
  for (const active of document.querySelectorAll("#moves .active, #chart .active"))
    active.classList.remove("active");
  if (ply) {
    const move = el("ply-" + ply);
    move.classList.add("active");
    el("chart").children[ply - 1].classList.add("active");
    const offset = move.getBoundingClientRect().top - list.getBoundingClientRect().top;
    if (offset < 0 || offset + 33 > list.clientHeight)
      list.scrollTop += offset - list.clientHeight / 2;
  } else list.scrollTop = 0;
  put(
    "latency",
    frame.ms == null ? (ply ? "Opening" : "Start") : frame.san + " · " + seconds(frame.ms),
  );
  const state =
    ply === last() ? "Final" : (frame.fen.split(" ")[1] === "w" ? "White" : "Black") + " to move";
  put(
    "status",
    "Ply " + ply + " / " + last() + " · " + state + (frame.check && ply < last() ? " · Check" : ""),
  );
  put("fen", "Copy FEN");
}
el("first").onclick = () => seek(0);
el("prev").onclick = () => seek(ply - 1);
el("next").onclick = () => seek(ply + 1);
el("last").onclick = () => seek(last());
el("slider").oninput = (event) => seek(Number(event.target.value));
el("play").onclick = () => (timer ? pause() : play());
el("speed").onchange = () => {
  if (timer) play();
};
el("flip").onclick = () => {
  flipped = !flipped;
  draw(game.moves[ply]);
};
el("fen").onclick = async () => {
  const fen = game.moves[ply].fen;
  try {
    await navigator.clipboard.writeText(fen);
    put("fen", "Copied");
  } catch {
    window.prompt("Copy position", fen);
  }
};
document.addEventListener("keydown", (event) => {
  if (
    event.target.matches('input[type="search"],select') ||
    event.ctrlKey ||
    event.metaKey ||
    event.altKey
  )
    return;
  const id = {
    ArrowLeft: "prev",
    ArrowRight: "next",
    Home: "first",
    End: "last",
    f: "flip",
    F: "flip",
    " ": "play",
  }[event.key];
  if (typeof id === "string") {
    event.preventDefault();
    el(id).click();
  }
});

function showPage(id) {
  for (const page of document.querySelectorAll(".page")) page.hidden = page.id !== id;
  for (const tab of document.querySelectorAll(".tabs button"))
    tab.classList.toggle("active", tab.dataset.page === id);
  if (id !== "movesPage") pause();
}
for (const tab of document.querySelectorAll(".tabs button"))
  tab.onclick = () => showPage(tab.dataset.page);

function reason(g) {
  const side = g.moves.at(-1).fen.split(" ")[1] === "w" ? "White" : "Black";
  if (g.reason === "forfeit")
    return side + " forfeited · " + (g.truncated ? "Truncated reply" : "Invalid reply");
  if (g.reason === "time")
    return side + " ran out of time" + (g.late_move ? " · " + g.late_move + " too late" : "");
  if (g.reason === "time_insufficient_material") return "Draw on time · Insufficient material";
  if (g.reason === "ply_limit") return "Draw at ply limit";
  return g.reason[0].toUpperCase() + g.reason.slice(1).replaceAll("_", " ");
}
const score = (g) => (g.result === "1/2-1/2" ? "½–½" : g.result.replace("-", "–"));
function choose(index) {
  game = games[index];
  showPage("movesPage");
  el("game").selectedIndex = index;
  el("previousGame").disabled = index === 0;
  el("nextGame").disabled = index === games.length - 1;
  el("slider").max = last();
  put("opening", game.opening);
  put("score", score(game));
  const missed = game.reason.startsWith("time") || game.reason === "forfeit";
  put("outcome", reason(game) + (missed ? " · " + seconds(game.last_attempt_ms) : ""));
  el("moves").replaceChildren();
  el("chart").replaceChildren();
  let peak = 1;
  for (const frame of game.moves) peak = Math.max(peak, frame.ms || 0);
  el("chart").style.gap = last() > 100 ? "0" : "2px";
  for (let i = 1; i <= last(); i++) {
    const { san, ms } = game.moves[i];
    if (i % 2) append(el("moves"), "span", Math.ceil(i / 2));
    const button = append(el("moves"), "button", san);
    button.id = "ply-" + i;
    button.classList.toggle("book", ms === null);
    const label = ms === null ? "Book" : seconds(ms);
    append(button, "small", label);
    const bar = append(el("chart"), "button");
    bar.title = Math.ceil(i / 2) + (i % 2 ? ". " : "… ") + san + " · " + label;
    bar.setAttribute("aria-label", bar.title);
    bar.style.setProperty("--duration", Math.max(5, (100 * ms) / peak) + "%");
    button.onclick = bar.onclick = () => seek(i);
  }
  if (!last()) append(el("moves"), "p", "No moves played");
  seek(game.start);
  for (const entry of el("games").children)
    entry.classList.toggle("active", entry.dataset.index === String(index));
}
const entries = games.map((g, i) => {
  const title = g.number + ". " + g.white + " vs " + g.black;
  append(el("game"), "option", title);
  const button = append(el("games"), "button");
  button.dataset.index = i;
  for (const [color, points] of [
    ["white", score(g)[0]],
    ["black", score(g).at(-1)],
  ]) {
    const line = append(button, "b");
    append(line, "i").className = "dot " + color;
    line.append(g[color]);
    append(line, "strong", points);
  }
  append(button, "small", "#" + g.number + " · " + g.opening + " · " + reason(g));
  button.onclick = () => choose(i);
  return {
    button,
    query: [title, g.opening, reason(g), g.reason, g.result, score(g)].join(" ").toLowerCase(),
  };
});
el("search").oninput = (event) => {
  const value = event.target.value.trim().toLowerCase();
  for (const { button, query } of entries) button.hidden = !query.includes(value);
};
el("previousGame").onclick = () => choose(el("game").selectedIndex - 1);
el("nextGame").onclick = () => choose(el("game").selectedIndex + 1);
el("game").onchange = (event) => choose(event.target.selectedIndex);
choose(0);
