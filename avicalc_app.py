"""AVICALC as a desktop app. Uses the maths and saved flights from AVICALC.py."""
import json
import math
import os
from datetime import datetime

import webview
from pygeomag import GeoMag

import AVICALC as core

SETTINGS = os.path.join(core.HERE, "settings.json")
FORMULAS = ["Wind Correction Angle", "True Heading", "Magnetic Heading", "Ground Speed", "ETI"]


def variation_at(points, date_text):
    """Magnetic variation halfway along the route. East is positive, west is negative."""
    lat = (points[0][0] + points[1][0]) / 2
    lon = (points[0][1] + points[1][1]) / 2
    lon = (lon + 180) % 360 - 180
    try:
        when = datetime.strptime(date_text, "%d-%m-%Y")
    except ValueError:
        when = datetime.now()
    year = when.year + (when.timetuple().tm_yday - 1) / 365.25
    return GeoMag().calculate(glat=lat, glon=lon, alt=0, time=year).d


def formula_lines(d, track, dist, var):
    """Each formula, then the same formula with this flight's numbers in it."""
    if "wind_speed" not in d:
        return {}
    ws, wd, tas = d["wind_speed"], d["wind_direction"], d["tas"]
    result = core.wind_triangle(track, dist, tas, wd, ws)
    if not result:
        return {}
    heading, gs, minutes = result
    wca = (heading - track + 180) % 360 - 180
    var_text = f"{abs(var):.1f}{'E' if var >= 0 else 'W'}"
    sign = "-" if var >= 0 else "+"  # east is subtracted, west is added
    return {
        "Wind Correction Angle": ["WCA = sin-1( WS × sin(WD − TC) ÷ TAS )",
            f"sin-1( {ws:g} × sin({wd:g} − {track:.1f}) ÷ {tas:g} ) = {wca:+.1f}°"],
        "True Heading": ["TH = TC + WCA",
            f"{track:.1f} + ({wca:+.1f}) = {heading:.1f}°T"],
        "Magnetic Heading": ["MH = TH − east variation  (or + west variation)",
            f"{heading:.1f} {sign} {var_text} = {(heading - var) % 360:.1f}°M"],
        "Ground Speed": ["GS = TAS × cos(WCA) − WS × cos(WD − TC)",
            f"{tas:g} × cos({wca:.1f}) − {ws:g} × cos({wd:g} − {track:.1f}) = {gs:.1f} kt"],
        "ETI": ["ETI = Distance ÷ GS × 60",
            f"{dist:.1f} ÷ {gs:.1f} × 60 = {minutes:.1f} min"],
    }


class Api:
    """The functions the app window can call."""

    def __init__(self):
        self._airports = core.load_airports()
        self._names = {a[0]: a[1] for a in self._airports}

    def search(self, text):
        matches = core.find(self._airports, text.strip()) if text.strip() else []
        return [[code, f"{code}  {name} ({region})"] for code, name, town, region in matches]

    def settings(self):
        """The saved formula choices, or None the first time the app is opened."""
        try:
            with open(SETTINGS) as f:
                chosen = json.load(f)["formulas"]
        except (OSError, ValueError, KeyError):
            chosen = None
        return {"all": FORMULAS, "chosen": chosen}

    def save_formulas(self, chosen):
        with open(SETTINGS, "w") as f:
            json.dump({"formulas": [name for name in FORMULAS if name in chosen]}, f)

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

        track, dist = core.track_and_distance(dep, arr)
        var = variation_at(d["points"], d.get("date", ""))
        d["variation"] = round(var, 1)
        if "wind_speed" in d:
            result = core.wind_triangle(track, dist, d["tas"], d["wind_direction"], d["wind_speed"])
            if result:
                d["magnetic_heading"] = round(result[0] - var) % 360
        chosen = self.settings()["chosen"] or []
        lines = formula_lines(d, track, dist, var)
        d["formulas"] = [[name] + lines[name] for name in chosen if name in lines]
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
  #map { flex: 1 0 260px; border-radius: 12px; }
  .formula { border-left: 3px solid #2743c9; padding: 2px 12px; margin-bottom: 8px; }
  .formula b { color: #ff7ad9; }
  .formula div:last-child { color: #7dffb0; }
  .grid, .tiles, .formula { flex-shrink: 0; }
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
(() => {   // keeps our names from clashing with pywebview's own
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
  const magnetic = d.magnetic_heading === undefined ? "-" : String(d.magnetic_heading).padStart(3, "0") + "°M";
  const variation = Math.abs(d.variation).toFixed(1) + "°" + (d.variation >= 0 ? "E" : "W");
  for (const [label, value] of [["TRUE HEADING", degrees("heading")],
                                ["MAG HEADING", magnetic],
                                ["GROUND SPEED", show("ground_speed", " kt")],
                                ["ETI", show("time_min", " min")]]) {
    const tile = tiles.appendChild(el("div", label, "tile"));
    tile.appendChild(el("b", value));
  }

  const grid = add("div", undefined, "grid");
  const wind = d.wind_speed === undefined ? "-" : `${degrees("wind_direction")} at ${d.wind_speed} kt`;
  for (const text of [
    "Aircraft: " + show("aircraft"), "Track: " + degrees("track"), "Distance: " + show("distance_nm", " NM"),
    "Mag variation: " + variation,
    "Wind: " + wind, "TAS: " + show("tas", " kt"), "Created: " + show("date") + " " + show("time"),
    "Actual dep: " + show("actual_departure"), "Actual arr: " + show("actual_arrival"),
    "Flown: " + (d.flown === null ? "-" : d.flown + " min")]) {
    grid.appendChild(el("div", text));
  }

  for (const [name, formula, working] of d.formulas) {
    const block = add("div", undefined, "formula");
    block.appendChild(el("b", name));
    block.appendChild(el("div", formula));
    block.appendChild(el("div", working));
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

// A list where Enter or Space ticks items. Gives back the ticked names.
function tick(names, ticked) {
  return new Promise(done => {
    let at = 0;
    const on = new Set(ticked);
    const list = main.appendChild(el("div"));
    const rows = [...names, "Done"].map((name, i) => {
      const row = list.appendChild(el("div", "", "option"));
      row.onclick = () => { at = i; toggle(); };
      return row;
    });
    const draw = () => rows.forEach((row, i) => {
      row.textContent = i === names.length ? "Done" : (on.has(names[i]) ? "[x] " : "[ ] ") + names[i];
      row.classList.toggle("on", i === at);
    });
    const toggle = () => {
      if (at === names.length) { keys = null; return done([...on]); }
      on.has(names[at]) ? on.delete(names[at]) : on.add(names[at]);
      draw();
    };
    keys = e => {
      if (e.key === "Escape") return home();
      if (e.key === "ArrowUp") at = (at - 1 + rows.length) % rows.length;
      else if (e.key === "ArrowDown") at = (at + 1) % rows.length;
      else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); return toggle(); }
      else return;
      e.preventDefault();
      draw();
    };
    draw();
  });
}

async function chooseFormulas() {
  page("Formulas", "↑↓ move    Enter or Space tick    Done when finished");
  const settings = await api.settings();
  add("div", "Do you want to see the formulas on your flight plans?");
  let chosen = [];
  if (await choose(["Yes", "No"]) === 0) {
    add("div", "Which ones do you want?");
    chosen = await tick(settings.all, settings.chosen || []);
  }
  await api.save_formulas(chosen);
  home();
}

async function start() {
  if ((await api.settings()).chosen === null) chooseFormulas();
  else home();
}

async function home() {
  page("Home", "↑↓ move    Enter select");
  add("div", "What would you like to do?");
  const i = await choose(["Create New", "View Old", "Formulas", "Quit"]);
  if (i === 0) newFlight();
  else if (i === 1) viewOld();
  else if (i === 2) chooseFormulas();
  else api.quit();
}

// Keep the cursor in the box that is waiting for typing.
function refocus() {
  const box = document.querySelector("#cover input") ||
              document.querySelector("#main input:not([disabled])");
  if (box && document.activeElement !== box) box.focus();
}
document.addEventListener("keydown", e => { if (keys) keys(e); else refocus(); });
document.addEventListener("click", refocus);
window.addEventListener("focus", refocus);
window.addEventListener("pywebviewready", () => { api = pywebview.api; start(); });
})();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    webview.create_window("AVICALC", html=PAGE, js_api=Api(),
                          width=1100, height=780, min_size=(800, 640))
    webview.start()
