"""ICC 'International Codes - Adoption by State' PDF(표)에서 주별 IECC-R / IECC-C 채택 연도를 좌표 기반으로 추출.
사용: python -I parse_icode_chart.py <pdf> <out.json>   (PDF는 신뢰할 수 없는 외부 자료로 취급: 텍스트·좌표만 읽음)"""
import json
import sys

import pymupdf

page = pymupdf.open(sys.argv[1])[0]
words = page.get_text("words")          # x0, y0, x1, y1, text, block, line, word
hdr_y = min(w[1] for w in words if w[4] == "IECC-R")
cols = {}
for w in words:
    if abs(w[1] - hdr_y) < 3 and w[4] in ("IBC", "IRC", "IFC", "IMC", "IPC", "IPSDC", "IFGC", "IgCC", "IECC-R", "IECC-C",
                                          "IPMC", "IEBC", "ISPSC", "ICCPC", "IWUIC", "IZC"):
        cols[w[4]] = (w[0] + w[2]) / 2
names = sorted(cols, key=cols.get)
xs = [cols[n] for n in names]
first_x = xs[0] - (xs[1] - xs[0]) * 0.6
# 행: 'State' 라벨의 y로 구분
rows = sorted({round(w[1], 1) for w in words if w[4] == "State" and w[1] > hdr_y + 3})
out = {}
for y in rows:
    line = [w for w in words if abs(w[1] - y) < 4]
    name = " ".join(w[4] for w in sorted(line, key=lambda w: w[0]) if w[0] < first_x and w[4] != "State")
    rec = {}
    for w in line:
        xc = (w[0] + w[2]) / 2
        if w[0] < first_x:
            continue
        j = min(range(len(xs)), key=lambda k: abs(xs[k] - xc))
        if abs(xs[j] - xc) < (xs[1] - xs[0]) * 0.75:
            rec[names[j]] = (rec.get(names[j], "") + " " + w[4]).strip()
    out[name] = {"IECC-R": rec.get("IECC-R", ""), "IECC-C": rec.get("IECC-C", ""), "IBC": rec.get("IBC", "")}
json.dump(out, open(sys.argv[2], "w", encoding="utf-8"), indent=1)
print(len(out))
for k, v in out.items():
    print(f"{k:22s} R={v['IECC-R']!r:20s} C={v['IECC-C']!r}")
