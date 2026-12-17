"""Generic 1D/2D cutting-stock optimizer and commercial purchase-order Excel generator.

Reads a structured steel BOM workbook (columns: Codigo, Material, Son:, Cant,
LARGO, ANCHO, Peso Tot), performs real 1D bar nesting (First-Fit Decreasing)
and 2D sheet shelf-packing across commercial steel formats, and outputs a clean
purchasing workbook with AutoFilter and utilization metrics.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


SHEET_FORMATS_MM = (
    (2440.0, 1220.0),
    (3000.0, 1500.0),
    (6000.0, 1500.0),
)


def pack_1d_ffd(lengths_mm: list[float], stock_mm: float, kerf_mm: float = 5.0) -> tuple[int, list[float]]:
    """Return required stock bars and remaining oversized lengths (> stock_mm)."""
    pieces = sorted(lengths_mm, reverse=True)
    bins: list[float] = []
    oversized: list[float] = []
    for p in pieces:
        if p <= 0:
            continue
        if p > stock_mm:
            oversized.append(p)
            continue
        placed = False
        for i, used in enumerate(bins):
            need = p if used == 0 else p + kerf_mm
            if used + need <= stock_mm:
                bins[i] += need
                placed = True
                break
        if not placed:
            bins.append(p)
    return len(bins), oversized


def pack_2d_shelf(
    rects_mm: list[tuple[float, float]],
    sheet_w: float,
    sheet_h: float,
    gap_mm: float = 10.0,
    trim_mm: float = 15.0,
) -> tuple[int, list[tuple[float, float]]]:
    """Pack rectangular plate blanks onto full commercial sheets using shelf packing."""
    usable_w = sheet_w - 2.0 * trim_mm
    usable_h = sheet_h - 2.0 * trim_mm
    normalized: list[tuple[float, float]] = []
    oversized: list[tuple[float, float]] = []

    for a, b in rects_mm:
        if a <= 0 or b <= 0:
            continue
        options = []
        if a <= usable_w and b <= usable_h:
            options.append((a, b))
        if b <= usable_w and a <= usable_h:
            options.append((b, a))
        if not options:
            oversized.append((a, b))
        else:
            options.sort(key=lambda x: x[1])
            normalized.append(options[0])

    normalized.sort(key=lambda x: (-x[1], -x[0]))
    sheets: list[dict] = []
    for rw, rh in normalized:
        placed = False
        for sh in sheets:
            for shelf in sh["shelves"]:
                add_w = rw if shelf["w"] == 0 else gap_mm + rw
                if rh <= shelf["h"] and shelf["w"] + add_w <= usable_w:
                    shelf["w"] += add_w
                    placed = True
                    break
            if placed:
                break
            used_h = sum(s["h"] for s in sh["shelves"]) + gap_mm * len(sh["shelves"])
            if used_h + rh <= usable_h:
                sh["shelves"].append({"h": rh, "w": rw})
                placed = True
                break
        if not placed:
            sheets.append({"shelves": [{"h": rh, "w": rw}]})

    return len(sheets), oversized


def classify_code(code: str) -> str:
    cu = code.upper()
    if cu.startswith("LHR") or "LAM" in cu:
        return "PLATE"
    if cu.startswith(("TC", "TT", "PER", "TUE")):
        return "HARDWARE"
    if cu.startswith(("HEA", "IPE", "WF", "W")) and not cu.startswith("VR"):
        return "BEAM"
    return "LINEAR_6M"  # Tubes (TER/TR), angles (ANG/AG), bars/rods (VR/VAR)


def build_purchase_workbook(
    bom_xlsx: Path,
    sheet_name: str,
    out_xlsx: Path,
    tube_len_mm: float,
    beam_len_mm: float,
    kerf_mm: float,
) -> None:
    wb = openpyxl.load_workbook(bom_xlsx, data_only=True)
    if sheet_name not in wb.sheetnames:
        raise ValueError(f"Hoja '{sheet_name}' no encontrada en {bom_xlsx}. Disponibles: {wb.sheetnames}")
    ws = wb[sheet_name]

    # Locate header row dynamically (contains Codigo / Material)
    hdr_row = None
    col_map: dict[str, int] = {}
    for r in range(1, min(20, ws.max_row + 1)):
        row_vals = {str(ws.cell(r, c).value or "").strip().lower(): c for c in range(1, ws.max_column + 1)}
        if "codigo" in row_vals and "material" in row_vals:
            hdr_row = r
            col_map = row_vals
            break
    if hdr_row is None:
        raise ValueError("No se encontró fila de encabezados con 'Codigo' y 'Material'.")

    c_mk = next((col_map[k] for k in ("marca",) if k in col_map), 1)
    c_son = next((col_map[k] for k in ("son:", "son") if k in col_map), 2)
    c_cant = next((col_map[k] for k in ("cant", "cantidad") if k in col_map), 4)
    c_mat = col_map["material"]
    c_cod = col_map["codigo"]
    c_l = col_map["largo"]
    c_w = col_map["ancho"]
    c_kg = next((col_map[k] for k in ("peso tot", "peso total", "peso") if k in col_map), 12)

    grouped_items: dict[str, list[tuple[float, float, int]]] = defaultdict(list)
    net_kg_by_code: dict[str, float] = defaultdict(float)
    desc_by_code: dict[str, str] = {}

    for r in range(hdr_row + 1, ws.max_row + 1):
        mk = ws.cell(r, c_mk).value
        cod = str(ws.cell(r, c_cod).value or "").strip()
        if not cod or (mk and str(mk).upper().startswith("TOTAL")):
            continue
        son = int(round(float(ws.cell(r, c_son).value or 1)))
        cant = int(round(float(ws.cell(r, c_cant).value or 1)))
        qty = max(son * cant, 0)
        l_mm = float(ws.cell(r, c_l).value or 0.0) * 1000.0
        w_mm = float(ws.cell(r, c_w).value or 0.0) * 1000.0
        kg = float(ws.cell(r, c_kg).value or 0.0)
        mat = str(ws.cell(r, c_mat).value or "").strip()

        desc_by_code.setdefault(cod, mat)
        grouped_items[cod].append((l_mm, w_mm, qty))
        net_kg_by_code[cod] += kg
    wb.close()

    output_rows: list[tuple] = []
    for cod in sorted(grouped_items.keys()):
        kind = classify_code(cod)
        mat = desc_by_code[cod]
        net_kg = round(net_kg_by_code[cod], 2)

        if kind == "HARDWARE":
            tot_qty = sum(q for _, _, q in grouped_items[cod])
            output_rows.append(("Pernería / Tuerca", mat, "Unidad", tot_qty, net_kg, net_kg, cod, "Cantidad neta exacta"))
        elif kind == "PLATE":
            rects = [(L, W) for L, W, q in grouped_items[cod] for _ in range(q)]
            # Parse thickness from LHRx code if present
            num = "".join(ch for ch in cod if ch.isdigit() or ch == ".")
            t_mm = float(num) if num else 0.0
            chosen_fmt = None
            chosen_qty = 0
            alt_notes = []
            for sw, sh in SHEET_FORMATS_MM:
                n_sh, ov = pack_2d_shelf(rects, sw, sh)
                if not ov:
                    if chosen_fmt is None:
                        chosen_fmt = (sw, sh)
                        chosen_qty = n_sh
                    else:
                        alt_notes.append(f"Alt. {n_sh} de {int(sw)}x{int(sh)}")
            if chosen_fmt is None:
                chosen_fmt = SHEET_FORMATS_MM[-1]
                chosen_qty = 1
                alt_notes.append("Piezas superan formato 6.000x1.500 (revisar empalme)")
            sw, sh = chosen_fmt
            largo_str = f"{int(sw):,} x {int(sh):,}".replace(",", ".")
            comm_kg = round(chosen_qty * (sw / 1000.0) * (sh / 1000.0) * t_mm * 7.85, 2) if t_mm > 0 else net_kg
            output_rows.append(("Lámina HR", mat, largo_str, chosen_qty, net_kg, comm_kg, cod, "; ".join(alt_notes) or "Formato estándar"))
        else:
            lens = [L for L, _, q in grouped_items[cod] for _ in range(q)]
            max_l = max(lens) if lens else 0.0
            tot_m = sum(lens) / 1000.0
            stock = beam_len_mm if (kind == "BEAM" and (max_l > tube_len_mm or tot_m > tube_len_mm / 1000.0)) else tube_len_mm
            n_bars, ov = pack_1d_ffd(lens, stock, kerf_mm=kerf_mm)
            if ov and stock < beam_len_mm:
                stock = beam_len_mm
                n_bars, ov = pack_1d_ffd(lens, stock, kerf_mm=kerf_mm)
            kg_per_m = (net_kg / tot_m) if tot_m > 0 else 0.0
            comm_kg = round(n_bars * (stock / 1000.0) * kg_per_m, 2)
            note = f"Longitud total piezas {tot_m:.2f} m (máx. {max_l:.0f} mm)"
            if ov:
                note = f"ATENCIÓN: {len(ov)} piezas exceden {int(stock)} mm; {note}"
            desc_lbl = "Viga Laminada" if kind == "BEAM" else "Perfil / Tubo / Varilla"
            output_rows.append((desc_lbl, mat, int(stock), n_bars, net_kg, comm_kg, cod, note))

    out_wb = openpyxl.Workbook()
    ws_out = out_wb.active
    ws_out.title = "Resumen Pedido OC"

    gold = PatternFill("solid", fgColor="FFC000")
    blue = PatternFill("solid", fgColor="9BC2E6")
    sup_hdr = PatternFill("solid", fgColor="16222E")
    sup_bg = PatternFill("solid", fgColor="F8FAFC")
    tot_fill = PatternFill("solid", fgColor="E2EFDA")
    thin = Side(border_style="thin", color="595959")
    bdr = Border(left=thin, right=thin, top=thin, bottom=thin)

    for j, h in enumerate(("Descripcion", "Especificacion", "Largo 1", "Cant\nPieza"), 1):
        c = ws_out.cell(1, j, h)
        c.font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        c.fill = gold
        c.border = bdr
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for j, h in enumerate(("Peso Neto (kg)", "Peso Comercial (kg)", "Aprovech. (%)", "Código", "Nota de Corte"), 6):
        c = ws_out.cell(1, j, h)
        c.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        c.fill = sup_hdr
        c.border = bdr
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws_out.row_dimensions[1].height = 34

    for i, row in enumerate(output_rows, start=2):
        desc, mat, largo_v, qty, net_kg, comm_kg, cod, note = row
        for j, val in enumerate((desc, mat, largo_v, qty), 1):
            c = ws_out.cell(i, j, val)
            c.font = Font(name="Calibri", size=10.5)
            c.fill = blue
            c.border = bdr
            c.alignment = Alignment(horizontal=("left" if j <= 2 else "right"), vertical="center")
            if j >= 3 and isinstance(val, (int, float)):
                c.number_format = "#,##0"

        c6 = ws_out.cell(i, 6, net_kg)
        c7 = ws_out.cell(i, 7, comm_kg)
        c8 = ws_out.cell(i, 8, f"=IF(G{i}>0,F{i}/G{i},0)")
        c9 = ws_out.cell(i, 9, cod)
        c10 = ws_out.cell(i, 10, note)
        c6.number_format = "#,##0.00"
        c7.number_format = "#,##0.00"
        c8.number_format = "0.0%"
        c9.alignment = Alignment(horizontal="center", vertical="center")
        for c in (c6, c7, c8, c9, c10):
            c.font = Font(name="Calibri", size=9.5, color="16222E")
            c.fill = sup_bg
            c.border = bdr

    last_r = 1 + len(output_rows)
    ws_out.auto_filter.ref = f"A1:D{last_r}"

    tr = last_r + 1
    ws_out.cell(tr, 1, "TOTAL PEDIDO").font = Font(name="Calibri", size=10.5, bold=True)
    ws_out.cell(tr, 6, f"=SUM(F2:F{last_r})").number_format = "#,##0.00"
    ws_out.cell(tr, 7, f"=SUM(G2:G{last_r})").number_format = "#,##0.00"
    ws_out.cell(tr, 8, f"=F{tr}/G{tr}").number_format = "0.0%"
    for j in (1, 2, 3, 4, 6, 7, 8, 9, 10):
        ws_out.cell(tr, j).fill = tot_fill
        ws_out.cell(tr, j).border = bdr
        if j >= 6:
            ws_out.cell(tr, j).font = Font(name="Calibri", size=9.5, bold=True)

    for idx_c, w in {1: 28, 2: 34, 3: 15, 4: 11, 5: 2.5, 6: 16, 7: 19, 8: 13, 9: 14, 10: 48}.items():
        ws_out.column_dimensions[get_column_letter(idx_c)].width = w

    out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    out_wb.save(out_xlsx)
    print(f"Generated purchase summary ({len(output_rows)} items) -> {out_xlsx}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Optimiza cortes 1D/2D desde un Excel BOM y genera tabla de Orden de Compra."
    )
    parser.add_argument("--bom-xlsx", required=True, type=Path, help="Ruta al Excel BOM de entrada")
    parser.add_argument("--sheet", default="análisis de materiales", help="Nombre de la hoja BOM")
    parser.add_argument("--out-xlsx", required=True, type=Path, help="Ruta del Excel de salida")
    parser.add_argument("--tube-len", type=float, default=6000.0, help="Largo estándar tubos/ángulos/varillas en mm")
    parser.add_argument("--beam-len", type=float, default=12000.0, help="Largo estándar vigas laminadas en mm")
    parser.add_argument("--kerf", type=float, default=5.0, help="Espesor de corte de sierra en mm")
    args = parser.parse_args()

    build_purchase_workbook(
        args.bom_xlsx,
        args.sheet,
        args.out_xlsx,
        tube_len_mm=args.tube_len,
        beam_len_mm=args.beam_len,
        kerf_mm=args.kerf,
    )


if __name__ == "__main__":
    main()
