#!/usr/bin/env python3
"""
ALBATROZ ORO - Alertas a Telegram (XAUUSD)
Misma logica del EA de MT5: tendencia M15 + zona OB/FVG + barrido + confirmacion M5.
Solo AVISA. No opera. Pensado para correr cada 5 minutos en GitHub Actions.
Solo libreria estandar de Python (sin instalar nada).
"""
import os, sys, json, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta

CFG = dict(
    piv_len=3, use_ema=True, ema=50,
    busqueda=80, fvg_min_atr=0.40, imp_body_atr=0.60, zona_max=8.0, zona_min_atr=0.30,
    barras_mss=12, vent_barrido=48, exigir_barrido=True, exigir_descuento=False, espera_velas=3,
    cuerpo_min_atr=0.25, martillo_rango=0.20, martillo_cierre=0.60,
    sl_colchon_atr=0.30, sl_colchon_min=0.50, sl_min=3.0, sl_max=8.0, rr=3.0,
    max_alertas_dia=5,
    asia=(0, 800), ny=(1300, 2100), noticias=(1225, 1400),   # HHMM en UTC
    stale_min=20,
)
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "state.json")


# ------------------------------------------------------------------ utilidades
def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_state(st):
    with open(STATE_FILE, "w") as f:
        json.dump(st, f, indent=1)

def telegram(text):
    token = os.environ.get("TELEGRAM_TOKEN", "")
    chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        print("[sin Telegram configurado]\n" + text)
        return False
    url = "https://api.telegram.org/bot%s/sendMessage" % token
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=20) as r:
            return r.status == 200
    except Exception as e:
        print("Error Telegram:", e)
        return False

def fetch(symbol, interval, size, key):
    q = urllib.parse.urlencode(dict(symbol=symbol, interval=interval, outputsize=size,
                                    timezone="UTC", order="ASC", apikey=key))
    with urllib.request.urlopen("https://api.twelvedata.com/time_series?" + q, timeout=30) as r:
        j = json.loads(r.read().decode())
    if j.get("status") == "error" or "values" not in j:
        raise RuntimeError(str(j.get("message", j))[:200])
    out = []
    for v in j["values"]:
        t = datetime.strptime(v["datetime"][:19].replace("T", " "), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        out.append(dict(t=t, o=float(v["open"]), h=float(v["high"]), l=float(v["low"]), c=float(v["close"])))
    return out

def closed_only(candles, minutes, now):
    return [c for c in candles if c["t"] + timedelta(minutes=minutes) <= now]


# ------------------------------------------------------------------ indicadores
def calc_atr(cs, n=14):
    trs = []
    for i in range(len(cs) - n, len(cs)):
        pc = cs[i - 1]["c"]
        trs.append(max(cs[i]["h"] - cs[i]["l"], abs(cs[i]["h"] - pc), abs(cs[i]["l"] - pc)))
    return sum(trs) / n

def calc_ema(vals, n):
    k = 2.0 / (n + 1)
    e = vals[0]
    for v in vals[1:]:
        e = v * k + e * (1 - k)
    return e

def m15_trend(r15, cfg, ema):
    n = len(r15); L = cfg["piv_len"]
    ph, pl = [], []
    i = L + 1
    while i < n - L - 1 and (len(ph) < 2 or len(pl) < 2):
        isH = all(r15[i]["h"] > r15[i - m]["h"] and r15[i]["h"] > r15[i + m]["h"] for m in range(1, L + 1))
        isL = all(r15[i]["l"] < r15[i - m]["l"] and r15[i]["l"] < r15[i + m]["l"] for m in range(1, L + 1))
        if isH and len(ph) < 2: ph.append(r15[i]["h"])
        if isL and len(pl) < 2: pl.append(r15[i]["l"])
        i += 1
    if len(ph) < 2 or len(pl) < 2:
        return 0
    t = 0
    if ph[0] > ph[1] and pl[0] > pl[1]: t = 1
    elif ph[0] < ph[1] and pl[0] < pl[1]: t = -1
    if t == 0: return 0
    if cfg["use_ema"]:
        c = r15[1]["c"]
        if t == 1 and c < ema: return 0
        if t == -1 and c > ema: return 0
    return t

def prev_day_levels(m15):
    today = m15[-1]["t"].date()
    days = {}
    for c in m15:
        d = c["t"].date()
        if d < today:
            days.setdefault(d, []).append(c)
    ok = [d for d, v in days.items() if len(v) >= 20]
    if not ok:
        return None, None
    d = max(ok)
    return max(c["h"] for c in days[d]), min(c["l"] for c in days[d])


# ------------------------------------------------------------------ deteccion
def transform(r5, d):
    if d == 1:
        return [[c["o"] for c in r5], [c["h"] for c in r5], [c["l"] for c in r5], [c["c"] for c in r5]]
    return [[-c["o"] for c in r5], [-c["l"] for c in r5], [-c["h"] for c in r5], [-c["c"] for c in r5]]

def pattern_ok(O, H, L, C, atr, cfg):
    o1, c1, h1, l1 = O[1], C[1], H[1], L[1]
    o2, c2 = O[2], C[2]
    body = abs(c1 - o1); rng = h1 - l1
    if rng <= 0: return None
    lowW = min(o1, c1) - l1
    upW = h1 - max(o1, c1)
    if c1 > o1 and c2 < o2 and c1 >= o2 and o1 <= c2 and body >= cfg["cuerpo_min_atr"] * atr:
        return "Envolvente"
    if rng >= cfg["martillo_rango"] * atr and lowW >= 1.5 * body and lowW >= 1.5 * upW and (c1 - l1) >= cfg["martillo_cierre"] * rng:
        return "Martillo"
    if c1 > o1 and rng >= cfg["martillo_rango"] * atr and lowW >= 0.5 * rng:
        return "Rechazo con mecha"
    return None

def detect(r5, d, atr, pd_hi, pd_lo, state, cfg):
    N = len(r5)
    if atr <= 0 or N < cfg["busqueda"] + cfg["vent_barrido"] + 40: return None
    O, H, L, C = transform(r5, d)
    pname = pattern_ok(O, H, L, C, atr, cfg)
    if not pname: return None
    if d == 1:
        pdl = pd_lo if pd_lo is not None else None
    else:
        pdl = -pd_hi if pd_hi is not None else None
    rh = max(H[i] for i in range(1, min(101, N)))
    rl = min(L[i] for i in range(1, min(101, N)))
    mid = (rh + rl) / 2.0
    last_ob = state.get("last_ob_buy" if d == 1 else "last_ob_sell")
    maxK = min(cfg["busqueda"], N - cfg["vent_barrido"] - 30)
    for k in range(2, maxK + 1):
        c3, c2, c1 = k, k + 1, k + 2
        gap = L[c3] - H[c1]
        if gap < cfg["fvg_min_atr"] * atr: continue
        if (C[c2] - O[c2]) < cfg["imp_body_atr"] * atr: continue
        ob = -1
        for j in range(c1, c1 + 4):
            if C[j] < O[j]:
                ob = j; break
        if ob < 0: continue
        zl, zh = L[ob], H[ob]
        zH = zh - zl
        if zH > cfg["zona_max"] or zH < cfg["zona_min_atr"] * atr: continue
        ph = max(H[j] for j in range(c1 + 1, c1 + cfg["barras_mss"] + 1))
        if max(C[c2], C[c3]) <= ph: continue
        ob_time = r5[ob]["t"].isoformat()
        if ob_time == last_ob: continue
        if any(C[b] < zl for b in range(k - 1, 0, -1)): continue
        touched = any(L[b] <= zh and H[b] >= zl for b in range(1, min(cfg["espera_velas"], k - 1) + 1))
        if not touched: continue
        if cfg["exigir_descuento"] and (zl + zh) / 2.0 >= mid: continue
        sw = False
        for j in range(c1, c1 + cfg["vent_barrido"] + 1):
            if sw: break
            lows = [L[m] for m in range(j + 1, min(j + 11, N))]
            if not lows: continue
            mn = min(lows)
            if L[j] < mn and C[j] > mn: sw = True
            if pdl is not None and L[j] < pdl and C[j] > pdl: sw = True
        if cfg["exigir_barrido"] and not sw: continue
        if d == 1:
            zlo, zhi = zl, zh; ext = r5[1]["l"]
        else:
            zlo, zhi = -zh, -zl; ext = r5[1]["h"]
        return dict(dir=d, zlo=zlo, zhi=zhi, ob_time=ob_time, pat=pname, gap=gap, sweep=sw, ext=ext)
    return None

def analyze(m5, m15, cfg, state):
    """m5, m15: velas CERRADAS en orden ascendente. Devuelve (senal|None, motivo)."""
    if len(m5) < 250 or len(m15) < 100:
        return None, "pocos datos"
    r5 = [m5[-1]] + m5[::-1]
    r15 = [m15[-1]] + m15[::-1]
    atr = calc_atr(m5)
    ema = calc_ema([c["c"] for c in m15], cfg["ema"])
    tr = m15_trend(r15, cfg, ema)
    if tr == 0:
        return None, "M15 sin tendencia clara"
    pd_hi, pd_lo = prev_day_levels(m15)
    s = detect(r5, tr, atr, pd_hi, pd_lo, state, cfg)
    if not s:
        return None, "sin setup"
    price = m5[-1]["c"]
    buf = max(cfg["sl_colchon_atr"] * atr, cfg["sl_colchon_min"])
    if tr == 1: sl = min(s["zlo"], s["ext"]) - buf
    else:       sl = max(s["zhi"], s["ext"]) + buf
    dist = abs(price - sl)
    if dist > cfg["sl_max"]:
        return None, "SL demasiado grande (%.2f)" % dist
    dist = max(dist, cfg["sl_min"])
    sl = price - dist if tr == 1 else price + dist
    s.update(price=price, sl=sl, dist=dist, atr=atr,
             tp1=price + tr * dist, tp=price + tr * cfg["rr"] * dist, trend=tr)
    return s, "ok"


# ------------------------------------------------------------------ mensajes y horario
def hhmm(dt): return dt.hour * 100 + dt.minute

def in_window(dt, w): return w[0] <= hhmm(dt) < w[1]

def build_msg(s, now, cfg):
    gt = now - timedelta(hours=6)
    lado = "COMPRA" if s["dir"] == 1 else "VENTA"
    ico = "🟢" if s["dir"] == 1 else "🔴"
    return (
        "%s ALBATROZ ORO: posible %s\n"
        "Tendencia M15: %s\n"
        "Confirmacion M5: %s | FVG %.2f | barrido %s\n"
        "Zona OB: %.2f - %.2f\n"
        "Entrada aprox (mercado): %.2f\n"
        "SL: %.2f (%.2f USD)\n"
        "Break even al llegar a %.2f (1R)\n"
        "TP final 3R: %.2f\n"
        "Hora Guatemala: %s\n\n"
        "Es una ALERTA, no una orden. Revisa el grafico, pon SL y TP al entrar. "
        "Material educativo, no es asesoria financiera."
    ) % (ico, lado, "ALCISTA" if s["dir"] == 1 else "BAJISTA", s["pat"], s["gap"],
         "si" if s["sweep"] else "no", s["zlo"], s["zhi"], s["price"], s["sl"], s["dist"],
         s["tp1"], s["tp"], gt.strftime("%H:%M"))


# ------------------------------------------------------------------ principal
def main():
    args = sys.argv[1:]
    state = load_state()
    now = datetime.now(timezone.utc)
    if "--test" in args:
        ok = telegram("✅ Prueba ALBATROZ ORO: Telegram conectado. Hora UTC %s" % now.strftime("%H:%M"))
        print("Telegram:", "OK" if ok else "FALLO")
        return
    force = "--force" in args
    if not force:
        if now.weekday() >= 5:
            print("Fin de semana: mercado cerrado."); return
        if not (in_window(now, CFG["asia"]) or in_window(now, CFG["ny"])):
            print("Fuera de sesion Asia/NY."); return
        if in_window(now, CFG["noticias"]):
            print("Ventana de noticias."); return
    key = os.environ.get("TWELVEDATA_KEY", "")
    try:
        m5 = closed_only(fetch("XAU/USD", "5min", 400, key), 5, now)
        m15 = closed_only(fetch("XAU/USD", "15min", 300, key), 15, now)
    except Exception as e:
        print("Error datos:", e)
        last = state.get("last_error")
        if not last or now - datetime.fromisoformat(last) > timedelta(hours=3):
            telegram("⚠️ ALBATROZ ORO: no pude bajar los datos (%s). Revisa la clave de Twelve Data." % str(e)[:120])
            state["last_error"] = now.isoformat(); save_state(state)
        return
    if not m5 or not m15:
        print("Sin velas."); return
    if now - m5[-1]["t"] > timedelta(minutes=CFG["stale_min"]) and not force:
        print("Datos viejos: mercado cerrado o sin precios."); return
    key_c = m5[-1]["t"].isoformat()
    if state.get("last_candle") == key_c and not force:
        print("Vela ya evaluada."); return
    state["last_candle"] = key_c
    today = now.strftime("%Y-%m-%d")
    if state.get("day") != today:
        state["day"] = today; state["alerts_today"] = 0
    if state["alerts_today"] >= CFG["max_alertas_dia"]:
        print("Maximo de alertas del dia."); save_state(state); return
    sig, why = analyze(m5, m15, CFG, state)
    print("Resultado:", why)
    if sig:
        if telegram(build_msg(sig, now, CFG)):
            state["alerts_today"] += 1
        state["last_ob_buy" if sig["dir"] == 1 else "last_ob_sell"] = sig["ob_time"]
    save_state(state)

if __name__ == "__main__":
    main()
