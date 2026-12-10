import csv
import curses
import html
import json
import math
import os
import pathlib
import urllib.request
import webbrowser
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"
FILE = os.path.join(HERE, "airports.csv")
FLIGHTS = os.path.join(HERE, "flights")

COORDS = {}
AIRCRAFT = ["Cessna 152", "Cessna 172", "Piper PA-28", "Diamond DA40", "Jabiru J230", "Other"]


# ---------- AIRPORTS ----------
def load_airports():
    if not os.path.exists(FILE):
        print("Downloading airport list...")
        urllib.request.urlretrieve(URL, FILE)

    airports = []
    with open(FILE, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            code = row["icao_code"] or row["gps_code"]
            if row["type"] != "closed" and len(code) == 4 and code.isalpha():
                airports.append((code, row["name"], row["municipality"], row["iso_region"]))
                if row["icao_code"] or code not in COORDS:
                    COORDS[code] = (float(row["latitude_deg"]), float(row["longitude_deg"]))
    return airports


def find(airports, text):
    text = text.lower()
    exact = [a for a in airports if a[0].lower() == text]
    if exact:
        return exact
    matches = [a for a in airports if text in a[1].lower() or text in a[2].lower()]
    matches.sort(key=lambda a: (a[2].lower() != text,
                                text not in a[1].lower().split(),
                                not a[1].lower().startswith(text),
                                not a[3].startswith("AU-")))
    return matches[:8]


# ---------- SCREEN HELPERS ----------
def put(screen, row, col, text, style=curses.A_NORMAL):
    """Like addstr, but doesn't crash if the text goes off the screen."""
    height, width = screen.getmaxyx()
    if 0 <= row < height and 0 <= col < width - 1:
        screen.addstr(row, col, text[:width - 1 - col], style)


def menu(screen, title, options):
    selected = 0
    top = 0
    while True:
        screen.clear()
        put(screen, 0, 0, title, curses.A_BOLD)
        rows = max(1, screen.getmaxyx()[0] - 3)  # how many options fit
        top = max(min(top, selected), selected - rows + 1)
        for line, i in enumerate(range(top, min(top + rows, len(options)))):
            style = curses.A_REVERSE if i == selected else curses.A_NORMAL
            put(screen, line + 2, 2, options[i], style)

        key = screen.getch()
        if key == curses.KEY_UP:
            selected = (selected - 1) % len(options)
        elif key == curses.KEY_DOWN:
            selected = (selected + 1) % len(options)
        elif key in (curses.KEY_ENTER, 10, 13):
            return options[selected]


def ask_text(screen, row, question):
    put(screen, row, 0, question)
    screen.clrtoeol()
    curses.echo()
    curses.curs_set(1)
    text = screen.getstr().decode().strip()
    curses.noecho()
    curses.curs_set(0)
    return text


def ask_number(screen, row, question):
    while True:
        try:
            number = float(ask_text(screen, row, question))
            if 0 <= number < 1000:
                return number
        except ValueError:
            pass


def ask_place(screen, airports, question):
    message = ""
    while True:
        screen.clear()
        put(screen, 1, 0, message)
        text = ask_text(screen, 0, question + " ")

        matches = find(airports, text) if text else []
        if not matches:
            message = "Not found, try again."
            continue

        labels = {f"{c}  {n} ({r})"[:70]: c for c, n, m, r in matches}
        choice = menu(screen, "Which one?", list(labels) + ["Search again"])
        if choice != "Search again":
            return labels[choice]
        message = ""


def ask_aircraft(screen):
    choice = menu(screen, "Aircraft:", AIRCRAFT)
    if choice != "Other":
        return choice

    name = ""
    while not name:
        screen.clear()
        name = ask_text(screen, 0, "Type the aircraft: ")
    return name


# ---------- MATHS ----------
def track_and_distance(dep, arr):
    lat1, lon1 = map(math.radians, COORDS[dep])
    lat2, lon2 = map(math.radians, COORDS[arr])
    dlon = lon2 - lon1

    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    dist = 2 * 3440.065 * math.asin(math.sqrt(a))  # nautical miles

    y = math.sin(dlon) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    track = math.degrees(math.atan2(y, x)) % 360
    return track, dist


def wind_triangle(track, dist, tas, wd, ws):
    angle = math.radians(wd - track)
    cross = ws * math.sin(angle) / tas if tas > 0 else 2
    if abs(cross) > 1:
        return None
    wca = math.asin(cross)
    gs = tas * math.cos(wca) - ws * math.cos(angle)
    if gs <= 0:
        return None
    heading = (track + math.degrees(wca)) % 360
    return heading, gs, dist / gs * 60


# ---------- FILES ----------
def save_flight(dep, arr, aircraft):
    os.makedirs(FLIGHTS, exist_ok=True)

    now = datetime.now()
    today = now.strftime("%d-%m-%Y")
    time = now.strftime("%H%M")
    # keep only characters that are safe in a file name
    plane = "".join(ch if ch.isalnum() or ch == "-" else "_" for ch in aircraft)
    name = f"{dep}-{arr}-{today}-{time}-{plane}"
    path = os.path.join(FLIGHTS, name + ".json")

    number = 2
    while os.path.exists(path):  # don't overwrite an earlier flight
        path = os.path.join(FLIGHTS, f"{name}-{number}.json")
        number += 1

    with open(path, "w") as f:
        json.dump({"departure": dep, "arrival": arr, "aircraft": aircraft,
                   "date": today, "time": time}, f, indent=2)
    return os.path.basename(path)


def update_flight(filename, extra):
    path = os.path.join(FLIGHTS, filename)
    with open(path) as f:
        data = json.load(f)
    data.update(extra)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


# ---------- MAPS ----------
MAP_PAGE = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>__TITLE__</title>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js"></script>
<style>
  html, body, #map { height: 100%; margin: 0; }
  #info { position: absolute; top: 10px; right: 10px; z-index: 1000; background: white;
          color: black; padding: 10px 14px; border-radius: 8px; font: 14px sans-serif;
          box-shadow: 0 2px 8px #0005; }
</style>
</head>
<body>
<div id="map"></div>
<div id="info">__INFO__</div>
<script>
  const points = __POINTS__;
  const names = __NAMES__;
  const map = L.map("map");
  L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
              { attribution: "Tiles &copy; Esri" }).addTo(map);
  L.polyline(points, { color: "magenta", weight: 4 }).addTo(map);
  points.forEach((point, i) => {
    L.circleMarker(point, { radius: 7, color: "blue" }).addTo(map)
      .bindTooltip(names[i], { permanent: true });
  });
  map.fitBounds(points, { padding: [60, 60] });
</script>
</body>
</html>
"""


def write_map(filename):
    """Makes a map page to go with a flight file. Returns the map's path."""
    with open(os.path.join(FLIGHTS, filename)) as f:
        data = json.load(f)
    dep, arr = data["departure"], data["arrival"]
    lat1, lon1 = COORDS[dep]
    lat2, lon2 = COORDS[arr]
    if lon2 - lon1 > 180:  # take the short way across the date line
        lon2 -= 360
    elif lon1 - lon2 > 180:
        lon2 += 360

    track, dist = track_and_distance(dep, arr)
    lines = [f"{dep} to {arr}", data.get("aircraft", ""),
             f"Track {track:03.0f}T", f"Distance {dist:.1f} NM"]
    info = "<br>".join(html.escape(line) for line in lines if line)

    page = (MAP_PAGE.replace("__TITLE__", f"{dep} to {arr}")
            .replace("__POINTS__", json.dumps([[lat1, lon1], [lat2, lon2]]))
            .replace("__NAMES__", json.dumps([dep, arr]))
            .replace("__INFO__", info))

    map_name = filename[:-5] + ".html"
    map_path = os.path.join(FLIGHTS, map_name)
    with open(map_path, "w", encoding="utf-8") as f:
        f.write(page)
    update_flight(filename, {"map": map_name})
    return map_path


def add_missing_maps():
    """Gives every older flight file a map too."""
    if not os.path.isdir(FLIGHTS):
        return
    for filename in os.listdir(FLIGHTS):
        map_path = os.path.join(FLIGHTS, filename[:-5] + ".html")
        if filename.endswith(".json") and not os.path.exists(map_path):
            try:
                write_map(filename)
            except (OSError, ValueError, KeyError):
                print("Couldn't make a map for", filename)


# ---------- ACTUAL TIMES ----------
def ask_time(screen, row, question):
    """Returns a time like 0930, or None if left blank."""
    while True:
        text = ask_text(screen, row, question).replace(":", "")
        if text == "":
            return None
        if len(text) == 4 and text.isdecimal() and int(text[:2]) < 24 and int(text[2:]) < 60:
            return text


def minutes_between(start, end):
    start_min = int(start[:2]) * 60 + int(start[2:])
    end_min = int(end[:2]) * 60 + int(end[2:])
    return (end_min - start_min) % (24 * 60)  # works past midnight


# ---------- THE FLIGHT CARD ----------
def box(screen, top, left, height, width, style):
    put(screen, top, left, "╭" + "─" * (width - 2) + "╮", style)
    for row in range(top + 1, top + height - 1):
        put(screen, row, left, "│", style)
        put(screen, row, left + width - 1, "│", style)
    put(screen, top + height - 1, left, "╰" + "─" * (width - 2) + "╯", style)


def show_card(screen, filename, data, names):
    blue = curses.color_pair(1)
    pink = curses.color_pair(2) | curses.A_BOLD
    bold = curses.A_BOLD
    width = 62

    def value(key, form="{}"):
        return form.format(data[key]) if key in data else "-"

    def divider(row):
        put(screen, row, 0, "├" + "─" * (width - 2) + "┤", blue)

    while True:
        screen.clear()
        height, columns = screen.getmaxyx()
        if height < 19 or columns < width + 1:
            put(screen, 0, 0, "Make the terminal bigger,")
            put(screen, 1, 0, "or press B to go back.")
        else:
            dep = data.get("departure", "????")
            arr = data.get("arrival", "????")

            box(screen, 0, 0, 17, width, blue)
            put(screen, 1, 24, "FLIGHT PLAN", bold)
            divider(2)

            put(screen, 3, 3, dep, pink)
            put(screen, 3, 9, "●" + "─" * 20 + " ✈ " + "─" * 20 + "●", blue)
            put(screen, 3, 55, arr, pink)
            put(screen, 4, 3, names.get(dep, "")[:27])
            put(screen, 4, 32, names.get(arr, "")[:27].rjust(27))

            put(screen, 5, 3, f"Aircraft: {value('aircraft')}"[:56])
            put(screen, 6, 3, f"Created:  {value('date')} at {value('time')}")
            divider(7)

            tiles = [("HEADING", value("heading", "{:03d}°T")),
                     ("GROUND SPEED", value("ground_speed", "{} kt")),
                     ("TIME", value("time_min", "{} min"))]
            for i, (label, text) in enumerate(tiles):
                left = 2 + i * 20
                box(screen, 8, left, 4, 18, blue)
                put(screen, 9, left + 1, label.center(16))
                put(screen, 10, left + 1, text.center(16), pink)

            put(screen, 12, 3, f"Track:    {value('track', '{:03d}°T')}")
            put(screen, 12, 34, f"Distance: {value('distance_nm', '{} NM')}")
            wind = f"{data['wind_direction']:03.0f}° at {data['wind_speed']:.0f} kt" if "wind_speed" in data else "-"
            put(screen, 13, 3, f"Wind:     {wind}")
            tas = f"{data['tas']:.0f} kt" if "tas" in data else "-"
            put(screen, 13, 34, f"TAS:      {tas}")
            divider(14)
            off = data.get("actual_departure")
            on = data.get("actual_arrival")
            flown = f"{minutes_between(off, on)} min" if off and on else "-"
            put(screen, 15, 3, f"Actual dep: {off or '-'}")
            put(screen, 15, 24, f"Actual arr: {on or '-'}")
            put(screen, 15, 44, f"Flown: {flown}")
            put(screen, 17, 0, "D = departure time, A = arrival time, M = map, B = back")

        key = screen.getch()
        if key in (ord("b"), ord("B")):
            return
        if height < 19 or columns < width + 1:
            continue

        if key in (ord("m"), ord("M")):
            try:
                webbrowser.open(pathlib.Path(write_map(filename)).as_uri())
            except (OSError, ValueError, KeyError):
                put(screen, 18, 0, "Couldn't make the map. Press any key.")
                screen.getch()
            continue

        if key in (ord("d"), ord("D")):
            field, label = "actual_departure", "departure"
        elif key in (ord("a"), ord("A")):
            field, label = "actual_arrival", "arrival"
        else:
            continue

        time = ask_time(screen, 18, f"Actual {label} time (HHMM, blank = keep): ")
        if time:
            data[field] = time
            update_flight(filename, {field: time})


# ---------- PAGES ----------
def create_new(screen, airports):
    dep = ask_place(screen, airports, "Departure (name or code):")
    arr = ask_place(screen, airports, "Arrival (name or code):")
    aircraft = ask_aircraft(screen)
    filename = save_flight(dep, arr, aircraft)
    track, dist = track_and_distance(dep, arr)

    screen.clear()
    put(screen, 0, 0, f"{dep} to {arr}   Track {track:03.0f}T   Distance {dist:.1f} NM")
    put(screen, 1, 0, f"Aircraft: {aircraft}")
    ws = ask_number(screen, 2, "Wind speed (kt): ")
    wd = ask_number(screen, 3, "Wind direction (deg true): ")
    tas = ask_number(screen, 4, "True airspeed (kt): ")

    data = {"track": round(track), "distance_nm": round(dist, 1),
            "wind_speed": ws, "wind_direction": wd, "tas": tas}
    result = wind_triangle(track, dist, tas, wd, ws)
    if result is None:
        put(screen, 6, 0, "Can't fly that track with this wind and airspeed.")
    else:
        heading, gs, minutes = result
        data.update({"heading": round(heading) % 360, "ground_speed": round(gs),
                     "time_min": round(minutes)})
        put(screen, 6, 0, f"Heading: {data['heading']:03d}T")
        put(screen, 7, 0, f"Ground speed: {gs:.0f} kt")
        put(screen, 8, 0, f"Time: {minutes:.0f} min")
    update_flight(filename, data)
    write_map(filename)

    put(screen, 10, 0, f"Saved as {filename}. Press any key.")
    screen.getch()


def view_old(screen, airports):
    names = {a[0]: a[1] for a in airports}
    while True:
        files = []
        if os.path.isdir(FLIGHTS):
            files = [f for f in os.listdir(FLIGHTS) if f.endswith(".json")]
        if not files:
            screen.clear()
            put(screen, 0, 0, "Nothing saved yet. Press any key.")
            screen.getch()
            return

        # newest first
        files.sort(key=lambda f: os.path.getmtime(os.path.join(FLIGHTS, f)), reverse=True)
        choice = menu(screen, "Pick a flight:", ["Back"] + [f[:-5] for f in files])
        if choice == "Back":
            return

        try:
            with open(os.path.join(FLIGHTS, choice + ".json")) as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            screen.clear()
            put(screen, 0, 0, "Couldn't read that file. Press any key.")
            screen.getch()
            continue
        show_card(screen, choice + ".json", data, names)


def main(screen, airports):
    curses.curs_set(0)  # hide the blinking cursor
    if curses.has_colors():
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_BLUE, -1)
        curses.init_pair(2, curses.COLOR_MAGENTA, -1)

    while True:
        choice = menu(screen, "Main Menu", ["Create New", "View Old", "Quit"])
        if choice == "Quit":
            break
        elif choice == "Create New":
            create_new(screen, airports)
        else:
            view_old(screen, airports)


airport_list = load_airports()
add_missing_maps()
curses.wrapper(main, airport_list)