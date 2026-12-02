"""Wowhead Classic drop samples per NPC, fetched politely and cached in .cache/wowhead/<npc>.json.

Each cache file holds {"id", "status", "fetched", "drops": [[item, count, outof], ...]} for the
"drops" listview of https://www.wowhead.com/classic/npc=<id> (mode 0, i.e. normal loot).
Wowhead counts are per looted corpse and mix Classic Era, Hardcore, Season of Discovery and Anniversary.
"""
import datetime, json, pathlib, re, sys, time, urllib.error, urllib.request

URL = 'https://www.wowhead.com/classic/npc={}'
# A plain browser User-Agent; no contact details or other personal data are sent.
HEADERS = {'User-Agent': 'Mozilla/5.0', 'Accept': 'text/html', 'Accept-Language': 'en'}
DELAY = 2.0  # seconds between requests
RETRIES = 5
MAX_BLOCKED = 3  # consecutive refusals (403) before giving up for this run

_last = [0.0]
_blocked = [0]

def _get(npc):
    """Return (status, html). status: 'ok', 'notfound' or 'error'."""
    for attempt in range(RETRIES):
        wait = _last[0] + DELAY - time.monotonic()
        if wait > 0: time.sleep(wait)
        _last[0] = time.monotonic()
        try:
            req = urllib.request.Request(URL.format(npc), headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as res:
                html = res.read().decode('utf8', 'replace')
            _blocked[0] = 0
            return 'ok', html
        except urllib.error.HTTPError as e:
            if e.code == 404: _blocked[0] = 0; return 'notfound', ''
            if e.code == 403:
                # Refused (CDN rate limiting): back off for a while, then stop the run rather than insist.
                _blocked[0] += 1
                print(f'wowhead npc={npc}: HTTP 403 ({_blocked[0]}/{MAX_BLOCKED})', file=sys.stderr, flush=True)
                if _blocked[0] >= MAX_BLOCKED: return 'error', ''
                time.sleep(300)
                continue
            if e.code == 429 or e.code >= 500:
                retry = e.headers.get('Retry-After')
                time.sleep(int(retry) if retry and retry.isdigit() else min(60, 2 ** (attempt + 2)))
                continue
            print(f'wowhead npc={npc}: HTTP {e.code}', file=sys.stderr)
            return 'error', ''
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            time.sleep(min(60, 2 ** (attempt + 2)))
    print(f'wowhead npc={npc}: gave up after {RETRIES} attempts', file=sys.stderr)
    return 'error', ''

def extract_drops(html):
    """[[item, count, outof], ...] from the 'drops' listview, mode 0; [] when the page has none."""
    m = re.search(r"new Listview\(\{[^\n]*?id:\s*'drops'[^\n]*?data:\s*\[", html)
    if not m: return []
    try:
        data, _ = json.JSONDecoder().raw_decode(html, m.end() - 1)
    except ValueError:
        return []
    out = []
    for row in data:
        mode = (row.get('modes') or {}).get('0')
        if isinstance(row.get('id'), int) and mode and mode.get('outof'):
            out.append([row['id'], int(mode.get('count') or 0), int(mode['outof'])])
    return out

def load(npc, cache_dir):
    """Cached drop sample for one NPC; fetches once. Returns the cache record or None on failure."""
    path = pathlib.Path(cache_dir) / f'{npc}.json'
    if path.exists(): return json.loads(path.read_text(encoding='utf8'))
    status, html = _get(npc)
    if status == 'error': return None
    drops = extract_drops(html) if status == 'ok' else []
    record = {'id': npc, 'status': status if status == 'notfound' else 'ok' if drops else 'nodata',
              'fetched': datetime.date.today().isoformat(), 'drops': drops}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, separators=(',', ':')), encoding='utf8')
    return record

def load_all(npcs, cache_dir):
    """{npc: record} for every NPC fetched or cached; failures are counted, not cached, and retried next run."""
    npcs = sorted(set(npcs)); out = {}; failed = []
    todo = sum(not (pathlib.Path(cache_dir) / f'{n}.json').exists() for n in npcs)
    if todo: print(f'Wowhead: {todo} NPC pages to fetch (~{todo * DELAY / 60:.0f} min), {len(npcs) - todo} cached', flush=True)
    for k, npc in enumerate(npcs):
        if _blocked[0] >= MAX_BLOCKED and not (pathlib.Path(cache_dir) / f'{npc}.json').exists():
            failed.append(npc); continue
        record = load(npc, cache_dir)
        if record is None: failed.append(npc)
        else: out[npc] = record
        if todo and (k + 1) % 100 == 0: print(f'Wowhead: {k + 1}/{len(npcs)}', flush=True)
    return out, failed
