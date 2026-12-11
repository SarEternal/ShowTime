"""Builds showtimes.json for showtimes.html. Run by GitHub Actions. Read-only, low volume.
Jarosław: the cinema's own ticket shop (room + seats). Rzeszów (Multikino, Zorza, Helios Galeria):
Filmweb's per-cinema listings (multikino.pl and helios.pl block or hide their data, so they are not touched)."""
import json, re, time, datetime as dt
from zoneinfo import ZoneInfo
import requests
from urllib.parse import urljoin
from bs4 import BeautifulSoup, NavigableString

S = requests.Session()
S.headers['User-Agent'] = 'Mozilla/5.0 (personal showtimes page; low volume)'
MSI = 'http://jaroslaw.kinonabiegunach.pl/MSI/'
FW = 'https://www.filmweb.pl/showtimes/Rzesz%C3%B3w/Multikino-1507'
FW_ZORZA = 'https://www.filmweb.pl/showtimes/Rzesz%C3%B3w/Zorza-228'
FW_HELIOS = 'https://www.filmweb.pl/showtimes/Rzesz%C3%B3w/Helios+Galeria-1709'
MSI_ZORZA = 'https://bilety.kinozorza.pl/MSI/'
BOOK_ZORZA = 'https://bilety.kinozorza.pl/MSI'
BOOK_HELIOS = 'https://helios.pl/rzeszow/kino-helios-galeria/repertuar'

def soup(url):
    time.sleep(1)
    r = S.get(url, timeout=30); r.raise_for_status()
    return BeautifulSoup(r.text, 'html.parser')

def clean(t):
    return re.sub(r'\s+(?:(?:2D|3D)\s*)?(?:DUBBING|NAPISY)$', '', t.strip(), flags=re.I)

def poster_of(h3, base):
    """The film's poster <img> sitting in the same block as its <h3> title (never one that is shared with other films)."""
    node = h3
    for _ in range(6):
        node = node.parent
        if node is None or len(node.find_all('h3')) > 1: break
        im = node.find('img')
        if im:
            src = (im.get('data-src') or im.get('data-original') or im.get('src') or '').strip()
            if src and not src.startswith('data:'): return urljoin(base, src)
    return ''

def msi(MSI):
    """The MSI ticket shop used by Kino na Biegunach (and, we hope, Kino Zorza): one page per day, one link per showing."""
    dre = re.compile(r'date=(\d{4}-\d\d-\d\d)')
    def links(sp):
        return {m.group(1) for a in sp.find_all('a', href=True) if (m := dre.search(a['href']))}
    days = links(soup(MSI + 'mvc'))
    shows = {}
    def parse_day(d):
        sp = soup(f'{MSI}mvc/pl?sort=Date&date={d}&datestart=0')
        days.update(links(sp))  # the day page may link to later days too
        n = 0
        title = lang = poster = ''; mins = None
        for el in sp.find_all(['h3', 'li', 'a']):
            txt = el.get_text(' ', strip=True)
            if el.name == 'h3':
                title = clean(txt); poster = poster_of(el, MSI)
            elif el.name == 'li':
                if txt.lower().startswith('wersja:'): lang = txt.split(':', 1)[1].strip()
                elif txt.lower().startswith('czas:'): mins = int(re.sub(r'\D', '', txt) or 0) or None
            else:
                m = re.search(r'event_id=(\d+)', el.get('href', ''))
                if m and re.fullmatch(r'\d{1,2}:\d\d', txt):
                    i = m.group(1); n += 1
                    shows[i] = dict(id=i, date=d, time=txt.zfill(5), title=title, lang=lang, min=mins,
                                    url=f'{MSI}OrderTickets.aspx?event_id={i}&typetran=0')
                    if poster: shows[i]['poster'] = poster
        return n
    done = set()
    while days - done:
        d = min(days - done); done.add(d)
        parse_day(d)
    # the day strip on the main page can be shorter than the real programme: probe the days after the last one
    last = dt.date.fromisoformat(max(done)); empty = 0
    for n in range(1, 15):
        d = (last + dt.timedelta(days=n)).isoformat()
        try: found = parse_day(d)
        except Exception: found = 0
        empty = 0 if found else empty + 1
        if empty >= 2: break
    for s in shows.values():
        try:
            t = soup(s['url']).get_text(' ', strip=True)
        except Exception:
            continue
        for key, rx in (('room', r'Sala\s*(\d+)'), ('free', r'Dostępnych miejsc:\s*(\d+)'), ('total', r'Miejsc łącznie:\s*(\d+)')):
            m = re.search(rx, t)
            if m: s[key] = int(m.group(1))
        if 'room' not in s:   # rooms with names instead of numbers (Zorza: 'sala Czerwona')
            m = re.search(r'Sala\s+([A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+)', t)
            if m: s['room'] = m.group(1)
    return sorted(shows.values(), key=lambda s: (s['date'], s['time']))

def jaroslaw(): return msi(MSI)

def rzeszow():
    today = dt.datetime.now(ZoneInfo('Europe/Warsaw')).date()
    shows = []
    for n in range(7):
        d = (today + dt.timedelta(days=n)).isoformat()
        film = ''
        for el in soup(FW + (f'?day={n}' if n else '')).find_all(['h2', 'a']):
            if el.name == 'h2':
                film = el.get_text(' ', strip=True); continue
            h = el.get('href', '')
            if 'rezerwacja-biletow' not in h: continue
            bits = [x.strip() for x in el.find_all_next(string=True, limit=8) if x.strip()]
            blob = ' '.join([el.get_text(' ', strip=True)] + bits[:2])
            m = re.search(r'\b(\d{1,2}:\d\d)\b', blob)
            if not (film and m): continue
            lang = 'DUB' if 'dubbing' in blob else 'NAP' if 'napisy' in blob else ''
            shows.append(dict(date=d, time=m.group(1).zfill(5), title=film, lang=lang, url=h.split('?')[0]))
    return shows

def filmweb_cinema(base, book, days=7):
    """One Filmweb cinema page per day. A film is an <h2>; its showtimes are plain text like
    '18:45', followed by small labels ('napisy', 'dubbing', 'seans z lektorem', 'sala Czerwona').
    No booking link per showing is published there, so every showing links to the cinema's booking page."""
    today = dt.datetime.now(ZoneInfo('Europe/Warsaw')).date()
    shows = []
    for n in range(days):
        d = (today + dt.timedelta(days=n)).isoformat()
        film = ''; cur = None
        for node in soup(base + (f'?day={n}' if n else '')).descendants:
            if getattr(node, 'name', None) == 'h2':
                film = node.get_text(' ', strip=True); cur = None; continue
            if not film or not isinstance(node, NavigableString): continue
            txt = str(node).strip()
            if not txt: continue
            if re.fullmatch(r'\d{1,2}:\d\d', txt):
                cur = dict(date=d, time=txt.zfill(5), title=film, lang='', url=book)
                shows.append(cur); continue
            if cur is None: continue
            low = txt.lower()
            if not cur['lang']:
                cur['lang'] = 'DUB' if 'dubbing' in low else 'NAP' if 'napisy' in low else 'LEK' if 'lektor' in low else ''
            m = re.search(r'sala\s+(.+)$', low)
            if m and 'room' not in cur: cur['room'] = m.group(1).strip().title()
    return shows

def zorza():
    """Zorza's own ticket shop first (a link per showing); Filmweb's listing if that does not work."""
    try:
        shows = [x for x in msi(MSI_ZORZA) if x.get('title')]
        for x in shows:   # same short labels as the other cinemas
            l = (x.get('lang') or '').lower()
            x['lang'] = 'DUB' if 'dub' in l else 'NAP' if 'napis' in l else 'LEK' if 'lektor' in l else x.get('lang', '')
        if shows:
            print('zorza: ticket shop,', len(shows), 'showings'); return shows
        print('zorza: ticket shop gave nothing, using Filmweb')
    except Exception as e:
        print('zorza: ticket shop failed, using Filmweb:', e)
    return filmweb_cinema(FW_ZORZA, BOOK_ZORZA)

def helios_probe():
    """Helios hides its data from me, so look at its repertoire page from here and write what it contains to
    helios-probe.txt (committed with showtimes.json). It changes nothing in showtimes.json."""
    out = []
    try:
        r = S.get(BOOK_HELIOS, timeout=30)
        t = r.text
        out += [f'status {r.status_code}', f'content-type {r.headers.get("content-type")}', f'length {len(t)}', '']
        out.append('-- booking links (bilety.helios.pl/screen/...)')
        out += sorted(set(re.findall(r'https?://bilety\.helios\.pl/screen/[^"\'<>\s]+', t)))[:40]
        out.append('-- api-looking urls')
        out += sorted(set(re.findall(r'https?://[^"\'<>\s\\]*(?:api|rest|graphql|repertoire|repertuar)[^"\'<>\s\\]*', t, flags=re.I)))[:60]
        out.append('-- script sources')
        out += sorted(set(re.findall(r'<script[^>]+src="([^"]+)"', t)))[:40]
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', t, re.S)
        out += ['-- __NEXT_DATA__ (first 4000 chars)', (m.group(1)[:4000] if m else 'none')]
        out += ['-- page text sample', BeautifulSoup(t, 'html.parser').get_text(' ', strip=True)[:1500]]
    except Exception as e:
        out.append('probe failed: ' + repr(e))
    open('helios-probe.txt', 'w', encoding='utf-8').write('\n'.join(map(str, out)))

def helios():
    helios_probe()
    return filmweb_cinema(FW_HELIOS, BOOK_HELIOS)

def main():
    try: out = json.load(open('showtimes.json')).get('cinemas', {})
    except Exception: out = {}
    for key, name, short, city, fn in (('jaroslaw', 'Kino na Biegunach', 'Biegunach', 'Jarosław', jaroslaw),
                                       ('rzeszow', 'Multikino Millennium Hall', 'Multikino', 'Rzeszów', rzeszow),
                                       ('zorza', 'Kino Zorza', 'Zorza', 'Rzeszów', zorza),
                                       ('helios', 'Helios Galeria', 'Helios', 'Rzeszów', helios)):
        try:
            shows = fn(); assert shows, 'no showings found'
            out[key] = dict(name=name, short=short, city=city, shows=shows)
        except Exception as e:
            print(key, 'failed, keeping old data:', e)
    json.dump(dict(updated=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), cinemas=out),
              open('showtimes.json', 'w'), ensure_ascii=False, indent=0)

if __name__ == '__main__':
    main()
