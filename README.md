# OrbitWatch Offline

OrbitWatch estimates when a few satellites may pass over a location. It uses one HTML page and a Python server, with no installed packages or internet connection required.

## Run it

Install Python 3, then start the local server:

```bash
python3 server.py
```

Open http://127.0.0.1:8000. If you started the server in Terminal, stop it with Ctrl+C.

## Troubleshooting

If `python3 server.py` says port 8000 is already in use, OrbitWatch may already be running through FreeMilk Run. Open http://127.0.0.1:8000 instead of starting another copy. If that page is not OrbitWatch, stop the other program using port 8000 or change `PORT` in `server.py`.

## What it can do

- Estimate passes for the built-in ISS and Tiangong orbital data
- Enter latitude and longitude by hand
- Paste two TLE lines for another satellite
- Filter by search window, minimum height, and estimated night visibility
- Draw a basic sky-path chart
- Remember settings in this browser

## Important limits

This version uses a simple two-body orbit estimate instead of SGP4. It has a small, fixed set of orbital data dated November 2, 2026, does not update satellite information, and does not search for cities. Pass times and visibility labels are approximate and can become less accurate as the orbital data ages. It has no 3D globe and must not be used for safety or operational decisions.

The application code is in `index.html` and `server.py`. The server uses only Python's standard library and listens on localhost.

The satellite elements are public data. The original project process report is kept in `OrbitWatch-V2-Process-Report.pdf`.

## Tags

`html`, `python`, `satellite`, `astronomy`, `offline`, `orbit-prediction`
