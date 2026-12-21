"""Autoverificación de analisis_portico.py contra cálculos a mano. Imprime OK."""
import math
import tempfile
from pathlib import Path

import analisis_portico as ap
import revision_acero as ra


def cerca(a, b, tol, msg):
    assert abs(a / b - 1) <= tol, f"{msg}: {a:.5g} vs {b:.5g}"


IPE300 = ra.propiedades("I", {"h": 300, "b": 150, "tw": 7.1, "tf": 10.7})

# 1. Viga simplemente apoyada IPE300, L = 6 m, wD = 10 kN/m, sin peso propio, eje X
viga = {"nudos": {"A": [0, 0, 3000], "B": [6000, 0, 3000]},
        "barras": [{"id": "V", "ni": "A", "nj": "B", "perfil": "IPE300", "grado": "A572", "tipo_elemento": "viga",
                    "Lb_mm": 6000}],
        "apoyos": {"A": [True, True, True, True, False, False], "B": [False, True, True, False, False, False]},
        "cargas_barra": [{"caso": "D", "barra": "V", "dir": "Z", "w_kNm": -10}], "peso_propio": False}
r = ap.analizar(viga)
b = r["barras"][0]
cerca(b["Mux_kNm"], 1.4 * 10 * 6 ** 2 / 8, 1e-3, "momento 1.4D")
cerca(b["Vu_kN"], 1.4 * 10 * 6 / 2, 1e-3, "cortante 1.4D")
delta = 5 * 10 * 6000 ** 4 / (384 * ra.E * IPE300["Ix"])
cerca(b["delta_servicio_mm"], delta, 0.01, "deflexión 5wL4/384EI")
assert abs(r["desplazamientos_mm"]["servicio D+L+Lr"]["A"][2]) < 1e-6, "apoyo sin descenso"
cerca(sum(v[2] for v in (r["reacciones_kN"]["A"]["B.2.4-1 1.4D"], r["reacciones_kN"]["B"]["B.2.4-1 1.4D"])),
      1.4 * 10 * 6, 1e-3, "suma de reacciones")
# la misma viga girada al eje Y da lo mismo (cambio de ejes Z-arriba -> PyNite)
viga_y = {**viga, "nudos": {"A": [0, 0, 3000], "B": [0, 6000, 3000]},
          "apoyos": {"A": [True, True, True, False, True, False], "B": [True, False, True, False, False, False]}}
cerca(ap.analizar(viga_y)["barras"][0]["Mux_kNm"], 1.4 * 10 * 6 ** 2 / 8, 1e-3, "viga en Y")

# 2. Columna en voladizo HEA200, H = 4 m, empotrada, H_W = 10 kN en la punta: M base = 1.6 * 10 * 4 = 64 kNm
col = {"nudos": {"B": [0, 0, 0], "T": [0, 0, 4000]},
       "barras": [{"id": "C", "ni": "B", "nj": "T", "perfil": "HEA200", "grado": "A572", "tipo_elemento": "columna",
                   "Kx": 2.0, "Ky": 2.0}],
       "apoyos": {"B": "empotrado"},
       "cargas_nudo": [{"caso": "W", "nudo": "T", "dir": "X", "P_kN": 10}], "peso_propio": False}
r = ap.analizar(col)
b = r["barras"][0]
cerca(b["Mux_kNm"], 64, 1e-3, "voladizo 1.6W")
HEA200 = ra.propiedades("I", {"h": 190, "b": 200, "tw": 6.5, "tf": 10})
cerca(r["desplazamientos_mm"]["B.2.4-4 1.6W"]["T"][0], 1.6 * 10e3 * 4000 ** 3 / (3 * ra.E * HEA200["Ix"]), 0.01,
      "flecha voladizo PL3/3EI")

# 3. P-Delta: misma columna con P = 0.2 Pe -> M base ~ M1 / (1 - P/Pe) (Pe del voladizo, K = 2)
Pe = math.pi ** 2 * ra.E * HEA200["Ix"] / (2 * 4000) ** 2 / 1e3  # kN
col_p = {**col, "cargas_nudo": col["cargas_nudo"] + [{"caso": "W", "nudo": "T", "dir": "Z", "P_kN": -0.2 * Pe / 1.6}]}
rl = ap.analizar(col_p)["barras"][0]["Mux_kNm"]
rp = ap.analizar(col_p, pdelta=True)["barras"][0]["Mux_kNm"]
cerca(rp / rl, 1 / (1 - 0.2), 0.05, "amplificación P-Delta")

# 4. Ejemplo completo (nave con arriostramiento solo-tensión) corre y escribe resultados
with tempfile.TemporaryDirectory() as d:
    import json
    modelo = json.loads(ap.ejemplo(d).read_text(encoding="utf-8"))
    r = ap.analizar(modelo)
    assert len(r["barras"]) == len(modelo["barras"])
    assert all(x["ratio_max"] < 1 for x in r["barras"]), [(x["id"], x["ratio_max"]) for x in r["barras"]]
    assert r["diagramas"]["V1-0"]["Mz_kNm"] and len(r["diagramas"]["V1-0"]["Mz_kNm"]) == ap.N_PUNTOS
print("OK")
