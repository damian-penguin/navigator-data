"""Refreshes data.json for the Global Valuation Navigator.
Runs on GitHub Actions. S&P prices from Yahoo (fallback Stooq); earnings from FactSet Earnings Insight."""
import json, re, io, csv, datetime as dt, urllib.request

UA = {'User-Agent': 'Mozilla/5.0 (navigator data bot)'}
def get(url, timeout=40):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()

def prices():
    try:
        j = json.loads(get('https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?range=5y&interval=1d'))
        r = j['chart']['result'][0]
        rows = [(dt.datetime.utcfromtimestamp(t).date().isoformat(), round(c, 2))
                for t, c in zip(r['timestamp'], r['indicators']['quote'][0]['close']) if c]
        m = r.get('meta', {})
        live = (dt.datetime.utcfromtimestamp(m['regularMarketTime']).date().isoformat(), round(m['regularMarketPrice'], 2)) if m.get('regularMarketPrice') else None
        return rows, live, 'Yahoo Finance'
    except Exception as e:
        print('Yahoo failed:', e)
    txt = get('https://stooq.com/q/d/l/?s=%5Espx&i=d').decode()
    rows = [(r['Date'], round(float(r['Close']), 2)) for r in csv.DictReader(io.StringIO(txt)) if r.get('Close')]
    return rows, None, 'Stooq'

def factset(today):
    from pypdf import PdfReader
    base = 'https://advantage.factset.com/hubfs/Website/Resources%20Section/Research%20Desk/Earnings%20Insight/EarningsInsight_{}.pdf'
    hdr = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
           'Accept': 'application/pdf,*/*'}
    for back in range(0, 15):
        d = today - dt.timedelta(days=back)
        for suffix in ('', 'A'):
            url = base.format(d.strftime('%m%d%y') + suffix)
            try:
                pdf = urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=40).read()
            except Exception as e:
                if back in (0, 7) or ('404' not in str(e)):
                    print('FactSet', d.isoformat(), suffix or '-', 'not fetched:', str(e)[:80])
                continue
            if not pdf.startswith(b'%PDF'):
                print('FactSet', d.isoformat(), 'not a PDF')
                continue
            text = ' '.join(p.extract_text() or '' for p in PdfReader(io.BytesIO(pdf)).pages)
            parsed = parse_factset(re.sub(r'\s+', ' ', text))
            print('FactSet report', d.isoformat(), suffix or '-', 'parsed:', parsed)
            if parsed:
                return d, parsed
    return None, None

def parse_factset(t):
    f = re.search(r'forward 12-month P/E ratio (?:for the S&P 500 )?(?:is|of|was) (\d{1,2}\.\d)', t)
    tr = re.search(r'trailing 12-month P/E ratio (?:for the S&P 500 )?(?:is|of|was) (\d{1,2}\.\d)', t)
    c = re.search(r'closing price of ([\d,]{4,6}\.\d{1,2})', t)
    if not f:
        return None
    out = {'fpe': float(f.group(1))}
    if tr:
        out['tpe'] = float(tr.group(1))
    if c:
        out['close'] = float(c.group(1).replace(',', ''))
    return out

def prev_trading_day(d):
    d -= dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d

# ---- v15: Nasdaq-100, Nasdaq Composite, Orbis Global Equity, gold ----------
AG = ('https://www.allangray.co.za/globalassets/documents-repository/fund/factsheet/'
      'Orbis%20Investment%20Management%20Limited%20-%20All%20Funds/Files/ORB00%20-%20{}.pdf')

def orbis_factsheet(today):
    """Orbis Global Equity month-end price from the official Allan Gray / Orbis fact sheet (monthly)."""
    from pypdf import PdfReader
    y, m = today.year, today.month
    for _ in range(4):
        tag = '%04d-%02d' % (y, m)
        try:
            pdf = get(AG.format(tag))
            if pdf.startswith(b'%PDF'):
                t = re.sub(r'\s+', ' ', PdfReader(io.BytesIO(pdf)).pages[0].extract_text() or '')
                p = re.search(r'Price\W{0,3}US\$\s?([\d,]+\.\d{2})', t)
                si = re.search(r'Since Fund inception\s+(\d{1,2}\.\d)', t)
                if p:
                    return tag, float(p.group(1).replace(',', '')), (float(si.group(1)) if si else None)
        except Exception as e:
            print('factsheet', tag, e)
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return None

def yahoo(sym, rng='5y', interval='1d'):
    j = json.loads(get('https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=%s'
                       % (urllib.request.quote(sym), rng, interval)))
    r = j['chart']['result'][0]
    q = r['indicators']['quote'][0]['close']
    rows = [(dt.datetime.utcfromtimestamp(t).date().isoformat(), round(c, 2)) for t, c in zip(r['timestamp'], q) if c]
    m = r.get('meta', {})
    if m.get('regularMarketPrice') and m.get('regularMarketTime'):
        ld = dt.datetime.utcfromtimestamp(m['regularMarketTime']).date().isoformat()
        if not rows or ld > rows[-1][0]:
            rows.append((ld, round(m['regularMarketPrice'], 2)))
    if len(rows) < 5:
        raise ValueError('too few rows for ' + sym)
    return rows

def summarise(rows, name, src, n=320):
    k = max(range(len(rows)), key=lambda i: rows[i][1])
    yr = rows[-260:]
    return {'name': name, 'src': src, 'px': rows[-1][1], 'date': rows[-1][0],
            'pk': rows[k][1], 'pkdate': rows[k][0], 'hi12': max(c for _, c in yr),
            'hist': [[a, b] for a, b in rows[-n:]]}

def monthly(rows):
    m = {}
    for a, b in rows:
        m[a[:7]] = b
    return [[k, v] for k, v in m.items()]

def markets(d, spx_rows):
    mk = d.get('mk', {})
    lng = d.get('long', {})
    for key, sym, name in [('ndx', '^NDX', 'Nasdaq-100'), ('ixic', '^IXIC', 'Nasdaq Composite'),
                           ('gold', 'GC=F', 'Gold (USD/oz)')]:
        try:
            rows = yahoo(sym)
            mk[key] = summarise(rows, name, 'Yahoo ' + sym)
            print(key, mk[key]['px'], mk[key]['date'])
        except Exception as e:
            print(key, 'failed:', e)
    # v16: S&P with 2 years of closes (200-day average), rand, breadth and regional ETFs
    for key, sym, name, n in [('spx2', '^GSPC', 'S&P 500 (2 years)', 520), ('zar', 'USDZAR=X', 'USD/ZAR', 320),
                              ('spy', 'SPY', 'SPY (S&P 500 ETF)', 320), ('rsp', 'RSP', 'RSP (equal-weight S&P ETF)', 320),
                              ('vxus', 'VXUS', 'VXUS (world ex-US ETF)', 320), ('vgk', 'VGK', 'VGK (Europe ETF)', 320),
                              ('ewj', 'EWJ', 'EWJ (Japan ETF)', 320), ('eem', 'EEM', 'EEM (emerging markets ETF)', 320),
                              ('kbe', 'KBE', 'KBE (US bank ETF)', 320), ('kre', 'KRE', 'KRE (US regional bank ETF)', 320)]:
        try:
            mk[key] = summarise(yahoo(sym, '2y' if n > 320 else '5y'), name, 'Yahoo ' + sym, n)
        except Exception as e:
            print(key, 'failed:', e)
    try:
        fs = orbis_factsheet(dt.date.today())
        if fs:
            tag, px, si = fs
            o = mk.get('orbis', {'name': 'Orbis Global Equity (fact-sheet price, monthly)', 'mhist': []})
            mh = [r for r in o.get('mhist', []) if r[0] != tag] + [[tag, px]]
            mh.sort()
            o.update({'src': 'Allan Gray / Orbis monthly fact sheet (ORB00)', 'px': px, 'date': tag,
                      'mhist': mh, 'since_inception': si,
                      'pk': max(r[1] for r in mh), 'pkdate': max(mh, key=lambda r: r[1])[0]})
            # one-off backfill of month-end prices from earlier fact sheets (up to 5 years)
            if len(o['mhist']) < 24:
                have = {r[0] for r in o['mhist']}
                y, m = int(tag[:4]), int(tag[5:])
                for _ in range(60):
                    m -= 1
                    if m == 0:
                        y, m = y - 1, 12
                    t2 = '%04d-%02d' % (y, m)
                    if t2 in have:
                        continue
                    try:
                        from pypdf import PdfReader
                        pdf = get(AG.format(t2))
                        if not pdf.startswith(b'%PDF'):
                            continue
                        tx = re.sub(r'\s+', ' ', PdfReader(io.BytesIO(pdf)).pages[0].extract_text() or '')
                        pm = re.search(r'Price\W{0,3}US\$\s?([\d,]+\.\d{2})', tx)
                        if pm:
                            o['mhist'].append([t2, float(pm.group(1).replace(',', ''))])
                    except Exception as e:
                        print('backfill', t2, e)
                o['mhist'].sort()
                o['pk'] = max(r[1] for r in o['mhist'])
                o['pkdate'] = max(o['mhist'], key=lambda r: r[1])[0]
            mk['orbis'] = o
            print('orbis', tag, px, si, len(o['mhist']))
    except Exception as e:
        print('orbis failed:', e)
    # long monthly history for drawdown charts (refresh once a day is plenty)
    if lng.get('date') != dt.date.today().isoformat():
        ser = lng.setdefault('series', {})
        for key, sym in [('spx', '^GSPC'), ('ndx', '^NDX')]:
            for rng in ['50y', 'max']:
                try:
                    m = monthly(yahoo(sym, rng, '1mo'))
                    if len(m) > len(ser.get(key, [])):
                        ser[key] = m
                    print('long', key, rng, len(m), m[0])
                    if len(m) > 400:
                        break
                except Exception as e:
                    print('long', key, rng, 'failed:', e)
        lng['date'] = dt.date.today().isoformat()
    d['mk'] = mk
    d['long'] = lng

# ---- v25: crash / recession precursors and liquidity stress (FRED needs no key for fredgraph.csv) ----
FRED = {  # key: (FRED id, label, frequency kept for the live panel)
    'curve3m': ('T10Y3M', '10-year minus 3-month Treasury yield (pts)', 'd'),
    'curve2y': ('T10Y2Y', '10-year minus 2-year Treasury yield (pts)', 'd'),
    'hy': ('BAMLH0A0HYM2', 'High-yield credit spread (pts)', 'd'),
    'sofr': ('SOFR', 'SOFR (%)', 'd'),
    'iorb': ('IORB', 'Interest on reserve balances (%)', 'd'),
    'ff': ('DFF', 'Fed funds effective rate (%)', 'd'),
    'rrp': ('RRPONTSYD', 'Fed reverse repo ($bn)', 'd'),
    'claims': ('ICSA', 'Initial jobless claims', 'w'),
    'reserves': ('WRESBAL', 'Bank reserves ($bn)', 'w'),
    'sahm': ('SAHMREALTIME', 'Sahm rule recession indicator (pts)', 'm'),
    'unrate': ('UNRATE', 'Unemployment rate (%)', 'm'),
    'nfci': ('NFCI', 'Chicago Fed financial conditions index', 'w'),
}
# v48: US core inflation, turned into % change on a year earlier (months with no figure a year earlier are skipped)
def yoy(rows):
    m = {a[:7]: b for a, b in rows}
    out = []
    for a, b in rows:
        y = '%04d-%s' % (int(a[:4]) - 1, a[5:7])
        if m.get(y):
            out.append([a, round((b / m[y] - 1) * 100, 2)])
    return out

YLIQ = {'vix': ('^VIX', 'VIX'), 'move': ('^MOVE', 'MOVE (Treasury volatility)'), 'dxy': ('DX-Y.NYB', 'US dollar index')}

def fred(sid):
    t = get('https://fred.stlouisfed.org/graph/fredgraph.csv?id=' + sid, 60).decode()
    rows = []
    for ln in t.splitlines()[1:]:
        a, _, b = ln.partition(',')
        try:
            rows.append((a, float(b)))
        except ValueError:
            pass
    if len(rows) < 5:
        raise ValueError('too few rows for ' + sid)
    return rows

def month_avg(rows):
    m = {}
    for a, b in rows:
        m.setdefault(a[:7], []).append(b)
    return [[k, round(sum(v) / len(v), 4)] for k, v in m.items()]

def liquidity(d):
    L = d.get('liq', {})
    rec = L.setdefault('recent', {})
    lng = L.setdefault('long', {})
    for k, (sid, lab, f) in FRED.items():
        try:
            rows = fred(sid)
            keep = {'d': 420, 'w': 160, 'm': 60}[f]
            rec[k] = {'name': lab, 'src': 'FRED ' + sid, 'freq': f, 'hist': [[a, b] for a, b in rows[-keep:]]}
            lng[k] = month_avg(rows)
            print('liq', k, rows[-1], len(rows))
        except Exception as e:
            print('liq', k, 'failed:', e)
    try:
        r = yoy(fred('CPILFESL'))
        if len(r) < 12:
            raise ValueError('too few rows')
        rec['cpicore'] = {'name': 'US core CPI (% on a year earlier)', 'src': 'FRED CPILFESL', 'freq': 'm', 'hist': r[-60:]}
        lng['cpicore'] = [[a[:7], b] for a, b in r]
        print('liq cpicore', r[-1])
    except Exception as e:
        print('liq cpicore failed:', e)
    for k, (sym, lab) in YLIQ.items():
        try:
            rows = yahoo(sym)
            rec[k] = {'name': lab, 'src': 'Yahoo ' + sym, 'freq': 'd', 'hist': [[a, b] for a, b in rows[-420:]]}
            if L.get('ldate') != dt.date.today().isoformat():
                for rng in ['50y', 'max']:
                    try:
                        m = monthly(yahoo(sym, rng, '1mo'))
                        if len(m) > len(lng.get(k, [])):
                            lng[k] = m
                        if len(m) > 300:
                            break
                    except Exception as e:
                        print('liq long', k, rng, e)
            print('liq', k, rows[-1])
        except Exception as e:
            print('liq', k, 'failed:', e)
    L['ldate'] = dt.date.today().isoformat()
    L['updated'] = dt.datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')
    d['liq'] = L

# ---- v48: Shiller CAPE and MSCI forward P/Es ----
def cape(d):
    """Latest Shiller CAPE and the S&P level it was worked out from; the page moves it with the S&P until the next month."""
    t = get('https://raw.githubusercontent.com/datasets/s-and-p-500/main/data/data.csv').decode()
    rows = [r for r in csv.DictReader(io.StringIO(t)) if r.get('PE10') and r.get('SP500')]
    r = [x for x in rows if float(x['PE10']) > 0][-1]
    v, px = float(r['PE10']), float(r['SP500'])
    if not (5 < v < 80 and px > 500):
        raise ValueError('CAPE out of range: %s' % r)
    d['cape'] = {'v': v, 'px': px, 'date': r['Date'], 'src': 'Shiller via datasets/s-and-p-500'}
    print('cape', d['cape'])

# Each fact sheet lists its own index first, then two comparison indices. MSCI refreshes these files every month.
MSCI = [('c92ce29c-78d1-4fd7-b1af-e0dc389c920b', 'MSCI ACWI ex USA', ['xus', 'world', 'acwi']),
        ('a4d530c2-caac-44be-a4c3-5e9a693e73de', 'MSCI Emerging Markets', ['em', 'acwi', 'world'])]

def parse_msci(t, title, keys):
    t = re.sub(r'\s+', ' ', t)
    if title + ' Index (USD)' not in t:
        raise ValueError('not the ' + title + ' fact sheet')
    m = re.search(r'FUNDAMENTALS \(([A-Z]{3} \d{1,2}, \d{4})\).*?P/BV((?: \d+\.\d+){12})', t)
    if not m:
        raise ValueError('fundamentals table not found')
    date = dt.datetime.strptime(m.group(1).title(), '%b %d, %Y').date().isoformat()
    n = [float(x) for x in m.group(2).split()]
    out = {k: n[i * 4 + 2] for i, k in enumerate(keys)}
    if not all(4 < v < 45 for v in out.values()):
        raise ValueError('P/E out of range: %s' % out)
    return date, out

def regions(d):
    from pypdf import PdfReader
    reg = d.setdefault('regions', {})
    for doc, title, keys in MSCI:
        try:
            pdf = get('https://www.msci.com/documents/10199/' + doc)
            date, pes = parse_msci(' '.join(p.extract_text() or '' for p in PdfReader(io.BytesIO(pdf)).pages), title, keys)
            for k, v in pes.items():
                if date >= reg.get(k, {}).get('date', ''):
                    reg[k] = {'pe': v, 'date': date, 'src': title + ' fact sheet'}
            print('msci', title, date, pes)
        except Exception as e:
            print('msci', title, 'failed:', e)

def main():
    d = json.load(open('data.json'))
    now = dt.datetime.utcnow()
    rows, live, src = prices()
    closes = [c for _, c in rows]
    k = max(range(len(rows)), key=lambda i: rows[i][1])
    last_date, last_px = live if live else rows[-1]
    d['price'] = {'px': last_px, 'date': last_date, 'pk': max(rows[k][1], last_px),
                  'pkdate': rows[k][0] if rows[k][1] >= last_px else last_date, 'source': src}
    d['hist'] = [[a, b] for a, b in rows[-320:]]
    d['trend'] = {'ma200': round(sum(closes[-200:]) / 200, 1), 'date': rows[-1][0], 'src': 'calculated from daily closes'}
    wk = {}
    for a, b in rows[-120:]:
        y, w, _ = dt.date.fromisoformat(a).isocalendar()
        wk[(y, w)] = [a, b]
    d['weekly'] = [{'date': a, 'px': b} for a, b in list(wk.values())[-12:]]
    try:
        rep, fs = factset(now.date())
        if fs:
            snap_date = prev_trading_day(rep).isoformat()
            prior = [c for a, c in rows if a <= snap_date]
            own = prior[-1] if prior else last_px
            # The report's "closing price" match can pick up another figure (on 11 Dec it read 9,045.4).
            # Use our own S&P close for the day before the report unless the report agrees within 3%.
            if 'close' not in fs or abs(fs['close'] / own - 1) > 0.03:
                if 'close' in fs:
                    print('FactSet close', fs['close'], 'rejected; using feed close', own)
                fs['close'] = own
            fs['fe'] = round(fs['close'] / fs['fpe'], 2)
            if 'tpe' in fs:
                fs['te'] = round(fs['close'] / fs['tpe'], 2)
            snaps = [s for s in d.get('snaps', []) if s['date'] != snap_date]
            snaps.append({'date': snap_date, 'fe': fs['fe'], **({'te': fs['te']} if 'te' in fs else {})})
            d['snaps'] = sorted(snaps, key=lambda s: s['date'])
            print('FactSet', rep, fs)
    except Exception as e:
        print('FactSet failed:', e)
    try:
        markets(d, rows)
    except Exception as e:
        print('Markets failed:', e)
    try:
        liquidity(d)
    except Exception as e:
        print('Liquidity failed:', e)
    for fn in (cape, regions):
        try:
            fn(d)
        except Exception as e:
            print(fn.__name__, 'failed:', e)
    d['updated'] = now.strftime('%Y-%m-%d %H:%M UTC')
    d['source'] = f'S&P: {src}. Earnings: FactSet Earnings Insight (EPS = close ÷ reported P/E).'
    json.dump(d, open('data.json', 'w'), indent=1)
    print('price', d['price'], 'ma200', d['trend'])

if __name__ == '__main__':
    main()
