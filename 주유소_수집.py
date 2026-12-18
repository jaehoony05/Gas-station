#!/usr/bin/env python3
"""오피넷 '우리 동네 주유소 찾기'(aroundAll) 최신 가격을 받아 주유소_대시보드.html 전체를 다시 만든다.
(이번 주 최저가, 지난 조회 때 최저가였던 업체의 가격 변화, 주차별 기록·추이, TOP10 표와 지도)

- 인증키는 환경변수 OPINET_API_KEY 또는 같은 폴더 .env 에서만 읽는다. HTML·로그·출력에 키를 쓰지 않는다.
- 받지 못한 값은 숫자를 만들지 않고 '미확인' / '수신 실패'로 표시한다.
- 오피넷 좌표는 KATEC 이라 위·경도(WGS84)를 변환해서 보낸다.
사용:  python -I 주유소_수집.py
       python -I 주유소_수집.py --html 파일
"""
import json, math, os, re, sys, html, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
PLACE = "서울 은평구 진관동 · 은평롯데몰 주변"
LAT, LON = 37.6369, 126.9190   # 은평롯데몰(통일로 1050) 부근 근사 좌표
RADIUS = 5000                       # m (오피넷 최대 5000)
TOP_N = 10
URL = "https://www.opinet.co.kr/api/aroundAll.do"
PRODUCTS = (("B027", "휘발유"), ("D047", "경유"))


def load_key():
    v = os.environ.get("OPINET_API_KEY", "").strip()      # GitHub Actions 등에서는 환경변수로 받는다
    if v:
        return v
    env = HERE / ".env"
    if not env.exists():
        return None
    for line in env.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line.startswith("OPINET_API_KEY="):
            v = line.split("=", 1)[1].strip().strip('"').strip("'")
            return v or None
    return None


KEY = load_key()


def scrub(text):
    t = str(text)
    if KEY:
        for k in {KEY, urllib.parse.quote(KEY, safe="")}:
            t = t.replace(k, "***")
    return t[:160]


def wgs84_to_katec(lat, lon):
    """WGS84 → KATEC (Bessel 타원체 TM: 원점 38N 128E, 축척 0.9999, 가산 400000/600000)."""
    # 1) WGS84 → Bessel(도쿄 측지계) 몰로덴스키 변환
    a_w, f_w = 6378137.0, 1 / 298.257223563
    a_b, f_b = 6377397.155, 1 / 299.1528128
    dx, dy, dz = -146.43, 507.89, 681.46
    phi, lam = math.radians(lat), math.radians(lon)
    e2 = 2 * f_w - f_w ** 2
    sp, cp, sl, cl = math.sin(phi), math.cos(phi), math.sin(lam), math.cos(lam)
    rn = a_w / math.sqrt(1 - e2 * sp ** 2)
    rm = a_w * (1 - e2) / (1 - e2 * sp ** 2) ** 1.5
    da, df = a_b - a_w, f_b - f_w
    dphi = (-dx * sp * cl - dy * sp * sl + dz * cp + (a_w * df + f_w * da) * math.sin(2 * phi)) / rm
    dlam = (-dx * sl + dy * cl) / (rn * cp)
    phi_b, lam_b = phi + dphi, lam + dlam
    # 2) 횡메르카토르(TM)
    e2b = 2 * f_b - f_b ** 2
    ep2 = e2b / (1 - e2b)
    phi0, lam0, k0, fe, fn = math.radians(38), math.radians(128), 0.9999, 400000.0, 600000.0

    def M(p):
        return a_b * ((1 - e2b / 4 - 3 * e2b ** 2 / 64 - 5 * e2b ** 3 / 256) * p
                      - (3 * e2b / 8 + 3 * e2b ** 2 / 32 + 45 * e2b ** 3 / 1024) * math.sin(2 * p)
                      + (15 * e2b ** 2 / 256 + 45 * e2b ** 3 / 1024) * math.sin(4 * p)
                      - (35 * e2b ** 3 / 3072) * math.sin(6 * p))
    n = a_b / math.sqrt(1 - e2b * math.sin(phi_b) ** 2)
    t, c, A = math.tan(phi_b) ** 2, ep2 * math.cos(phi_b) ** 2, (lam_b - lam0) * math.cos(phi_b)
    x = fe + k0 * n * (A + (1 - t + c) * A ** 3 / 6 + (5 - 18 * t + t ** 2 + 72 * c - 58 * ep2) * A ** 5 / 120)
    y = fn + k0 * (M(phi_b) - M(phi0) + n * math.tan(phi_b) * (A ** 2 / 2 + (5 - t + 9 * c + 4 * c ** 2) * A ** 4 / 24
                   + (61 - 58 * t + t ** 2 + 600 * c - 330 * ep2) * A ** 6 / 720))
    return x, y


def katec_to_wgs84(x, y):
    """KATEC → (위도, 경도). 정변환을 뉴턴법으로 뒤집는다."""
    lat = 38 + (y - 600000) / 111000
    lon = 128 + (x - 400000) / 88000
    for _ in range(8):
        fx, fy = wgs84_to_katec(lat, lon)
        h = 1e-6
        ax, ay = wgs84_to_katec(lat + h, lon)
        bx, by = wgs84_to_katec(lat, lon + h)
        j11, j12, j21, j22 = (ax - fx) / h, (bx - fx) / h, (ay - fy) / h, (by - fy) / h
        det = j11 * j22 - j12 * j21
        ex, ey = x - fx, y - fy
        lat += (j22 * ex - j12 * ey) / det
        lon += (-j21 * ex + j11 * ey) / det
    return lat, lon


def meters(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2
    return 12742000 * math.asin(math.sqrt(a))


class Fail(Exception):
    pass


def call(prodcd, x, y):
    q = urllib.parse.urlencode({"code": KEY, "x": f"{x:.1f}", "y": f"{y:.1f}", "radius": RADIUS,
                                "prodcd": prodcd, "sort": 1, "out": "json"})
    try:
        with urllib.request.urlopen(f"{URL}?{q}", timeout=20) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise Fail(f"HTTP {e.code}")
    except Exception as e:
        raise Fail("연결 실패: " + scrub(type(e).__name__))
    try:
        oil = json.loads(body)["RESULT"]["OIL"]
    except Exception:
        raise Fail("응답 형식 오류(인증키·요청 확인): " + scrub(re.sub(r"\s+", " ", body)[:80]))
    return oil


def fetch():
    x, y = wgs84_to_katec(LAT, LON)
    stations, errs = {}, []
    ok = {}
    for code, name in PRODUCTS:
        try:
            for o in call(code, x, y):
                s = stations.setdefault(o["UNI_ID"], {"id": o["UNI_ID"], "name": o.get("OS_NM", "미확인"), "prices": {}})
                for k, f in (("x", "GIS_X_COOR"), ("y", "GIS_Y_COOR"), ("dist", "DISTANCE")):
                    try: s.setdefault(k, float(o[f]))
                    except (KeyError, ValueError): pass
                try:
                    s["prices"][name] = float(o["PRICE"])
                except (KeyError, ValueError):
                    pass
            ok[name] = True
        except Fail as e:
            errs.append(f"{name} 수신 실패 — {scrub(e)}")
            ok[name] = False
    return stations, errs, ok


def won(v):
    return "미확인" if v is None else f"{v:,.0f}원"


# ───────────────────────── 기록(주별로 쌓기) ─────────────────────────
HISTORY = HERE / "주유소_가격기록_은평.json"   # 상일동 기록과 섞이지 않도록 새 파일 사용
WEEKS = 5                      # 추이에 보여 줄 최근 주 수(금주 포함)
FUELS = (("gas", "휘발유"), ("diesel", "경유"))


def load_history():
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except Exception:
        return []


def make_snap(now, stations):
    """이번에 받은 값 전체(주유소 id·이름·가격)를 한 덩어리로 만든다."""
    lst = []
    for sid, s in stations.items():
        lst.append({"id": sid, "name": s["name"], "gas": s["prices"].get("휘발유"),
                    "diesel": s["prices"].get("경유"), "dist": s.get("dist")})
    snap = {"at": now.strftime("%Y-%m-%d %H:%M"), "radius_m": RADIUS, "stations": lst}
    for k, _ in FUELS:
        v = [x[k] for x in lst if x[k] is not None]
        snap[k + "_min"] = min(v) if v else None
        snap[k + "_avg"] = round(sum(v) / len(v), 1) if v else None
        snap[k + "_n"] = len(v)
    return snap


def monday(d):
    return (d - timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)


def week_key(snap):
    return monday(datetime.strptime(snap["at"], "%Y-%m-%d %H:%M")).strftime("%Y-%m-%d")


def week_label(key):
    return f"{datetime.strptime(key, '%Y-%m-%d').isocalendar()[1]}주차"


def by_week(hist):
    """주(월요일 시작)마다 그 주의 마지막 기록 하나. 예전 형식(주유소 id 없음)은 쓰지 않는다."""
    d = {}
    for h in hist:
        if "stations" in h:
            d[week_key(h)] = h
    return dict(sorted(d.items()))


def cheapest(snap, key):
    v = [s for s in snap["stations"] if s.get(key) is not None]
    if not v:
        return None, []
    m = min(s[key] for s in v)
    return m, [s for s in v if s[key] == m]


def find(snap, sid):
    for s in snap["stations"]:
        if s["id"] == sid:
            return s
    return None


# ───────────────────────── 화면 조각 ─────────────────────────
def esc(x):
    return html.escape(str(x))


def chip(d):
    if d is None:
        return '<span class="chip na">비교 불가</span>'
    if d > 0:
        return f'<span class="chip up">▲ +{d:,.0f}원</span>'
    if d < 0:
        return f'<span class="chip down">▼ {d:,.0f}원</span>'
    return '<span class="chip flat">변동 없음</span>'


def names(lst, n=2):
    a = [esc(s["name"]) for s in lst[:n]]
    return " · ".join(a) + (f" 외 {len(lst) - n}곳" if len(lst) > n else "")


def money(v):
    return "미확인" if v is None else f"{v:,.0f}원"


def kpi_cards(cur, prev, prev_key):
    out = []
    for k, f in FUELS:
        m, lst = cheapest(cur, k)
        if m is None:
            out.append(f'<article class="kpi"><div class="kpi-tag">{f} 이번 주 최저가</div><div class="kpi-price na">미확인</div></article>')
            continue
        dist = lst[0].get("dist")
        extra = f"은평롯데몰에서 {dist / 1000:.1f}km" if dist else ""
        avg = cur[k + "_avg"]
        lines = [f'<li>반경 {RADIUS/1000:g}km 평균 {avg:,.0f}원보다 <b>{avg - m:,.0f}원</b> 저렴</li>']
        if prev and prev.get(k + "_min") is not None:
            lines.append(f'<li>{week_label(prev_key)} 최저가 {prev[k + "_min"]:,.0f}원 대비 {chip(m - prev[k + "_min"])}</li>')
        else:
            lines.append("<li>지난주 기록이 없어 최저가 변화는 다음 주부터 표시됩니다</li>")
        out.append(
            f'<article class="kpi"><div class="kpi-tag">{f} 이번 주 최저가</div>'
            f'<div class="kpi-price">{m:,.0f}<small>원/L</small></div>'
            f'<div class="kpi-name">{names(lst)}</div><div class="kpi-sub">{extra}</div>'
            f'<ul class="kpi-list">{"".join(lines)}</ul></article>')
    return "".join(out)


def tracking_cards(cur, prev, prev_key):
    out = []
    for k, f in FUELS:
        cm, clst = cheapest(cur, k)
        if not prev:
            who = names(clst) if clst else "미확인"
            out.append(
                f'<article class="track empty"><h3>{f}</h3><p class="empty-t">지난주 기록이 아직 없습니다.</p>'
                f'<p>이번 주 최저가 업체는 <b>{who}</b>({money(cm)})입니다. 다음 주에 대시보드를 다시 실행하면 이 업체가 가격을 얼마나 올렸는지 여기에 표시됩니다.</p></article>')
            continue
        pm, plst = cheapest(prev, k)
        items = []
        for s in plst[:3]:
            now_s = find(cur, s["id"])
            nowp = now_s.get(k) if now_s else None
            if nowp is None:
                body = f'<div class="t-line"><span>{week_label(prev_key)} {s[k]:,.0f}원</span><span class="arrow">→</span><span>이번 주 조회에 없음</span></div>{chip(None)}'
                sub = "반경 밖이거나 판매 가격이 조회되지 않았습니다(추정하지 않음)"
            else:
                d = nowp - s[k]
                rank = 1 + sum(1 for x in cur["stations"] if x.get(k) is not None and x[k] < nowp)
                body = (f'<div class="t-line"><span>{week_label(prev_key)} {s[k]:,.0f}원</span><span class="arrow">→</span>'
                        f'<span class="t-now">이번 주 {nowp:,.0f}원</span></div>{chip(d)}')
                sub = f"이번 주 순위 {rank}위 / {sum(1 for x in cur['stations'] if x.get(k) is not None)}곳"
            items.append(f'<div class="t-item"><div class="t-name">{esc(s["name"])}</div>{body}<div class="t-sub">{sub}</div></div>')
        more = f'<p class="t-more">같은 가격의 최저가 업체가 {len(plst) - 3}곳 더 있습니다.</p>' if len(plst) > 3 else ""
        out.append(f'<article class="track"><h3>{f} · {week_label(prev_key)} 최저가 업체는 이번 주에?</h3>{"".join(items)}{more}</article>')
    return "".join(out)


def history_tables(weeks):
    keys = list(weeks.keys())[-WEEKS:]
    out = []
    for k, f in FUELS:
        rows = []
        for i, wk in enumerate(keys):
            snap = weeks[wk]
            m, lst = cheapest(snap, k)
            if m is None:
                continue
            nxt = weeks[keys[i + 1]] if i + 1 < len(keys) else None
            s0 = lst[0]
            if nxt:
                n = find(nxt, s0["id"])
                np_ = n.get(k) if n else None
                after = money(np_) if np_ is not None else "조회 없음"
                dd = chip(np_ - m) if np_ is not None else chip(None)
            else:
                after, dd = "다음 조회 대기", ""
            extra = f' <span class="more">외 {len(lst) - 1}곳 동일</span>' if len(lst) > 1 else ""
            rows.append(f'<tr><td data-label="주차">{week_label(wk)}<span class="sub">{wk[5:]}~</span></td>'
                        f'<td data-label="최저가 업체">{esc(s0["name"])}{extra}</td>'
                        f'<td data-label="최저가" class="num">{m:,.0f}원</td>'
                        f'<td data-label="다음 조회 가격" class="num">{after}</td>'
                        f'<td data-label="변동" class="num">{dd}</td></tr>')
        body = "".join(reversed(rows)) or '<tr><td colspan="5">기록 없음</td></tr>'
        out.append(f'<article class="card"><h3>{f} · 주차별 최저가 업체와 다음 조회 때 가격</h3><div class="table-wrap">'
                   '<table class="rt"><thead><tr><th>주차</th><th>최저가 업체</th><th class="num">최저가</th><th class="num">다음 조회 가격</th><th class="num">변동</th></tr></thead>'
                   f'<tbody>{body}</tbody></table></div></article>')
    return "".join(out)


def trend_charts(weeks_all):
    this = monday(datetime.now(KST).replace(tzinfo=None))
    wk = []
    for i in range(WEEKS - 1, -1, -1):
        key = (this - timedelta(weeks=i)).strftime("%Y-%m-%d")
        wk.append((key, weeks_all.get(key)))
    if not any(h for _, h in wk):
        return ""

    def spec_for(f, k):
        data = []
        for key, h in wk:
            r = {"주차": week_label(key)}
            if h and h.get(k + "_min") is not None:
                r[f"{f} 최저가"] = h[k + "_min"]
                r[f"{f} 평균"] = h[k + "_avg"]
            data.append(r)
        return {"type": "line", "data": data, "encoding": {"x": "주차", "y": [f"{f} 최저가", f"{f} 평균"]},
                "options": {"zero": False, "format": "integer", "unit": "원", "locale": "ko-KR", "showLabels": True},
                "card": {"title": f"{f} 주별 가격 추이", "subtitle": f"최근 {WEEKS}주(금주 포함) · 반경 {RADIUS/1000:g}km 전체 · 원/L · 축은 0부터가 아님",
                         "source": "한국석유공사 오피넷(이 대시보드가 받아 쌓은 값)", "legend": "auto"}}
    cells = "".join('<div data-ztd-chart>' + html.escape(json.dumps(spec_for(f, k), ensure_ascii=False), quote=False) + "</div>" for k, f in FUELS)
    return f'<div class="two">{cells}</div>'


def top_table(rows, cur_snap, prev):
    body = []
    for i, s in enumerate(rows):
        cells = [f'<td data-label="순위"><b class="rk{" first" if i == 0 else ""}">{i + 1}</b></td>',
                 f'<td data-label="주유소">{esc(s["name"])}{"" if s["pt"] else " <span class=\"chip na\">위치 미확인</span>"}</td>']
        for k, f in (("gas", "휘발유"), ("diesel", "경유")):
            v = s["prices"].get(f)
            cells.append(f'<td data-label="{f}" class="num">{money(v)}</td>')
            dd = ""
            if prev and v is not None:
                p = find(prev, s["id"])
                dd = chip(v - p[k]) if p and p.get(k) is not None else '<span class="chip na">지난주 없음</span>'
            elif not prev:
                dd = '<span class="chip na">기록 없음</span>'
            cells.append(f'<td data-label="{f} 지난주 대비" class="num">{dd}</td>')
        body.append(f'<tr data-rank="{i + 1}">{"".join(cells)}</tr>')
    return ('<div class="table-wrap"><table class="rt" id="fuel-table"><thead><tr><th>순위</th><th>주유소</th>'
            '<th class="num">휘발유</th><th class="num">지난주 대비</th><th class="num">경유</th><th class="num">지난주 대비</th></tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


CSS = """
:root{--ink:#0F172A;--muted:#64748B;--line:#E2E8F0;--bg:#F1F5F9;--card:#fff;--navy:#0B2545;--navy2:#13315C;
--green:#059669;--green-soft:#D1FAE5;--red:#DC2626;--red-soft:#FEE2E2;--blue:#2563EB;--blue-soft:#DBEAFE;--amber:#B45309;--amber-soft:#FEF3C7;
--r:18px;--shadow:0 1px 2px rgba(15,23,42,.06),0 8px 24px rgba(15,23,42,.06);--max:1240px}
*{box-sizing:border-box}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
.mob{display:none}
@media (pointer:coarse){.desk{display:none}.mob{display:inline}}
body{margin:0;background:var(--bg);color:var(--ink);font-family:Pretendard,"Apple SD Gothic Neo","Noto Sans KR","Malgun Gothic",system-ui,sans-serif;line-height:1.6;word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
a{color:inherit}
.hero{background:linear-gradient(135deg,var(--navy) 0%,var(--navy2) 60%,#1D4E89 100%);color:#fff;padding:clamp(28px,5vw,56px) 0 clamp(70px,9vw,110px)}
.wrap{max-width:var(--max);margin:0 auto;padding:0 clamp(16px,3vw,32px)}
.hero h1{margin:0 0 8px;font-size:clamp(24px,4vw,38px);letter-spacing:-.02em;line-height:1.25}
.hero p{margin:0;color:#BFD0E8}
.pills{display:flex;flex-wrap:wrap;gap:8px;margin-top:16px}
.pill{display:inline-block;font-size:13px;padding:2px 12px;border-radius:999px;background:rgba(255,255,255,.14);color:#E6EEF9}
.pill.ok{background:#047857;color:#fff}.pill.err{background:#B91C1C;color:#fff}.pill.warn{background:#B45309;color:#fff}
main{margin-top:-64px;display:grid;gap:clamp(20px,3vw,32px);padding-bottom:48px}
.sec-h{margin:0 0 12px;font-size:clamp(18px,2.2vw,22px);letter-spacing:-.01em}
.sec-d{margin:-6px 0 14px;color:var(--muted);font-size:14px}
.card,.kpi,.track{background:var(--card);border-radius:var(--r);box-shadow:var(--shadow);padding:clamp(16px,2vw,24px);min-width:0}
.card h3,.track h3{margin:0 0 12px;font-size:16px}
.two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.kpis{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.kpi{border-top:5px solid var(--green)}
.kpi:nth-child(2){border-top-color:var(--blue)}
.kpi-tag{font-size:14px;color:var(--muted);font-weight:600}
.kpi-price{font-size:clamp(40px,6vw,60px);font-weight:800;letter-spacing:-.03em;line-height:1.15;margin:4px 0}
.kpi-price small{font-size:16px;font-weight:600;color:var(--muted);margin-left:6px}
.kpi-price.na{color:var(--muted)}
.kpi-name{font-size:18px;font-weight:700}
.kpi-sub{font-size:13px;color:var(--muted)}
.kpi-list{margin:12px 0 0;padding:12px 0 0;list-style:none;border-top:1px solid var(--line);font-size:14px;display:grid;gap:6px}
.chip{display:inline-block;font-size:13px;font-weight:700;padding:1px 10px;border-radius:999px;white-space:nowrap}
.chip.up{background:var(--red-soft);color:var(--red)}
.chip.down{background:var(--blue-soft);color:var(--blue)}
.chip.flat{background:#E5E7EB;color:#374151}
.chip.na{background:#F1F5F9;color:var(--muted);font-weight:500}
.track h3{font-size:16px}
.t-item{padding:12px 0;border-top:1px solid var(--line)}
.t-item:first-of-type{border-top:0;padding-top:0}
.t-name{font-weight:700;margin-bottom:4px}
.t-line{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;margin-bottom:6px;font-size:15px}
.t-now{font-weight:700}.arrow{color:var(--muted)}
.t-sub,.t-more{font-size:13px;color:var(--muted);margin:4px 0 0}
.track.empty{background:linear-gradient(180deg,#fff,#F8FAFC);border:1px dashed #CBD5E1;box-shadow:none}
.empty-t{font-weight:700;margin:0 0 6px}.track.empty p{margin:0 0 6px;font-size:14px;color:#334155}
.table-wrap{overflow-x:auto}
.rt{width:100%;border-collapse:collapse;font-size:14px}
.rt th{text-align:left;font-size:12px;color:var(--muted);font-weight:600;padding:8px 10px;border-bottom:2px solid var(--line);white-space:nowrap}
.rt td{padding:10px;border-bottom:1px solid var(--line);vertical-align:middle}
.rt .num{text-align:right;white-space:nowrap}.rt td:first-child{white-space:nowrap}.rt tbody tr:hover{background:#F8FAFC}
.rt .sub{display:block;font-size:12px;color:var(--muted)}.rt .more{font-size:12px;color:var(--muted)}
#fuel-table tbody tr{cursor:pointer}
.rk{display:inline-flex;align-items:center;justify-content:center;width:24px;height:24px;border-radius:50%;background:var(--navy);color:#fff;font-size:12px}
.rk.first{background:var(--green)}
.split{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:16px;align-items:start}
.map-wrap{position:relative;border-radius:14px;overflow:hidden;background:#E2E8F0}
#map{width:100%;height:clamp(340px,48vw,560px)}
.map-status{position:absolute;inset:auto 0 50% 0;text-align:center;font-size:13px;color:var(--muted);pointer-events:none;padding:0 16px}
.map-status.err{color:var(--red)}
.pin{width:28px;height:28px;border-radius:50%;background:var(--navy);color:#fff;border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.4);display:flex;align-items:center;justify-content:center;font:700 13px/1 inherit;cursor:pointer}
.pin.first{background:var(--green);width:36px;height:36px;font-size:16px}
.pin.ref{width:14px;height:14px;background:#94A3B8}
.maplibregl-popup-content{font:13px/1.5 inherit;color:var(--ink)}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;margin:12px 0 0;padding:0;list-style:none;font-size:13px;color:var(--muted)}
.legend i{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:6px;vertical-align:-1px}
.note{font-size:13px;color:var(--muted);margin:10px 0 0}
.errs{margin:0 0 16px;padding:10px 16px 10px 32px;background:var(--red-soft);color:var(--red);border-radius:12px;font-size:14px}
footer{background:var(--navy);color:#9FB3CF;font-size:13px;padding:24px 0 calc(24px + env(safe-area-inset-bottom,0px))}
footer b{color:#fff}
@media (max-width:980px){.split{grid-template-columns:minmax(0,1fr)}}
@media (max-width:720px){.kpis,.two{grid-template-columns:minmax(0,1fr)}
 #map{height:clamp(300px,78vw,440px)}.legend{font-size:12px}.sec-d{font-size:13px}.rk{width:28px;height:28px}
 .rt thead{display:none}.rt,.rt tbody,.rt tr,.rt td{display:block}
 .rt tr{border:1px solid var(--line);border-radius:12px;margin-bottom:10px;padding:6px 8px}
 .rt td{display:grid;grid-template-columns:96px minmax(0,1fr);gap:8px;border-bottom:0;padding:5px 4px}
 .rt td::before{content:attr(data-label);font-size:12px;color:var(--muted)}
 .rt .num{text-align:left}}
@media print{.map-wrap{display:none}}
"""

JS = """
(function(){
  var CENTER=[126.9190,37.6369],PITCH=window.matchMedia("(max-width:720px)").matches?30:55,status=document.getElementById("map-status");
  function fail(m){status.textContent=m;status.className="map-status err"}
  if(!window.maplibregl){fail("지도 라이브러리를 불러오지 못했습니다. 인터넷 연결을 확인해 주세요.");return}
  setTimeout(function(){if(status.style.display!=="none"&&!status.classList.contains("err"))fail("지도를 불러오지 못했습니다. 인터넷 연결을 확인해 주세요.")},15000);
  var map=new maplibregl.Map({container:"map",style:"https://tiles.openfreemap.org/styles/liberty",center:CENTER,zoom:13,pitch:PITCH,bearing:-20,maxPitch:75,cooperativeGestures:true,locale:{"CooperativeGesturesHandler.MobileHelpText":"두 손가락으로 지도를 움직이세요","CooperativeGesturesHandler.WindowsHelpText":"Ctrl + 스크롤로 지도를 확대하세요","CooperativeGesturesHandler.MacHelpText":"⌘ + 스크롤로 지도를 확대하세요"}});
  map.addControl(new maplibregl.NavigationControl({visualizePitch:true}),"top-right");
  map.on("error",function(e){if(!map.loaded())fail("지도를 불러오지 못했습니다: "+((e&&e.error&&e.error.message)||"네트워크 오류"))});
  map.on("load",function(){
    status.style.display="none";
    map.getStyle().layers.filter(function(l){return l.type==="fill-extrusion"}).forEach(function(l){map.removeLayer(l.id)});
    map.addLayer({id:"bld-3d",type:"fill-extrusion",source:"openmaptiles","source-layer":"building",minzoom:14,
      paint:{"fill-extrusion-height":["coalesce",["get","render_height"],6],"fill-extrusion-base":["coalesce",["get","render_min_height"],0],"fill-extrusion-opacity":.9,
      "fill-extrusion-color":["interpolate",["linear"],["coalesce",["get","render_height"],6],0,"#D5DBE3",30,"#AEB9C9",60,"#8FA4BE",120,"#5C7799"]}});
    var ref=document.createElement("div");ref.className="pin ref";ref.setAttribute("aria-label","기준 위치 은평롯데몰");
    new maplibregl.Marker({element:ref}).setLngLat(CENTER).setPopup(new maplibregl.Popup({offset:10}).setText("기준 위치: 은평롯데몰")).addTo(map);
    try{
      var fuel=JSON.parse(document.getElementById("fuel-data").textContent||"[]"),pins={};
      var won=function(v){return v==null?"미확인":v.toLocaleString("ko-KR")+"원"};
      fuel.forEach(function(f){
        var el=document.createElement("div");el.className="pin"+(f.rank===1?" first":"");el.textContent=f.rank;el.setAttribute("aria-label",f.rank+"위 "+f.name);
        var d=document.createElement("div"),b=document.createElement("b");b.textContent=f.rank+". "+f.name;
        d.append(b,document.createElement("br"),"휘발유 "+won(f.gas),document.createElement("br"),"경유 "+won(f.diesel));
        pins[f.rank]=new maplibregl.Marker({element:el}).setLngLat([f.lon,f.lat]).setPopup(new maplibregl.Popup({offset:20}).setDOMContent(d)).addTo(map);
      });
      document.querySelectorAll("#fuel-table tbody tr[data-rank]").forEach(function(tr){tr.addEventListener("click",function(){
        var m=pins[tr.dataset.rank];if(!m)return;
        document.getElementById("mapbox").scrollIntoView({behavior:"smooth",block:"center"});
        map.flyTo({center:m.getLngLat(),zoom:16});Object.values(pins).forEach(function(x){x.getPopup().remove()});m.togglePopup()})});
      if(fuel.length){var bb=new maplibregl.LngLatBounds(CENTER,CENTER);fuel.forEach(function(f){bb.extend([f.lon,f.lat])});
        map.fitBounds(bb,{padding:40,pitch:PITCH,bearing:-20,duration:0,maxZoom:15})}
    }catch(e){}
  });
})();
"""


# ───────────────────────── 갱신 버튼 (GitHub Actions 실행 요청) ─────────────────────────
REFRESH_CSS = """
.rfbar{position:sticky;top:0;z-index:100;background:var(--navy);padding:8px 0;padding-top:calc(8px + env(safe-area-inset-top,0px));box-shadow:0 2px 8px rgba(0,0,0,.25)}
.rf{margin-top:0;display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center}
.rf-btn,.rf-tok button{font:inherit;font-weight:700;font-size:14px;padding:8px 16px;border-radius:999px;border:0;background:#fff;color:var(--navy);cursor:pointer}
.rf-btn:disabled{opacity:.6;cursor:default}
.rf-msg{font-size:13px;color:#E6EEF9}.rf-msg a{color:#fff}
.rf-tok{flex-basis:100%;background:rgba(255,255,255,.12);border-radius:14px;padding:12px;font-size:13px;color:#E6EEF9}
.rf-tok p{margin:0 0 8px}.rf-tok a{color:#fff}
.rf-tok input{width:100%;font:inherit;font-size:16px;padding:8px 12px;border-radius:10px;border:0;margin-bottom:8px;color:var(--ink)}
.rf-clear{font-size:12px;color:#BFD0E8}
@media print{.rfbar{display:none}}
"""

REFRESH_HTML = """<div class="rf"><button type="button" id="rf-btn" class="rf-btn">↻ 지금 갱신</button><span id="rf-msg" class="rf-msg" role="status"></span>
  <div id="rf-tok" class="rf-tok" hidden><p>GitHub 토큰을 한 번만 입력하면 이 폰에만 저장돼요. <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener">토큰 만들기</a></p><input id="rf-in" type="password" autocomplete="off" placeholder="github_pat_..."><button type="button" id="rf-save">저장하고 갱신</button></div>
  <a href="#" id="rf-clear" class="rf-clear" hidden>저장된 토큰 삭제</a></div>"""

REFRESH_JS = r"""
(function(){
  var WORKFLOW="update.yml",REF="main",KEY="gh_refresh_token";
  var btn=document.getElementById("rf-btn"),msg=document.getElementById("rf-msg"),tokBox=document.getElementById("rf-tok"),
      inp=document.getElementById("rf-in"),save=document.getElementById("rf-save"),clr=document.getElementById("rf-clear");
  if(!btn)return;
  var m=location.hostname.match(/^(.+)\.github\.io$/),owner=m&&m[1],repo=location.pathname.split("/")[1];
  function tok(){try{return localStorage.getItem(KEY)||""}catch(e){return ""}}
  function setTok(v){try{if(v)localStorage.setItem(KEY,v);else localStorage.removeItem(KEY)}catch(e){}}
  function say(t,url){msg.textContent=t;if(url){msg.appendChild(document.createTextNode(" "));var a=document.createElement("a");a.href=url;a.target="_blank";a.rel="noopener";a.textContent="로그 보기";msg.appendChild(a)}}
  function sleep(ms){return new Promise(function(r){setTimeout(r,ms)})}
  function api(path,opt){opt=opt||{};opt.headers={"Accept":"application/vnd.github+json","Authorization":"Bearer "+tok(),"X-GitHub-Api-Version":"2022-11-28"};return fetch("https://api.github.com/repos/"+owner+"/"+repo+path,opt)}
  function stamp(t){var x=/받은 시각 (\d{4}-\d\d-\d\d \d\d:\d\d)/.exec(t);return x?x[1]:""}
  function showClr(){clr.hidden=!tok()}
  async function runs(n){var r=await api("/actions/workflows/"+WORKFLOW+"/runs?event=workflow_dispatch&per_page="+n);if(!r.ok)throw r.status;var j=await r.json();return j.workflow_runs||[]}
  async function go(){
    btn.disabled=true;tokBox.hidden=true;
    try{
      say("갱신 요청 중…");
      var before=await runs(1),prev=before[0]?before[0].id:0;
      var r=await api("/actions/workflows/"+WORKFLOW+"/dispatches",{method:"POST",body:JSON.stringify({ref:REF})});
      if(r.status!==204)throw r.status;
      var base=stamp(document.body.textContent),found=null,t0=Date.now();
      say("실행 대기 중…");
      while(Date.now()-t0<360000){
        await sleep(6000);
        var list=await runs(3),c=list.filter(function(x){return x.id>prev})[0];
        if(c){found=c;if(c.status==="completed")break;say("가격을 받아오는 중… ("+Math.round((Date.now()-t0)/1000)+"초)")}
      }
      if(!found||found.status!=="completed"){say("시간이 오래 걸리고 있어요. 잠시 뒤 새로고침해 보세요.");return}
      if(found.conclusion!=="success"){say("갱신에 실패했어요. 오피넷 조회나 설정 문제일 수 있어요.",found.html_url);return}
      say("페이지에 반영 중…");
      for(var i=0;i<30;i++){
        await sleep(8000);
        try{var p=await fetch(location.pathname+"?t="+Date.now(),{cache:"no-store"});var s=stamp(await p.text());
          if(s&&s!==base){location.replace(location.pathname+"?t="+Date.now());return}}catch(e){}
      }
      say("갱신은 끝났어요. 반영이 늦어지고 있으니 잠시 뒤 새로고침해 보세요.");
    }catch(e){
      if(e===401){setTok("");showClr();tokBox.hidden=false;say("토큰이 올바르지 않거나 만료됐어요. 다시 입력해 주세요.")}
      else if(e===403||e===404){say("권한이 없거나 저장소를 찾지 못했어요. 토큰의 저장소·Actions 권한을 확인해 주세요.")}
      else say("요청에 실패했어요"+(typeof e==="number"?" (코드 "+e+")":"")+". 네트워크를 확인해 주세요.")
    }finally{btn.disabled=false}
  }
  btn.addEventListener("click",function(){
    if(!owner||!repo){say("GitHub Pages 주소로 열었을 때만 쓸 수 있어요.");return}
    if(!tok()){tokBox.hidden=false;inp.focus();return}
    go()});
  save.addEventListener("click",function(){var v=inp.value.trim();if(!v)return;setTok(v);inp.value="";showClr();go()});
  clr.addEventListener("click",function(e){e.preventDefault();setTok("");showClr();say("저장된 토큰을 지웠어요.")});
  showClr();
})();
"""


def build_page(now, stations, errs, ok, hist):
    stamp = now.strftime("%Y-%m-%d %H:%M")
    cur = make_snap(now, stations) if stations else None
    weeks = by_week(hist)
    this_key = monday(now.replace(tzinfo=None)).strftime("%Y-%m-%d")
    prev_key = next((k for k in reversed(list(weeks)) if k < this_key), None)
    prev = weeks.get(prev_key) if prev_key else None

    if KEY is None:
        pill = '<span class="pill err">수신 실패 · 인증키 없음(.env)</span>'
    elif not any(ok.values()):
        pill = '<span class="pill err">수신 실패</span>'
    elif not all(ok.values()):
        pill = '<span class="pill warn">일부 수신</span>'
    elif not stations:
        pill = '<span class="pill warn">반경 내 주유소 없음</span>'
    else:
        pill = '<span class="pill ok">수신 완료</span>'
    errbox = ("<ul class=\"errs\" role=\"alert\">" + "".join(f"<li>{esc(e)}</li>" for e in errs) + "</ul>") if errs else ""

    rows = sorted(stations.values(), key=lambda s: (s["prices"].get("휘발유", 1e9), s["prices"].get("경유", 1e9)))[:TOP_N]
    pts = []
    for i, s in enumerate(rows):
        s["pt"] = None
        if "x" in s and "y" in s:
            la, lo = katec_to_wgs84(s["x"], s["y"])
            if "dist" not in s or abs(meters(LAT, LON, la, lo) - s["dist"]) <= 500:   # 오피넷 거리와 500m 넘게 어긋나면 찍지 않음
                s["pt"] = (la, lo)
                pts.append({"rank": i + 1, "name": s["name"], "lat": round(la, 6), "lon": round(lo, 6),
                            "gas": s["prices"].get("휘발유"), "diesel": s["prices"].get("경유")})
    data = json.dumps(pts, ensure_ascii=False).replace("<", "\\u003c")

    if cur:
        sec_kpi = f'<section aria-labelledby="h-kpi"><h2 class="sec-h" id="h-kpi">이번 주 최저가 주유소</h2><div class="kpis">{kpi_cards(cur, prev, prev_key)}</div></section>'
        sec_track = (f'<section aria-labelledby="h-track"><h2 class="sec-h" id="h-track">최저가였던 업체, 가격을 올렸을까?</h2>'
                     f'<p class="sec-d">지난 조회 때 최저가였던 업체의 이번 가격을 같은 업체끼리 비교합니다.</p><div class="two">{tracking_cards(cur, prev, prev_key)}</div></section>')
        wk_all = dict(weeks)
        if ok and all(ok.values()):
            wk_all[this_key] = cur
        sec_hist = (f'<section aria-labelledby="h-hist"><h2 class="sec-h" id="h-hist">주차별 최저가 업체 기록</h2>'
                    f'<p class="sec-d">매주 마지막 조회에서 가장 쌌던 업체와, 그 업체의 다음 조회 가격입니다(최근 {WEEKS}주).</p>'
                    f'<div class="two">{history_tables(wk_all)}</div></section>')
        trend = trend_charts(wk_all)
        sec_trend = f'<section aria-labelledby="h-trend"><h2 class="sec-h" id="h-trend">주별 가격 추이</h2>{trend}</section>' if trend else ""
        sec_top = (f'<section aria-labelledby="h-top"><h2 class="sec-h" id="h-top">최저가 TOP {len(rows)}와 위치</h2>'
                   f'<p class="sec-d">휘발유 가격 낮은 순입니다. 행을 누르면 지도에서 해당 주유소로 이동합니다.</p>'
                   f'<div class="split"><div class="card">{top_table(rows, cur, prev)}</div>'
                   '<div class="card" id="mapbox"><div class="map-wrap"><div id="map" role="img" aria-label="은평롯데몰 주변 주유소 위치 지도"></div>'
                   '<div class="map-status" id="map-status">지도를 불러오는 중…</div></div>'
                   '<ul class="legend"><li><i style="background:#059669"></i>1번 · 휘발유 최저가</li><li><i style="background:#0B2545"></i>2~10번</li><li><i style="background:#94A3B8"></i>기준 위치(은평롯데몰)</li></ul>'
                   '<p class="note">지도: © OpenFreeMap, © OpenStreetMap 기여자 · <span class="desk">왼쪽 드래그 이동, 오른쪽 드래그 회전·기울기, 휠 확대</span><span class="mob">두 손가락으로 이동·확대·회전</span></p></div></div></section>')
        body = sec_kpi + sec_top + sec_track + sec_hist + sec_trend
    else:
        body = '<section><div class="card"><p>표시할 가격이 없습니다. 숫자를 만들어 넣지 않았습니다.</p></div></section>'

    n = len(stations)
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>은평롯데몰 최저가 주유소 주간 리포트</title>
<style>{CSS}{REFRESH_CSS}</style>
<link rel="stylesheet" href="https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.css">
<script src="https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.js"></script>
</head>
<body>
<div class="rfbar"><div class="wrap">{REFRESH_HTML}</div></div>
<header class="hero"><div class="wrap">
  <h1>은평롯데몰 최저가 주유소 주간 리포트</h1>
  <p>{esc(PLACE)} · 반경 {RADIUS/1000:g}km · 이번 주 최저가와, 지난주 최저가였던 업체의 가격 변화</p>
  <div class="pills">{pill}<span class="pill">받은 시각 {stamp} (KST)</span><span class="pill">조회 주유소 {n}곳</span></div>
</div></header>
<main class="wrap">
  {errbox}
  {body}
</main>
<footer><div class="wrap"><b>출처</b> 한국석유공사 오피넷 Open API(우리 동네 주유소 찾기) · 조회 시점의 최신 데이터 · 받은 시각 {stamp} (KST)<br>
받지 못한 값은 미확인으로 표시하며 추정하지 않습니다. 과거 가격은 이 대시보드를 실행해 받아 쌓은 값만 사용합니다. 최저가·평균은 반경 내 전체 주유소 기준입니다.</div></footer>
<script type="application/json" id="fuel-data">{data}</script>
<script>{JS}</script>
<script>{REFRESH_JS}</script>
<script src="https://cdn.jsdelivr.net/gh/stanlee7/ztd-charts-html@main/dist/ztd-charts-html.js"></script>
</body>
</html>
"""


def main():
    now = datetime.now(KST)
    stations, errs, ok = ({}, ["OPINET_API_KEY 없음(.env) — 가격을 받지 않았습니다."], {})
    if KEY is not None:
        stations, errs, ok = fetch()
    hist = load_history()
    if KEY is not None and ok and all(ok.values()) and stations:
        hist.append(make_snap(now, stations))            # 전부 정상 수신했을 때만 기록
        HISTORY.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    target = HERE / "주유소_대시보드.html"
    if "--html" in sys.argv:
        target = Path(sys.argv[sys.argv.index("--html") + 1])
    target.write_text(build_page(now, stations, errs, ok, hist), encoding="utf-8")
    print(f"{target.name}: 갱신 ({len(stations)}곳 수신, 오류 {len(errs)}건, 기록 {len(by_week(hist))}주)")
    for e in errs:
        print(" -", e)
    if "--strict" in sys.argv and (errs or not stations):   # 자동 실행 시: 실패하면 종료코드 1 → 이전 정상 페이지를 덮어쓰지 않음
        sys.exit(1)


if __name__ == "__main__":
    main()
