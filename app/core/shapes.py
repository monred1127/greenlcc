"""건물 평면 형상 생성(직사각형·L자·U자·사용자 다각형)과 3D 모델(STL) 형상 분석.

- 평면은 지역좌표(m)의 반시계방향 다각형이며 장변이 x축(동서 방향)이다. 건물 방향(orientation, 시계방향 +°)은 별도로 적용한다.
- STL에는 재료·공간 용도·열적 구역·창호 정보가 없으므로 외곽 형상(평면·높이·체적·외피면적)만 읽고 나머지는 사용자 입력/기본값으로 보완한다.
"""
import math

import numpy as np

SHAPES = {"rect": "직사각형 (Rectangle)", "L": "L자형 (L-shape)", "U": "U자형 (U-shape)", "custom": "사용자 평면 (3D 모델/좌표)"}
PERIM_DEPTH = 4.57      # 외주부 존 깊이(ASHRAE 90.1 Appendix G / DOE 프로토타입 관례)


def _area(poly):
    return 0.5 * sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1] for i in range(len(poly)))


def _scale_to(poly, area):
    a = abs(_area(poly))
    k = math.sqrt(area / a)
    return [(x * k, y * k) for x, y in poly]


def footprint(shape, area, aspect=1.5, params=None, custom=None):
    """목표 면적의 평면 다각형(CCW). params: L자 notch_x/notch_y, U자 court_w/court_d (0~0.8 비율)."""
    p = params or {}
    aspect = max(float(aspect or 1.5), 1.0)
    if shape == "custom" and custom and len(custom) >= 3:
        poly = [(float(x), float(y)) for x, y in custom]
        if _area(poly) < 0:
            poly = poly[::-1]
        x0, y0 = min(q[0] for q in poly), min(q[1] for q in poly)
        poly = [(x - x0, y - y0) for x, y in poly]
        return _scale_to(poly, area) if area else poly
    if shape == "L":
        nx, ny = min(max(p.get("notch_x", 0.5), 0.1), 0.8), min(max(p.get("notch_y", 0.5), 0.1), 0.8)
        L, W = aspect, 1.0
        poly = [(0, 0), (L, 0), (L, W * (1 - ny)), (L * (1 - nx), W * (1 - ny)), (L * (1 - nx), W), (0, W)]
        return _scale_to(poly, area)
    if shape == "U":
        cw, cd = min(max(p.get("court_w", 0.4), 0.1), 0.8), min(max(p.get("court_d", 0.6), 0.1), 0.8)
        L, W = aspect, 1.0
        a, b = L * (1 - cw) / 2, L * (1 + cw) / 2
        poly = [(0, 0), (L, 0), (L, W), (b, W), (b, W * (1 - cd)), (a, W * (1 - cd)), (a, W), (0, W)]
        return _scale_to(poly, area)
    L = math.sqrt(area * aspect)
    W = area / L
    return [(0.0, 0.0), (L, 0.0), (L, W), (0.0, W)]


def edges(poly):
    """[(p, q, 길이, 외향 법선 방위각°(북=0, 동=90; 지역좌표 +y=북))]"""
    out = []
    n = len(poly)
    for i in range(n):
        p, q = poly[i], poly[(i + 1) % n]
        dx, dy = q[0] - p[0], q[1] - p[1]
        ln = math.hypot(dx, dy)
        if ln < 1e-6:
            continue
        nx, ny = dy / ln, -dx / ln          # CCW 다각형의 외향 법선
        out.append((p, q, ln, math.degrees(math.atan2(nx, ny)) % 360))
    return out


def facades(poly, height, wwr):
    """[(방위각, 외벽 총면적, 창면적)] - 같은 방위는 합산."""
    acc = {}
    for _, _, ln, az in edges(poly):
        k = round(az, 1) % 360
        acc[k] = acc.get(k, 0.0) + ln * height
    return [(az, a, a * wwr) for az, a in sorted(acc.items())]


def cardinal(az):
    return ["N", "E", "S", "W"][int(((az + 45) % 360) // 90)]


def zone_polys(poly, dp=PERIM_DEPTH, single=False):
    """외주부(변마다 1존)·내주부 평면 분할. 반환: ({이름: 다각형}, {이름: 외기에 면한 변 index 집합}, 분할방식).
    마이터(mitre) 안쪽 오프셋이 단순 다각형으로 유지될 때만 분할하고, 폭이 좁거나 형상이 복잡하면 단일존."""
    from shapely.geometry import Polygon
    n = len(poly)
    P = Polygon(poly)
    whole = ({"A": list(poly)}, {"A": set(range(n))}, "single")
    if single or n > 12:
        return whole
    inner = P.buffer(-dp, join_style=2, mitre_limit=10.0)
    if inner.is_empty or inner.geom_type != "Polygon" or inner.area < 9.0 or len(inner.exterior.coords) - 1 != n:
        return whole
    if P.buffer(-(dp + 1.5), join_style=2).is_empty:
        return whole
    # 각 꼭짓점의 안쪽 대응점 = 인접 두 변의 오프셋 직선 교점
    E = edges(poly)
    if len(E) != n:
        return whole
    lines = []
    for p, q, ln, _ in E:
        dx, dy = (q[0] - p[0]) / ln, (q[1] - p[1]) / ln
        nx, ny = -dy, dx                     # 내향 법선(CCW)
        lines.append(((p[0] + nx * dp, p[1] + ny * dp), (dx, dy)))
    inn = []
    for i in range(n):
        (p1, d1), (p2, d2) = lines[i - 1], lines[i]
        den = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(den) < 1e-9:
            inn.append(p2)
            continue
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / den
        inn.append((p1[0] + d1[0] * t, p1[1] + d1[1] * t))
    core = Polygon(inn)
    if not core.is_valid or abs(core.area - inner.area) > 0.02 * P.area or _area(inn) <= 0:
        return whole
    polys, ext = {}, {}
    for i in range(n):
        quad = [poly[i], poly[(i + 1) % n], inn[(i + 1) % n], inn[i]]
        if not Polygon(quad).is_valid or _area(quad) <= 0.5:
            return whole
        polys[f"P{i}"], ext[f"P{i}"] = quad, {0}
    polys["C"], ext["C"] = inn, set()
    return polys, ext, "perimeter_core"


def triangulate(poly):
    """다각형 → 볼록 조각(삼각형) 목록. 볼록 사각형 이하는 그대로."""
    if len(poly) <= 4 and _convex(poly):
        return [list(poly)]
    import mapbox_earcut as earcut
    v = np.array(poly, dtype=np.float64)
    idx = earcut.triangulate_float64(v, np.array([len(poly)], dtype=np.uint32))
    tris = []
    for k in range(0, len(idx), 3):
        t = [poly[idx[k]], poly[idx[k + 1]], poly[idx[k + 2]]]
        if _area(t) < 0:
            t = t[::-1]
        if abs(_area(t)) > 1e-4:
            tris.append(t)
    return tris


def _convex(poly):
    n = len(poly)
    sgn = 0
    for i in range(n):
        a, b, c = poly[i], poly[(i + 1) % n], poly[(i + 2) % n]
        cr = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if abs(cr) > 1e-9:
            s = 1 if cr > 0 else -1
            if sgn and s != sgn:
                return False
            sgn = s
    return True


def bbox(poly):
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return max(xs) - min(xs), max(ys) - min(ys)


def mesh3d(poly, floors, h):
    """Plotly Mesh3d용 꼭짓점·면(압출 매스)과 층 구분선."""
    H = floors * h
    tris = triangulate(poly) if len(poly) > 3 else [list(poly)]
    xs, ys, zs, I, J, K = [], [], [], [], [], []

    def add(pts):
        b = len(xs)
        for x, y, z in pts:
            xs.append(x), ys.append(y), zs.append(z)
        for k in range(1, len(pts) - 1):
            I.append(b), J.append(b + k), K.append(b + k + 1)
    for t in tris:
        add([(x, y, H) for x, y in t])
        add([(x, y, 0.0) for x, y in t])
    n = len(poly)
    for i in range(n):
        p, q = poly[i], poly[(i + 1) % n]
        add([(p[0], p[1], 0), (q[0], q[1], 0), (q[0], q[1], H), (p[0], p[1], H)])
    lines = []
    for f in range(floors + 1):
        z = f * h
        lines.append(([p[0] for p in poly] + [poly[0][0]], [p[1] for p in poly] + [poly[0][1]], [z] * (n + 1)))
    return {"x": xs, "y": ys, "z": zs, "i": I, "j": J, "k": K, "lines": lines}


# ------------------------------------------------------------------ STL
UNIT_M = {"mm": 0.001, "cm": 0.01, "m": 1.0, "inch": 0.0254, "ft": 0.3048}


def guess_unit(extent_max):
    """모델 최대 치수(원시값)로 단위 추정: 건물 한 변을 3~300 m로 가정. 여러 단위가 가능하면 후보를 모두 반환."""
    ok = [u for u, k in UNIT_M.items() if 3.0 <= extent_max * k <= 300.0]
    pref = ["m", "mm", "inch", "cm", "ft"]
    ok.sort(key=pref.index)
    return ok or ["m"]


def analyze_stl(data, unit=None, up="z", floor_height=3.5):
    """STL 바이트 → 형상 분석 dict. unit=None이면 자동 추정(후보 표시). up: 'z'(SketchUp 기본) 또는 'y'."""
    import io

    import trimesh
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    rep = {"ok": False, "checks": [], "warnings": []}
    try:
        m = trimesh.load(io.BytesIO(data), file_type="stl", force="mesh")
    except Exception as e:
        rep["warnings"].append(f"STL을 읽지 못했습니다: {e!r}")
        return rep
    if m.faces is None or len(m.faces) < 4:
        rep["warnings"].append("면(face)이 4개 미만인 모델입니다.")
        return rep
    rep["n_faces"], rep["n_vertices"] = int(len(m.faces)), int(len(m.vertices))
    if up == "y":
        m.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, [1, 0, 0]))
        rep["checks"].append("축 방향: Y-up 모델로 지정되어 Z-up으로 회전함")
    ext_raw = m.extents
    cands = guess_unit(float(max(ext_raw)))
    u = unit or cands[0]
    rep["unit"], rep["unit_candidates"] = u, cands
    if not unit and len(cands) > 1:
        rep["warnings"].append(f"단위를 확정할 수 없습니다(가능 후보: {', '.join(cands)}). STL에는 단위 정보가 없으므로 내보낼 때 쓴 단위를 선택하세요.")
    m.apply_scale(UNIT_M[u])
    # 폐합·법선 검사와 자동 보정
    wt0 = bool(m.is_watertight)
    if not wt0:
        try:
            m.merge_vertices()
            trimesh.repair.fill_holes(m)
        except Exception:
            pass
    try:
        trimesh.repair.fix_normals(m)
    except Exception:
        pass
    wt = bool(m.is_watertight)
    rep["watertight"] = wt
    rep["checks"].append("표면 폐합(watertight): " + ("정상" if wt0 else ("자동 보정 후 정상" if wt else "열린 면 있음 - 체적은 외접 프리즘으로 추정")))
    rep["checks"].append("면 방향(법선): 일관성 자동 정리 수행" + ("" if (not wt or m.volume > 0) else " (체적 음수 → 뒤집음)"))
    if wt and m.volume < 0:
        m.invert()
    bodies = m.body_count if hasattr(m, "body_count") else 1
    if bodies > 1:
        rep["warnings"].append(f"분리된 덩어리 {bodies}개가 있습니다. 전체 외곽을 하나의 건물로 처리합니다(부속동·조경 요소는 삭제 후 내보내기 권장).")
    zmin = float(m.bounds[0][2])
    m.apply_translation([0, 0, -zmin])
    H = float(m.extents[2])
    # 평면: 삼각형의 수평 투영 합집합
    V, F = m.vertices, m.faces
    tri = V[F][:, :, :2]
    a2 = np.abs(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]))
    keep = a2 > 1e-6
    if keep.sum() > 60000:
        rep["warnings"].append("면이 매우 많아 평면 외곽을 볼록 껍질로 단순화했습니다.")
        from shapely.geometry import MultiPoint
        fp = MultiPoint(V[:, :2]).convex_hull
    else:
        fp = unary_union([Polygon(t).buffer(0.005) for t in tri[keep]]).buffer(-0.005)
    if fp.geom_type == "MultiPolygon":
        fp = max(fp.geoms, key=lambda g: g.area)
    if fp.is_empty or fp.area < 1.0:
        rep["warnings"].append("수평 투영 면적이 1 m² 미만입니다. 단위 또는 축 방향을 확인하세요.")
        return rep
    if len(fp.interiors) > 0:
        rep["warnings"].append("중정(평면 내부의 빈 공간)이 있습니다. 열해석 모델에서는 중정을 채운 외곽으로 단순화하고 면적만 보정합니다.")
    hole_area = sum(Polygon(r).area for r in fp.interiors)
    outer = Polygon(fp.exterior).simplify(max(0.15, 0.004 * math.sqrt(fp.area)), preserve_topology=True)
    pts = list(outer.exterior.coords)[:-1]
    if _area(pts) < 0:
        pts = pts[::-1]
    # 방위: 최소 외접 직사각형 장변을 x축에 맞춤. 모델의 +Y를 북으로 가정(SketchUp 녹색축)
    mrr = outer.minimum_rotated_rectangle
    c = list(mrr.exterior.coords)
    e1, e2 = (c[1][0] - c[0][0], c[1][1] - c[0][1]), (c[2][0] - c[1][0], c[2][1] - c[1][1])
    lg = e1 if math.hypot(*e1) >= math.hypot(*e2) else e2
    ang = math.degrees(math.atan2(lg[1], lg[0]))        # 장변의 x축 대비 반시계 각
    ang = (ang + 90) % 180 - 90                         # -90~90
    ca, sa = math.cos(math.radians(-ang)), math.sin(math.radians(-ang))
    rot = [(x * ca - y * sa, x * sa + y * ca) for x, y in pts]
    x0, y0 = min(p[0] for p in rot), min(p[1] for p in rot)
    rot = [(round(x - x0, 3), round(y - y0, 3)) for x, y in rot]
    Lb, Wb = bbox(rot)
    area_fp = abs(_area(rot)) - hole_area
    vol = float(m.volume) if wt else area_fp * H
    fa = m.area_faces
    nz = m.face_normals[:, 2]
    roof_area = float(fa[nz > 0.3].sum())
    bottom_area = float(fa[nz < -0.9].sum())
    env_area = float(fa.sum())
    wall_area = float(fa[np.abs(nz) <= 0.3].sum())
    prism = vol / max(area_fp * H, 1e-9)
    floors = max(1, int(round(H / floor_height)))
    rep.update(ok=True, length=Lb, width=Wb, height=H, footprint_area=area_fp, volume=vol, roof_area=roof_area,
               wall_area=wall_area, bottom_area=bottom_area, envelope_area=env_area, footprint_xy=rot,
               orientation=(-ang) % 360 if abs(ang) > 0.5 else 0.0, prism_ratio=prism, floors_est=floors,
               floor_height_est=H / floors, gfa_est=vol / max(H / floors, 1e-9), aspect=Lb / max(Wb, 1e-9),
               mesh={"x": V[:, 0].tolist(), "y": V[:, 1].tolist(), "z": (V[:, 2]).tolist(),
                     "i": F[:, 0].tolist(), "j": F[:, 1].tolist(), "k": F[:, 2].tolist()} if len(F) <= 40000 else None)
    rep["checks"].append(f"단위: {u} 적용 → 외곽 {Lb:.1f} × {Wb:.1f} × 높이 {H:.1f} m")
    rep["checks"].append("축 방향: Z-up, +Y=북 가정(SketchUp 기본 좌표). 실제 방위가 다르면 '건물 방향'을 수정하세요.")
    if prism < 0.85:
        rep["warnings"].append(f"체적이 외접 기둥(평면×높이)의 {prism * 100:.0f}%입니다(경사지붕·셋백·필로티 등). 열해석 모델은 같은 평면의 수직 압출체로 "
                               "단순화하고, 연면적은 체적÷층고로 추정합니다.")
    if H < 2.2:
        rep["warnings"].append("높이가 2.2 m 미만입니다. 단위 선택을 확인하세요.")
    rep["not_in_stl"] = ["창호 위치·면적(창면적비 입력 필요)", "재료·단열 성능", "공간 용도·열적 구역", "층 구획(높이÷층고로 추정)"]
    return rep


def box_stl(L, W, H):
    """테스트용 직육면체 STL(ASCII) 바이트."""
    import trimesh
    m = trimesh.creation.box(extents=[L, W, H])
    m.apply_translation([L / 2, W / 2, H / 2])
    return m.export(file_type="stl")
