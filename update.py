"""Refreshes data.json for the Global Valuation Navigator.
Runs on GitHub Actions. S&P prices from Yahoo (fallback Stooq); earnings from FactSet Earnings Insight."""
import json, re, io, csv, datetime as dt, urllib.request

UA = {'User-Agent': 'Mozilla/5.0 (navigator data bot)'}
def get(url, timeout=40):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()

def prices():
    try:
        j = json.loads(get('https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?range=max&interval=1d'))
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
    for back in range(0, 15):
        d = today - dt.timedelta(days=back)
        try:
            pdf = get(base.format(d.strftime('%m%d%y')))
        except Exception:
            continue
        if not pdf.startswith(b'%PDF'):
            continue
        text = ' '.join(p.extract_text() or '' for p in PdfReader(io.BytesIO(pdf)).pages[:6])
        return d, parse_factset(re.sub(r'\s+', ' ', text))
    return None, None

def parse_factset(t):
    f = re.search(r'forward 12-month P/E ratio (?:for the S&P 500 )?(?:is|of) (\d{1,2}\.\d)', t)
    tr = re.search(r'trailing 12-month P/E ratio (?:for the S&P 500 )?(?:is|of) (\d{1,2}\.\d)', t)
    c = re.search(r'closing price of ([\d,]{4,6}\.\d{1,2})', t)
    if not (f and c):
        return None
    close = float(c.group(1).replace(',', ''))
    out = {'fe': round(close / float(f.group(1)), 2), 'close': close, 'fpe': float(f.group(1))}
    if tr:
        out['te'] = round(close / float(tr.group(1)), 2)
    return out

def prev_trading_day(d):
    d -= dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d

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
            snaps = [s for s in d.get('snaps', []) if s['date'] != snap_date]
            snaps.append({'date': snap_date, 'fe': fs['fe'], **({'te': fs['te']} if 'te' in fs else {})})
            d['snaps'] = sorted(snaps, key=lambda s: s['date'])
            print('FactSet', rep, fs)
    except Exception as e:
        print('FactSet failed:', e)
    d['updated'] = now.strftime('%Y-%m-%d %H:%M UTC')
    d['source'] = f'S&P: {src}. Earnings: FactSet Earnings Insight (EPS = close ÷ reported P/E).'
    json.dump(d, open('data.json', 'w'), indent=1)
    print('price', d['price'], 'ma200', d['trend'])

if __name__ == '__main__':
    main()
