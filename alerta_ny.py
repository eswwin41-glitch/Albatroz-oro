#!/usr/bin/env python3
"""
ALBATROZ ORO - CAJAS (NEW YORK + ASIA) + OB/FVG + SEGUIMIENTO  (alertas a Telegram)
Usa alerta_oro.py (debe estar en la misma carpeta). Solo AVISA, no opera.

Cajas (rango de una hora o dos que despues se rompe):
  NY   = 08:00 a 09:00 hora de New York (07:00 a 08:00 de Guatemala en invierno)
  ASIA = 00:00 a 02:00 UTC (18:00 a 20:00 de Guatemala)
Dos formas en cada caja, siempre con confirmacion en M5 (envolvente, martillo o rechazo con mecha):
  1) RUPTURA + RETESTEO: cierra fuera de la caja, vuelve a tocar el borde y confirma a favor de la ruptura.
  2) BARRIDO + REGRESO: sale de la caja, barre la liquidez del borde, cierra de nuevo adentro y confirma.
Ademas avisa los setups OB + FVG + barrido (sesiones de Asia y New York).
Filtro: la direccion tiene que coincidir con la tendencia M15 (se puede apagar en CFGN).

SEGUIMIENTO: cada alerta queda como operacion abierta. El bot avisa cuando:
  - llega a TP1 (1R): mover el SL a break-even,
  - despues de TP1 el precio regresa a la entrada (cierre en break-even),
  - toca el SL, o llega al TP final.
No manda senales nuevas durante la ventana corta de noticias de las 8:30 NY.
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
    cajas=[
        dict(nombre="NY", tz="America/New_York", ini=800, fin=900, hasta=1200,
             label="08:00-09:00 hora NY"),
        dict(nombre="ASIA", tz="UTC", ini=0, fin=200, hasta=500,
             label="00:00-02:00 UTC = 18:00-20:00 Guatemala"),
    ],
    caja_min_atr=1.0,           # altura minima de la caja (x ATR M5)
    tol_atr=0.25,               # tolerancia al tocar el borde (x ATR)
    caja_espera=4,              # el retesteo debe ser de las ultimas N velas
    caja_barrido_vent=6,        # el barrido debe ser de las ultimas N velas
    sl_max_caja=10.0,           # SL maximo para senales de la caja (USD)
    filtro_tendencia=True,      # exigir que coincida con la tendencia M15
    op_vence_h=24,              # una operacion sin resolver se da por vencida a las 24 h
    max_ops=5,                  # maximo de operaciones abiertas que se siguen
)

def hhmm_ny(dt):
    t = dt.astimezone(NY)
    return t.hour * 100 + t.minute

def in_ny_session(now):
    return CFGN["ny_et"][0] <= hhmm_ny(now) < CFGN["ny_et"][1]

def in_news(now):
    return CFGN["noticias_et"][0] <= hhmm_ny(now) < CFGN["noticias_et"][1]

def _hm(dt, tz):
    t = dt.astimezone(tz)
    return t.hour * 100 + t.minute

def caja_edges(m5, now, caja):
    """Devuelve (alto, bajo, n_post) o None. m5 = velas cerradas ascendentes."""
    tz = ZoneInfo(caja["tz"])
    d0 = now.astimezone(tz).date()
    box = [c for c in m5 if c["t"].astimezone(tz).date() == d0 and caja["ini"] <= _hm(c["t"], tz) < caja["fin"]]
    if len(box) < 10:
        return None
    post = [c for c in m5 if c["t"].astimezone(tz).date() == d0 and caja["fin"] <= _hm(c["t"], tz) < caja["hasta"]]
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
    r15 = [m15[-1]] + m15[::-1]
    tr = A.m15_trend(r15, cfg, A.calc_ema([c["c"] for c in m15], cfg["ema"]))
    r5 = [m5[-1]] + m5[::-1]
    atr = A.calc_atr(m5)
    price = m5[-1]["c"]
    res = []
    for caja in cfg["cajas"]:
        edges = caja_edges(m5, now, caja)
        if not edges:
            continue
        bh, bl, n_post = edges
        if bh - bl < cfg["caja_min_atr"] * atr:
            continue
        day = now.astimezone(ZoneInfo(caja["tz"])).date().isoformat()
        hechas = state.get("caja_hechas", [])
        for d in (1, -1):
            if cfg["filtro_tendencia"] and d != tr:
                continue
            for s in caja_signals(r5, d, atr, bh, bl, n_post, cfg):
                clave = "%s:%s:%s:%d" % (caja["nombre"], day, s["tipo"], d)
                if clave in hechas:
                    continue
                dist = abs(price - s["sl"])
                if dist > cfg["sl_max_caja"]:
                    continue
                dist = max(dist, cfg["sl_min"])
                sl = price - d * dist
                s.update(price=price, sl=sl, dist=dist, tp1=price + d * dist, tp=price + d * cfg["rr"] * dist,
                         bh=bh, bl=bl, trend=tr, caja=caja["nombre"], label=caja["label"], clave=clave)
                res.append(s)
    return res, tr

def msg_caja(s, now):
    gt = now - timedelta(hours=6)
    lado = "COMPRA" if s["dir"] == 1 else "VENTA"
    ico = "🟢" if s["dir"] == 1 else "🔴"
    forma = "ruptura + retesteo" if s["tipo"] == "ruptura" else "barrido + regreso"
    extra = ("Objetivo caja (borde opuesto): %.2f\n" % s["objetivo"]) if s["objetivo"] is not None else ""
    return (
        "%s ALBATROZ ORO | CAJA %s: posible %s (%s)\n"
        "Caja %s - %s: %.2f - %.2f\n"
        "Tendencia M15: %s\n"
        "Confirmacion M5: %s\n"
        "Entrada aprox (mercado): %.2f\n"
        "SL: %.2f (%.2f USD)\n"
        "Break even al llegar a %.2f (1R). Te aviso cuando llegue.\n"
        "%s"
        "TP final 3R: %.2f\n"
        "Hora Guatemala: %s\n\n"
        "Es una ALERTA, no una orden. Revisa el grafico, pon SL y TP al entrar. "
        "Material educativo, no es asesoria financiera."
    ) % (ico, s["caja"], lado, forma, s["caja"], s["label"], s["bl"], s["bh"],
         "ALCISTA" if s["trend"] == 1 else "BAJISTA", s["pat"],
         s["price"], s["sl"], s["dist"], s["tp1"], extra, s["tp"], gt.strftime("%H:%M"))

# ------------------------------------------------------------------ seguimiento de operaciones
def abrir_op(state, s, fuente, now, t_vela):
    ops = state.setdefault("ops", [])
    ops.append(dict(dir=s["dir"], entry=round(s["price"], 2), sl=round(s["sl"], 2), tp1=round(s["tp1"], 2),
                    tp=round(s["tp"], 2), src=fuente, st="open", last=t_vela.isoformat(), t0=now.isoformat()))
    del ops[:-CFGN["max_ops"]]

def _gt(now):
    return (now - timedelta(hours=6)).strftime("%H:%M")

def seguir_ops(state, m5, now):
    """Revisa las velas nuevas contra cada operacion abierta y avisa TP1, break-even, SL y TP."""
    keep = []
    for op in state.get("ops", []):
        d = op["dir"]
        lado = "COMPRA" if d == 1 else "VENTA"
        nombre = "%s %s de %.2f" % (lado, op.get("src", ""), op["entry"])
        last = datetime.fromisoformat(op["last"])
        cerrada = False
        for c in m5:
            if c["t"] <= last:
                continue
            op["last"] = c["t"].isoformat()
            hi, lo = c["h"], c["l"]
            if op["st"] == "open":
                toca_sl = lo <= op["sl"] if d == 1 else hi >= op["sl"]
                toca_tp1 = hi >= op["tp1"] if d == 1 else lo <= op["tp1"]
                toca_tp = hi >= op["tp"] if d == 1 else lo <= op["tp"]
                if toca_sl:
                    A.telegram("❌ ALBATROZ ORO: SL tocado en la %s (%.2f). Perdida de 1R.\nHora Guatemala: %s" % (nombre, op["sl"], _gt(now)))
                    cerrada = True; break
                if toca_tp1 and toca_tp:
                    A.telegram("✅ ALBATROZ ORO: la %s llego a TP1 y al TP final %.2f (3R) en la misma vela.\nHora Guatemala: %s" % (nombre, op["tp"], _gt(now)))
                    cerrada = True; break
                if toca_tp1:
                    op["st"] = "be"
                    A.telegram("🎯 ALBATROZ ORO: TP1 alcanzado (1R) en la %s.\nMueve el SL a break-even: %.2f (tu entrada).\n"
                               "Si el precio regresa ahi, la operacion cierra sin perdida. TP final: %.2f\nHora Guatemala: %s"
                               % (nombre, op["entry"], op["tp"], _gt(now)))
            else:
                toca_be = lo <= op["entry"] if d == 1 else hi >= op["entry"]
                toca_tp = hi >= op["tp"] if d == 1 else lo <= op["tp"]
                if toca_be:
                    A.telegram("🟡 ALBATROZ ORO: el precio regreso al break-even (%.2f) en la %s.\n"
                               "Si moviste el SL, la operacion cerro en 0R (sin perdida). Si no, cierrala a mano.\nHora Guatemala: %s"
                               % (op["entry"], nombre, _gt(now)))
                    cerrada = True; break
                if toca_tp:
                    A.telegram("✅ ALBATROZ ORO: TP final alcanzado (%.2f, 3R) en la %s.\nHora Guatemala: %s" % (op["tp"], nombre, _gt(now)))
                    cerrada = True; break
        if not cerrada and now - datetime.fromisoformat(op["t0"]) > timedelta(hours=CFGN["op_vence_h"]):
            A.telegram("⏱ ALBATROZ ORO: la %s lleva mas de %d h sin resolverse; dejo de seguirla." % (nombre, CFGN["op_vence_h"]))
            cerrada = True
        if not cerrada:
            keep.append(op)
    state["ops"] = keep

# ------------------------------------------------------------------ principal
def main():
    args = sys.argv[1:]
    state = A.load_state()
    now = datetime.now(timezone.utc)
    if "--test" in args:
        ok = A.telegram("✅ Prueba ALBATROZ ORO (cajas NY y Asia): Telegram conectado. Hora UTC %s" % now.strftime("%H:%M"))
        print("Telegram:", "OK" if ok else "FALLO")
        return
    force = "--force" in args
    en_sesion = A.in_window(now, CFGN["asia"]) or in_ny_session(now)
    noticias = in_news(now)
    if not force:
        if now.weekday() >= 5:
            print("Fin de semana: mercado cerrado."); return
        if not en_sesion and not state.get("ops"):
            print("Fuera de sesion Asia/NY y sin operaciones abiertas."); return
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
    # seguimiento de operaciones abiertas (TP1, break-even, SL, TP)
    n_ops = len(state.get("ops", []))
    seguir_ops(state, m5, now)
    if n_ops:
        print("Operaciones seguidas: %d abiertas antes, %d ahora." % (n_ops, len(state.get("ops", []))))
    if not force and (not en_sesion or noticias):
        print("Sin senales nuevas (%s)." % ("ventana de noticias 8:20-8:40 NY" if noticias else "fuera de sesion"))
        A.save_state(state); return
    key_c = m5[-1]["t"].isoformat()
    if state.get("last_candle") == key_c and not force:
        print("Vela ya evaluada."); A.save_state(state); return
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
            abrir_op(state, sig, "OB/FVG", now, m5[-1]["t"])
        state["last_ob_buy" if sig["dir"] == 1 else "last_ob_sell"] = sig["ob_time"]
    # 2) cajas (New York y Asia)
    sigs, tr = analyze_caja(m5, m15, CFGN, state, now)
    print("Cajas:", len(sigs), "senal(es), tendencia M15 =", tr)
    for s in sigs:
        if state["alerts_today"] >= CFGN["max_alertas_dia"]:
            break
        if A.telegram(msg_caja(s, now)):
            state["alerts_today"] += 1
            abrir_op(state, s, "CAJA " + s["caja"], now, m5[-1]["t"])
        state.setdefault("caja_hechas", []).append(s["clave"])
        del state["caja_hechas"][:-30]
    A.save_state(state)

if __name__ == "__main__":
    main()
