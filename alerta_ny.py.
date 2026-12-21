#!/usr/bin/env python3
"""
ALBATROZ ORO - CAJA DE NEW YORK + OB/FVG  (alertas a Telegram)
Usa alerta_oro.py (debe estar en la misma carpeta). Solo AVISA, no opera.

Caja de New York = maximo y minimo de 08:00 a 09:00 hora de New York
(07:00 a 08:00 de Guatemala en invierno; se ajusta solo con el horario de verano de EE. UU.).

Dos formas, siempre con confirmacion en M5 (envolvente, martillo o rechazo con mecha):
  1) RUPTURA + RETESTEO: cierra fuera de la caja, vuelve a tocar el borde y confirma a favor de la ruptura.
  2) BARRIDO + REGRESO: sale de la caja, barre la liquidez del borde, cierra de nuevo adentro y confirma.
Ademas sigue avisando los setups OB + FVG + barrido del metodo original.
Filtro: la direccion tiene que coincidir con la tendencia M15 (se puede apagar en CFGN).
"""
import sys
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import alerta_oro as A

NY = ZoneInfo("America/New_York")
CFGN = dict(A.CFG)
CFGN.update(
    ny_et=(800, 1600),          # sesion New York (hora de NY)
    noticias_et=(820, 840),     # bloqueo corto: datos de las 8:30 NY
    caja_ini=800, caja_fin=900, # la caja (hora de NY)
    caja_hasta=1200,            # hasta que hora de NY se buscan senales de la caja
    caja_min_atr=1.0,           # altura minima de la caja (x ATR M5)
    tol_atr=0.25,               # tolerancia al tocar el borde (x ATR)
    caja_espera=4,              # el retesteo debe ser de las ultimas N velas
    caja_barrido_vent=6,        # el barrido debe ser de las ultimas N velas
    sl_max_caja=10.0,           # SL maximo para senales de la caja (USD)
    filtro_tendencia=True,      # exigir que coincida con la tendencia M15
)

def hhmm_ny(dt):
    t = dt.astimezone(NY)
    return t.hour * 100 + t.minute

def in_ny_session(now):
    return CFGN["ny_et"][0] <= hhmm_ny(now) < CFGN["ny_et"][1]

def in_news(now):
    return CFGN["noticias_et"][0] <= hhmm_ny(now) < CFGN["noticias_et"][1]

def caja_edges(m5, now):
    """Devuelve (alto, bajo, n_post) o None. m5 = velas cerradas ascendentes."""
    d0 = now.astimezone(NY).date()
    box = [c for c in m5 if c["t"].astimezone(NY).date() == d0 and CFGN["caja_ini"] <= hhmm_ny(c["t"]) < CFGN["caja_fin"]]
    if len(box) < 10:
        return None
    post = [c for c in m5 if c["t"].astimezone(NY).date() == d0 and CFGN["caja_fin"] <= hhmm_ny(c["t"]) < CFGN["caja_hasta"]]
    if len(post) < 2 or post[-1] is not m5[-1]:
        return None
    return max(c["h"] for c in box), min(c["l"] for c in box), len(post)

def caja_signals(r5, d, atr, bh, bl, n_post, cfg):
    O, H, L, C = A.transform(r5, d)
    Eh, El = (bh, bl) if d == 1 else (-bl, -bh)      # bordes en el espacio "de compra"
    tol = cfg["tol_atr"] * atr
    pat = A.pattern_ok(O, H, L, C, atr, cfg)
    if not pat:
        return []
    buf = max(cfg["sl_colchon_atr"] * atr, cfg["sl_colchon_min"])
    out = []
    # 1) ruptura + retesteo
    bi = max((i for i in range(1, n_post + 1) if C[i] > Eh), default=0)
    if bi >= 2 and C[1] > Eh:
        sostiene = all(C[i] >= Eh - 0.5 * atr for i in range(1, bi + 1))
        retest = any(L[i] <= Eh + tol for i in range(1, min(bi - 1, cfg["caja_espera"]) + 1))
        if sostiene and retest:
            ext = min(L[i] for i in range(1, bi))
            out.append(dict(tipo="ruptura", sl_t=min(ext, Eh) - buf, objetivo=None))
    # 2) barrido del borde + regreso
    for si in range(1, min(n_post, cfg["caja_barrido_vent"]) + 1):
        if L[si] < El - 0.05 * atr:
            volvio = any(C[j] > El for j in range(si, max(si - 2, 1) - 1, -1))
            dentro = El < C[1] < Eh
            sin_fuga = all(C[j] > El - 0.3 * atr for j in range(1, si))
            if volvio and dentro and sin_fuga:
                ext = min(L[j] for j in range(1, si + 1))
                out.append(dict(tipo="barrido", sl_t=ext - buf, objetivo=Eh))
            break
    for s in out:
        s["dir"] = d; s["pat"] = pat
        s["sl"] = s.pop("sl_t") * d                      # de vuelta a precio real
        s["objetivo"] = None if s["objetivo"] is None else s["objetivo"] * d
    return out

def analyze_caja(m5, m15, cfg, state, now):
    """Devuelve (lista de senales, tendencia M15)."""
    if len(m5) < 250 or len(m15) < 100:
        return [], 0
    edges = caja_edges(m5, now)
    r15 = [m15[-1]] + m15[::-1]
    tr = A.m15_trend(r15, cfg, A.calc_ema([c["c"] for c in m15], cfg["ema"]))
    if not edges:
        return [], tr
    bh, bl, n_post = edges
    r5 = [m5[-1]] + m5[::-1]
    atr = A.calc_atr(m5)
    if bh - bl < cfg["caja_min_atr"] * atr:
        return [], tr
    price = m5[-1]["c"]
    day = now.astimezone(NY).date().isoformat()
    hechas = state.get("caja_hechas", []) if state.get("caja_dia") == day else []
    res = []
    for d in (1, -1):
        if cfg["filtro_tendencia"] and d != tr:
            continue
        for s in caja_signals(r5, d, atr, bh, bl, n_post, cfg):
            if "%s:%d" % (s["tipo"], d) in hechas:
                continue
            dist = abs(price - s["sl"])
            if dist > cfg["sl_max_caja"]:
                continue
            dist = max(dist, cfg["sl_min"])
            sl = price - d * dist
            s.update(price=price, sl=sl, dist=dist, tp1=price + d * dist, tp=price + d * cfg["rr"] * dist,
                     bh=bh, bl=bl, trend=tr)
            res.append(s)
    return res, tr

def msg_caja(s, now):
    gt = now - timedelta(hours=6)
    lado = "COMPRA" if s["dir"] == 1 else "VENTA"
    ico = "🟢" if s["dir"] == 1 else "🔴"
    forma = "ruptura + retesteo" if s["tipo"] == "ruptura" else "barrido + regreso"
    extra = ("Objetivo caja (borde opuesto): %.2f\n" % s["objetivo"]) if s["objetivo"] is not None else ""
    return (
        "%s ALBATROZ ORO | CAJA NY: posible %s (%s)\n"
        "Caja NY (08:00-09:00 hora NY): %.2f - %.2f\n"
        "Tendencia M15: %s\n"
        "Confirmacion M5: %s\n"
        "Entrada aprox (mercado): %.2f\n"
        "SL: %.2f (%.2f USD)\n"
        "Break even al llegar a %.2f (1R)\n"
        "%s"
        "TP final 3R: %.2f\n"
        "Hora Guatemala: %s\n\n"
        "Es una ALERTA, no una orden. Revisa el grafico, pon SL y TP al entrar. "
        "Material educativo, no es asesoria financiera."
    ) % (ico, lado, forma, s["bl"], s["bh"], "ALCISTA" if s["trend"] == 1 else "BAJISTA", s["pat"],
         s["price"], s["sl"], s["dist"], s["tp1"], extra, s["tp"], gt.strftime("%H:%M"))

def main():
    args = sys.argv[1:]
    state = A.load_state()
    now = datetime.now(timezone.utc)
    if "--test" in args:
        ok = A.telegram("✅ Prueba ALBATROZ ORO (caja NY): Telegram conectado. Hora UTC %s" % now.strftime("%H:%M"))
        print("Telegram:", "OK" if ok else "FALLO")
        return
    force = "--force" in args
    if not force:
        if now.weekday() >= 5:
            print("Fin de semana: mercado cerrado."); return
        if not (A.in_window(now, CFGN["asia"]) or in_ny_session(now)):
            print("Fuera de sesion Asia/NY."); return
        if in_news(now):
            print("Ventana corta de noticias (8:20-8:40 NY)."); return
    key = A.os.environ.get("TWELVEDATA_KEY", "")
    try:
        m5 = A.closed_only(A.fetch("XAU/USD", "5min", 400, key), 5, now)
        m15 = A.closed_only(A.fetch("XAU/USD", "15min", 300, key), 15, now)
    except Exception as e:
        print("Error datos:", e)
        last = state.get("last_error")
        if not last or now - datetime.fromisoformat(last) > timedelta(hours=3):
            A.telegram("⚠️ ALBATROZ ORO: no pude bajar los datos (%s). Revisa la clave de Twelve Data." % str(e)[:120])
            state["last_error"] = now.isoformat(); A.save_state(state)
        return
    if not m5 or not m15:
        print("Sin velas."); return
    if now - m5[-1]["t"] > timedelta(minutes=CFGN["stale_min"]) and not force:
        print("Datos viejos: mercado cerrado o sin precios."); return
    key_c = m5[-1]["t"].isoformat()
    if state.get("last_candle") == key_c and not force:
        print("Vela ya evaluada."); return
    state["last_candle"] = key_c
    today = now.strftime("%Y-%m-%d")
    if state.get("day") != today:
        state["day"] = today; state["alerts_today"] = 0
    if state["alerts_today"] >= CFGN["max_alertas_dia"]:
        print("Maximo de alertas del dia."); A.save_state(state); return
    # 1) metodo OB + FVG + barrido
    sig, why = A.analyze(m5, m15, CFGN, state)
    print("OB/FVG:", why)
    if sig and state["alerts_today"] < CFGN["max_alertas_dia"]:
        if A.telegram(A.build_msg(sig, now, CFGN)):
            state["alerts_today"] += 1
        state["last_ob_buy" if sig["dir"] == 1 else "last_ob_sell"] = sig["ob_time"]
    # 2) caja de New York
    sigs, tr = analyze_caja(m5, m15, CFGN, state, now)
    print("Caja NY:", len(sigs), "senal(es), tendencia M15 =", tr)
    day_ny = now.astimezone(NY).date().isoformat()
    if state.get("caja_dia") != day_ny:
        state["caja_dia"] = day_ny; state["caja_hechas"] = []
    for s in sigs:
        if state["alerts_today"] >= CFGN["max_alertas_dia"]:
            break
        if A.telegram(msg_caja(s, now)):
            state["alerts_today"] += 1
        state["caja_hechas"].append("%s:%d" % (s["tipo"], s["dir"]))
    A.save_state(state)

if __name__ == "__main__":
    main()
