"""Revisión de resistencia de una estructura de acero existente (NSR-10 Título B y Título F.2 = AISC 360-10, LRFD).

Hace verificaciones de código por pieza; NO es un programa de análisis estructural. Las fuerzas de cada
miembro vienen de dos formas (por fila de la tabla):
  * Directa: Pu_kN (+compresión, -tensión), Mux_kNm, Muy_kNm, Vu_kN ya mayoradas (envolvente de SAP2000,
    ETABS, RFEM, Robot... con análisis de segundo orden o B1/B2 ya aplicados).
  * Simple: el miembro es una viga simplemente apoyada con carga uniforme (correas, vigas secundarias,
    largueros) y/o lleva carga axial por caso. Cargas por caso D, L, Lr, W, E en kN/m (w_*) y kN (P_*),
    o por zona (cargas de área del proyecto x ancho tributario). La herramienta arma las combinaciones
    NSR-10 B.2.4-1..7, suma peso propio y revisa la deflexión. No sirve para pórticos rígidos: esos van
    en modo directo.

Unidades internas N, mm, MPa. Resultado: ratio demanda/capacidad por pieza y por conexión, con el modo que
gobierna y una sugerencia de refuerzo. Todo resultado lo revisa y firma un ingeniero civil con matrícula.

Uso (desde la raíz del repo):
    py tools/estructural/revision_acero.py plantilla <carpeta>                # miembros.csv, conexiones.csv, proyecto.json de ejemplo
    py tools/estructural/revision_acero.py desde-ifc modelo.ifc miembros.csv  # tabla de miembros prellenada desde el IFC
    py tools/estructural/revision_acero.py revisar miembros.csv [--conexiones c.csv] [--proyecto p.json] --out <carpeta>
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "autocad"))
from dxf_a_ifc import dims_perfil  # noqa: E402  (mismo lector de perfiles y catálogo que el dibujo)

CATALOGO = AQUI.parent / "autocad" / "perfiles_acero.json"
E, G = 200000.0, 77200.0
GAMMA_ACERO = 7850 * 9.81e-9  # N/mm3

# Fy, Fu en MPa (ASTM). "SIN-GRADO" o grado no reconocido -> A36 y se marca para confirmar con ensayo.
MATERIALES = {
    "A36": (250, 400), "A572": (345, 450), "A572-50": (345, 450), "A572-42": (290, 415), "A992": (345, 450),
    "A500": (317, 400), "A500-B": (317, 400), "A500-C": (345, 427), "A53": (240, 415), "A1011": (230, 360),
    "A588": (345, 485), "A529": (345, 485),
}
# Soldadura y pernos: AISC 360-10 tabla J3.2 (MPa)
PERNOS = {"A307": (310, 188), "A325N": (620, 372), "A325X": (620, 457), "A490N": (780, 457), "A490X": (780, 579)}

# NSR-10 B.2.4.2 (sin F, T, H, G, Le). En coliseos el factor de L no se reduce a 0.5 (B.2.4.2.2: reunión pública).
COMBOS = {
    "B.2.4-1 1.4D": {"D": 1.4},
    "B.2.4-2 1.2D+1.6L+0.5Lr": {"D": 1.2, "L": 1.6, "Lr": 0.5},
    "B.2.4-3 1.2D+1.6Lr+1.0L": {"D": 1.2, "Lr": 1.6, "L": 1.0},
    "B.2.4-3 1.2D+1.6Lr+0.8W": {"D": 1.2, "Lr": 1.6, "W": 0.8},
    "B.2.4-4 1.2D+1.6W+1.0L+0.5Lr": {"D": 1.2, "W": 1.6, "L": 1.0, "Lr": 0.5},
    "B.2.4-5 1.2D+1.0E+1.0L": {"D": 1.2, "E": 1.0, "L": 1.0},
    "B.2.4-5 1.2D-1.0E+1.0L": {"D": 1.2, "E": -1.0, "L": 1.0},
    "B.2.4-6 0.9D+1.6W": {"D": 0.9, "W": 1.6},
    "B.2.4-7 0.9D+1.0E": {"D": 0.9, "E": 1.0},
    "B.2.4-7 0.9D-1.0E": {"D": 0.9, "E": -1.0},
}
CASOS = ("D", "L", "Lr", "W", "E")


def material(grado: str, extra: dict | None = None):
    g = (grado or "").upper().replace(" ", "-").replace("GR", "")
    tabla = {**MATERIALES, **(extra or {})}
    for k in sorted(tabla, key=len, reverse=True):
        if g.startswith(k):
            fy, fu = tabla[k]
            return float(fy), float(fu), None
    return 250.0, 400.0, f"grado '{grado}' no reconocido: se supuso A36 (Fy 250); confirmar con ensayo de tracción"


# ---------------------------------------------------------------- propiedades de sección (sin radios de acuerdo)
def perfil_seccion(nombre: str, catalogo: dict) -> tuple[str, dict]:
    """Como dims_perfil, más secciones armadas de ángulos:
    2L<h>X<b>X<t>[-S<sep>]        ángulo doble espalda con espalda (alas h juntas), sep = cartela (10 mm por defecto)
    4L<B>X<H>-L<h>X<b>X<t>        columna/cordón de 4 ángulos en las esquinas de un rectángulo B x H (celosía)"""
    n = nombre.strip().upper().replace(" ", "")
    if n.startswith("2L"):
        base, _, sep = n[1:].partition("-S")
        _, d = dims_perfil(base, catalogo)
        return "2L", {**d, "s": float(sep.replace(",", ".")) if sep else 10.0}
    if n.startswith("4L"):
        caja, _, ang = n[2:].partition("-")
        B, H = (float(v.replace(",", ".")) for v in caja.split("X"))
        _, d = dims_perfil(ang, catalogo)
        return "4L", {**d, "B": B, "H": H}
    return dims_perfil(n, catalogo)


def propiedades(forma: str, d: dict) -> dict:
    """Propiedades geométricas en mm. Sin radios de acuerdo: da A, I, Z ~1-2 % menores que las tablas (conservador)."""
    p = {"forma": forma}
    if forma in ("I", "C"):
        h, b, tw, tf = d["h"], d["b"], d["tw"], d["tf"]
        hw = h - 2 * tf
        A = 2 * b * tf + hw * tw
        Ix = (b * h ** 3 - (b - tw) * hw ** 3) / 12
        Zx = b * tf * (h - tf) + tw * hw ** 2 / 4
        ho = h - tf
        J = (2 * b * tf ** 3 + ho * tw ** 3) / 3
        if forma == "I":
            Iy = 2 * tf * b ** 3 / 12 + hw * tw ** 3 / 12
            Zy = tf * b ** 2 / 2 + hw * tw ** 2 / 4
            Sy = 2 * Iy / b
            Cw = Iy * ho ** 2 / 4
            c = 1.0
        else:
            xb = (2 * b * tf * b / 2 + hw * tw * tw / 2) / A
            Iy = 2 * (tf * b ** 3 / 12 + b * tf * (b / 2 - xb) ** 2) + hw * tw ** 3 / 12 + hw * tw * (tw / 2 - xb) ** 2
            Zy = None  # shortcut: canal en eje débil se revisa con Fy*Sy (conservador); calcular Zy si gobierna
            Sy = Iy / (b - xb)
            bp, hp = b - tw / 2, h - tf
            Cw = tf * bp ** 3 * hp ** 2 / 12 * (3 * bp * tf + 2 * hp * tw) / (6 * bp * tf + hp * tw)
            c = ho / 2 * math.sqrt(Iy / Cw)
        p.update(A=A, Ix=Ix, Iy=Iy, Zx=Zx, Zy=Zy, Sx=2 * Ix / h, Sy=Sy, J=J, Cw=Cw, ho=ho, c=c,
                 Aw=h * tw, h_tw=hw / tw, bt_ala=(b / 2 if forma == "I" else b) / tf)
    elif forma == "RHS":
        h, b, t = d["h"], d["b"], d["t"]
        A = 2 * t * (b + h - 2 * t)
        Ix = (b * h ** 3 - (b - 2 * t) * (h - 2 * t) ** 3) / 12
        Iy = (h * b ** 3 - (h - 2 * t) * (b - 2 * t) ** 3) / 12
        p.update(A=A, Ix=Ix, Iy=Iy, Zx=(b * h ** 2 - (b - 2 * t) * (h - 2 * t) ** 2) / 4,
                 Zy=(h * b ** 2 - (h - 2 * t) * (b - 2 * t) ** 2) / 4, Sx=2 * Ix / h, Sy=2 * Iy / b,
                 J=2 * t * (b - t) ** 2 * (h - t) ** 2 / (b + h - 2 * t), Aw=2 * (h - 3 * t) * t,
                 bt_b=(b - 3 * t) / t, bt_h=(h - 3 * t) / t)
    elif forma in ("CHS", "RD"):
        D = d["D"]
        di = D - 2 * d["t"] if forma == "CHS" else 0.0
        I = math.pi * (D ** 4 - di ** 4) / 64
        Z = (D ** 3 - di ** 3) / 6
        p.update(A=math.pi * (D ** 2 - di ** 2) / 4, Ix=I, Iy=I, Zx=Z, Zy=Z, Sx=2 * I / D, Sy=2 * I / D,
                 J=2 * I, D_t=(D / d["t"] if forma == "CHS" else 0.0))
    elif forma == "L":
        h, b, t = d["h"], d["b"], d["t"]
        rects = [(t, h, t / 2, h / 2), (b - t, t, t + (b - t) / 2, t / 2)]  # (ancho, alto, xc, yc)
        A = sum(w * hh for w, hh, _, _ in rects)
        xc = sum(w * hh * x for w, hh, x, _ in rects) / A
        yc = sum(w * hh * y for w, hh, _, y in rects) / A
        Ix = sum(w * hh ** 3 / 12 + w * hh * (y - yc) ** 2 for w, hh, _, y in rects)
        Iy = sum(hh * w ** 3 / 12 + w * hh * (x - xc) ** 2 for w, hh, x, _ in rects)
        Ixy = sum(w * hh * (x - xc) * (y - yc) for w, hh, x, y in rects)
        Iz = (Ix + Iy) / 2 - math.sqrt(((Ix - Iy) / 2) ** 2 + Ixy ** 2)
        p.update(A=A, Ix=Ix, Iy=Iy, Iz=Iz, J=(h + b - t) * t ** 3 / 3, Aw=h * t, bt_L=max(h, b) / t, xc=xc, yc=yc)
    elif forma == "2L":
        a = propiedades("L", d)
        A, dx = 2 * a["A"], a["xc"] + d["s"] / 2
        p.update(A=A, Ix=2 * a["Ix"], Iy=2 * (a["Iy"] + a["A"] * dx ** 2), J=2 * a["J"], Aw=2 * a["Aw"],
                 bt_L=a["bt_L"], yo=a["yc"] - d["t"] / 2, angulo=a)  # yo: centroide a centro de corte
    elif forma == "4L":
        a = propiedades("L", d)
        dx, dy = d["B"] - 2 * a["xc"], d["H"] - 2 * a["yc"]  # distancia entre centroides de cordones
        # shortcut: J = suma de los 4 ángulos (la celosía da más rigidez torsional); solo afecta el modelo de análisis
        p.update(A=4 * a["A"], Ix=4 * (a["Ix"] + a["A"] * (dy / 2) ** 2), Iy=4 * (a["Iy"] + a["A"] * (dx / 2) ** 2),
                 J=4 * a["J"], bt_L=a["bt_L"], dx=dx, dy=dy, angulo=a)
    else:
        raise ValueError(f"forma {forma} no soportada")
    p["rx"], p["ry"] = math.sqrt(p["Ix"] / p["A"]), math.sqrt(p["Iy"] / p["A"])
    p["rmin"] = math.sqrt(p["Iz"] / p["A"]) if forma == "L" else min(p["rx"], p["ry"])
    return p


# ---------------------------------------------------------------- resistencias de diseño (phi*Rn), N y N*mm
def tension(p, fy, fu, An=None, U=1.0):
    return min(0.90 * fy * p["A"], 0.75 * fu * U * (An or p["A"]))


def compresion(p, fy, KLx, KLy, notas):
    """E3 pandeo por flexión. Elementos esbeltos (E7), flexo-torsión de C y L (E4/E5) se marcan para revisar."""
    s = math.sqrt(E / fy)
    f = p["forma"]
    if f == "L":
        kl_r = max(KLx, KLy) / p["rmin"]  # conservador: eje principal menor
        notas.append("ángulo simple: revisar E5 (excentricidad de la conexión)")
    else:
        kl_r = max(KLx / p["rx"], KLy / p["ry"])
    if f == "2L":
        notas.append("ángulo doble: separadores a distancia a con (a/ri) <= 3/4 (KL/r) del miembro (E6)")
    if f == "4L":
        notas.append("celosía: revisar diagonales con V = máx(Vu, 2 % Pu) (E6.2)")
    esbelto = {"I": p.get("bt_ala", 0) > 0.56 * s or p.get("h_tw", 0) > 1.49 * s,
               "C": p.get("bt_ala", 0) > 0.56 * s or p.get("h_tw", 0) > 1.49 * s,
               "RHS": max(p.get("bt_b", 0), p.get("bt_h", 0)) > 1.40 * s,
               "CHS": p.get("D_t", 0) > 0.11 * E / fy, "RD": False}.get(f, p.get("bt_L", 0) > 0.45 * s)
    if esbelto:
        notas.append("REVISAR: sección esbelta a compresión (E7, factor Q no aplicado)")
    if f == "C":
        notas.append("canal: revisar pandeo flexo-torsional E4")
    if kl_r > 200:
        notas.append(f"KL/r = {kl_r:.0f} > 200 (recomendación E2)")
    Fcr = _fcr(fy, kl_r)
    if f == "2L":  # E4 flexo-torsión de secciones T y ángulos dobles (E4-2)
        ro2 = p["yo"] ** 2 + (p["Ix"] + p["Iy"]) / p["A"]
        H = 1 - p["yo"] ** 2 / ro2
        Fcry, Fcrz = _fcr(fy, KLy / p["ry"]), G * p["J"] / (p["A"] * ro2)
        Fcr = min(Fcr, (Fcry + Fcrz) / (2 * H) * (1 - math.sqrt(1 - 4 * Fcry * Fcrz * H / (Fcry + Fcrz) ** 2)))
    return 0.90 * Fcr * p["A"], kl_r


def _fcr(fy, kl_r):
    """E3-2 / E3-3."""
    Fe = math.pi ** 2 * E / kl_r ** 2
    return 0.658 ** (fy / Fe) * fy if kl_r <= 4.71 * math.sqrt(E / fy) else 0.877 * Fe


def _reduccion_ala(Mp, Mr, lam, lp, lr):
    return Mp if lam <= lp else Mp - (Mp - Mr) * (lam - lp) / (lr - lp)


def flexion_x(p, fy, Lb, Cb, notas):
    s = math.sqrt(E / fy)
    f = p["forma"]
    if f in ("I", "C"):
        Mp, Sx = fy * p["Zx"], p["Sx"]
        if p["h_tw"] > 3.76 * s:
            notas.append("REVISAR: alma no compacta en flexión (F4/F5)")
        ry = p["ry"]
        rts = math.sqrt(math.sqrt(p["Iy"] * p["Cw"]) / Sx)
        jc = p["J"] * p["c"] / (Sx * p["ho"])
        Lp = 1.76 * ry * s
        Lr = 1.95 * rts * E / (0.7 * fy) * math.sqrt(jc + math.sqrt(jc ** 2 + 6.76 * (0.7 * fy / E) ** 2))
        if Lb <= Lp:
            Mltb = Mp
        elif Lb <= Lr:
            Mltb = min(Mp, Cb * (Mp - (Mp - 0.7 * fy * Sx) * (Lb - Lp) / (Lr - Lp)))
        else:
            Fcr = Cb * math.pi ** 2 * E / (Lb / rts) ** 2 * math.sqrt(1 + 0.078 * jc * (Lb / rts) ** 2)
            Mltb = min(Mp, Fcr * Sx)
        lam = p["bt_ala"]
        lp, lr = 0.38 * s, 1.0 * s
        if lam <= lr:
            Mflb = _reduccion_ala(Mp, 0.7 * fy * Sx, lam, lp, lr)
        else:
            kc = min(0.76, max(0.35, 4 / math.sqrt(p["h_tw"])))
            Mflb = 0.9 * E * kc * Sx / lam ** 2
        return 0.90 * min(Mltb, Mflb), {"Lp": Lp, "Lr": Lr}
    if f == "RHS":
        return 0.90 * _rhs(p["Zx"], p["Sx"], p["bt_b"], p["bt_h"], fy, notas), {}
    if f == "CHS":
        return 0.90 * _chs(p, fy, notas), {}
    if f == "RD":
        return 0.90 * min(fy * p["Zx"], 1.6 * fy * p["Sx"]), {}
    return None, {}


def flexion_y(p, fy, notas):
    s = math.sqrt(E / fy)
    f = p["forma"]
    if f == "I":
        Mp = min(fy * p["Zy"], 1.6 * fy * p["Sy"])
        return 0.90 * _reduccion_ala(Mp, 0.7 * fy * p["Sy"], p["bt_ala"], 0.38 * s, 1.0 * s)
    if f == "C":
        return 0.90 * fy * p["Sy"]
    if f == "RHS":
        return 0.90 * _rhs(p["Zy"], p["Sy"], p["bt_h"], p["bt_b"], fy, notas)
    if f == "CHS":
        return 0.90 * _chs(p, fy, notas)
    if f == "RD":
        return 0.90 * min(fy * p["Zy"], 1.6 * fy * p["Sy"])
    return None


def _rhs(Z, S, bt_ala, bt_alma, fy, notas):
    s = math.sqrt(E / fy)
    Mp = fy * Z
    if bt_alma > 2.42 * s:
        notas.append("REVISAR: alma de tubo no compacta (F7.3)")
    if bt_ala > 1.40 * s:
        notas.append("REVISAR: ala de tubo esbelta (F7.2c, ancho efectivo)")
    if bt_ala <= 1.12 * s:
        return Mp
    return min(Mp, Mp - (Mp - fy * S) * (3.57 * bt_ala * math.sqrt(fy / E) - 4.0))


def _chs(p, fy, notas):
    Dt = p["D_t"]
    if Dt <= 0.07 * E / fy:
        return fy * p["Zx"]
    if Dt <= 0.31 * E / fy:
        return (0.021 * E / Dt + fy) * p["Sx"]
    notas.append("REVISAR: tubo redondo esbelto en flexión (F8)")
    return 0.33 * E / Dt * p["Sx"]


def cortante(p, fy):
    f = p["forma"]
    if f in ("CHS", "RD"):
        return 0.90 * 0.6 * fy * p["A"] / 2
    if f == "4L":
        return float("inf")  # el cortante lo toma la celosía (nota en compresión)
    kv = 1.2 if f in ("L", "2L") else 5.0
    ht = {"I": p.get("h_tw"), "C": p.get("h_tw"), "RHS": p.get("bt_h")}.get(f, p.get("bt_L"))
    s = math.sqrt(kv * E / fy)
    if f in ("I", "C") and ht <= 2.24 * math.sqrt(E / fy):
        return 1.00 * 0.6 * fy * p["Aw"]  # G2.1(a), perfiles laminados
    Cv = 1.0 if ht <= 1.10 * s else (1.10 * s / ht if ht <= 1.37 * s else 1.51 * kv * E / (ht ** 2 * fy))
    return 0.90 * 0.6 * fy * p["Aw"] * Cv


def interaccion(Pr, Pc, Mrx, Mcx, Mry, Mcy):
    """H1-1a / H1-1b."""
    m = (Mrx / Mcx if Mcx else 0) + (Mry / Mcy if Mcy else 0)
    r = Pr / Pc if Pc else 0
    return r + 8 / 9 * m if r >= 0.2 else r / 2 + m


# ---------------------------------------------------------------- miembros
def _num(fila, k, defecto=None):
    v = (fila.get(k) or "").strip().replace(",", ".")
    return float(v) if v else defecto


def fuerzas_por_combo(fila, p, proyecto):
    """Lista de (combo, Pu N, Mux N*mm, Muy N*mm, Vu N, w_servicio_vivo N/mm, w_servicio_total N/mm)."""
    L = _num(fila, "L_mm")
    if any(_num(fila, k) is not None for k in ("Pu_kN", "Mux_kNm", "Muy_kNm", "Vu_kN")):
        return [("fuerzas dadas (análisis externo)", _num(fila, "Pu_kN", 0) * 1e3, abs(_num(fila, "Mux_kNm", 0)) * 1e6,
                 abs(_num(fila, "Muy_kNm", 0)) * 1e6, abs(_num(fila, "Vu_kN", 0)) * 1e3, None, None)]
    w = {c: (_num(fila, f"w{c}_kNm", 0)) for c in CASOS}  # kN/m = N/mm
    P = {c: (_num(fila, f"P{c}_kN", 0)) * 1e3 for c in CASOS}
    zona = (fila.get("zona") or "").strip()
    if zona:
        cargas = proyecto.get("zonas", {}).get(zona)
        if cargas is None:
            raise ValueError(f"zona '{zona}' no está en proyecto.json")
        ancho = _num(fila, "ancho_trib_m", 0)
        for c in CASOS:
            w[c] += cargas.get(c, 0) * ancho  # kPa * m = kN/m
    if (fila.get("tipo_elemento") or "").lower() != "columna":
        w["D"] += GAMMA_ACERO * p["A"]  # peso propio
    vivo = max(abs(w["L"]), abs(w["Lr"]))
    total = abs(w["D"] + w["L"] + w["Lr"])
    out = []
    for nombre, fac in COMBOS.items():
        wu = sum(fac.get(c, 0) * w[c] for c in CASOS)
        Pu = sum(fac.get(c, 0) * P[c] for c in CASOS)
        out.append((nombre, Pu, abs(wu) * L ** 2 / 8, 0.0, abs(wu) * L / 2, vivo, total))
    return out


def revisar_miembro(fila, catalogo, proyecto):
    notas = []
    forma, dims = perfil_seccion(fila["perfil"], catalogo)
    p = propiedades(forma, dims)
    fy, fu, aviso = material(fila.get("grado", ""), proyecto.get("materiales"))
    if aviso:
        notas.append(aviso)
    L = _num(fila, "L_mm")
    if not L or not 50 <= L <= 60000:
        raise ValueError(f"L_mm = {L}: fuera de 50-60 000 mm, revisar unidades del levantamiento/IFC")
    Lx, Ly = _num(fila, "Lx_mm", L), _num(fila, "Ly_mm", L)
    Kx, Ky = _num(fila, "Kx", 1.0), _num(fila, "Ky", 1.0)
    Lb, Cb = _num(fila, "Lb_mm", L), _num(fila, "Cb", 1.0)
    notas_c = []  # solo cuentan si algún combo comprime el miembro
    phiPc, kl_r = compresion(p, fy, Kx * Lx, Ky * Ly, notas_c)
    if forma == "C" and dims["tw"] == dims["tf"] and dims["tf"] <= 6:
        notas.append("REVISAR: parece perfil formado en frío (lámina delgada): aplica NSR-10 F.4 / AISI S100")
    phiPt = tension(p, fy, fu, _num(fila, "An_mm2"), _num(fila, "U", 1.0))
    phiMx, lims = flexion_x(p, fy, Lb, Cb, notas)
    phiMy = flexion_y(p, fy, notas)
    phiV = cortante(p, fy)
    if forma == "4L":  # cordón entre diagonales: ángulo simple con KL = a
        a = _num(fila, "a_mm", 400.0)
        phiPch = compresion(p["angulo"], fy, a, a, [])[0]
        phiTch = tension(p["angulo"], fy, fu)
        phiMx = phiMy = float("inf")  # la flexión se revisa como fuerza en los cordones
    peor = None
    for combo, Pu, Mux, Muy, Vu, w_viv, w_tot in fuerzas_por_combo(fila, p, proyecto):
        r_ch = 0.0
        if forma == "4L":
            ch = Pu / 4 + Mux / (2 * p["dy"]) + Muy / (2 * p["dx"])  # cordón más comprimido
            ct = Pu / 4 - Mux / (2 * p["dy"]) - Muy / (2 * p["dx"])  # cordón más traccionado
            r_ch = max(ch / phiPch if ch > 0 else 0, -ct / phiTch if ct < 0 else 0)
        if (Mux and phiMx is None) or (Muy and phiMy is None):
            notas.append("REVISAR: flexión en ángulo simple/doble no calculada (F9/F10)")
            phiMx, phiMy = phiMx or float("inf"), phiMy or float("inf")
        Pc = phiPc if Pu >= 0 else phiPt
        if Pu > 0:
            notas += notas_c
        r_pm = interaccion(abs(Pu), Pc, Mux, phiMx, Muy, phiMy)
        r_v = Vu / phiV
        modo = "interacción P-M" if (Mux or Muy) and Pu else ("flexión" if (Mux or Muy) else
                                                           ("compresión" if Pu > 0 else "tensión"))
        r = max(r_pm, r_v, r_ch)
        if r_v > r_pm:
            modo = "cortante"
        if r_ch > max(r_pm, r_v):
            modo = "cordón de celosía"
        if peor is None or r > peor["ratio_max"]:
            peor = {"combo": combo, "Pu_kN": Pu / 1e3, "Mux_kNm": Mux / 1e6, "Muy_kNm": Muy / 1e6, "Vu_kN": Vu / 1e3,
                    "ratio_PM": r_pm, "ratio_V": r_v, "ratio_max": r, "modo": modo}
    # deflexión de servicio (solo modo simple)
    lim = _num(fila, "lim_def", proyecto.get("lim_def_viva", 360) if (fila.get("tipo_elemento") or "").lower() == "graderia"
               else proyecto.get("lim_def_cubierta", 240))
    r_def = None
    if w_viv is not None and w_viv > 0:
        delta = 5 * w_viv * L ** 4 / (384 * E * p["Ix"])
        r_def = delta / (L / lim)
        peor["L/delta_viva"] = L / delta
        if r_def > peor["ratio_max"]:
            peor["ratio_max"], peor["modo"] = r_def, f"deflexión viva (L/{lim:g})"
    if (fila.get("tipo_elemento") or "").lower() in ("columna", "riostra") or peor["Pu_kN"] > 0:
        if peor["Pu_kN"] < 0 and kl_r > 300:
            notas.append(f"tensor con L/r = {kl_r:.0f} > 300 (D1)")
    sin_cargas = peor["ratio_max"] == 0
    estado = "SIN CARGAS" if sin_cargas else "NO CUMPLE" if peor["ratio_max"] > 1.0 else (
        "REVISAR" if any(n.startswith("REVISAR") for n in notas) else "CUMPLE")
    return {"id": fila.get("id", ""), "tipo_elemento": fila.get("tipo_elemento", ""), "perfil": fila["perfil"],
            "grado": fila.get("grado", ""), "Fy_MPa": fy, "L_mm": L, "KL/r": round(kl_r, 1),
            "phiPc_kN": phiPc / 1e3, "phiPt_kN": phiPt / 1e3, "phiMnx_kNm": _kNm(phiMx), "phiMny_kNm": _kNm(phiMy),
            "phiVn_kN": phiV / 1e3 if phiV != float("inf") else "",
            **peor, "ratio_def": r_def, "estado": estado, "sugerencia": sugerencia(peor, estado, kl_r),
            "notas": "; ".join(dict.fromkeys(notas))}


def _kNm(m):
    return "" if m is None or m == float("inf") else m / 1e6


def sugerencia(peor, estado, kl_r):
    if estado != "NO CUMPLE":
        return ""
    m = peor["modo"]
    if m.startswith("deflexión"):
        return "rigidizar: aumentar inercia (platina en ala, sección mayor) o reducir luz con apoyo intermedio"
    if m == "cortante":
        return "reforzar alma (platina de alma/rigidizadores) o cambiar sección"
    if m == "cordón de celosía":
        return "reducir el paso de la celosía (a) o reforzar los ángulos esquineros"
    if m == "compresión" and kl_r > 100:
        return "arriostrar para reducir la longitud no arriostrada, o sección con mayor radio de giro"
    if m in ("flexión", "interacción P-M"):
        return "platinas en alas, arriostrar ala comprimida (reducir Lb) o cambiar sección"
    return "aumentar área (platinas) o cambiar sección"


# ---------------------------------------------------------------- conexiones (capítulo J)
def tamano_min_filete(t):
    return 3 if t <= 6 else 5 if t <= 13 else 6 if t <= 19 else 8  # tabla J2.4, mm


# Distancia mínima al borde, centro de agujero estándar (tabla J3.4 de AISC 360-10, pulgadas pasadas a mm)
_BORDE_MIN = [(12.7, 19.1), (15.9, 22.2), (19.05, 25.4), (22.2, 28.6), (25.4, 31.8), (28.6, 38.1), (31.75, 41.3)]


def borde_minimo(d):
    if d > 31.75:
        return 1.25 * d
    for (d0, e0), (d1, e1) in zip(_BORDE_MIN, _BORDE_MIN[1:]):
        if d <= d1:
            return e0 if d <= d0 else e0 + (e1 - e0) * (d - d0) / (d1 - d0)
    return _BORDE_MIN[-1][1]


def angulo_pernado(perfil, grado_base, grado_perno, d, n, Ru, s=None, le=None, g=None, t_cartela=None,
                   catalogo=None, proyecto=None):
    """Extremo de un ángulo simple o doble (2L) apernado por un ala a una cartela, una línea de n pernos en la
    dirección de la fuerza (J3 pernos, J3.10 aplastamiento, D2/D3 área neta con U de la tabla D3.1, J4.3 bloque de
    cortante). Devuelve (phiRn N, modo que gobierna, notas). d, s, le, g, t en mm; Ru en N."""
    catalogo = catalogo if catalogo is not None else json.loads(CATALOGO.read_text(encoding="utf-8"))
    forma, dm = perfil_seccion(perfil, catalogo)
    if forma not in ("L", "2L"):
        raise ValueError("angulo_pernado: el perfil debe ser L o 2L")
    a = propiedades("L", dm)
    na = 2 if forma == "2L" else 1
    t, ala = dm["t"], dm["h"]  # se conecta el ala h
    fy, fu, aviso = material(grado_base, (proyecto or {}).get("materiales"))
    notas = [aviso] if aviso else []
    grado_perno = grado_perno.strip().upper().replace(" ", "")
    if grado_perno not in PERNOS:
        raise ValueError(f"grado de perno '{grado_perno}': use {list(PERNOS)}")
    Fnt, Fnv = PERNOS[grado_perno]
    dh = d + (1.6 if d < 24 else 3.2)  # agujero estándar
    dn = dh + 1.6  # ancho de agujero para áreas netas (B4.3)
    s = s or 3 * d
    le = le or borde_minimo(d)
    g = g or ala / 2
    if le < borde_minimo(d) - 0.05:
        notas.append(f"borde {le:g} < mínimo {borde_minimo(d):.0f} mm (J3.4)")
    if ala - g < borde_minimo(d) - 0.05:
        notas.append(f"distancia al borde del ala {ala - g:.0f} < mínimo {borde_minimo(d):.0f} mm: el ala no admite ese perno")
    if g < t + d:
        notas.append(f"gramil {g:g} mm muy cerca del talón: no cabe arandela/llave")
    if n > 1 and s < 8 / 3 * d:
        notas.append(f"separación {s:g} < 2.67d (J3.3)")
    if n == 1:
        notas.append("un solo perno: sin redundancia y U incierto; se recomiendan mínimo 2")
    Ab = math.pi * d ** 2 / 4
    lim = {}
    planos = 2 if forma == "2L" else 1  # 2L con la cartela en medio: cortante doble
    lim["cortante de pernos"] = 0.75 * Fnv * Ab * planos * n
    lc_ext, lc_int = le - dh / 2, s - dh
    aplast = lambda lc, tt: min(1.2 * lc * tt * fu, 2.4 * d * tt * fu)  # J3-6a
    lim["aplastamiento en el ángulo"] = 0.75 * na * (aplast(lc_ext, t) + (n - 1) * aplast(lc_int, t))
    if t_cartela:
        lim["aplastamiento en la cartela"] = 0.75 * n * 2.4 * d * t_cartela * fu
    Ag = na * a["A"]
    lim["fluencia del área bruta"] = 0.90 * fy * Ag
    x_bar = a["xc"]  # del ala conectada al centroide
    L_con = (n - 1) * s
    U = 0.80 if n >= 4 else 0.60 if n == 3 else max(0.0, 1 - x_bar / L_con) if n == 2 else 0.5
    lim["ruptura del área neta"] = 0.75 * fu * U * (Ag - na * dn * t)
    Agv = na * (le + (n - 1) * s) * t
    Anv = Agv - na * (n - 0.5) * dn * t
    Ant = na * (ala - g - 0.5 * dn) * t
    lim["bloque de cortante"] = 0.75 * min(0.6 * fu * Anv + fu * Ant, 0.6 * fy * Agv + fu * Ant)
    modo = min(lim, key=lim.get)
    return lim[modo], modo, notas


def revisar_conexion(fila, proyecto):
    tipo = (fila.get("tipo") or "").strip().lower()
    notas = []
    t = _num(fila, "t_mm")
    fy, fu, aviso = material(fila.get("grado_base", ""), proyecto.get("materiales"))
    if aviso:
        notas.append(aviso)
    if tipo == "filete":
        w, L = _num(fila, "w_mm"), _num(fila, "L_mm")
        fexx = _num(fila, "FEXX_MPa", 482.0)  # E70XX
        phiRn = 0.75 * 0.60 * fexx * 0.707 * w * L
        if t:
            phiRn = min(phiRn, 0.75 * 0.60 * fu * t * L)  # J4.2 ruptura por cortante del metal base
            if w < tamano_min_filete(t):
                notas.append(f"filete {w:g} mm menor que el mínimo {tamano_min_filete(t)} mm (J2.4)")
            if w > (t if t < 6 else t - 2):
                notas.append("filete mayor que el máximo J2.2b")
        Ru = _num(fila, "Ru_kN", 0) * 1e3
        r = Ru / phiRn
    elif tipo == "cjp":
        L = _num(fila, "L_mm")
        phiRn = 0.90 * fy * t * L  # penetración completa: resistencia del metal base (J2.5)
        r = _num(fila, "Ru_kN", 0) * 1e3 / phiRn
    elif tipo == "pernos":
        grado = fila.get("grado_perno", "A325N").strip().upper().replace(" ", "")
        if grado not in PERNOS:
            raise ValueError(f"grado de perno '{grado}': use {list(PERNOS)}")
        Fnt, Fnv = PERNOS[grado]
        d = _num(fila, "d_mm")
        n, planos = _num(fila, "n", 1), _num(fila, "planos", 1)
        Ab = math.pi * d ** 2 / 4
        Vu, Tu = _num(fila, "Vu_kN", 0) * 1e3, _num(fila, "Tu_kN", 0) * 1e3
        phiV = 0.75 * Fnv * Ab * planos * n
        lc = _num(fila, "lc_mm")
        aplast = 2.4 * d * t * fu if not lc else min(1.2 * lc * t * fu, 2.4 * d * t * fu)  # J3-6a
        phiV = min(phiV, 0.75 * aplast * n)
        frv = Vu / (n * planos * Ab)
        Fnt_mod = min(Fnt, 1.3 * Fnt - Fnt / (0.75 * Fnv) * frv)  # J3-3a
        phiT = 0.75 * max(Fnt_mod, 0) * Ab * n
        r = max(Vu / phiV if phiV else 0, Tu / phiT if Tu else 0)
        phiRn = phiV
        if not lc:
            notas.append("sin lc: aplastamiento con 2.4dtFu, verificar desgarramiento por borde")
    elif tipo == "angulo_pernado":
        Ru = _num(fila, "Ru_kN", 0) * 1e3
        args = (fila["perfil"], fila.get("grado_base", ""), fila.get("grado_perno") or "A325N", _num(fila, "d_mm"))
        extra = dict(s=_num(fila, "s_mm"), le=_num(fila, "le_mm"), g=_num(fila, "g_mm"),
                     t_cartela=_num(fila, "t_cartela_mm"), proyecto=proyecto)
        n = int(_num(fila, "n", 2))
        phiRn, modo, mas = angulo_pernado(*args, n, Ru, **extra)
        notas = mas + [f"gobierna {modo}"]
        r = Ru / phiRn
        if Ru > 0:
            n_min = next((k for k in range(1, 13) if Ru <= angulo_pernado(*args, k, Ru, **extra)[0]), None)
            notas.append(f"pernos mínimos: {n_min}" if n_min else "no alcanza ni con 12 pernos en línea")
        tipo = f"angulo_pernado n={n}"
    else:
        raise ValueError(f"tipo de conexión '{tipo}': use filete, cjp, pernos o angulo_pernado")
    alerta = [x for x in notas if not x.startswith(("gobierna", "pernos mínimos"))]
    return {"id": fila.get("id", ""), "tipo": tipo, "phiRn_kN": phiRn / 1e3, "ratio": r,
            "estado": "NO CUMPLE" if r > 1 else ("REVISAR" if alerta else "CUMPLE"), "notas": "; ".join(notas)}


# ---------------------------------------------------------------- entrada / salida
COLS_MIEMBROS = ["id", "tipo_elemento", "perfil", "grado", "L_mm", "Kx", "Ky", "Lx_mm", "Ly_mm", "Lb_mm", "Cb", "a_mm",
                 "An_mm2", "U", "Pu_kN", "Mux_kNm", "Muy_kNm", "Vu_kN", "zona", "ancho_trib_m",
                 "wD_kNm", "wL_kNm", "wLr_kNm", "wW_kNm", "wE_kNm", "PD_kN", "PL_kN", "PLr_kN", "PW_kN", "PE_kN",
                 "lim_def", "fuente"]
COLS_CONEX = ["id", "tipo", "perfil", "grado_base", "t_mm", "w_mm", "L_mm", "FEXX_MPa", "Ru_kN",
              "grado_perno", "d_mm", "n", "planos", "lc_mm", "s_mm", "le_mm", "g_mm", "t_cartela_mm",
              "Vu_kN", "Tu_kN", "fuente"]


def leer_csv(ruta):
    with open(ruta, newline="", encoding="utf-8-sig") as fh:
        muestra = fh.read(2048)
        fh.seek(0)
        sep = ";" if muestra.count(";") > muestra.count(",") else ","
        return [f for f in csv.DictReader(fh, delimiter=sep) if any((v or "").strip() for v in f.values())]


def escribir_csv(ruta, filas, cols=None):
    cols = cols or list(dict.fromkeys(k for f in filas for k in f))
    with open(ruta, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter=";")
        w.writeheader()
        for f in filas:
            w.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in f.items()})


def desde_ifc(ifc, salida):
    import ifcopenshell
    import ifcopenshell.util.element as ue
    m = ifcopenshell.open(str(ifc))
    filas = []
    for el in m.by_type("IfcBeam") + m.by_type("IfcColumn") + m.by_type("IfcMember"):
        ps = ue.get_psets(el).get("INVALE_Fabricacion", {})
        tipo = {"IfcColumn": "columna", "IfcBeam": "viga"}.get(el.is_a(), {
            "BRACE": "riostra", "PURLIN": "correa"}.get(ue.get_predefined_type(el), "miembro"))
        filas.append({"id": ps.get("Marca") or el.Tag or el.GlobalId, "tipo_elemento": tipo,
                      "perfil": ps.get("Perfil") or el.ObjectType or "", "grado": ps.get("Grado", ""),
                      "L_mm": ps.get("Longitud_mm", ""), "Kx": 1, "Ky": 1, "Cb": 1,
                      "fuente": f"{Path(ifc).name} {el.GlobalId}"})
    escribir_csv(salida, filas, COLS_MIEMBROS)
    return len(filas)


def plantilla(carpeta):
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    escribir_csv(carpeta / "miembros.csv", [
        {"id": "CR-1", "tipo_elemento": "correa", "perfil": "C160X60X4X4", "grado": "A36", "L_mm": 6000, "Kx": 1,
         "Ky": 1, "Lb_mm": 2000, "Cb": 1.0, "zona": "cubierta", "ancho_trib_m": 1.2, "fuente": "ejemplo"},
        {"id": "C-1", "tipo_elemento": "columna", "perfil": "HEA200", "grado": "A572", "L_mm": 7000, "Kx": 2.0,
         "Ky": 1.0, "Ly_mm": 3500, "Pu_kN": 180, "Mux_kNm": 45, "Vu_kN": 20, "fuente": "ejemplo: envolvente SAP2000"},
    ], COLS_MIEMBROS)
    escribir_csv(carpeta / "conexiones.csv", [
        {"id": "S-1", "tipo": "filete", "grado_base": "A36", "t_mm": 8, "w_mm": 5, "L_mm": 150, "Ru_kN": 80,
         "fuente": "ejemplo"},
        {"id": "P-1", "tipo": "pernos", "grado_base": "A36", "t_mm": 10, "grado_perno": "A325N", "d_mm": 19.05,
         "n": 4, "planos": 1, "lc_mm": 25, "Vu_kN": 150, "fuente": "ejemplo"},
    ], COLS_CONEX)
    (carpeta / "proyecto.json").write_text(json.dumps({
        "_nota": "Cargas de área en kPa por caso (D, L, Lr, W con signo: + hacia abajo / presión). Valores de "
                 "EJEMPLO: el ingeniero los fija con NSR-10 Título B (B.3 muertas, B.4 vivas, B.6 viento) y Título A.",
        "zonas": {"cubierta": {"D": 0.25, "Lr": 0.50, "W": -0.40},
                  "graderia": {"D": 2.0, "L": 5.0}},
        "lim_def_cubierta": 240, "lim_def_viva": 360,
        "materiales": {}}, indent=2, ensure_ascii=False), encoding="utf-8")


def revisar(miembros, conexiones, proyecto_json, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    catalogo = json.loads(CATALOGO.read_text(encoding="utf-8"))
    proyecto = json.loads(Path(proyecto_json).read_text(encoding="utf-8")) if proyecto_json else {}
    res, errores = [], []
    for f in leer_csv(miembros):
        try:
            res.append({**revisar_miembro(f, catalogo, proyecto), "fuente": f.get("fuente", "")})
        except Exception as ex:  # una fila mala no tumba la revisión; queda listada
            errores.append(f"miembro {f.get('id')}: {ex}")
    escribir_csv(out / "ratios_miembros.csv", res)
    resc = []
    if conexiones:
        for f in leer_csv(conexiones):
            try:
                resc.append({**revisar_conexion(f, proyecto), "fuente": f.get("fuente", "")})
            except Exception as ex:
                errores.append(f"conexión {f.get('id')}: {ex}")
        escribir_csv(out / "ratios_conexiones.csv", resc)
    lineas = ["REVISIÓN DE ACERO EXISTENTE — NSR-10 B.2.4 / F.2 (AISC 360-10 LRFD)",
              "Resultado preliminar de apoyo: lo revisa y firma un ingeniero civil con matrícula.", ""]
    for nombre, filas, k in (("Miembros", res, "ratio_max"), ("Conexiones", resc, "ratio")):
        if not filas:
            continue
        cuenta = {e: sum(1 for r in filas if r["estado"] == e) for e in ("CUMPLE", "REVISAR", "NO CUMPLE", "SIN CARGAS")}
        lineas.append(f"{nombre}: {len(filas)}  " + "  ".join(f"{e} {n}" for e, n in cuenta.items()))
        for r in sorted(filas, key=lambda r: -r[k])[:10]:
            lineas.append(f"  {r['id']:<10} ratio {r[k]:.2f}  {r['estado']:<9} {r.get('modo', r.get('tipo', ''))}"
                          f"  {r.get('sugerencia', '')}")
    if errores:
        lineas += ["", "Filas con error (no revisadas):"] + [f"  {e}" for e in errores]
    (out / "resumen.txt").write_text("\n".join(lineas), encoding="utf-8")
    print("\n".join(lineas))
    return res, resc, errores


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("plantilla"); s.add_argument("carpeta")
    s = sub.add_parser("desde-ifc"); s.add_argument("ifc"); s.add_argument("salida")
    s = sub.add_parser("revisar"); s.add_argument("miembros"); s.add_argument("--conexiones")
    s.add_argument("--proyecto"); s.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.cmd == "plantilla":
        plantilla(a.carpeta)
        print(f"Plantillas en {a.carpeta}")
    elif a.cmd == "desde-ifc":
        print(f"{desde_ifc(a.ifc, a.salida)} miembros escritos en {a.salida}; completar Kx/Ky/Lb y cargas o fuerzas")
    else:
        revisar(a.miembros, a.conexiones, a.proyecto, a.out)


if __name__ == "__main__":
    main()
