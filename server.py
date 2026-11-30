#!/usr/bin/env python3
"""A tiny offline server and approximate satellite pass calculator."""

from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from math import asin, atan2, cos, degrees, pi, radians, sin, sqrt
from pathlib import Path
import errno
import json

HOST = "127.0.0.1"
PORT = 8000
EARTH_RADIUS_KM = 6378.137
EARTH_MU_KM3_S2 = 398600.4418
SECONDS_PER_DAY = 86400
SCAN_SECONDS = 30

# These two-line elements were bundled with the app on November 2, 2026.
# They do not update while offline and become less useful as they age.
SATELLITES = {
    "25544": {
        "name": "ISS (ZARYA)",
        "line1": "1 25544U 98067A   26305.40213001  .00006924  00000+0  13304-3 0  9991",
        "line2": "2 25544  51.6333 341.0833 0007085 335.3698  24.6951 15.49140766593021",
    },
    "48274": {
        "name": "CSS (TIANHE)",
        "line1": "1 48274U 21035A   26305.38936678  .00008747  00000+0  10390-3 0  9993",
        "line2": "2 48274  41.4675 208.4160 0004086 243.9286 116.1132 15.61278896314597",
    },
}

DATA_EPOCH = "2026-11-02"


def parse_orbit(name, line1, line2):
    """Read the basic orbital numbers from two TLE lines."""
    line1 = line1.strip()
    line2 = line2.strip()
    if not line1.startswith("1 ") or not line2.startswith("2 "):
        raise ValueError("A TLE must have one line starting with 1 and one starting with 2.")
    if len(line1) < 32 or len(line2) < 63:
        raise ValueError("One of the TLE lines is too short.")
    if line1[2:7].strip() != line2[2:7].strip():
        raise ValueError("The satellite numbers on the two TLE lines do not match.")

    try:
        short_year = int(line1[18:20])
        year = 2000 + short_year if short_year < 57 else 1900 + short_year
        day_of_year = float(line1[20:32])
        epoch = datetime(year, 1, 1, tzinfo=timezone.utc) + timedelta(days=day_of_year - 1)

        parts = line2.split()
        inclination = radians(float(parts[2]))
        ascending_node = radians(float(parts[3]))
        eccentricity = float("0." + parts[4])
        argument_perigee = radians(float(parts[5]))
        mean_anomaly = radians(float(parts[6]))
        mean_motion = float(parts[7])
    except (ValueError, IndexError, OverflowError):
        raise ValueError("The TLE has orbital values that could not be read.") from None

    if mean_motion <= 0 or eccentricity < 0 or eccentricity >= 1:
        raise ValueError("The TLE does not describe a usable orbit.")

    mean_motion_radians = mean_motion * 2 * pi / SECONDS_PER_DAY
    semi_major_axis = (EARTH_MU_KM3_S2 / (mean_motion_radians ** 2)) ** (1 / 3)
    return {
        "name": name[:60],
        "catalog_id": line1[2:7].strip(),
        "epoch": epoch,
        "inclination": inclination,
        "ascending_node": ascending_node,
        "eccentricity": eccentricity,
        "argument_perigee": argument_perigee,
        "mean_anomaly": mean_anomaly,
        "mean_motion": mean_motion_radians,
        "semi_major_axis": semi_major_axis,
    }


def position_eci(orbit, moment):
    """Estimate a satellite's Earth-centred position with Kepler's equation."""
    seconds = (moment - orbit["epoch"]).total_seconds()
    mean_anomaly = (orbit["mean_anomaly"] + orbit["mean_motion"] * seconds) % (2 * pi)
    eccentric_anomaly = mean_anomaly

    # Newton's method solves E - e sin(E) = M.
    for _ in range(10):
        change = (eccentric_anomaly - orbit["eccentricity"] * sin(eccentric_anomaly) - mean_anomaly) / (
            1 - orbit["eccentricity"] * cos(eccentric_anomaly)
        )
        eccentric_anomaly -= change
        if abs(change) < 0.000001:
            break

    eccentricity = orbit["eccentricity"]
    a = orbit["semi_major_axis"]
    x_orbit = a * (cos(eccentric_anomaly) - eccentricity)
    y_orbit = a * sqrt(1 - eccentricity * eccentricity) * sin(eccentric_anomaly)

    cos_node = cos(orbit["ascending_node"])
    sin_node = sin(orbit["ascending_node"])
    cos_inclination = cos(orbit["inclination"])
    sin_inclination = sin(orbit["inclination"])
    cos_perigee = cos(orbit["argument_perigee"])
    sin_perigee = sin(orbit["argument_perigee"])

    x = (cos_node * cos_perigee - sin_node * sin_perigee * cos_inclination) * x_orbit
    x += (-cos_node * sin_perigee - sin_node * cos_perigee * cos_inclination) * y_orbit
    y = (sin_node * cos_perigee + cos_node * sin_perigee * cos_inclination) * x_orbit
    y += (-sin_node * sin_perigee + cos_node * cos_perigee * cos_inclination) * y_orbit
    z = sin_perigee * sin_inclination * x_orbit + cos_perigee * sin_inclination * y_orbit
    return (x, y, z)


def julian_day(moment):
    return moment.timestamp() / SECONDS_PER_DAY + 2440587.5


def earth_rotation(moment):
    """Return Earth's approximate rotation angle in radians."""
    jd = julian_day(moment)
    centuries = (jd - 2451545.0) / 36525
    degrees_gmst = 280.46061837 + 360.98564736629 * (jd - 2451545.0)
    degrees_gmst += 0.000387933 * centuries * centuries - centuries ** 3 / 38710000
    return radians(degrees_gmst % 360)


def eci_to_ecef(position, moment):
    angle = earth_rotation(moment)
    x, y, z = position
    return (
        cos(angle) * x + sin(angle) * y,
        -sin(angle) * x + cos(angle) * y,
        z,
    )


def look_angles(position_eci_km, moment, latitude, longitude):
    """Find the direction and height of an object from a ground location."""
    x, y, z = eci_to_ecef(position_eci_km, moment)
    lat = radians(latitude)
    lon = radians(longitude)
    observer_x = EARTH_RADIUS_KM * cos(lat) * cos(lon)
    observer_y = EARTH_RADIUS_KM * cos(lat) * sin(lon)
    observer_z = EARTH_RADIUS_KM * sin(lat)
    dx, dy, dz = x - observer_x, y - observer_y, z - observer_z

    east = -sin(lon) * dx + cos(lon) * dy
    north = -sin(lat) * cos(lon) * dx - sin(lat) * sin(lon) * dy + cos(lat) * dz
    up = cos(lat) * cos(lon) * dx + cos(lat) * sin(lon) * dy + sin(lat) * dz
    distance = sqrt(east * east + north * north + up * up)
    elevation = degrees(asin(max(-1, min(1, up / distance))))
    azimuth = degrees(atan2(east, north)) % 360
    return {"elevation": elevation, "azimuth": azimuth}


def sun_direction(moment):
    """A small approximate Sun model; it is only used for rough visibility labels."""
    days = julian_day(moment) - 2451545.0
    mean_longitude = radians((280.460 + 0.9856474 * days) % 360)
    mean_anomaly = radians((357.528 + 0.9856003 * days) % 360)
    ecliptic_longitude = mean_longitude + radians(1.915) * sin(mean_anomaly)
    ecliptic_longitude += radians(0.020) * sin(2 * mean_anomaly)
    tilt = radians(23.439 - 0.0000004 * days)
    return (
        cos(ecliptic_longitude),
        cos(tilt) * sin(ecliptic_longitude),
        sin(tilt) * sin(ecliptic_longitude),
    )


def sun_elevation(moment, latitude, longitude):
    sun_km = tuple(value * 149597870.7 for value in sun_direction(moment))
    return look_angles(sun_km, moment, latitude, longitude)["elevation"]


def satellite_is_sunlit(position, moment):
    direction = sun_direction(moment)
    along_sun = sum(position[i] * direction[i] for i in range(3))
    distance_squared = sum(value * value for value in position)
    across_sun_squared = max(0, distance_squared - along_sun * along_sun)
    return not (along_sun < 0 and across_sun_squared < EARTH_RADIUS_KM ** 2)


def observe(orbit, moment, latitude, longitude):
    position = position_eci(orbit, moment)
    look = look_angles(position, moment, latitude, longitude)
    return {**look, "position": position}


def bisect_horizon(orbit, below, above, latitude, longitude):
    """Refine a below-horizon/above-horizon crossing to about a second."""
    low = below
    high = above
    for _ in range(16):
        middle = (low + high) / 2
        moment = datetime.fromtimestamp(middle, timezone.utc)
        if observe(orbit, moment, latitude, longitude)["elevation"] > 0:
            high = middle
        else:
            low = middle
    return (low + high) / 2


def highest_point(orbit, start, end, latitude, longitude):
    """Look for the highest point inside a pass using a short ternary search."""
    low = start
    high = end
    for _ in range(24):
        first = low + (high - low) / 3
        second = high - (high - low) / 3
        first_look = observe(orbit, datetime.fromtimestamp(first, timezone.utc), latitude, longitude)
        second_look = observe(orbit, datetime.fromtimestamp(second, timezone.utc), latitude, longitude)
        if first_look["elevation"] < second_look["elevation"]:
            low = first
        else:
            high = second
    moment = (low + high) / 2
    return moment, observe(orbit, datetime.fromtimestamp(moment, timezone.utc), latitude, longitude)


def build_pass(orbit, start, end, latitude, longitude):
    max_time, peak = highest_point(orbit, start, end, latitude, longitude)
    peak_date = datetime.fromtimestamp(max_time, timezone.utc)
    sun_el = sun_elevation(peak_date, latitude, longitude)
    sunlit = satellite_is_sunlit(peak["position"], peak_date)
    if sun_el >= 0:
        visibility = "daylight"
        visibility_label = "Daylight"
    elif not sunlit:
        visibility = "eclipsed"
        visibility_label = "In Earth's shadow"
    elif sun_el < -6:
        visibility = "visible"
        visibility_label = "Night and sunlit"
    else:
        visibility = "twilight"
        visibility_label = "Twilight"

    start_look = observe(orbit, datetime.fromtimestamp(start, timezone.utc), latitude, longitude)
    end_look = observe(orbit, datetime.fromtimestamp(end, timezone.utc), latitude, longitude)
    duration = end - start
    sample_count = min(80, max(20, int(duration / 15)))
    samples = []
    for index in range(sample_count + 1):
        stamp = start + duration * index / sample_count
        look = observe(orbit, datetime.fromtimestamp(stamp, timezone.utc), latitude, longitude)
        samples.append({"azimuth": look["azimuth"], "elevation": look["elevation"]})

    return {
        "start": round(start * 1000),
        "end": round(end * 1000),
        "durationSeconds": round(duration),
        "maxElevation": round(peak["elevation"], 1),
        "maxTime": round(max_time * 1000),
        "startAzimuth": round(start_look["azimuth"], 1),
        "endAzimuth": round(end_look["azimuth"], 1),
        "sunElevation": round(sun_el, 1),
        "visibility": visibility,
        "visibilityLabel": visibility_label,
        "samples": samples,
    }


def find_passes(orbit, latitude, longitude, days, minimum_elevation, visible_only):
    start = datetime.now(timezone.utc).timestamp()
    end = start + days * SECONDS_PER_DAY
    previous_time = start
    previous = observe(orbit, datetime.fromtimestamp(start, timezone.utc), latitude, longitude)
    open_start = start if previous["elevation"] > 0 else None
    passes = []

    while previous_time < end:
        current_time = min(previous_time + SCAN_SECONDS, end)
        current = observe(orbit, datetime.fromtimestamp(current_time, timezone.utc), latitude, longitude)
        if previous["elevation"] <= 0 < current["elevation"]:
            open_start = bisect_horizon(orbit, previous_time, current_time, latitude, longitude)
        elif previous["elevation"] > 0 >= current["elevation"] and open_start is not None:
            pass_end = bisect_horizon(orbit, current_time, previous_time, latitude, longitude)
            result = build_pass(orbit, open_start, pass_end, latitude, longitude)
            passes.append(result)
            open_start = None
        previous_time = current_time
        previous = current

    if open_start is not None:
        passes.append(build_pass(orbit, open_start, end, latitude, longitude))

    matching = [item for item in passes if item["maxElevation"] >= minimum_elevation]
    if visible_only:
        matching = [item for item in matching if item["visibility"] == "visible"]
    return matching


def json_response(handler, data, status=200):
    body = json.dumps(data).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


class OrbitWatchHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/index.html"):
            page = Path(__file__).with_name("index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(page)
        elif self.path == "/api/satellites":
            json_response(self, {
                "satellites": [
                    {"id": key, "name": value["name"]}
                    for key, value in SATELLITES.items()
                ]
            })
        else:
            json_response(self, {"error": "Page not found."}, 404)

    def do_POST(self):
        if self.path != "/api/passes":
            json_response(self, {"error": "Route not found."}, 404)
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 100_000:
                raise ValueError("Request body is missing or too large.")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            latitude = float(body["latitude"])
            longitude = float(body["longitude"])
            days = int(body.get("days", 2))
            minimum_elevation = float(body.get("minElevation", 10))
            visible_only = bool(body.get("visibleOnly", False))

            if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
                raise ValueError("Latitude must be -90 to 90 and longitude -180 to 180.")
            if not 1 <= days <= 7:
                raise ValueError("Choose between 1 and 7 days.")
            if not 0 <= minimum_elevation <= 60:
                raise ValueError("Minimum height must be between 0 and 60 degrees.")

            satellite_id = str(body.get("satelliteId", ""))
            if satellite_id == "custom":
                name = str(body.get("tleName", "Custom satellite")).strip() or "Custom satellite"
                line1 = str(body.get("tleLine1", ""))
                line2 = str(body.get("tleLine2", ""))
            else:
                satellite = SATELLITES.get(satellite_id)
                if not satellite:
                    raise ValueError("Choose a satellite from the list or enter a custom TLE.")
                name = satellite["name"]
                line1 = satellite["line1"]
                line2 = satellite["line2"]

            orbit = parse_orbit(name, line1, line2)
            passes = find_passes(orbit, latitude, longitude, days, minimum_elevation, visible_only)
            json_response(self, {
                "satellite": orbit["name"],
                "epoch": orbit["epoch"].strftime("%Y-%m-%d %H:%M UTC"),
                "dataEpoch": DATA_EPOCH,
                "windowDays": days,
                "minElevation": minimum_elevation,
                "passes": passes,
            })
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            json_response(self, {"error": str(error) or "Could not read the request."}, 400)
        except Exception:
            json_response(self, {"error": "The offline orbit estimate failed."}, 500)


def main():
    try:
        server = ThreadingHTTPServer((HOST, PORT), OrbitWatchHandler)
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            print(f"Port {PORT} is already in use.")
            print(f"OrbitWatch may already be running at http://{HOST}:{PORT}.")
            print("If it is not, stop the other server or change PORT in server.py.")
            return
        raise

    print(f"OrbitWatch is running at http://{HOST}:{PORT}")
    print("Press Ctrl+C to stop. No external network is used.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping OrbitWatch.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
