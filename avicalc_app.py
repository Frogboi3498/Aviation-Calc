"""AVICALC as a desktop app. Uses the maths and saved flights from AVICALC.py."""
import array
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import wave
from datetime import datetime, timedelta, timezone

import webview
from pygeomag import GeoMag

import AVICALC as core

SETTINGS = os.path.join(core.HERE, "settings.json")
FORMULAS = ["Wind Correction Angle", "True Heading", "Magnetic Heading", "Ground Speed", "ETI"]

EXPLAIN = {
    "Wind Correction Angle": "How far to point the nose into the wind so you don't drift off track. "
        "WS is wind speed, WD is where the wind comes from, TC is true course (your track), "
        "TAS is true airspeed. A plus answer means turn right, a minus answer means turn left.",
    "True Heading": "The direction to point the nose, measured from true north. "
        "It is your true course with the wind correction added.",
    "Magnetic Heading": "The heading measured from magnetic north, which is what your compass shows. "
        "Remember: east is least (subtract it), west is best (add it).",
    "Ground Speed": "How fast you move over the ground. A headwind makes it lower than TAS "
        "and a tailwind makes it higher.",
    "ETI": "Estimated time interval: how long the leg should take. Distance in NM divided by "
        "ground speed in knots gives hours, and × 60 turns that into minutes.",
}


def make_plane_sound(path):
    """Creates a short propeller plane fly-past as a WAV file."""
    rate, seconds = 22050, 3.5
    samples = array.array("h")
    phase = noise = 0.0
    for i in range(int(rate * seconds)):
        t = i / rate
        pitch = 105 - 18 * math.tanh((t - 1.8) * 2.5)  # drops as the plane passes
        phase += 2 * math.pi * pitch / rate
        engine = sum(math.sin(k * phase) / k for k in range(1, 9))
        chop = 0.7 + 0.3 * math.sin(phase * 0.5)
        noise += 0.08 * (random.uniform(-1, 1) - noise)  # soft wind noise
        loudness = math.exp(-((t - 1.8) / 1.1) ** 2) * min(1, t * 4, (seconds - t) * 3)
        value = (engine * chop * 0.4 + noise) * loudness * 0.6
        samples.append(int(max(-1, min(1, value)) * 32767))
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(samples.tobytes())


def play_plane_sound():
    """Plays the sound. If anything goes wrong, the app just stays quiet."""
    try:
        path = os.path.join(tempfile.gettempdir(), "avicalc_plane.wav")
        make_plane_sound(path)
        if sys.platform == "win32":
            import winsound
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
            return
        env = dict(os.environ)
        if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
            env["LD_LIBRARY_PATH"] = env.get("LD_LIBRARY_PATH_ORIG", "")
        players = ["afplay"] if sys.platform == "darwin" else ["paplay", "pw-play", "aplay"]
        for player in players:
            if shutil.which(player):
                subprocess.Popen([player, path], env=env, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                return
    except (OSError, RuntimeError):
        pass


# rough heights above sea level for each forecast level
LEVELS = [["Surface (10 m above ground)", "10m"], ["About 2,500 ft", "925hPa"],
          ["About 5,000 ft", "850hPa"], ["About 10,000 ft", "700hPa"]]


def get_forecast(lat, lon, time_text, level):
    """Forecast from Open-Meteo. time_text is HHMM local time at the place, or "now"."""
    wanted = ["temperature_2m", "pressure_msl", "cloud_cover",
              f"wind_speed_{level}", f"wind_direction_{level}"]
    query = urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "hourly": ",".join(wanted),
        "wind_speed_unit": "kn", "timezone": "auto", "forecast_days": 3})
    url = "https://api.open-meteo.com/v1/forecast?" + query
    with urllib.request.urlopen(url, timeout=10) as response:
        data = json.load(response)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    now += timedelta(seconds=data["utc_offset_seconds"])  # local time at departure
    when = now
    if time_text != "now":
        when = now.replace(hour=int(time_text[:2]), minute=int(time_text[2:]))
        if when < now - timedelta(hours=1):  # already gone, so they mean tomorrow
            when += timedelta(days=1)

    hour = (when + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:00")  # nearest hour
    values = data["hourly"]
    i = values["time"].index(hour)
    speed, direction = values[f"wind_speed_{level}"][i], values[f"wind_direction_{level}"][i]
    if speed is None or direction is None:
        raise ValueError("no wind for that level")
    return {"for": when.strftime("%d-%m %H:%M"), "level": dict((k, n) for n, k in LEVELS)[level],
            "wind_speed": round(speed), "wind_direction": round(direction) % 360,
            "temperature": values["temperature_2m"][i], "qnh": values["pressure_msl"][i],
            "cloud": values["cloud_cover"][i]}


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
        "Wind Correction Angle": ["WCA = asin( WS × sin(WD − TC) ÷ TAS )",
            f"asin( {ws:g} × sin({wd:g} − {track:.1f}) ÷ {tas:g} ) = {wca:+.1f}°"],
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
        self._airports = []
        self._names = {}
        self._error = ""
        self._ready = threading.Event()

    def _load(self):
        """Runs behind the splash screen."""
        play_plane_sound()
        try:
            self._airports = core.load_airports()
            self._names = {a[0]: a[1] for a in self._airports}
        except Exception as error:  # show any problem in the window
            self._error = f"Couldn't load the airport list. Check your internet. ({error})"
        self._ready.set()

    def wait_ready(self):
        self._ready.wait()
        return self._error

    def search(self, text):
        matches = core.find(self._airports, text.strip()) if text.strip() else []
        return [[code, f"{code}  {name} ({region})"] for code, name, town, region in matches]

    def settings(self):
        """Saved choices. A value is None until the person has picked it."""
        saved = self._saved()
        return {"all": FORMULAS, "chosen": saved.get("formulas"), "theme": saved.get("theme")}

    def save_formulas(self, chosen):
        self._save("formulas", [name for name in FORMULAS if name in chosen])

    def save_theme(self, theme):
        self._save("theme", "gui" if theme == "gui" else "terminal")

    def _saved(self):
        try:
            with open(SETTINGS) as f:
                saved = json.load(f)
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, key, value):
        saved = self._saved()
        saved[key] = value
        with open(SETTINGS, "w") as f:
            json.dump(saved, f)

    def aircraft(self):
        return core.AIRCRAFT

    def levels(self):
        return LEVELS

    def forecast(self, dep, time_text, level):
        try:
            lat, lon = core.COORDS[dep]
            return get_forecast(lat, lon, time_text, level)
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return None  # no internet, or no forecast

    def create(self, dep, arr, aircraft, ws, wd, tas, weather=None):
        filename = core.save_flight(dep, arr, aircraft)
        track, dist = core.track_and_distance(dep, arr)
        data = {"track": round(track), "distance_nm": round(dist, 1),
                "wind_speed": ws, "wind_direction": wd, "tas": tas}
        if weather:
            data["weather"] = weather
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
        d["explain"] = EXPLAIN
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
  .formula .why { color: #7c89ac; }
  .formula div:last-child { color: #7dffb0; }
  .grid, .tiles, .formula { flex-shrink: 0; }
  #main > div:not(#map) { flex-shrink: 0; }
  #cover { position: fixed; inset: 0; background: #000a; z-index: 2000;
           display: flex; align-items: center; justify-content: center; }
  #box { background: #111a33; border: 1px solid #4a68ff; border-radius: 12px; padding: 20px 26px;
         box-shadow: 0 20px 60px #000c; width: 360px; }
  #box input { font-size: 30px; width: 100%; margin: 8px 0; }
  #error { color: #ff8a8a; min-height: 1.6em; }
  #splash { position: fixed; inset: 0; z-index: 3000; background: #0b1020; display: flex;
            flex-direction: column; align-items: center; justify-content: center;
            transition: opacity .5s; overflow: hidden; }
  #splash svg { width: 150px; height: 150px; }
  #splash h1 { letter-spacing: 10px; margin: 18px 0 4px; }
  #bar { width: 260px; height: 6px; background: #222c4a; border-radius: 3px; margin-top: 18px; }
  #bar div { height: 100%; width: 0; border-radius: 3px; background: #ff7ad9;
             animation: fill 3.2s ease-in-out forwards; }
  #flyer { position: absolute; top: 18%; left: -60px; font-size: 42px;
           animation: fly 3.4s linear forwards; }
  @keyframes fill { to { width: 100%; } }
  @keyframes fly { to { left: 110%; top: 10%; } }
  .gui-only { display: none; }
  #splash { color: #d7e0f5; }

  /* ---------- clean GUI look ---------- */
  body.gui { background: #f3f5fb; color: #1c2540;
             font: 15px/1.6 -apple-system, "Segoe UI", system-ui, sans-serif; }
  body.gui .gui-only { display: inline-block; }
  body.gui .prompt { display: none; }
  body.gui header { background: linear-gradient(90deg, #2743c9, #6a4be8); padding: 14px 24px;
                    box-shadow: 0 2px 12px #2743c955; }
  body.gui main { padding: 24px max(24px, calc(50% - 460px)); }
  body.gui footer { border-color: #dde2f0; color: #66708f; font-size: 13px; }
  body.gui .dim { color: #66708f; }
  body.gui .option { background: white; border: 1px solid #dde2f0; border-radius: 12px;
                     padding: 11px 18px; margin: 5px 0; box-shadow: 0 1px 3px #1c254012; }
  body.gui .option::before { content: ""; }
  body.gui .option:hover { border-color: #6a4be8; }
  body.gui .option.on { background: #2743c9; border-color: #2743c9; color: white; }
  body.gui .line { margin: 8px 0; font-weight: 600; }
  body.gui input { background: white; color: #1c2540; border: 1px solid #c3cbe4;
                   border-radius: 9px; padding: 8px 12px; }
  body.gui input:focus { border-color: #2743c9; box-shadow: 0 0 0 3px #2743c933; }
  body.gui .line input { width: 45%; }
  button { font: 600 14px system-ui, sans-serif; border: 0; border-radius: 9px; padding: 9px 16px;
           margin: 0 0 0 8px; background: #2743c9; color: white; cursor: pointer; }
  button.plain { background: #e3e7f5; color: #1c2540; }
  header button { float: right; margin: -5px 0; background: #ffffff2e; }
  .toolbar { margin-bottom: 10px; }
  .toolbar button { margin: 0 8px 0 0; }
  body.gui .title { color: #2743c9; font-size: 28px; }
  body.gui .tile { background: white; border: 0; box-shadow: 0 4px 14px #1c254018; padding: 12px; }
  body.gui .tile b { color: #2743c9; font-size: 24px; }
  body.gui .formula { background: white; border-radius: 0 10px 10px 0; padding: 10px 16px; }
  body.gui .formula b { color: #2743c9; }
  body.gui .formula div:last-child { color: #0a7a45; }
  body.gui .formula .why { color: #66708f; }
  body.gui #box { background: white; border: 0; }
  body.gui #error { color: #c0262d; }
</style>
</head>
<body>
<div id="splash">
  <div id="flyer">✈</div>
  <svg viewBox="64 64 896 896">
    <rect x="64" y="64" width="896" height="896" rx="200" fill="#2743c9"/>
    <path d="M190 840 Q230 520 470 506" fill="none" stroke="#ff7ad9" stroke-width="34"
          stroke-linecap="round" stroke-dasharray="1 62"/>
    <path transform="translate(570 450) rotate(45)" fill="white"
          d="M0-300 34-270 44-200V-80L300 60V125L44 50 36 190 125 255V300L0 268-125 300V255L-36 190-44 50-300 125V60L-44-80V-200L-34-270Z"/>
  </svg>
  <h1>AVICALC</h1>
  <div class="dim" id="status">Preparing for departure...</div>
  <div id="bar"><div></div></div>
</div>
<header><span id="head">✈ AVICALC</span><button class="gui-only" id="homeButton">Home</button></header>
<main id="main"></main>
<footer id="foot"></footer>
<script>
(() => {   // keeps our names from clashing with pywebview's own
const main = document.getElementById("main");
let keys = null;   // what the keyboard does on this page
let map = null;
let explaining = false;   // are the formula explanations showing?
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
    const line = add("div", undefined, "line");
    line.appendChild(el("span", "❯ ", "prompt"));
    line.appendChild(el("span", question));
    const input = line.appendChild(el("input"));
    const next = line.appendChild(el("button", "Next", "gui-only"));
    const submit = () => {
      const value = check(input.value.trim());
      if (value === null || value === "") return input.select();
      input.disabled = true;
      next.remove();
      done(value);
    };
    next.onclick = submit;
    input.onkeydown = e => {
      e.stopPropagation();
      if (e.key === "Escape") return home();
      if (e.key === "Enter") submit();
    };
    input.focus();
  });
}

const number = text => (text !== "" && Number(text) >= 0 && Number(text) < 1000) ? Number(text) : null;

const clock = text => {
  if (text === "") return "now";
  const t = text.replace(":", "");
  return /^([01][0-9]|2[0-3])[0-5][0-9]$/.test(t) ? t : null;
};

const describe = w => `  Forecast for ${w.for} local, ${w.level}: ` +
  `wind ${String(w.wind_direction).padStart(3, "0")}°T at ${w.wind_speed} kt, ` +
  `ground temp ${w.temperature}°C, QNH ${Math.round(w.qnh)}, cloud ${w.cloud}%`;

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

  let ws, wd, weather = null;
  add("div", "Where should the wind come from?");
  if (await choose(["Check the forecast", "Enter my own"]) === 0) {
    const time = await ask("Departure time, local HHMM (blank = now):", clock);
    add("div", "Which height?");
    const levels = await api.levels();
    const level = levels[await choose(levels.map(l => l[0]))];
    add("div", "  Checking the weather...", "dim");
    const found = await api.forecast(dep, time, level[1]);
    if (!found) {
      add("div", "  Couldn't get the forecast. Enter your own wind.", "dim");
    } else {
      add("div", describe(found), "dim");
      add("div", "Use this wind?");
      if (await choose(["Yes, use it", "No, enter my own"]) === 0) {
        weather = found;
        ws = found.wind_speed;
        wd = found.wind_direction;
      }
    }
  }
  if (ws === undefined) {
    ws = await ask("Wind speed (kt):", number);
    wd = await ask("Wind direction (°T):", number);
  }
  const tas = await ask("True airspeed (kt):", number);
  const filename = await api.create(dep, arr, aircraft, ws, wd, tas, weather);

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
  page("Flight plan", "D = departure time    A = arrival time    E = explain formulas    B = back");
  const show = (key, unit = "") => d[key] === undefined ? "-" : d[key] + unit;
  const degrees = key => d[key] === undefined ? "-" : String(d[key]).padStart(3, "0") + "°T";

  add("div", `${d.departure} → ${d.arrival}`, "title");
  add("div", `${d.names[0]}  to  ${d.names[1]}`, "dim");

  const bar = add("div", undefined, "toolbar gui-only");
  for (const [label, key] of [["Departure time", "d"], ["Arrival time", "a"],
                              ["Explain formulas", "e"], ["Back", "b"]]) {
    const button = bar.appendChild(el("button", label, key === "b" ? "plain" : ""));
    button.onclick = event => {
      event.stopPropagation();
      button.blur();
      keys({ key, preventDefault() {} });
    };
  }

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

  if (d.weather) {
    add("div", describe(d.weather).trim() + "  (Open-Meteo.com)", "dim");
  }

  for (const [name, formula, working] of d.formulas) {
    const block = add("div", undefined, "formula");
    block.appendChild(el("b", name));
    if (explaining) block.appendChild(el("div", d.explain[name], "why"));
    block.appendChild(el("div", formula));
    block.appendChild(el("div", working));
  }

  if (explaining && !d.formulas.length) {
    add("div", "No formulas to explain here. Pick some from Formulas on the main menu.", "dim");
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
    if (key === "e") {
      explaining = !explaining;
      const scrolled = main.scrollTop;
      draw(filename, d);
      main.scrollTop = scrolled;
      return;
    }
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
  const save = async () => {
    const updated = await api.set_time(filename, "actual_" + which, input.value);
    if (!updated) { error.textContent = "Use 24 hour time, like 0930."; return; }
    cover.remove();
    draw(filename, updated);
  };
  const buttons = box.appendChild(el("div", undefined, "gui-only"));
  buttons.appendChild(el("button", "Save")).onclick = save;
  buttons.appendChild(el("button", "Cancel", "plain")).onclick = close;
  input.onkeydown = e => {
    e.stopPropagation();
    if (e.key === "Escape") close();
    else if (e.key === "Enter") save();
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
      row.textContent = i === names.length ? "Done" : (document.body.classList.contains("gui")
        ? (on.has(names[i]) ? "☑  " : "☐  ") : (on.has(names[i]) ? "[x] " : "[ ] ")) + names[i];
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

function applyTheme(theme) {
  document.body.classList.toggle("gui", theme === "gui");
}

async function chooseTheme() {
  page("Appearance", "↑↓ move    Enter select");
  add("div", "How should AVICALC look?");
  const theme = ["terminal", "gui"][await choose(["Terminal style", "Clean GUI"])];
  applyTheme(theme);
  await api.save_theme(theme);
}

async function start() {
  const splash = document.getElementById("splash");
  const [problem] = await Promise.all([api.wait_ready(),
                                       new Promise(done => setTimeout(done, 3200))]);
  if (problem) {
    document.getElementById("status").textContent = problem;
    return;
  }
  const saved = await api.settings();
  applyTheme(saved.theme);
  splash.style.opacity = 0;
  setTimeout(() => splash.remove(), 500);
  if (!saved.theme) await chooseTheme();
  if (!saved.chosen) chooseFormulas();
  else home();
}

async function home() {
  page("Home", "↑↓ move    Enter select");
  add("div", "What would you like to do?");
  const i = await choose(["Create New", "View Old", "Formulas", "Appearance", "Quit"]);
  if (i === 0) newFlight();
  else if (i === 1) viewOld();
  else if (i === 2) chooseFormulas();
  else if (i === 3) { await chooseTheme(); home(); }
  else api.quit();
}

// Keep the cursor in the box that is waiting for typing.
function refocus() {
  const box = document.querySelector("#cover input") ||
              document.querySelector("#main input:not([disabled])");
  if (box && document.activeElement !== box) box.focus();
}
document.getElementById("homeButton").onclick = () => { if (!document.getElementById("splash")) home(); };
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
    api = Api()
    webview.create_window("AVICALC", html=PAGE, js_api=api, background_color="#0b1020",
                          width=1100, height=780, min_size=(800, 640))
    icon = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))),
                        "icon.png")
    if sys.platform.startswith("linux") and os.path.exists(icon):
        webview.start(api._load, icon=icon)
    else:
        webview.start(api._load)
