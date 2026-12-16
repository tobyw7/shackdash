#!/usr/bin/env python3
"""
ShackDash Local Server
Serves ~/.local/share/shackdash/ on localhost:7373 and proxies SOTA/POTA spots from Spothole.
"""
import http.server
import socketserver
import os
import urllib.request
import json

PORT = 7373
DIRECTORY = os.path.expanduser("~/.local/share/shackdash")

# Spots come from Spothole (https://spothole.app, by M0TRT), which aggregates
# SOTA, POTA and other programmes into one API (issue #24: SOTA's own api2
# endpoint is deprecated). Spothole asks clients to identify themselves in the
# User-Agent and to poll no more than every few minutes; the widget polls
# every 5 minutes. If Spothole is unreachable we fall back to the POTA API
# directly, so POTA spots keep working (SOTA spots are then missing).
SPOTHOLE_URL = ("https://spothole.app/api/v3/spots"
                "?source=SOTA,POTA&max_age=3600&dedupe=true&allow_qrt=false")
POTA_URL = "https://api.pota.app/spot/activator"
USER_AGENT = "ShackDash (+https://github.com/tobyw7/shackdash)"


def _khz_to_mhz(value):
    """POTA reports frequency in kHz; the widget uses MHz."""
    try:
        return f"{float(value) / 1000:.3f}"
    except (TypeError, ValueError):
        return ''


def _hz_to_mhz(value):
    """Spothole reports frequency in Hz; the widget uses MHz."""
    try:
        return f"{float(value) / 1e6:.3f}"
    except (TypeError, ValueError):
        return ''


def _fetch_json(url):
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read())


def _spothole_spots():
    """SOTA and POTA spots from Spothole, newest first, in the widget's format."""
    data = _fetch_json(SPOTHOLE_URL)
    spots = []
    for s in sorted((data if isinstance(data, list) else []),
                    key=lambda s: s.get('time') or 0, reverse=True):
        kind = s.get('source')
        if kind not in ('SOTA', 'POTA'):
            continue
        refs = [r for r in (s.get('activity_refs') or [])
                if r.get('activity') == kind]
        spots.append({
            'type':      kind,
            'callsign':  s.get('dx_call') or '',
            'reference': refs[0].get('id', '') if refs else '',
            'freq':      _hz_to_mhz(s.get('freq')),
            'mode':      s.get('mode') or '',
            'comment':   s.get('comment') or '',
            'time':      s.get('time_iso') or '',
        })
    return spots


def _pota_direct_spots():
    """Fallback: POTA spots straight from the POTA API."""
    pota = _fetch_json(POTA_URL)
    return [{
        'type':      'POTA',
        'callsign':  s.get('activator', ''),
        'reference': s.get('reference', ''),
        'freq':      _khz_to_mhz(s.get('frequency', '')),
        'mode':      s.get('mode', ''),
        'comment':   s.get('comments', ''),
        'time':      s.get('spotTime', ''),
    } for s in (pota if isinstance(pota, list) else [])]

MAX_SPOTS_PER_TYPE = 12

# CQ zone -> callsign prefixes. Spots are filtered to the operator's zone
# here (before trimming) so regional spots aren't crowded out by busy
# zones; the widget and notifications both consume the filtered list.
CQ_ZONE_PREFIXES = {
    '1':  ['VE8','VY1','VY0'],
    '2':  ['VE1','VE2','VE3','VE4','VE5','VE6','VE7','VY2'],
    '3':  ['KL','AL','VE8','ZL8'],
    '4':  ['VE','VB','VC'],
    '5':  ['W','K','N','AA','AB','AC','AD','AE','AF','AG','AH','AI','AJ','AK','AL','AM','AN','AO'],
    '6':  ['XE','XF'],
    '7':  ['XE','YN','TI','HR','YS','TG'],
    '8':  ['W1','W2','W3','W4','KP4','KP2','VP9','V2','J3'],
    '9':  ['PY','PP','PQ','PR','PS','PT','PU','PV','PX','ZY','ZZ'],
    '10': ['CE','XQ','XR','CB','CA'],
    '11': ['LU','L2','L3','L4','L5','L6','L7','L8','L9','PY1'],
    '14': ['G','M','2E','2I','2M','2W','EI','GD','GI','GJ','GM','GU','GW',
           'PA','DL','F','ON','SP','OK','OZ','SM','LA','OH','ES','YL','LY',
           'HA','S5','9A','YU','LZ','SV','TA','UA','OE','HB','I','IS','IT',
           'EA','CT','TF','LX','DF','DC','DH','DK','DA','DB','DD'],
    '16': ['UA','RA','RK','RM','R0','R1','R2','R3','R4','R5','R6','R7','R8','R9'],
    '17': ['UA9','RA9','UA0','RA0'],
    '18': ['UA9','RA9'],
    '19': ['UA0','RA0'],
    '20': ['UR','US','UT','UX','UY','UZ','EM','EN','EO','ER','EU','EW','EK'],
    '21': ['4X','4Z','YI','OD','A4','A6','A7','A9','HZ'],
    '24': ['BY','BT','BV','BA','BD','BI','BJ','BL'],
    '25': ['JA','JD','JE','JF','JG','JH','JI','JJ','JK','JL','JM','JN','JO','JP','JQ','JR','JS','HL','DS','DT'],
    '26': ['VU','AT','AU','AV','AW','4S','S2','XW','XZ','HS','E2','XU'],
    '28': ['DU','4D','YB','YC','YD','YE','YF','YG','YH','V8','9M'],
    '29': ['VK','ZL','FK','FO','KH0'],
    '33': ['EA8','CN','D4','TU','9G','5N','TZ','XT','TL','TR','TJ','CR','D2','ZS'],
    '35': ['ZS','ZR','ZT','ZU','A2','V5','ZE','9J','C9','7Q','VQ9'],
    '38': ['5Z','5H','5X','ET','9I','C9'],
}


def _zone_prefixes():
    """Prefixes for the operator's CQ zone from shack.json, or None (no filter)."""
    try:
        with open(os.path.join(DIRECTORY, 'shack.json')) as f:
            zone = str(json.load(f).get('cq_zone', '') or '')
    except (OSError, ValueError):
        return None
    return CQ_ZONE_PREFIXES.get(zone)


def _in_zone(spot, prefixes):
    ref = (spot.get('reference') or '').upper()
    call = (spot.get('callsign') or '').upper()
    return any(ref.startswith(p + '/') or call.startswith(p) for p in prefixes)


def _filter_and_trim(spots, prefixes):
    if prefixes:
        spots = [s for s in spots if _in_zone(s, prefixes)]
    return spots[:MAX_SPOTS_PER_TYPE]


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=DIRECTORY, **kwargs)

    def do_GET(self):
        if self.path == '/spots':
            self._serve_spots()
        else:
            super().do_GET()

    def _serve_spots(self):
        prefixes = _zone_prefixes()
        try:
            fetched = _spothole_spots()
        except Exception as e:
            print(f"Spothole fetch error: {e}; falling back to POTA API")
            try:
                fetched = _pota_direct_spots()
            except Exception as e:
                print(f"POTA fetch error: {e}")
                fetched = []
        spots = []
        for kind in ('SOTA', 'POTA'):
            spots += _filter_and_trim(
                [s for s in fetched if s['type'] == kind], prefixes)

        body = json.dumps(spots).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', len(body))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, format, *args):
        pass

if __name__ == "__main__":
    os.chdir(DIRECTORY)
    with socketserver.TCPServer(("127.0.0.1", PORT), Handler) as httpd:
        print(f"ShackDash server running on http://127.0.0.1:{PORT}")
        httpd.serve_forever()
