"""AVICALC as a desktop app. Uses the maths and saved flights from AVICALC.py."""
import json
import os

import webview

import AVICALC as core


class Api:
    """The functions the app window can call."""

    def __init__(self):
        self._airports = core.load_airports()
        self._names = {a[0]: a[1] for a in self._airports}

    def search(self, text):
        matches = core.find(self._airports, text.strip()) if text.strip() else []
        return [[code, f"{code}  {name} ({region})"] for code, name, town, region in matches]

    def aircraft(self):
        return core.AIRCRAFT

    def create(self, dep, arr, aircraft, ws, wd, tas):
        filename = core.save_flight(dep, arr, aircraft)
        track, dist = core.track_and_distance(dep, arr)
        data = {"track": round(track), "distance_nm": round(dist, 1),
                "wind_speed": ws, "wind_direction": wd, "tas": tas}
        result = core.wind_triangle(track, dist, tas, wd, ws)
        if result:
            heading, gs, minutes = result
            data.update({"heading": round(heading) % 360, "ground_speed": round(gs),
                         "time_min": round(minutes)})
        core.update_flight(filename, data)
        core.write_map(filename)
        return filename

    def flights(self):
        if not os.path.isdir(core.FLIGHTS):
            return []
        files = [f for f in os.listdir(core.FLIGHTS) if f.endswith(".json")]
        files.sort(key=lambda f: os.path.getmtime(os.path.join(core.FLIGHTS, f)), reverse=True)
        result = []
        for filename in files:
            try:
                d = self._read(filename)
                t = d.get("time", "----")
                label = (f"{d['departure']} → {d['arrival']}   {d.get('date', '-')}  "
                         f"{t[:2]}:{t[2:]}   {d.get('aircraft', '')}")
                result.append([filename, label])
            except (OSError, ValueError, KeyError):
                pass  # skip damaged files
        return result

    def flight(self, filename):
        d = self._read(filename)
        dep, arr = d["departure"], d["arrival"]
        (lat1, lon1), (lat2, lon2) = core.COORDS[dep], core.COORDS[arr]
        if lon2 - lon1 > 180:  # short way across the date line
            lon2 -= 360
        elif lon1 - lon2 > 180:
            lon2 += 360
        d["points"] = [[lat1, lon1], [lat2, lon2]]
        d["names"] = [self._names.get(dep, ""), self._names.get(arr, "")]
        off, on = d.get("actual_departure"), d.get("actual_arrival")
        d["flown"] = core.minutes_between(off, on) if off and on else None
        return d

    def set_time(self, filename, field, text):
        text = text.strip().replace(":", "")
        valid = (len(text) == 4 and text.isdecimal()
                 and int(text[:2]) < 24 and int(text[2:]) < 60)
        if not valid or field not in ("actual_departure", "actual_arrival"):
            return None
        core.update_flight(filename, {field: text})
        return self.flight(filename)

    def quit(self):
        webview.windows[0].destroy()

    def _read(self, filename):
        with open(os.path.join(core.FLIGHTS, filename)) as f:
            return json.load(f)


PAGE = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js"></script>
<style>
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; }
  body { background: #0b1020; color: #d7e0f5; font: 15px/1.6 Menlo, Consolas, monospace;
         display: flex; flex-direction: column; }
  header { background: #2743c9; color: white; padding: 8px 18px; font-weight: bold; }
  main { flex: 1; min-height: 0; overflow: auto; padding: 18px; display: flex; flex-direction: column; }
  footer { white-space: pre-wrap; padding: 8px 18px; color: #7c89ac; border-top: 1px solid #222c4a; }
  .option { padding: 2px 10px; cursor: pointer; white-space: pre-wrap; }
  .option::before { content: "  "; }
  .option.on { background: #2743c9; color: white; }
  .option.on::before { content: "❯ "; }
  input { background: transparent; border: 0; outline: 0; color: #7dffb0; font: inherit; }
  .line input { width: 60%; margin-left: 8px; }
  .dim { color: #7c89ac; }
  .title { font-size: 20px; font-weight: bold; color: #ff7ad9; }
  .tiles { display: flex; gap: 10px; margin: 10px 0; }
  .tile { flex: 1; border: 1px solid #2743c9; border-radius: 10px; padding: 6px; text-align: center; }
  .tile b { display: block; font-size: 20px; color: #ff7ad9; }
  .grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 2px 16px; margin-bottom: 10px; }
  #map { flex: 1; min-height: 260px; border-radius: 12px; }
  #cover { position: fixed; inset: 0; background: #000a; z-index: 2000;
           display: flex; align-items: center; justify-content: center; }
  #box { background: #111a33; border: 1px solid #4a68ff; border-radius: 12px; padding: 20px 26px;
         box-shadow: 0 20px 60px #000c; width: 360px; }
  #box input { font-size: 30px; width: 100%; margin: 8px 0; }
  #error { color: #ff8a8a; min-height: 1.6em; }
</style>
</head>
<body>
<header id="head">✈ AVICALC</header>
<main id="main">Loading airports...</main>
<footer id="foot"></footer>
<script>
const main = document.getElementById("main");
let keys = null;   // what the keyboard does on this page
let map = null;
let api;

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
const add = (...args) => main.appendChild(el(...args));

function page(title, hints) {
  if (map) { map.remove(); map = null; }
  keys = null;
  main.textContent = "";
  document.getElementById("head").textContent = "✈ AVICALC │ " + title;
  document.getElementById("foot").textContent = hints;
}

// A list you move through with the arrows. Gives back the chosen number.
function choose(labels) {
  return new Promise(done => {
    let at = 0;
    const list = main.appendChild(el("div"));
    const rows = labels.map((label, i) => {
      const row = list.appendChild(el("div", label, "option"));
      row.onclick = () => pick(i);
      return row;
    });
    const draw = () => rows.forEach((row, i) => {
      row.classList.toggle("on", i === at);
      if (i === at) row.scrollIntoView({ block: "nearest" });
    });
    const pick = i => { keys = null; list.remove(); done(i); };
    keys = e => {
      if (e.key === "Escape") return home();
      if (e.key === "ArrowUp") at = (at - 1 + rows.length) % rows.length;
      else if (e.key === "ArrowDown") at = (at + 1) % rows.length;
      else if (e.key === "Enter") return pick(at);
      else return;
      e.preventDefault();
      draw();
    };
    draw();
  });
}

// A terminal style prompt. Keeps asking until check() accepts the answer.
function ask(question, check = text => text) {
  return new Promise(done => {
    const line = add("div", "❯ " + question, "line");
    const input = line.appendChild(el("input"));
    input.onkeydown = e => {
      e.stopPropagation();
      if (e.key === "Escape") return home();
      if (e.key !== "Enter") return;
      const value = check(input.value.trim());
      if (value === null || value === "") return input.select();
      input.disabled = true;
      done(value);
    };
    input.focus();
  });
}

const number = text => (text !== "" && Number(text) >= 0 && Number(text) < 1000) ? Number(text) : null;

async function askPlace(question) {
  while (true) {
    const text = await ask(question);
    const found = await api.search(text);
    if (!found.length) { add("div", "  Not found, try again.", "dim"); continue; }
    const i = await choose([...found.map(f => f[1]), "Search again"]);
    if (i < found.length) {
      add("div", "  " + found[i][1], "dim");
      return found[i][0];
    }
  }
}

async function newFlight() {
  page("New flight", "Enter = next    Esc = main menu");
  const dep = await askPlace("Departure:");
  const arr = await askPlace("Arrival:");

  add("div", "Which aircraft?");
  const planes = await api.aircraft();
  let aircraft = planes[await choose(planes)];
  if (aircraft === "Other") aircraft = await ask("Aircraft type:");
  else add("div", "  " + aircraft, "dim");

  const ws = await ask("Wind speed (kt):", number);
  const wd = await ask("Wind direction (°T):", number);
  const tas = await ask("True airspeed (kt):", number);
  const filename = await api.create(dep, arr, aircraft, ws, wd, tas);

  add("div", "✔ Saved " + filename, "dim");
  add("div", "Do you want to view your flight plan now?");
  if (await choose(["Yes", "No"]) === 0) showFlight(filename);
  else home();
}

async function viewOld() {
  page("View old", "↑↓ move    Enter open    Esc main menu");
  const flights = await api.flights();
  if (!flights.length) add("div", "Nothing saved yet.", "dim");
  const i = await choose([...flights.map(f => f[1]), "Back"]);
  if (i < flights.length) showFlight(flights[i][0]);
  else home();
}

async function showFlight(filename) {
  draw(filename, await api.flight(filename));
}

function draw(filename, d) {
  page("Flight plan", "D = departure time    A = arrival time    B = back");
  const show = (key, unit = "") => d[key] === undefined ? "-" : d[key] + unit;
  const degrees = key => d[key] === undefined ? "-" : String(d[key]).padStart(3, "0") + "°T";

  add("div", `${d.departure} → ${d.arrival}`, "title");
  add("div", `${d.names[0]}  to  ${d.names[1]}`, "dim");

  const tiles = add("div", undefined, "tiles");
  for (const [label, value] of [["HEADING", degrees("heading")],
                                ["GROUND SPEED", show("ground_speed", " kt")],
                                ["TIME", show("time_min", " min")]]) {
    const tile = tiles.appendChild(el("div", label, "tile"));
    tile.appendChild(el("b", value));
  }

  const grid = add("div", undefined, "grid");
  const wind = d.wind_speed === undefined ? "-" : `${degrees("wind_direction")} at ${d.wind_speed} kt`;
  for (const text of [
    "Aircraft: " + show("aircraft"), "Track: " + degrees("track"), "Distance: " + show("distance_nm", " NM"),
    "Wind: " + wind, "TAS: " + show("tas", " kt"), "Created: " + show("date") + " " + show("time"),
    "Actual dep: " + show("actual_departure"), "Actual arr: " + show("actual_arrival"),
    "Flown: " + (d.flown === null ? "-" : d.flown + " min")]) {
    grid.appendChild(el("div", text));
  }

  const holder = add("div");
  holder.id = "map";
  if (window.L) {
    map = L.map(holder, { keyboard: false });
    L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
                { attribution: "Tiles &copy; Esri" }).addTo(map);
    L.polyline(d.points, { color: "magenta", weight: 4 }).addTo(map);
    d.points.forEach((point, i) => L.circleMarker(point, { radius: 7 }).addTo(map)
      .bindTooltip(i ? d.arrival : d.departure, { permanent: true }));
    map.fitBounds(d.points, { padding: [50, 50] });
  } else {
    holder.textContent = "The map needs an internet connection.";
  }

  keys = e => {
    const key = e.key.toLowerCase();
    if (e.metaKey || e.ctrlKey) return;
    if (key === "b" || key === "escape") return viewOld();
    if (key !== "d" && key !== "a") return;
    e.preventDefault();   // stops the letter being typed into the box
    timeWindow(filename, d, key === "d" ? "departure" : "arrival");
  };
}

// The small window that sits on top of everything.
function timeWindow(filename, d, which) {
  const pageKeys = keys;
  keys = null;
  const cover = document.body.appendChild(el("div"));
  cover.id = "cover";
  const box = cover.appendChild(el("div"));
  box.id = "box";
  box.appendChild(el("div", `Actual ${which} time`));
  const input = box.appendChild(el("input"));
  input.placeholder = "HHMM";
  input.maxLength = 5;
  input.value = d["actual_" + which] || "";
  const error = box.appendChild(el("div", "", undefined));
  error.id = "error";
  box.appendChild(el("div", "Enter = save    Esc = cancel", "dim"));

  const close = () => { cover.remove(); keys = pageKeys; };
  input.onkeydown = async e => {
    e.stopPropagation();
    if (e.key === "Escape") return close();
    if (e.key !== "Enter") return;
    const updated = await api.set_time(filename, "actual_" + which, input.value);
    if (!updated) { error.textContent = "Use 24 hour time, like 0930."; return; }
    cover.remove();
    draw(filename, updated);
  };
  input.focus();
  input.select();
}

async function home() {
  page("Home", "↑↓ move    Enter select");
  add("div", "What would you like to do?");
  const i = await choose(["Create New", "View Old", "Quit"]);
  if (i === 0) newFlight();
  else if (i === 1) viewOld();
  else api.quit();
}

document.addEventListener("keydown", e => { if (keys) keys(e); });
window.addEventListener("pywebviewready", () => { api = pywebview.api; home(); });
</script>
</body>
</html>
"""


if __name__ == "__main__":
    webview.create_window("AVICALC", html=PAGE, js_api=Api(),
                          width=1100, height=780, min_size=(800, 640))
    webview.start()
