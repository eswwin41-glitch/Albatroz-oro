#!/usr/bin/env python3
"""
ALBATROZ ORO - CAJAS (NEW YORK + ASIA) + OB/FVG + SEGUIMIENTO  (alertas a Telegram)
Usa alerta_oro.py (debe estar en la misma carpeta). Solo AVISA, no opera.

Cajas (rango de una hora o dos que despues se rompe):
  NY   = 07:00 a 08:00 hora de Guatemala (13:00-14:00 UTC, fija todo el ano, igual que el indicador)
  ASIA = 00:00 a 02:00 UTC (18:00 a 20:00 de Guatemala)
Dos formas en cada caja, siempre con confirmacion en M5 (envolvente, martillo o rechazo con mecha):
  1) RUPTURA + RETESTEO: cierra fuera de la caja, vuelve a tocar el borde y confirma a favor de la ruptura.
  2) BARRIDO + REGRESO: sale de la caja, barre la liquidez del borde, cierra de nuevo adentro y confirma.
Ademas avisa los setups OB + FVG + barrido (sesiones de Asia y New York).
MOTOR DEL INDICADOR (ALBATROZ v8.0, mismos valores de fabrica): OB M15 y M5 (giros sensibles), zona premium/descuento,
  patrones de vela, SL en borde del OB, TP1 1.5R con cierre parcial 50% + break-even, TP final 3R, freno tras SL,
  2a entrada si la 1a ya esta en BE, contra-tendencia en zona fuerte, noticias 12:25-14:00 UTC. Se repite vela por vela
  con las ultimas 5000 velas M5 y M15 (los OB viejos siguen vigentes), asi sabe si ya hay una operacion abierta igual que el indicador.
Tendencia mayor = H1 + H4 (se recalcula cada hora). Las cajas y las senales 1D la usan como filtro.
Senales "1D" iguales a las del indicador ALBATROZ v8 (M5):
  - RECHAZO EN EL 50% del dia anterior (venia del otro lado, toca el 50% y confirma con una vela)
  - BARRIDO del maximo/minimo de ayer + regreso hacia el 50%
  Con filtro de tendencia mayor H1 + H4 (aproximada con pivotes), TP1 = 1.5R y TP final = 3R.
Filtro: la direccion tiene que coincidir con la tendencia M15 (se puede apagar en CFGN).

SEGUIMIENTO: cada alerta queda como operacion abierta. El bot avisa cuando:
  - llega a TP1 (1R): mover el SL a break-even,
  - despues de TP1 el precio regresa a la entrada (cierre en break-even),
  - toca el SL, o llega al TP final.
No manda senales nuevas durante la ventana corta de noticias de las 8:30 NY.
"""
import sys
import time as _time
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import alerta_oro as A

NY = ZoneInfo("America/New_York")
CFGN = dict(A.CFG)
CFGN.update(
    ny_et=(800, 1600),          # sesion New York (hora de NY)
    noticias_et=(820, 840),     # bloqueo corto: datos de las 8:30 NY
    cajas=[
        dict(nombre="NY", tz="America/Guatemala", ini=700, fin=800, hasta=1100,
             label="07:00-08:00 hora Guatemala"),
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
    max_alertas_dia=12,
    espera_dato_s=60,           # segundos despues del cierre de la vela antes de pedir los datos (Twelve Data la corrige un poco)
    ajuste_precio=0.0,          # USD que se suman a los precios de Twelve Data para igualarlos a tu grafico (ej. 1.2)
)
# Senales 1D (mismos valores de fabrica del ALBATROZ v8.0)
D1 = dict(
    activo=True, tendencia=True,        # tendencia mayor H1 + H4 a favor
    ny=(1300, 2100), asia=(0, 800),     # horarios UTC donde se permiten
    noticias=(1225, 1400),              # ventana de noticias (UTC) sin senales
    zona_pct=25.0, tol_atr=0.25, ventana_toque=3, venia_de=36,
    espera_velas=12, max_dia=4, rango_min=20.0, barrido_vent=6,
    sl_max=10.0, sl_min=3.0, tp1_r=1.5, rr=3.0, h1_piv=5, h4_piv=3,
    cuerpo_min_atr=0.25, martillo_rango=0.20, martillo_cierre=0.60, pinza_tol=0.10, doji_cuerpo=0.10,
)
CFGN["d1"] = D1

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

_CAJA_LOG = [True]

def caja_signals(r5, d, atr, bh, bl, n_post, cfg):
    O, H, L, C = A.transform(r5, d)
    Eh, El = (bh, bl) if d == 1 else (-bl, -bh)      # bordes en el espacio "de compra"
    tol = cfg["tol_atr"] * atr
    pat = patron_full(O, H, L, C, atr, D1, d)
    if not pat:
        if _CAJA_LOG[0]:
            print("  Caja %s: sin patron de vela en la ultima vela cerrada" % ("compra" if d == 1 else "venta"))
        return []
    buf = max(cfg["sl_colchon_atr"] * atr, cfg["sl_colchon_min"])
    out = []
    # 1) ruptura + retesteo
    bi = max((i for i in range(1, n_post + 1) if C[i] > Eh), default=0)
    if bi >= 2 and C[1] > Eh:
        sostiene = all(C[i] >= Eh - 0.5 * atr for i in range(1, bi + 1))
        retest = any(L[i] <= Eh + tol for i in range(1, min(bi - 1, cfg["caja_espera"]) + 1))
        if _CAJA_LOG[0]:
            print("  Caja %s ruptura: sostiene=%s retesteo=%s" % ("compra" if d == 1 else "venta", sostiene, retest))
        if sostiene and retest:
            ext = min(L[i] for i in range(1, bi))
            out.append(dict(tipo="ruptura", sl_t=min(ext, Eh) - buf, objetivo=None))
    # 2) barrido del borde + regreso
    for si in range(1, min(n_post, cfg["caja_barrido_vent"]) + 1):
        if L[si] < El - 0.05 * atr:
            volvio = any(C[j] > El for j in range(si, max(si - 2, 1) - 1, -1))
            dentro = El < C[1] < Eh
            sin_fuga = all(C[j] > El - 0.3 * atr for j in range(1, si))
            if _CAJA_LOG[0]:
                print("  Caja %s barrido (hace %d velas): volvio=%s dentro=%s sin_fuga=%s" % ("compra" if d == 1 else "venta", si, volvio, dentro, sin_fuga))
            if volvio and dentro and sin_fuga:
                ext = min(L[j] for j in range(1, si + 1))
                out.append(dict(tipo="barrido", sl_t=ext - buf, objetivo=Eh))
            break
    for s in out:
        s["dir"] = d; s["pat"] = pat
        s["sl"] = s.pop("sl_t") * d                      # de vuelta a precio real
        s["objetivo"] = None if s["objetivo"] is None else s["objetivo"] * d
    return out

def analyze_caja(m5, m15, cfg, state, now, tr_override=None):
    """Devuelve (lista de senales, tendencia M15). Revisa las 2 ultimas velas cerradas (como el motor de OB)."""
    if len(m5) < 250 or len(m15) < 100:
        return [], 0
    r15 = [m15[-1]] + m15[::-1]
    tr = A.m15_trend(r15, cfg, A.calc_ema([c["c"] for c in m15], cfg["ema"]))
    if tr_override is not None:
        tr = tr_override
    res = []
    vistas = set()
    atr_all = atr_rma(m5, 14)          # ATR(14) con media RMA, igual que ta.atr del indicador
    for shift in (0, 1):
        m5s = m5[:len(m5) - shift] if shift else m5
        _CAJA_LOG[0] = (shift == 0)
        r5 = [m5s[-1]] + m5s[::-1]
        atr = atr_all[len(m5s) - 1]
        price = m5s[-1]["c"]
        for caja in cfg["cajas"]:
            edges = caja_edges(m5s, now, caja)
            if not edges:
                continue
            bh, bl, n_post = edges
            if shift == 0:
                print("Caja %s: alto %.2f bajo %.2f (alto %.2f, ATR M5 %.2f) | velas despues de cerrar: %d | tendencia M15 %s" % (caja["nombre"], bh, bl, bh - bl, atr, n_post, tr))
            if bh - bl < cfg["caja_min_atr"] * atr:
                if shift == 0:
                    print("  Caja muy chica, se ignora")
                continue
            day = now.astimezone(ZoneInfo(caja["tz"])).date().isoformat()
            hechas = state.get("caja_hechas", [])
            for d in (1, -1):
                if cfg["filtro_tendencia"] and d != tr:
                    if shift == 0:
                        print("  Caja %s: no coincide con la tendencia M15, se ignora" % ("compra" if d == 1 else "venta"))
                    continue
                for s in caja_signals(r5, d, atr, bh, bl, n_post, cfg):
                    clave = "%s:%s:%s:%d" % (caja["nombre"], day, s["tipo"], d)
                    if clave in hechas or clave in vistas:
                        continue
                    dist = abs(price - s["sl"])
                    if dist > cfg["sl_max_caja"]:
                        continue
                    dist = max(dist, cfg["sl_min"])
                    sl = price - d * dist
                    tp1 = price + d * cfg["d1"]["tp1_r"] * dist
                    if shift == 1:
                        u = m5[-1]      # la vela cerrada mas reciente: la senal no debe estar vencida
                        if (d == 1 and (u["l"] <= sl or u["h"] >= tp1)) or (d == -1 and (u["h"] >= sl or u["l"] <= tp1)):
                            print("  Caja: senal de la vela anterior ya vencida (SL o TP1 tocado), no se avisa")
                            vistas.add(clave)
                            continue
                        print("  Caja: senal detectada en la vela anterior (%s)" % clave)
                    vistas.add(clave)
                    s.update(price=price, sl=sl, dist=dist, r1=cfg["d1"]["tp1_r"], tp1=tp1,
                             tp=price + d * cfg["rr"] * dist,
                             bh=bh, bl=bl, trend=tr, caja=caja["nombre"], label=caja["label"], clave=clave)
                    res.append(s)
    _CAJA_LOG[0] = True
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
        "Tendencia mayor H1+H4: %s\n"
        "Confirmacion M5: %s\n"
        "Entrada aprox (mercado): %.2f\n"
        "SL: %.2f (%.2f USD)\n"
        "Break even al llegar a %.2f (%.1fR). Te aviso cuando llegue.\n"
        "%s"
        "TP final 3R: %.2f\n"
        "Hora Guatemala: %s\n\n"
        "Es una ALERTA, no una orden. Revisa el grafico, pon SL y TP al entrar. "
        "Material educativo, no es asesoria financiera."
    ) % (ico, s["caja"], lado, forma, s["caja"], s["label"], s["bl"], s["bh"],
         "ALCISTA" if s["trend"] == 1 else "BAJISTA", s["pat"],
         s["price"], s["sl"], s["dist"], s["tp1"], s["r1"], extra, s["tp"], gt.strftime("%H:%M"))

# ------------------------------------------------------------------ SENALES 1D (rechazo 50% y barrido de ayer)
def _patron_base(O, H, L, C, atr, c):
    """Patrones del ALBATROZ en 'espacio de compra' (indice 1 = ultima vela cerrada). Devuelve nombre o None."""
    mb = c["cuerpo_min_atr"] * atr
    body = abs(C[1] - O[1]); cr = H[1] - L[1]
    if cr <= 0:
        return None
    lowW = min(O[1], C[1]) - L[1]
    pos = (C[1] - L[1]) / cr
    bd1 = abs(C[2] - O[2]); bd2 = abs(C[3] - O[3])
    bigUp = C[1] > O[1] and body >= mb
    insd = H[2] < H[3] and L[2] > L[3] and (H[3] - L[3]) >= 0.5 * atr
    if C[1] > O[1] and C[2] < O[2] and C[1] >= O[2] and O[1] <= C[2] and body >= mb:
        return "Envolvente"
    if cr >= c["martillo_rango"] * atr and pos >= c["martillo_cierre"] and lowW >= 2 * body:
        return "Martillo / pin bar"
    if C[3] < O[3] and bd2 >= mb and bd1 <= 0.5 * bd2 and bigUp and C[1] > (O[3] + C[3]) / 2:
        return "Estrella de la manana"
    if insd and L[1] < L[3] and C[1] > L[3] and C[1] > O[1]:
        return "Ruptura falsa de barra interior"
    if insd and C[1] > H[3] and C[1] > O[1]:
        return "Barra interior"
    if bigUp and C[2] < O[2] and abs(L[1] - L[2]) <= c["pinza_tol"] * atr:
        return "Pinza"
    cr1 = H[2] - L[2]
    lw1 = min(O[2], C[2]) - L[2]; uw1 = H[2] - max(O[2], C[2])
    if cr1 >= c["martillo_rango"] * atr and bd1 <= c["doji_cuerpo"] * cr1 and lw1 >= 0.6 * cr1 and uw1 <= 0.1 * cr1 \
            and bigUp and C[1] > H[2]:
        return "Doji libelula"
    if C[1] > O[1] and C[2] < O[2] and bd1 >= mb and O[1] >= C[2] and C[1] <= O[2] and body <= 0.6 * bd1:
        return "Harami"
    if C[1] > O[1] and body >= mb and pos >= c["martillo_cierre"] and lowW >= 0.35 * cr:
        return "Rechazo con mecha"
    return None

_NOMBRE_VENTA = {
    "Envolvente": "Envolvente bajista",
    "Martillo / pin bar": "Estrella fugaz / pin bar",
    "Estrella de la manana": "Estrella de la tarde",
    "Ruptura falsa de barra interior": "Ruptura falsa de barra interior",
    "Barra interior": "Barra interior (ruptura bajista)",
    "Pinza": "Pinza (techo)",
    "Doji libelula": "Doji lapida",
    "Harami": "Harami bajista",
    "Rechazo con mecha": "Rechazo con mecha arriba",
}

def patron_full(O, H, L, C, atr, c, d=1):
    """Igual que _patron_base, pero con el nombre en el sentido real: en ventas el espacio esta en espejo."""
    p = _patron_base(O, H, L, C, atr, c)
    if p and d == -1:
        return _NOMBRE_VENTA.get(p, p)
    return p

def _local(t):
    """Hora de NY menos 17h: el 'dia' de los futuros/oro empieza a las 17:00 NY."""
    return t.astimezone(NY).replace(tzinfo=None) - timedelta(hours=17)

def dia_previo(m15):
    kt = _local(m15[-1]["t"]).date()
    dias = {}
    for c in m15:
        k = _local(c["t"]).date()
        if k < kt:
            dias.setdefault(k, []).append(c)
    ok = [k for k, v in dias.items() if len(v) >= 40]
    if not ok:
        return None
    v = dias[max(ok)]
    return max(c["h"] for c in v), min(c["l"] for c in v), kt

def _gap_ok(st, clave, t, velas):
    u = st.get(clave)
    return u is None or (t - datetime.fromisoformat(u)).total_seconds() >= velas * 300

def analyze_d1(m5, m15, cfg, state, now, maj_info):
    """Replica las senales 1D del ALBATROZ v8. Revisa la ultima vela cerrada y la anterior (por si el aviso se atraso)."""
    c = cfg["d1"]
    if not c["activo"] or len(m5) < 150 or len(m15) < 300:
        return [], None
    niv = dia_previo(m15)
    if not niv:
        return [], None
    dyH, dyL, kt = niv
    rng = dyH - dyL; mid = (dyH + dyL) / 2.0; Z = rng * c["zona_pct"] / 100.0
    info = dict(dyH=dyH, dyL=dyL, mid=mid)
    if rng < c["rango_min"]:
        return [], info
    st = state.setdefault("d1", {})
    if st.get("day") != kt.isoformat():
        st.clear(); st["day"] = kt.isoformat(); st["n"] = 0
    maj, h1, h4 = maj_info["maj"], maj_info["h1"], maj_info["h4"]
    info.update(maj=maj, h1=h1, h4=h4)
    vistas = st.setdefault("vistas", [])
    out = []
    atr_all = atr_rma(m5, 14)          # ATR(14) con media RMA, igual que ta.atr del indicador
    for k in (2, 1):
        base = m5[:len(m5) - (k - 1)]
        if len(base) < 120:
            continue
        t = base[-1]["t"]
        hm = t.hour * 100 + t.minute
        if not (A.in_window(t, c["ny"]) or A.in_window(t, c["asia"])):
            continue
        if c["noticias"][0] <= hm < c["noticias"][1]:
            continue
        r5 = [base[-1]] + base[::-1]
        atr = atr_all[len(base) - 1]
        price = base[-1]["c"]
        buf = max(0.3 * atr, 0.5)
        for d in (1, -1):
            if st["n"] >= c["max_dia"]:
                break
            if c["tendencia"] and maj != d:
                continue
            O, H, L, C = A.transform(r5, d)
            pat = patron_full(O, H, L, C, atr, c, d)
            if not pat:
                continue
            m_ = mid * d
            hi_t, lo_t = (dyH, dyL) if d == 1 else (-dyL, -dyH)     # nivel opuesto / propio, en espacio de compra
            cands = []
            # a) rechazo en el 50%
            loW = min(L[1:c["ventana_toque"] + 1]); hiF = max(H[1:c["venia_de"] + 1])
            en_banda = m_ - Z <= C[1] <= m_ + Z
            if en_banda and loW <= m_ + c["tol_atr"] * atr and loW >= m_ - Z and hiF > m_ + 0.25 * atr \
                    and _gap_ok(st, "rz%d" % d, t, c["espera_velas"]):
                cands.append(("rechazo 50%", "rz%d" % d, loW - buf, mid))
            # b) barrido del max/min de ayer y regreso
            kb = next((i for i in range(0, c["barrido_vent"]) if L[1 + i] < lo_t - 0.05 * atr), None)
            if kb is not None and C[1] > lo_t and C[1] < m_ and _gap_ok(st, "sw%d" % d, t, c["espera_velas"]):
                fuga = any(C[1 + o] <= lo_t - 0.3 * atr for o in range(0, kb + 1))
                if not fuga:
                    ext = min(L[1 + o] for o in range(0, kb + 1))
                    cands.append(("barrido de ayer", "sw%d" % d, ext - buf, mid))
            for forma, clave, raw_t, obj in cands:
                kk = "%s:%s:%d" % (t.isoformat(), forma, d)
                if kk in vistas or st["n"] >= c["max_dia"]:
                    continue
                raw = raw_t * d                                       # vuelve a precio real
                dist = abs(price - raw)
                if dist > c["sl_max"]:
                    continue
                dist = max(dist, c["sl_min"])
                sl = price - d * dist
                tp1 = price + d * c["tp1_r"] * dist
                tp = price + d * c["rr"] * dist
                # si las velas posteriores ya tocaron SL o TP1, la senal quedo vieja
                tarde = [x for x in m5 if x["t"] > t]
                if any((x["l"] <= sl or x["h"] >= tp1) if d == 1 else (x["h"] >= sl or x["l"] <= tp1) for x in tarde):
                    vistas.append(kk); continue
                vistas.append(kk); del vistas[:-30]
                st[clave] = t.isoformat(); st["n"] += 1
                out.append(dict(dir=d, tipo="1D", forma=forma, pat=pat, price=price, sl=sl, dist=dist, tp1=tp1, tp=tp,
                                r1=c["tp1_r"], obj=obj, trend=maj, t=t, now_price=m5[-1]["c"],
                                dyH=dyH, dyL=dyL, mid=mid))
    return out, info

def msg_d1(s, now):
    gt = now - timedelta(hours=6)
    lado = "COMPRA" if s["dir"] == 1 else "VENTA"
    ico = "🟢" if s["dir"] == 1 else "🔴"
    tz = (s["t"] - timedelta(hours=6)).strftime("%H:%M")
    atraso = abs(s["now_price"] - s["price"])
    extra = ("Precio actual: %.2f (la vela de la senal cerro en %.2f)\n" % (s["now_price"], s["price"])) if atraso >= 0.3 else ""
    return (
        "%s ALBATROZ ORO | 1D: posible %s (%s)\n"
        "Ayer: max %.2f / 50%% %.2f / min %.2f\n"
        "Tendencia mayor H1+H4: %s\n"
        "Confirmacion M5: %s (vela de las %s Guatemala)\n"
        "Entrada aprox: %.2f\n%s"
        "SL: %.2f (%.2f USD)\n"
        "TP1 %.1fR: %.2f (mover a break-even; te aviso)\n"
        "Objetivo 50%% de ayer: %.2f\n"
        "TP final 3R: %.2f\n"
        "Hora Guatemala: %s\n\n"
        "Es una ALERTA, no una orden. Revisa el grafico, pon SL y TP al entrar. "
        "Material educativo, no es asesoria financiera."
    ) % (ico, lado, s["forma"], s["dyH"], s["mid"], s["dyL"],
         "ALCISTA" if s["trend"] == 1 else "BAJISTA", s["pat"], tz,
         s["price"], extra, s["sl"], s["dist"], s["r1"], s["tp1"], s["obj"], s["tp"], gt.strftime("%H:%M"))

# ------------------------------------------------------------------ MOTOR ALBATROZ (copia de las reglas del indicador v8.0)
import bisect
ALB = dict(
    sw_len=50, int_len=5, atr_filt=True, max_ob=5,
    use_news=True, news=(1225, 1400),                 # UTC
    req_zone=True, wait_bars=5, trend_f=False,
    use_ct=True, ct_choch=True, ct_bars=12, ct_near=1.0,
    sl_buf=0.3, sl_atr_mul=1.5, min_sl=3.0, max_sl=12.0,
    rr=3.0, be_r=1.5, use_be=True, use_part=True, part_pct=0.5, spread=0.30,
    cd_on=True, cd_bars=24, allow_second=True,
)
CFGN["alb"] = ALB

def atr_rma(cs, n):
    """ta.atr de TradingView (media RMA)."""
    out = [None] * len(cs); prev = None; acc = 0.0
    for i, c in enumerate(cs):
        tr = c["h"] - c["l"] if i == 0 else max(c["h"] - c["l"], abs(c["h"] - cs[i - 1]["c"]), abs(c["l"] - cs[i - 1]["c"]))
        if i < n - 1:
            acc += tr; continue
        if i == n - 1:
            prev = (acc + tr) / n
        else:
            prev = (prev * (n - 1) + tr) / n
        out[i] = prev
    return out

def struct_run(cs, L, atr_filt=True):
    """f_struct del indicador (modo 'giros sensibles' encendido). Devuelve por vela:
    (tendencia, OBcompra_alto, OBcompra_bajo, OBcompra_tiempo, OBventa_alto, OBventa_bajo, OBventa_tiempo, ruptura, choch)."""
    n = len(cs); atr = atr_rma(cs, 200); res = []
    ph = pl = None; phBar = plBar = 0; phUsed = plUsed = True; trend = 0
    bT = bB = sT = sB = None; bTm = sTm = None; leg = 0
    for b in range(n):
        c = cs[b]; brk = 0; choch = False; prev_leg = leg; h_ = l_ = None
        if b - L >= 0:
            w = cs[max(0, b - L + 1):b + 1]
            hiR = max(x["h"] for x in w); loR = min(x["l"] for x in w)
            if cs[b - L]["h"] > hiR: leg = -1
            elif cs[b - L]["l"] < loR: leg = 1
            if leg == -1 and prev_leg != -1: h_ = cs[b - L]["h"]
            if leg == 1 and prev_leg != 1: l_ = cs[b - L]["l"]
        if h_ is not None:
            ph = h_; phBar = b - L; phUsed = False
        if l_ is not None:
            pl = l_; plBar = b - L; plUsed = False
        if not phUsed and c["c"] > ph:
            phUsed = True; brk = 1; choch = (trend == -1); trend = 1
            best = None; idx = None
            for i in range(1, max(1, min(b - phBar, 500)) + 1):
                j = b - i
                if j < 0: break
                x = cs[j]
                ok = (not atr_filt) or atr[b] is None or (x["h"] - x["l"]) < 2 * atr[b]
                if ok and (best is None or x["l"] < best):
                    best = x["l"]; idx = j
            if idx is not None:
                bT = cs[idx]["h"]; bB = cs[idx]["l"]; bTm = cs[idx]["t"]
        if not plUsed and c["c"] < pl:
            plUsed = True; brk = -1; choch = (trend == 1); trend = -1
            best = None; idx = None
            for i in range(1, max(1, min(b - plBar, 500)) + 1):
                j = b - i
                if j < 0: break
                x = cs[j]
                ok = (not atr_filt) or atr[b] is None or (x["h"] - x["l"]) < 2 * atr[b]
                if ok and (best is None or x["h"] > best):
                    best = x["h"]; idx = j
            if idx is not None:
                sT = cs[idx]["h"]; sB = cs[idx]["l"]; sTm = cs[idx]["t"]
        res.append((trend, bT, bB, bTm, sT, sB, sTm, brk, choch))
    return res

def agregar_h4(h1):
    """H1 -> H4 (los dias empiezan 17:00 NY). Quita la ultima si esta incompleta."""
    out = []; cur = None; kc = None
    for c in h1:
        tl = _local(c["t"]); k = (tl.date(), tl.hour // 4)
        if k != kc:
            if cur: out.append(cur)
            cur = dict(t=c["t"], o=c["o"], h=c["h"], l=c["l"], c=c["c"]); kc = k
        else:
            cur["h"] = max(cur["h"], c["h"]); cur["l"] = min(cur["l"], c["l"]); cur["c"] = c["c"]
    if cur: out.append(cur)
    if out and _local(h1[-1]["t"]).hour % 4 != 3:
        out.pop()
    return out

def actualizar_maj(state, now, key):
    """Tendencia mayor H1 + H4 (se recalcula una vez por hora: ahorra consultas a Twelve Data)."""
    hora = now.replace(minute=0, second=0, microsecond=0).isoformat()
    m = state.get("maj")
    if m and m.get("hora") == hora and m.get("v") == 2:
        return m
    try:
        h1 = A.closed_only(A.fetch("XAU/USD", "1h", 2000, key), 60, now)
        try:
            h4 = A.closed_only(A.fetch("XAU/USD", "4h", 1500, key), 240, now)
            fuente4 = "4h directo"
        except Exception as e4:
            print("H4 directo fallo (%s); uso H1 agrupado" % str(e4)[:80])
            h4 = agregar_h4(h1); fuente4 = "H1 agrupado"
        t1 = struct_run(h1, ALB["sw_len"])[-1][0]
        t4 = struct_run(h4, ALB["sw_len"])[-1][0]
        if t4 == 0 and fuente4 == "4h directo":
            h4b = agregar_h4(h1); t4b = struct_run(h4b, ALB["sw_len"])[-1][0]
            if t4b != 0:
                t4 = t4b; fuente4 = "H1 agrupado"
        print("Datos H1: %d velas | H4: %d velas (%s)" % (len(h1), len(h4), fuente4))
        m = dict(v=2, hora=hora, h1=t1, h4=t4, maj=(t1 if t1 == t4 else 0))
        state["maj"] = m
    except Exception as e:
        print("H1/H4 error:", repr(e)[:150])
        m = m or dict(hora=hora, h1=0, h4=0, maj=0)
    return m

def alb_replay(m5, m15, maj, cfg=ALB, p=D1):
    """Repite el indicador vela por vela y devuelve los eventos (entradas, TP1, BE, SL, TP)."""
    n = len(m5)
    if n < 260 or len(m15) < 120:
        return [], None
    s5 = struct_run(m5, cfg["int_len"], cfg["atr_filt"])
    s15 = struct_run(m15, cfg["int_len"], cfg["atr_filt"])
    t15 = [c["t"] for c in m15]
    atr = atr_rma(m5, 14)
    obs = []; oblog = []; l1 = l2 = l3 = l4 = None
    top = bot = None
    armB = armS = -1000; armBLvl = armSLvl = None; armBStrong = armSStrong = False
    lastBrkDir = 0; lastBrkBar = -1000
    st = dict(slB=-1000, slS=-1000)
    tr = tr2 = None; ev = []

    def add(t_, b_, bull, kind):
        _o = dict(top=t_, bot=b_, bull=bull, kind=kind, t0=t, x=None)
        obs.append(_o); oblog.append(_o)
        cnt = 0
        for q in range(len(obs) - 1, -1, -1):
            if obs[q]["kind"] == kind:
                cnt += 1
                if cnt > cfg["max_ob"]:
                    obs[q]["x"] = "limite " + t.strftime("%H:%M")
                    del obs[q]

    def manage(T, i, c):
        if T is None or i <= T["start"]:
            return T
        d = T["dir"]; be_act = T["be"] and cfg["use_be"]
        stop = T["entry"] if be_act else T["sl"]
        hitSL = c["l"] <= stop if d == 1 else c["h"] >= stop
        hitTP = c["h"] >= T["tp"] if d == 1 else c["l"] <= T["tp"]
        hit1 = c["h"] >= T["tp1"] if d == 1 else c["l"] <= T["tp1"]
        cost = cfg["spread"] / T["dist"]
        if hitSL:
            r = T["banked"] + (0.0 if be_act else -1.0) * T["rem"] - cost
            if r < -0.05:
                st["slB" if d == 1 else "slS"] = i
            ev.append(dict(tipo="be" if be_act else "sl", t=c["t"], T=T, r=r)); return None
        if hitTP:
            ev.append(dict(tipo="tp", t=c["t"], T=T)); return None
        if hit1 and not T["be"] and (cfg["use_be"] or cfg["use_part"]):
            T["be"] = True
            if cfg["use_part"]:
                T["banked"] = cfg["part_pct"] * cfg["be_r"]; T["rem"] = 1.0 - cfg["part_pct"]
            ev.append(dict(tipo="tp1", t=c["t"], T=T))
        return T

    def pat_at(i, d, a):
        if i < 3: return None
        ks = (m5[i], m5[i - 1], m5[i - 2])
        if d == 1:
            O = [0] + [k["o"] for k in ks]; H = [0] + [k["h"] for k in ks]
            L = [0] + [k["l"] for k in ks]; C = [0] + [k["c"] for k in ks]
        else:
            O = [0] + [-k["o"] for k in ks]; H = [0] + [-k["l"] for k in ks]
            L = [0] + [-k["h"] for k in ks]; C = [0] + [-k["c"] for k in ks]
        return patron_full(O, H, L, C, a, p, d)

    for i in range(n):
        c = m5[i]; t = c["t"]; a = atr[i] or 0.0
        # --- OB de M15 (valores de la vela M15 anterior, como request.security con [1])
        ts = t - timedelta(minutes=t.minute % 15)
        j = bisect.bisect_left(t15, ts) - 1
        if j >= 0:
            o = s15[j]
            if o[3] is not None and o[3] != l1:
                add(o[1], o[2], True, "OB COMPRA M15"); l1 = o[3]
            if o[6] is not None and o[6] != l2:
                add(o[4], o[5], False, "OB VENTA M15"); l2 = o[6]
        o5 = s5[i]
        if o5[3] is not None and o5[3] != l3:
            add(o5[1], o5[2], True, "OB COMPRA M5"); l3 = o5[3]
        if o5[6] is not None and o5[6] != l4:
            add(o5[4], o5[5], False, "OB VENTA M5"); l4 = o5[6]
        # --- toques
        touchB = touchS = touchB15 = touchS15 = False; lvlB = lvlS = None
        for q in range(len(obs) - 1, -1, -1):
            ob = obs[q]
            if (ob["bull"] and c["l"] < ob["bot"]) or ((not ob["bull"]) and c["h"] > ob["top"]):
                ob["x"] = "rota " + t.strftime("%H:%M")
                del obs[q]
            elif c["l"] <= ob["top"] and c["h"] >= ob["bot"]:
                if ob["bull"]:
                    touchB = True
                    if ob["kind"] == "OB COMPRA M15": touchB15 = True
                    lvlB = ob["bot"] if lvlB is None else min(lvlB, ob["bot"])
                else:
                    touchS = True
                    if ob["kind"] == "OB VENTA M15": touchS15 = True
                    lvlS = ob["top"] if lvlS is None else max(lvlS, ob["top"])
        # --- premium / descuento (pivotes de 50 velas)
        L = cfg["sw_len"]
        w = m5[max(0, i - L + 1):i + 1]
        hh = max(x["h"] for x in w); ll = min(x["l"] for x in w)
        piv_h = piv_l = False
        if i - 2 * L >= 0:
            ww = m5[i - 2 * L:i + 1]
            piv_h = m5[i - L]["h"] >= max(x["h"] for x in ww)
            piv_l = m5[i - L]["l"] <= min(x["l"] for x in ww)
        top = hh if piv_h else (c["h"] if top is None else max(top, c["h"]))
        bot = ll if piv_l else (c["l"] if bot is None else min(bot, c["l"]))
        rng = top - bot; eqMid = bot + rng * 0.5
        inDisc = c["l"] <= bot + rng * 0.05; inPrem = c["h"] >= top - rng * 0.05
        zoneB = (not cfg["req_zone"]) or c["c"] <= eqMid
        zoneS = (not cfg["req_zone"]) or c["c"] >= eqMid
        # --- armado
        if touchB and zoneB:
            armB = i; armBLvl = lvlB
            armBStrong = touchB15 and (inDisc or c["l"] <= bot + cfg["ct_near"] * a)
        if touchS and zoneS:
            armS = i; armSLvl = lvlS
            armSStrong = touchS15 and (inPrem or c["h"] >= top - cfg["ct_near"] * a)
        # --- gestion de operaciones abiertas
        tr = manage(tr, i, c); tr2 = manage(tr2, i, c)
        if tr is None and tr2 is not None:
            tr, tr2 = tr2, None
        # --- ruptura M5 (para contra-tendencia)
        if o5[7] != 0:
            lastBrkDir = o5[7]; lastBrkBar = i
        hm = t.hour * 100 + t.minute
        inNews = cfg["use_news"] and cfg["news"][0] <= hm < cfg["news"][1]
        ctB = cfg["use_ct"] and armBStrong and ((not cfg["ct_choch"]) or (lastBrkDir == 1 and i - lastBrkBar <= cfg["ct_bars"]))
        ctS = cfg["use_ct"] and armSStrong and ((not cfg["ct_choch"]) or (lastBrkDir == -1 and i - lastBrkBar <= cfg["ct_bars"]))
        trendB = (not cfg["trend_f"]) or maj == 1 or ctB
        trendS = (not cfg["trend_f"]) or maj == -1 or ctS
        cdB = (not cfg["cd_on"]) or i - st["slB"] > cfg["cd_bars"]
        cdS = (not cfg["cd_on"]) or i - st["slS"] > cfg["cd_bars"]
        buy = (not inNews) and cdB and i - armB < cfg["wait_bars"] and trendB and pat_at(i, 1, a) is not None
        sell = (not inNews) and cdS and i - armS < cfg["wait_bars"] and trendS and pat_at(i, -1, a) is not None
        canSecond = cfg["allow_second"] and tr is not None and tr2 is None and tr["be"] and cfg["use_be"] \
            and ((buy and tr["dir"] == 1) or (sell and tr["dir"] == -1))
        if (tr is None or canSecond) and buy != sell:
            d = 1 if buy else -1
            pat = pat_at(i, d, a)
            lvl = armBLvl if buy else armSLvl
            slAtr = c["c"] - d * cfg["sl_atr_mul"] * a
            slOB = None if lvl is None else (lvl - cfg["sl_buf"] * a if buy else lvl + cfg["sl_buf"] * a)
            raw = slOB if slOB is not None else slAtr
            dist = max(abs(c["c"] - raw), cfg["min_sl"])
            if dist <= cfg["max_sl"]:
                px = c["c"]
                T = dict(dir=d, entry=px, sl=px - d * dist, tp1=px + d * dist * cfg["be_r"], tp=px + d * dist * cfg["rr"],
                         start=i, be=False, dist=dist, banked=0.0, rem=1.0, t0=t, pat=pat,
                         ct=((d == 1 and maj == -1) or (d == -1 and maj == 1)), second=(tr is not None))
                if tr is None: tr = T
                else: tr2 = T
                ev.append(dict(tipo="entrada", t=t, T=T))
                armB = armS = -1000
        if i == n - 1:
            px = c["c"]
            diag = dict(t=t, close=px, tr=(tr is not None), tr2=(tr2 is not None), armB=i - armB, armS=i - armS,
                        eqMid=eqMid, zoneB=zoneB, zoneS=zoneS, cdB=cdB, cdS=cdS, news=inNews,
                        patB=pat_at(i, 1, a), patS=pat_at(i, -1, a), atr=a,
                        obs=sorted([(o_["kind"].replace("OB ", ""), o_["bot"], o_["top"]) for o_ in obs
                                    if o_["bot"] - 12 <= px <= o_["top"] + 12], key=lambda x: x[1]),
                        oblog=[(o_["t0"].strftime("%d %H:%M"), o_["kind"].replace("OB ", ""), o_["bot"], o_["top"], o_["x"] or "viva")
                               for o_ in oblog[-14:]])
    return ev, diag

def diag_eventos(m5, m15, evs):
    """Diagnostico: dice que vela de Twelve Data disparo cada evento de las ultimas 24 h (TP1, BE, SL, TP) y si el M15 lo confirma."""
    por_t = {c["t"]: c for c in m5}
    por_15 = {c["t"]: c for c in m15}
    desde = m5[-1]["t"] - timedelta(hours=24)
    pausa = [c for c in m5 if c["t"] >= desde and c["t"].astimezone(NY).hour == 17]
    print("Diagnostico: velas M5 dentro de la pausa diaria (17:00-18:00 NY) en las ultimas 24 h: %d" % len(pausa))
    for c in pausa[:3]:
        print("  vela en pausa %s UTC  O %.2f H %.2f L %.2f C %.2f" % (c["t"].strftime("%H:%M"), c["o"], c["h"], c["l"], c["c"]))
    for e in sorted(evs, key=lambda x: x["t"]):
        if e["t"] < desde:
            continue
        c = por_t.get(e["t"]); T = e["T"]
        if not c:
            continue
        c15 = por_15.get(e["t"] - timedelta(minutes=e["t"].minute % 15))
        t15 = ("M15 H %.2f L %.2f" % (c15["h"], c15["l"])) if c15 else "M15 sin dato"
        print("  evento %s UTC %-7s %s entrada %.2f SL %.2f TP1 %.2f | vela M5 O %.2f H %.2f L %.2f C %.2f | %s"
              % (e["t"].strftime("%H:%M"), e["tipo"], "compra" if T["dir"] == 1 else "venta", T["entry"], T["sl"], T["tp1"],
                 c["o"], c["h"], c["l"], c["c"], t15))

def _tid(T):
    return "%s:%d" % (T["t0"].isoformat(), T["dir"])

def msg_alb(e, now):
    T = e["T"]; d = T["dir"]; lado = "COMPRA" if d == 1 else "VENTA"
    gt = (now - timedelta(hours=6)).strftime("%H:%M")
    nom = "%s de %.2f" % (lado, T["entry"])
    if e["tipo"] == "entrada":
        ico = "🟢" if d == 1 else "🔴"
        extra = "⚠️ CONTRA la tendencia mayor H1+H4 (entrada en zona fuerte con cambio de estructura).\n" if T["ct"] else ""
        seg = "2ª entrada (la anterior ya esta en break-even).\n" if T["second"] else ""
        return ("%s ALBATROZ ORO | %s (%s)\n%s%s"
                "Entrada aprox: %.2f\nSL: %.2f (%.2f USD)\n"
                "TP1 %.1fR: %.2f -> cierra %d%% y mueve el SL a break-even (te aviso)\n"
                "TP final %.0fR: %.2f\nHora Guatemala: %s\n\n"
                "Es una ALERTA, no una orden. Revisa el grafico, pon SL y TP al entrar. "
                "Material educativo, no es asesoria financiera."
                ) % (ico, lado, T["pat"], seg, extra, T["entry"], T["sl"], T["dist"], ALB["be_r"], T["tp1"],
                     int(ALB["part_pct"] * 100), ALB["rr"], T["tp"], gt)
    if e["tipo"] == "tp1":
        return ("🎯 ALBATROZ ORO: TP1 alcanzado (%.1fR) en la %s.\nCierra el %d%% y mueve el SL a break-even: %.2f. "
                "TP final: %.2f\nHora Guatemala: %s") % (ALB["be_r"], nom, int(ALB["part_pct"] * 100), T["entry"], T["tp"], gt)
    if e["tipo"] == "be":
        return ("🟡 ALBATROZ ORO: la %s volvio al break-even (%.2f); la operacion cierra sin perdida (el parcial ya quedo ganado).\n"
                "Hora Guatemala: %s") % (nom, T["entry"], gt)
    if e["tipo"] == "sl":
        return "❌ ALBATROZ ORO: SL tocado en la %s (%.2f). Perdida de 1R.\nHora Guatemala: %s" % (nom, T["sl"], gt)
    return "✅ ALBATROZ ORO: TP final alcanzado (%.2f, %.0fR) en la %s.\nHora Guatemala: %s" % (T["tp"], ALB["rr"], nom, gt)

def alb_alertas(m5, evs, state, now):
    """Envia las entradas nuevas (ultimas 2 velas) y los avisos de las operaciones ya enviadas."""
    sent = state.setdefault("alb_sent", [])
    desde = m5[-2]["t"]
    n_env = 0
    for e in sorted(evs, key=lambda x: x["t"]):
        ke = "E:" + _tid(e["T"])
        if e["tipo"] == "entrada":
            k = ke
            if k in sent or e["t"] < desde:
                continue
        else:
            if ke not in sent:
                continue
            k = "%s:%s" % (e["tipo"], ke)
            if k in sent:
                continue
        if A.telegram(msg_alb(e, now)):
            sent.append(k); n_env += 1
    del sent[:-80]
    return n_env

# ------------------------------------------------------------------ seguimiento de operaciones
def abrir_op(state, s, fuente, now, t_vela):
    ops = state.setdefault("ops", [])
    ops.append(dict(dir=s["dir"], entry=round(s["price"], 2), sl=round(s["sl"], 2), tp1=round(s["tp1"], 2),
                    tp=round(s["tp"], 2), r1=s.get("r1", 1.0), src=fuente, st="open", last=t_vela.isoformat(), t0=now.isoformat()))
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
                    A.telegram("🎯 ALBATROZ ORO: TP1 alcanzado (%.1fR) en la %s.\nMueve el SL a break-even: %.2f (tu entrada).\n"
                               "Si el precio regresa ahi, la operacion cierra sin perdida. TP final: %.2f\nHora Guatemala: %s"
                               % (op.get("r1", 1.0), nombre, op["entry"], op["tp"], _gt(now)))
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
        ok = A.telegram("✅ Prueba ALBATROZ ORO (motor del indicador v8 + cajas + 1D): Telegram conectado. Hora UTC %s" % now.strftime("%H:%M"))
        print("Telegram:", "OK" if ok else "FALLO")
        return
    force = "--force" in args
    noticias = in_news(now)
    if not force:
        if now.weekday() >= 5:
            print("Fin de semana: mercado cerrado."); return
        if now.hour == 22 or (now.weekday() == 4 and now.hour >= 22):
            print("Mercado en pausa (22-23 UTC) o cerrado por el fin de semana."); return
    key = A.os.environ.get("TWELVEDATA_KEY", "")
    if not force:
        seg = (now.minute % 5) * 60 + now.second
        if seg < CFGN["espera_dato_s"]:
            print("Espero %d s para que Twelve Data asiente la vela recien cerrada." % (CFGN["espera_dato_s"] - seg))
            _time.sleep(CFGN["espera_dato_s"] - seg)
            now = datetime.now(timezone.utc)
    try:
        m5 = A.closed_only(A.fetch("XAU/USD", "5min", 5000, key), 5, now)
        m15 = A.closed_only(A.fetch("XAU/USD", "15min", 5000, key), 15, now)
    except Exception as e:
        print("Error datos:", e)
        last = state.get("last_error")
        if not last or now - datetime.fromisoformat(last) > timedelta(hours=3):
            A.telegram("⚠️ ALBATROZ ORO: no pude bajar los datos (%s). Revisa la clave de Twelve Data." % str(e)[:120])
            state["last_error"] = now.isoformat(); A.save_state(state)
        return
    if not m5 or not m15:
        print("Sin velas."); return
    # Twelve Data entrega velas con precios inventados dentro de la pausa diaria del oro (17:00-18:00 NY):
    # esas velas disparaban TP1/BE falsos. Se descartan (el mercado esta cerrado; MT5 no las tiene).
    # La primera vela despues de la pausa (18:00 NY) tambien viene contaminada: trae la apertura y el maximo/minimo
    # de la pausa (ej. 23:00 UTC: O 3537.36 H 3546.00 L 3521.13 cuando el mercado real estaba en ~3526). Tambien se descarta.
    def _mala(c, mins):
        tn = c["t"].astimezone(NY)
        return tn.hour == 17 or (tn.hour == 18 and tn.minute < mins)
    n_antes = len(m5)
    m5 = [c for c in m5 if not _mala(c, 5)]
    m15 = [c for c in m15 if not _mala(c, 15)]
    if n_antes != len(m5):
        print("Filtro de pausa: descarte %d velas M5 de la pausa y de la primera vela tras reabrir (17:00-18:05 NY)." % (n_antes - len(m5)))
    if not m5 or not m15:
        print("Sin velas."); return
    adj = CFGN.get("ajuste_precio", 0.0)
    if adj:
        for lst in (m5, m15):
            for c in lst:
                c["o"] += adj; c["h"] += adj; c["l"] += adj; c["c"] += adj
    if now - m5[-1]["t"] > timedelta(minutes=CFGN["stale_min"]) and not force:
        print("Datos viejos: mercado cerrado o sin precios."); return
    # diagnostico: ¿cambio la ultima vela que vimos en la corrida anterior? (si cambia, el aviso salio con datos provisionales)
    ant = state.get("ult_vela")
    if ant:
        ta_ = datetime.fromisoformat(ant["t"])
        nv = next((c for c in reversed(m5[-6:]) if c["t"] == ta_), None)
        if nv:
            dif = [("cierre", ant["c"], nv["c"]), ("alto", ant["h"], nv["h"]), ("bajo", ant["l"], nv["l"])]
            cam = ["%s %.2f->%.2f" % (n_, a_, b_) for n_, a_, b_ in dif if abs(a_ - b_) > 0.005]
            print("Revision de la vela %s UTC (vista antes): %s" % (ta_.strftime("%H:%M"), ("CAMBIO: " + ", ".join(cam)) if cam else "sin cambios"))
    u_ = m5[-1]
    state["ult_vela"] = dict(t=u_["t"].isoformat(), o=u_["o"], h=u_["h"], l=u_["l"], c=u_["c"])
    maj_info = actualizar_maj(state, now, key)
    maj = maj_info["maj"]
    print("Tendencia mayor H1+H4: %s (H1 %s, H4 %s)" % (maj, maj_info.get("h1"), maj_info.get("h4")))
    today = now.strftime("%Y-%m-%d")
    if state.get("day") != today:
        state["day"] = today; state["alerts_today"] = 0
    # 1) MOTOR DEL INDICADOR: OB M15 y M5 + zona + patron + SL borde OB + TP1/BE (se repite vela por vela)
    try:
        evs, dg = alb_replay(m5, m15, maj)
        n_env = alb_alertas(m5, evs, state, now)
        print("Motor ALBATROZ: %d evento(s) en el historial cargado, %d aviso(s) enviado(s)." % (len(evs), n_env))
        diag_eventos(m5, m15, evs)
        if dg:
            print("Motor estado (vela %s UTC, cierre %.2f): op_abierta=%s/%s | OB tocado hace B=%d S=%d velas | equilibrio %.2f "
                  "| zona compra=%s venta=%s | freno compra=%s venta=%s | noticias=%s | patron compra=%s venta=%s"
                  % (dg["t"].strftime("%H:%M"), dg["close"], dg["tr"], dg["tr2"], dg["armB"], dg["armS"], dg["eqMid"],
                     dg["zoneB"], dg["zoneS"], dg["cdB"], dg["cdS"], dg["news"], dg["patB"], dg["patS"]))
            print("OB cerca del precio: " + (" ; ".join("%s %.2f-%.2f" % o for o in dg["obs"]) or "ninguno"))
            print("Ultimos OB creados (hora UTC, tipo, rango, estado):")
            for o_ in dg["oblog"]:
                print("  %s | %s | %.2f-%.2f | %s" % o_)
    except Exception as e:
        print("Motor ALBATROZ error:", repr(e)[:300])
    # seguimiento de las operaciones de cajas y 1D
    n_ops = len(state.get("ops", []))
    seguir_ops(state, m5, now)
    if n_ops:
        print("Operaciones seguidas: %d abiertas antes, %d ahora." % (n_ops, len(state.get("ops", []))))
    if not force and noticias:
        print("Sin senales de cajas/1D (ventana de noticias 8:20-8:40 NY).")
        A.save_state(state); return
    key_c = m5[-1]["t"].isoformat()
    if state.get("last_candle") == key_c and not force:
        print("Vela ya evaluada."); A.save_state(state); return
    state["last_candle"] = key_c
    if state["alerts_today"] >= CFGN["max_alertas_dia"]:
        print("Maximo de alertas del dia."); A.save_state(state); return
    # 2) cajas (New York y Asia), a favor de la tendencia mayor H1+H4
    sigs, tr = analyze_caja(m5, m15, CFGN, state, now, tr_override=maj)
    print("Cajas:", len(sigs), "senal(es), tendencia mayor =", tr)
    for s in sigs:
        if state["alerts_today"] >= CFGN["max_alertas_dia"]:
            break
        if A.telegram(msg_caja(s, now)):
            state["alerts_today"] += 1
            abrir_op(state, s, "CAJA " + s["caja"], now, m5[-1]["t"])
        state.setdefault("caja_hechas", []).append(s["clave"])
        del state["caja_hechas"][:-30]
    # 3) senales 1D del ALBATROZ (rechazo en el 50% de ayer y barrido del max/min de ayer)
    try:
        s1d, niv = analyze_d1(m5, m15, CFGN, state, now, maj_info)
    except Exception as e:
        s1d, niv = [], None
        print("1D error:", repr(e)[:200])
    if niv:
        print("1D: ayer %.2f / 50%% %.2f / %.2f | %d senal(es)" % (niv["dyH"], niv["mid"], niv["dyL"], len(s1d)))
    for s in s1d:
        if state["alerts_today"] >= CFGN["max_alertas_dia"]:
            break
        if A.telegram(msg_d1(s, now)):
            state["alerts_today"] += 1
            abrir_op(state, s, "1D " + s["forma"], now, s["t"])
    A.save_state(state)

if __name__ == "__main__":
    main()
