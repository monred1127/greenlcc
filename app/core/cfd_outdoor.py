"""실외 CFD (OpenFOAM simpleFoam, 대기경계층): 건물 주변 풍환경 → 외벽 풍압계수(Cp)·보행자 풍쾌적(Lawson)·자연환기 가능성.

방법(AIJ 지침 2008, COST Action 732 최선 실무 지침 2007 준용)
- 형상: 대상 건물(평면 다각형 압출, 실제 방위 회전) + 주변 건물(OSM 윤곽·높이, 반경 내). 주변 건물이 없으면 단독 건물(명시).
- 영역: 풍상 5H, 측면 5H, 상부 6H(최소), 풍하 15H (H = 대상·주변 중 최고 높이). 폐색률(풍향 단면적 / 영역 단면적) 3% 이하 확인.
- 유입: 대수 법칙 대기경계층(atmBoundaryLayerInlet*, Richards & Hoxey 1993), 지면 거칠기 z0(지형 구분별), 기준 풍속 10 m/s @10 m.
  결과는 풍속비(K = U/U10)와 Cp 로 정리 → 레이놀즈수 독립 가정으로 실제 풍속 통계(EPW)와 결합.
- 난류 모델: realizable k-ε (실내 해석과 동일), 지면 nutkAtmRoughWallFunction, 건물 벽 nutkWallFunction.
- 격자: blockMesh 배경 + snappyHexMesh(건물 표면 세분화, 보행자 높이 지상 세분화 영역).
- 풍향: EPW 풍배도 8방위 중 빈도 상위 N개(기본 4). 풍향마다 형상을 회전해 바람이 항상 +x 로 불게 계산.
산출
- 대상 건물 외벽면별(방위) 평균 Cp, 지붕 Cp, 방위 간 최대 ΔCp → 침기·자연환기 연동(cfd_verify)
- 보행자 높이(1.5 m) 풍속비 → EPW 시간별 풍속(관측 지점 거칠기 → 부지 거칠기 변환)과 결합 → Lawson(LDDC) 등급 지도
한계: 정상상태 RANS(박리·후류 변동 과소), 주변 건물은 단순 압출체, 수목·지형 미반영, 해석하지 않은 풍향은 가까운 해석 풍향으로 대체.
"""
import math
import os

import numpy as np

from . import foam
from .foam import Raw

U10 = 10.0          # 해석 기준 풍속(m/s, 10 m 높이) - 결과는 비율로 사용
TERRAIN_Z0 = {"open": 0.03, "suburban": 0.3, "urban": 1.0, "city_center": 2.0}
TERRAIN_LABEL = {"open": "개활지(z0 0.03 m)", "suburban": "교외·저층 주거(z0 0.3 m)", "urban": "도시(z0 1.0 m)",
                 "city_center": "도심 고층(z0 2.0 m)"}
LAWSON = [(4.0, "A", "앉아 머무르기(Sitting)"), (6.0, "B", "서 있기(Standing)"), (8.0, "C", "걷기(Strolling)"),
          (10.0, "D", "빠르게 걷기(Business walking)"), (1e9, "E", "불쾌(Uncomfortable)")]
LAWSON_EXCEED = 0.05        # 5% 초과 확률 기준(Lawson LDDC 1975 / City of London 2019 지침 형식)
SAFETY_U, SAFETY_P = 15.0, 0.00022     # 15 m/s 연 0.022%(약 2시간) 초과 시 안전 위험(City of London 지침)
# v4.2: NEN 8100(2006, 네덜란드) - 5 m/s 초과 확률로 등급 A <2.5%, B 2.5~5%, C 5~10%, D 10~20%, E ≥20%,
# 위험: 15 m/s 초과 0.05~0.3% 제한적 위험, >0.3% 위험. 값은 문헌 조사 노트의 사전 지식([PK]) - 원문/Janssen 외 2013 확인 필요
NEN_U = 5.0
NEN_CLASSES = [(0.025, "A"), (0.05, "B"), (0.10, "C"), (0.20, "D"), (9.9, "E")]
NEN_DANGER = (0.0005, 0.003)
QUALITY = {"coarse": {"div": 4.0, "lvl": 2}, "medium": {"div": 5.0, "lvl": 3}}
SECTORS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


# ------------------------------------------------------------------ 바람 통계
def wind_data(epw_path):
    """EPW 시간별 풍향(°, 불어오는 방향)·풍속(m/s, 관측 10 m)·건구온도."""
    with open(epw_path, encoding="latin-1") as f:
        rows = [ln.split(",") for ln in f.read().splitlines()[8:] if ln.strip()][:8760]
    wd = np.array([float(r[20]) for r in rows])
    ws = np.array([float(r[21]) for r in rows])
    tdb = np.array([float(r[6]) for r in rows])
    ws = np.where((ws < 0) | (ws > 70), 0.0, ws)
    wd = np.where((wd < 0) | (wd > 360), 0.0, wd) % 360
    return {"wd": wd, "ws": ws, "tdb": tdb}


def wind_rose(w, calm=0.5):
    """8방위 빈도(%)·평균 풍속. 고요(<0.5 m/s) 별도."""
    sec = ((w["wd"] + 22.5) // 45).astype(int) % 8
    act = w["ws"] >= calm
    out = []
    for i, nm in enumerate(SECTORS):
        m = act & (sec == i)
        out.append({"sector": nm, "deg": i * 45.0, "freq_pct": float(m.mean() * 100), "mean_ws": float(w["ws"][m].mean()) if m.any() else 0.0,
                    "p95_ws": float(np.percentile(w["ws"][m], 95)) if m.any() else 0.0})
    return {"sectors": out, "calm_pct": float((~act).mean() * 100), "sector_idx": sec, "active": act}


def pick_directions(rose, n=4):
    s = sorted(rose["sectors"], key=lambda x: -x["freq_pct"] * max(x["mean_ws"], 0.1) ** 2)   # 빈도 × 풍속² (풍환경 영향 가중)
    return sorted(x["deg"] for x in s[:n])


def site_factor(z0_site, z0_met=0.03, zb=60.0, z=10.0):
    """관측소(개활지) 10 m 풍속 → 부지 거칠기 10 m 풍속 변환 계수(혼합 높이 zb 에서 풍속 동일, 대수 법칙)."""
    return (math.log(zb / z0_met) / math.log(z / z0_met)) * (math.log(z / z0_site) / math.log(zb / z0_site))


# ------------------------------------------------------------------ 형상
def _rot(pts, ang):
    c, s = math.cos(ang), math.sin(ang)
    return [(x * c - y * s, x * s + y * c) for x, y in pts]


def target_true(d):
    """대상 건물 평면을 실제 방위 좌표(동 +x, 북 +y, 중심 원점)로. EnergyPlus north_axis(시계방향 +)와 같은 회전."""
    g = d["geo"]
    poly = g.get("poly") or [(0, 0), (g["L"], 0), (g["L"], g["W"]), (0, g["W"])]
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    th = math.radians(g.get("orientation") or 0.0)
    pts = [(x - cx, y - cy) for x, y in poly]
    return [(x * math.cos(th) + y * math.sin(th), -x * math.sin(th) + y * math.cos(th)) for x, y in pts]


def _stl_solid(name, polys_heights):
    """[(다각형, 높이)] → ASCII STL 텍스트(하나의 solid). 바닥면은 지면과 붙으므로 제외."""
    import trimesh
    from shapely.geometry import Polygon
    meshes = []
    for poly, h in polys_heights:
        P = Polygon(poly)
        if not P.is_valid:
            P = P.buffer(0)
        if P.is_empty or P.geom_type != "Polygon":
            continue
        m = trimesh.creation.extrude_polygon(P, h)
        meshes.append(m)
    if not meshes:
        return None
    m = trimesh.util.concatenate(meshes)
    lines = [f"solid {name}"]
    for tri, n in zip(m.triangles, m.face_normals):
        lines.append(f"  facet normal {n[0]:.6e} {n[1]:.6e} {n[2]:.6e}\n    outer loop")
        for v in tri:
            lines.append(f"      vertex {v[0]:.4f} {v[1]:.4f} {v[2]:.4f}")
        lines.append("    endloop\n  endfacet")
    lines.append(f"endsolid {name}")
    return "\n".join(lines) + "\n"


def build_case(target, H_t, around, wind_from, z0=1.0, quality="coarse", end_iter=1200, radius=None):
    """풍향 wind_from(°, 불어오는 방향)에 대한 케이스. target: 실제 좌표 다각형, around: nearby_footprints 결과.
    형상을 회전해 흐름 방향을 +x 로 맞춘다. 반환 (files, steps, meta)."""
    fx, fy = -math.sin(math.radians(wind_from)), -math.cos(math.radians(wind_from))     # 흐름 방향(동, 북)
    ang = -math.atan2(fy, fx)
    q = QUALITY[quality]
    radius = radius or max(3.0 * H_t, 60.0)
    tgt = _rot(target, ang)
    sur = []
    for b in around or []:
        cx = sum(p[0] for p in b["poly"]) / len(b["poly"])
        cy = sum(p[1] for p in b["poly"]) / len(b["poly"])
        if math.hypot(cx, cy) <= radius:
            sur.append((_rot(b["poly"], ang), float(b["height_m"])))
    allp = tgt + [p for s, _ in sur for p in s]
    xs, ys = [p[0] for p in allp], [p[1] for p in allp]
    Hm = max([H_t] + [h for _, h in sur])
    x0, x1 = min(xs) - 5 * Hm, max(xs) + 15 * Hm
    y0, y1 = min(ys) - 5 * Hm, max(ys) + 5 * Hm
    z1 = max(6 * Hm, Hm + 5 * Hm)
    b = max(2.0, min(8.0, H_t / q["div"]))            # 배경 격자 크기
    nx, ny, nz = int(math.ceil((x1 - x0) / b)), int(math.ceil((y1 - y0) / b)), int(math.ceil(z1 / b))
    # 폐색률: 바람 직각 단면의 건물 투영 / 영역 단면
    proj = (max(p[1] for p in tgt) - min(p[1] for p in tgt)) * H_t
    blockage = proj / ((y1 - y0) * z1)
    F = {}
    F["system/blockMeshDict"] = foam.foam_file("dictionary", "blockMeshDict", {
        "scale": 1,
        "vertices": Raw(f"( ({x0} {y0} 0) ({x1} {y0} 0) ({x1} {y1} 0) ({x0} {y1} 0) ({x0} {y0} {z1}) ({x1} {y0} {z1}) ({x1} {y1} {z1}) ({x0} {y1} {z1}) )"),
        "blocks": Raw(f"( hex (0 1 2 3 4 5 6 7) ({nx} {ny} {nz}) simpleGrading (1 1 1) )"),
        "edges": Raw("()"),
        "boundary": Raw("""(
    inlet  { type patch; faces ((0 4 7 3)); }
    outlet { type patch; faces ((1 2 6 5)); }
    ground { type wall;  faces ((0 3 2 1)); }
    top    { type patch; faces ((4 5 6 7)); }
    sides  { type symmetry; faces ((0 1 5 4) (3 7 6 2)); }
)"""),
        "mergePatchPairs": Raw("()")})
    stl_t = _stl_solid("target", [(tgt, H_t)])
    stl_s = _stl_solid("surround", sur) if sur else None
    F["constant/triSurface/target.stl"] = stl_t
    geom = {"target.stl": {"type": "triSurfaceMesh", "name": "target"}}
    feats = [{"file": '"target.eMesh"', "level": q["lvl"]}]
    surfs = {"target": {"level": Raw(f"({q['lvl']} {q['lvl']})"), "patchInfo": {"type": "wall"}}}
    if stl_s:
        F["constant/triSurface/surround.stl"] = stl_s
        geom["surround.stl"] = {"type": "triSurfaceMesh", "name": "surround"}
        feats.append({"file": '"surround.eMesh"', "level": max(q["lvl"] - 1, 1)})
        surfs["surround"] = {"level": Raw(f"({max(q['lvl'] - 1, 1)} {max(q['lvl'] - 1, 1)})"), "patchInfo": {"type": "wall"}}
    # 보행자 높이 세분화: 대상 건물 주변(반경) 지상 6 m 이하
    rx0, rx1 = min(p[0] for p in tgt) - radius, max(p[0] for p in tgt) + radius
    ry0, ry1 = min(p[1] for p in tgt) - radius, max(p[1] for p in tgt) + radius
    geom["pedBox"] = {"type": "searchableBox", "min": (rx0, ry0, -1.0), "max": (rx1, ry1, 6.0)}
    geom["nearBox"] = {"type": "searchableBox", "min": (rx0, ry0, -1.0), "max": (rx1, ry1, 1.5 * Hm)}
    F["system/surfaceFeatureExtractDict"] = foam.foam_file("dictionary", "surfaceFeatureExtractDict", {
        **{f"{nm}.stl": {"extractionMethod": "extractFromSurface", "includedAngle": 150,
                         "subsetFeatures": {"nonManifoldEdges": "no", "openEdges": "yes"}, "writeObj": "no"}
           for nm in (["target"] + (["surround"] if stl_s else []))}})
    loc = (x0 + 0.37 * b, y0 + 0.41 * b, z1 - 0.53 * b)         # 영역 안(건물 밖) 점
    F["system/snappyHexMeshDict"] = foam.foam_file("dictionary", "snappyHexMeshDict", {
        "castellatedMesh": True, "snap": True, "addLayers": False,
        "geometry": geom,
        "castellatedMeshControls": {
            "maxLocalCells": 2000000, "maxGlobalCells": 4000000, "minRefinementCells": 10, "maxLoadUnbalance": 0.10,
            "nCellsBetweenLevels": 3, "features": feats, "refinementSurfaces": surfs, "resolveFeatureAngle": 30,
            "refinementRegions": {"pedBox": {"mode": "inside", "levels": Raw(f"((1e15 {q['lvl']}))")},
                                  "nearBox": {"mode": "inside", "levels": Raw("((1e15 1))")}},
            "locationInMesh": loc, "allowFreeStandingZoneFaces": True},
        "snapControls": {"nSmoothPatch": 3, "tolerance": 2.0, "nSolveIter": 50, "nRelaxIter": 5,
                         "nFeatureSnapIter": 10, "implicitFeatureSnap": False, "explicitFeatureSnap": True, "multiRegionFeatureSnap": False},
        "addLayersControls": {"relativeSizes": True, "layers": {}, "expansionRatio": 1.0, "finalLayerThickness": 0.3,
                              "minThickness": 0.1, "nGrow": 0, "featureAngle": 60, "nRelaxIter": 3, "nSmoothSurfaceNormals": 1,
                              "nSmoothNormals": 3, "nSmoothThickness": 10, "maxFaceThicknessRatio": 0.5,
                              "maxThicknessToMedialRatio": 0.3, "minMedianAxisAngle": 90, "nBufferCellsNoExtrude": 0,
                              "nLayerIter": 50},
        # OpenFOAM 기본 meshQualityDict 값(실행용 패키지에는 caseDicts 가 없어 직접 기재)
        "meshQualityControls": {"maxNonOrtho": 65, "maxBoundarySkewness": 20, "maxInternalSkewness": 4, "maxConcave": 80,
                                "minVol": 1e-13, "minTetQuality": 1e-15, "minArea": -1, "minTwist": 0.02, "minDeterminant": 0.001,
                                "minFaceWeight": 0.05, "minVolRatio": 0.01, "minTriangleTwist": -1, "nSmoothScale": 4,
                                "errorReduction": 0.75},
        "mergeTolerance": 1e-6})
    # ---------------- 물성·모델·경계조건
    F["constant/transportProperties"] = foam.foam_file("dictionary", "transportProperties", {"transportModel": "Newtonian", "nu": 1.5e-5})
    F["constant/turbulenceProperties"] = foam.foam_file("dictionary", "turbulenceProperties", {
        "simulationType": "RAS", "RAS": {"RASModel": "realizableKE", "turbulence": "on", "printCoeffs": "on"}})
    abl = {"flowDir": (1, 0, 0), "zDir": (0, 0, 1), "Uref": U10, "Zref": 10.0, "z0": Raw(f"uniform {z0}"), "d": Raw("uniform 0"),
           "kappa": 0.41, "Cmu": 0.09}
    ustar = 0.41 * U10 / math.log((10.0 + z0) / z0)
    k0 = ustar ** 2 / math.sqrt(0.09)
    walls = ["target"] + (["surround"] if stl_s else [])

    def bf(d_):
        return d_

    Ub = {"inlet": dict({"type": "atmBoundaryLayerInletVelocity", "value": Raw("$internalField")}, **abl),
          "outlet": {"type": "inletOutlet", "inletValue": Raw("uniform (0 0 0)"), "value": Raw("$internalField")},
          "ground": {"type": "noSlip"}, "top": {"type": "slip"}, "sides": {"type": "symmetry"}}
    kb = {"inlet": dict({"type": "atmBoundaryLayerInletK", "value": Raw("$internalField")}, **abl),
          "outlet": {"type": "inletOutlet", "inletValue": Raw("$internalField"), "value": Raw("$internalField")},
          "ground": {"type": "kqRWallFunction", "value": Raw("$internalField")}, "top": {"type": "slip"}, "sides": {"type": "symmetry"}}
    eb = {"inlet": dict({"type": "atmBoundaryLayerInletEpsilon", "value": Raw("$internalField")}, **abl),
          "outlet": {"type": "inletOutlet", "inletValue": Raw("$internalField"), "value": Raw("$internalField")},
          "ground": {"type": "atmEpsilonWallFunction", "z0": Raw(f"uniform {z0}"), "value": Raw("$internalField")},
          "top": {"type": "slip"}, "sides": {"type": "symmetry"}}
    # 거친 지면 벽함수: ESI OpenFOAM(v2512)의 이름은 atmNutkWallFunction (Foundation 판의 nutkAtmRoughWallFunction 에 해당)
    nb = {"inlet": {"type": "calculated", "value": Raw("uniform 0")}, "outlet": {"type": "calculated", "value": Raw("uniform 0")},
          "ground": {"type": "atmNutkWallFunction", "z0": Raw(f"uniform {z0}"), "value": Raw("uniform 0")},
          "top": {"type": "calculated", "value": Raw("uniform 0")}, "sides": {"type": "symmetry"}}
    pb = {"inlet": {"type": "zeroGradient"}, "outlet": {"type": "fixedValue", "value": Raw("uniform 0")},
          "ground": {"type": "zeroGradient"}, "top": {"type": "slip"}, "sides": {"type": "symmetry"}}
    for w in walls:
        Ub[w] = {"type": "noSlip"}
        kb[w] = {"type": "kqRWallFunction", "value": Raw("$internalField")}
        eb[w] = {"type": "epsilonWallFunction", "value": Raw("$internalField")}
        nb[w] = {"type": "nutkWallFunction", "value": Raw("uniform 0")}
        pb[w] = {"type": "zeroGradient"}

    def field(name, cls, dims, internal, bnd):
        return foam.foam_file(cls, name, {"dimensions": Raw(dims), "internalField": Raw(internal), "boundaryField": bnd}, location="0")
    F["0/U"] = field("U", "volVectorField", "[0 1 -1 0 0 0 0]", f"uniform ({U10} 0 0)", Ub)
    F["0/k"] = field("k", "volScalarField", "[0 2 -2 0 0 0 0]", f"uniform {k0:.5f}", kb)
    F["0/epsilon"] = field("epsilon", "volScalarField", "[0 2 -3 0 0 0 0]", f"uniform {ustar ** 3 / (0.41 * (10 + z0)):.5f}", eb)
    F["0/nut"] = field("nut", "volScalarField", "[0 2 -1 0 0 0 0]", "uniform 0", nb)
    F["0/p"] = field("p", "volScalarField", "[0 2 -2 0 0 0 0]", "uniform 0", pb)
    F["system/fvSchemes"] = foam.foam_file("dictionary", "fvSchemes", {
        "ddtSchemes": {"default": "steadyState"},
        "gradSchemes": {"default": "Gauss linear", "grad(U)": Raw("cellLimited Gauss linear 1")},
        "divSchemes": {"default": "none", "div(phi,U)": Raw("bounded Gauss linearUpwind grad(U)"),
                       "div(phi,k)": Raw("bounded Gauss upwind"), "div(phi,epsilon)": Raw("bounded Gauss upwind"),
                       "div((nuEff*dev2(T(grad(U)))))": Raw("Gauss linear")},
        "laplacianSchemes": {"default": "Gauss linear limited corrected 0.33"},
        "interpolationSchemes": {"default": "linear"},
        "snGradSchemes": {"default": "limited corrected 0.33"},
        "wallDist": {"method": "meshWave"}})
    F["system/fvSolution"] = foam.foam_file("dictionary", "fvSolution", {
        "solvers": {"p": {"solver": "GAMG", "tolerance": 1e-7, "relTol": 0.05, "smoother": "GaussSeidel"},
                    "\"(U|k|epsilon)\"": {"solver": "smoothSolver", "smoother": "symGaussSeidel", "tolerance": 1e-8, "relTol": 0.1}},
        "SIMPLE": {"consistent": "yes", "nNonOrthogonalCorrectors": 1,
                   "residualControl": {"p": 1e-4, "U": 1e-4, "\"(k|epsilon)\"": 1e-4}},
        "relaxationFactors": {"equations": {"U": 0.9, "\".*\"": 0.7}}})
    # ---------------- 출력
    tb = [min(p[0] for p in tgt), max(p[0] for p in tgt), min(p[1] for p in tgt), max(p[1] for p in tgt)]
    ref_pt = (x0 + 2.0 * Hm, 0.5 * (y0 + y1), H_t)                 # 기준 정압·풍속(풍상, 대상 높이)
    monitors = [ref_pt, (tb[0] - 5.0, 0.5 * (tb[2] + tb[3]), 1.5), (tb[1] + 10.0, 0.5 * (tb[2] + tb[3]), 1.5),
                (0.5 * (tb[0] + tb[1]), tb[3] + 5.0, 1.5)]
    funcs = {
        "probes": {"type": "probes", "libs": ["sampling"], "writeControl": "timeStep", "writeInterval": 1,
                   "fields": ["p", "U"], "probeLocations": monitors},
        "surfs": {"type": "surfaces", "libs": ["sampling"], "writeControl": "writeTime", "surfaceFormat": "raw",
                  "fields": ["p", "U", "k"],
                  "surfaces": {"ped": {"type": "cuttingPlane", "planeType": "pointAndNormal",
                                       "pointAndNormalDict": {"point": (0, 0, 1.5), "normal": (0, 0, 1)}, "interpolate": False},
                               "bldg": {"type": "patch", "patches": ["target"], "interpolate": False}}},
    }
    F["system/controlDict"] = foam.foam_file("dictionary", "controlDict", {
        "application": "simpleFoam", "libs": ["atmosphericModels"],     # atmBoundaryLayerInlet*, atmNutkWallFunction, atmEpsilonWallFunction
        "startFrom": "latestTime", "startTime": 0, "stopAt": "endTime", "endTime": end_iter,
        "deltaT": 1, "writeControl": "timeStep", "writeInterval": end_iter, "purgeWrite": 1, "writeFormat": "binary",
        "writePrecision": 7, "writeCompression": "off", "timeFormat": "general", "timePrecision": 6,
        "runTimeModifiable": "false", "functions": funcs})
    nproc = 12
    F["system/decomposeParDict"] = foam.foam_file("dictionary", "decomposeParDict", {"numberOfSubdomains": nproc, "method": "scotch"})
    steps = [("surfaceFeatureExtract", "surfaceFeatureExtract", False), ("blockMesh", "blockMesh", False),
             ("snappyHexMesh", "snappyHexMesh -overwrite", False), ("checkMesh", "checkMesh", False),
             ("decomposePar", "decomposePar -force", False), ("solver", "simpleFoam", True)]
    ped_dz = b / 2 ** q["lvl"]        # 보행자 세분화 영역 셀 크기
    meta = {"ped_cell_m": ped_dz, "ped_cells_below_1p5": 1.5 / ped_dz,      # 지침: 보행자 높이 아래 최소 3셀(Franke 외 2007, Blocken 2015)
            "wind_from": wind_from, "rot": ang, "target_rot": tgt, "H": H_t, "Hmax": Hm, "domain": (x0, x1, y0, y1, z1),
            "bg_cell": b, "bg_cells": nx * ny * nz, "blockage_pct": blockage * 100, "n_surround": len(sur), "z0": z0,
            "ustar": ustar, "ref_pt": ref_pt, "nproc": nproc, "end_iter": end_iter, "radius": radius}
    return F, steps, meta


def u_log(z, ustar, z0):
    return ustar / 0.41 * math.log((z + z0) / z0)


# ------------------------------------------------------------------ 결과 해석
def _raw(run_dir, name):
    import glob
    hits = sorted(glob.glob(os.path.join(run_dir, "postProcessing", "**", name), recursive=True))
    if not hits:
        return None
    rows = [[float(x) for x in ln.split()] for ln in open(hits[-1], encoding="utf-8", errors="replace")
            if ln.strip() and not ln.startswith("#")]
    return np.array(rows) if rows else None


def _probe_last(run_dir, field):
    import glob
    hits = sorted(glob.glob(os.path.join(run_dir, "postProcessing", "probes", "**", field), recursive=True))
    if not hits:
        return None, {}
    rows = [ln for ln in open(hits[-1], encoding="utf-8", errors="replace") if ln.strip() and not ln.startswith("#")]
    series = {}
    for ln in rows:
        ln = ln.replace("(", " ").replace(")", " ")
        v = [float(x) for x in ln.split()[1:]]
        if field == "U":
            mags = [math.sqrt(v[i] ** 2 + v[i + 1] ** 2 + v[i + 2] ** 2) for i in range(0, len(v), 3)]
            for j, m in enumerate(mags):
                series.setdefault(f"U{j}", []).append(m)
        else:
            for j, x in enumerate(v):
                series.setdefault(f"p{j}", []).append(x)
    last = {k: s[-1] for k, s in series.items()}
    return last, series


def facade_cp(meta, bldg):
    """대상 건물 표면 면 중심 p → 외벽 변(실제 방위)별·지붕 평균 Cp. bldg: raw 배열 [x y z p]."""
    tgt, H = meta["target_rot"], meta["H"]
    p_ref, u_ref = meta["p_ref"], meta["u_ref"]
    q = 0.5 * u_ref ** 2
    n = len(tgt)
    edges = []
    for i in range(n):
        (ax, ay), (bx, by) = tgt[i], tgt[(i + 1) % n]
        ln = math.hypot(bx - ax, by - ay)
        if ln < 1e-6:
            continue
        nx_, ny_ = (by - ay) / ln, -(bx - ax) / ln        # CCW 외향 법선(회전 좌표)
        az_rot = math.degrees(math.atan2(nx_, ny_))
        edges.append((i, (ax, ay), (bx, by), ln, nx_, ny_))
    acc = {i: [] for i, *_ in edges}
    roof = []
    for x, y, z, p in bldg[:, :4]:
        if z > H - 0.25:
            roof.append(p)
            continue
        best, bi = 1e9, None
        for i, (ax, ay), (bx, by), ln, nx_, ny_ in edges:
            t = ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / (ln * ln)
            if t < -0.02 or t > 1.02:
                continue
            dist = abs((x - ax) * nx_ + (y - ay) * ny_)
            if dist < best:
                best, bi = dist, i
        if bi is not None and best < 0.5 * meta["bg_cell"]:
            acc[bi].append(p)
    out = []
    for i, (ax, ay), (bx, by), ln, nx_, ny_ in edges:
        # 회전 좌표의 외향 법선 → 실제 방위각
        c, s = math.cos(-meta["rot"]), math.sin(-meta["rot"])
        tx, ty = nx_ * c - ny_ * s, nx_ * s + ny_ * c
        az = round(math.degrees(math.atan2(tx, ty)), 1) % 360       # 359.99 → 0 (같은 방위가 0°/360° 로 나뉘지 않게)
        vals = acc[i]
        out.append({"edge": i, "azimuth": az, "length": ln, "cp_mean": float((np.mean(vals) - p_ref) / q) if vals else None,
                    "cp_min": float((np.min(vals) - p_ref) / q) if vals else None, "cp_max": float((np.max(vals) - p_ref) / q) if vals else None,
                    "n": len(vals)})
    return out, (float((np.mean(roof) - p_ref) / q) if roof else None)


def analyze(run_dir, meta):
    out = {"ok": False, "errors": []}
    last_p, sp = _probe_last(run_dir, "p")
    last_u, su = _probe_last(run_dir, "U")
    if not last_p or not last_u:
        out["errors"].append("감시점 결과가 없습니다")
        return out
    meta["p_ref"], meta["u_ref"] = last_p["p0"], last_u["U0"]
    out["u_ref_H"], out["u_ref_log"] = meta["u_ref"], u_log(meta["H"], meta["ustar"], meta["z0"])
    bldg = _raw(run_dir, "p_bldg.raw")
    ped_u = _raw(run_dir, "U_ped.raw")
    if bldg is None or ped_u is None:
        out["errors"].append("표면 출력(p_bldg / U_ped)을 찾지 못했습니다")
        return out
    out["facades"], out["roof_cp"] = facade_cp(meta, bldg)
    cps = [f["cp_mean"] for f in out["facades"] if f["cp_mean"] is not None]
    out["dcp_max"] = float(max(cps) - min(cps)) if cps else 0.0
    # 보행자 높이 풍속비 K = |U| / U10(유입 10 m)
    x, y = ped_u[:, 0], ped_u[:, 1]
    K = np.linalg.norm(ped_u[:, 3:6], axis=1) / U10
    # 실제 좌표로 되돌림
    c, s = math.cos(-meta["rot"]), math.sin(-meta["rot"])
    xt, yt = x * c - y * s, x * s + y * c
    keep = np.hypot(xt, yt) <= meta["radius"] + 1e-6
    out["ped"] = {"x": xt[keep], "y": yt[keep], "K": K[keep]}
    out["K_mean"], out["K_max"] = float(K[keep].mean()), float(K[keep].max())
    out["series"] = {**{k: v for k, v in sp.items()}, **{k: v for k, v in su.items()}}
    out["ok"] = True
    return out


def comfort_map(results, w, z0_site, rose):
    """풍향별 K 지도 + EPW 시간별 풍속 → 지점별 Lawson 등급·안전 위험. 해석하지 않은 풍향은 가장 가까운 해석 풍향 사용.
    결과 격자: 첫 풍향의 점 위치 기준(다른 풍향은 최근접 보간)."""
    from scipy.spatial import cKDTree
    dirs = sorted(results)
    base = results[dirs[0]]["ped"]
    pts = np.column_stack([base["x"], base["y"]])
    Ks = {}
    for dg in dirs:
        pd_ = results[dg]["ped"]
        tr = cKDTree(np.column_stack([pd_["x"], pd_["y"]]))
        _, j = tr.query(pts)
        Ks[dg] = pd_["K"][j]
    fac = site_factor(z0_site)
    ws = w["ws"] * fac
    sec_deg = rose["sector_idx"] * 45.0
    near = {s: min(dirs, key=lambda dg: abs(((dg - s) + 180) % 360 - 180)) for s in range(0, 360, 45)}
    covered = sum(sx["freq_pct"] for sx in rose["sectors"] if sx["deg"] in dirs)
    n = len(ws)
    # 지점별 초과 확률: P(K·U > Uth)
    exceed = {}
    for th, cls, _ in LAWSON[:-1] + [(SAFETY_U, "S", ""), (NEN_U, "N5", "")]:
        cnt = np.zeros(len(pts))
        for s in range(0, 360, 45):
            m = rose["active"] & (sec_deg == s)
            if not m.any():
                continue
            Kp = Ks[near[s]]
            u = ws[m]
            # 각 지점: K·u > th 인 시간 수 = u > th/K 인 시간 수
            us = np.sort(u)
            cnt += len(us) - np.searchsorted(us, th / np.maximum(Kp, 1e-6), side="right")
        exceed[cls] = cnt / n
    cls_arr = np.full(len(pts), "E", dtype=object)
    for th, cls, _ in reversed(LAWSON[:-1]):
        cls_arr = np.where(exceed[cls] <= LAWSON_EXCEED, cls, cls_arr)
    # 위에서 reversed 로 덮어써 가장 엄격한 만족 등급이 남음
    unsafe = exceed["S"] > SAFETY_P
    share = {c: float(np.mean(cls_arr == c) * 100) for _, c, _ in LAWSON}
    nen = np.full(len(pts), "E", dtype=object)
    for lim, c in reversed(NEN_CLASSES):
        nen = np.where(exceed["N5"] < lim, c, nen)
    nen_share = {c: float(np.mean(nen == c) * 100) for _, c in NEN_CLASSES}
    nen_danger = {"limited_pct": float(np.mean((exceed["S"] >= NEN_DANGER[0]) & (exceed["S"] <= NEN_DANGER[1])) * 100),
                  "danger_pct": float(np.mean(exceed["S"] > NEN_DANGER[1]) * 100)}
    return {"x": base["x"], "y": base["y"], "cls": cls_arr, "unsafe": unsafe, "share_pct": share,
            "nen_cls": nen, "nen_share_pct": nen_share, "nen_danger": nen_danger,
            "unsafe_pct": float(unsafe.mean() * 100), "covered_pct": covered, "site_factor": fac,
            "K_by_dir": {str(k): v for k, v in Ks.items()}}


def natural_vent_hours(w, dcp, z0_site, op_mask=None, t_lo=16.0, t_hi=26.0, u_min=1.0):
    """자연환기 가능 시간: 외기 16~26 °C, 부지 10 m 풍속 ≥ 1 m/s, (운영 시간). ΔCp 로 단위 개구면적당 환기량도 추정."""
    fac = site_factor(z0_site)
    u = w["ws"] * fac
    ok = (w["tdb"] >= t_lo) & (w["tdb"] <= t_hi) & (u >= u_min)
    if op_mask is not None:
        ok = ok & op_mask
    q_per_m2 = 0.6 * u * math.sqrt(max(dcp, 0.0)) / math.sqrt(2.0)     # 개구 2개 직렬(맞통풍), Cd 0.6 [m³/s per m² 개구]
    return {"hours": int(ok.sum()), "mask": ok, "mean_flow_m3s_m2": float(q_per_m2[ok].mean()) if ok.any() else 0.0,
            "criteria": f"외기 {t_lo:.0f}~{t_hi:.0f} °C, 부지 풍속 {u_min} m/s 이상" + (", 운영 시간" if op_mask is not None else "")}


def run(d, epw_path, around=None, z0=1.0, quality="coarse", n_dirs=4, progress=None, end_iter=1200, directions=None):
    """실외 CFD 전체: 풍향 선택 → 풍향별 계산 → Cp·풍쾌적. 반환 dict."""
    w = wind_data(epw_path)
    rose = wind_rose(w)
    dirs = directions or pick_directions(rose, n_dirs)
    target = target_true(d)
    H_t = d["geo"]["h"] * d["geo"]["floors"]
    res = {"ok": False, "rose": {k: v for k, v in rose.items() if k in ("sectors", "calm_pct")}, "dirs": dirs, "per_dir": {},
           "errors": [], "z0": z0, "n_surround_total": len(around or []), "H": H_t}
    for i, wd in enumerate(dirs):
        files, steps, meta = build_case(target, H_t, around, wd, z0, quality, end_iter)

        def prog(m, f=None, i=i, wd=wd):
            if progress:
                progress(f"풍향 {wd:.0f}° ({i + 1}/{len(dirs)}) · {m}", ((i + (f or 0.0)) / len(dirs)))
        run_dir, log = foam.run_case(files, steps, tag=f"outdoor{int(wd):03d}", nproc=meta["nproc"], timeout=10800, progress=prog,
                                     solver_log="solver", end_iter=end_iter)
        item = {"meta": {k: v for k, v in meta.items() if k != "target_rot"}, "log": {k: v for k, v in log.items() if k != "residuals"}}
        if run_dir:
            a = analyze(run_dir, meta)
            item.update(a)
            if log.get("residuals"):
                pr = a.get("series") or {}
                strict = foam.convergence(log["residuals"])
                item["convergence"] = strict if strict["ok"] else foam.convergence_averaged(
                    log["residuals"], {k: v for k, v in pr.items() if k.startswith("U")}, tol=1e-3, tol_p=1e-3, mean_tol=0.05)
                item["residuals"] = {k: v[:: max(1, len(v) // 300)] for k, v in log["residuals"].items()}
            item.pop("series", None)
            mesh_log = os.path.join(run_dir, "log.checkMesh")
            if os.path.exists(mesh_log):
                txt = open(mesh_log, encoding="utf-8", errors="replace").read()
                import re
                mc = re.search(r"cells:\s+(\d+)", txt)
                item["cells"] = int(mc.group(1)) if mc else None
                item["mesh_ok"] = "Mesh OK" in txt
        else:
            res["errors"] += log["errors"][:2]
        res["per_dir"][wd] = item
    okd = {wd: it for wd, it in res["per_dir"].items() if it.get("ok")}
    if okd:
        res["comfort"] = comfort_map(okd, w, z0, rose)
        # 방위별 Cp: 풍향 빈도 가중 평균과 풍향별 값
        res["cp_table"] = {wd: [(f["azimuth"], f["cp_mean"]) for f in it["facades"]] for wd, it in okd.items()}
        res["dcp_by_dir"] = {wd: it["dcp_max"] for wd, it in okd.items()}
        wsum = sum(next(s["freq_pct"] for s in rose["sectors"] if s["deg"] == wd) for wd in okd) or 1.0
        res["dcp_weighted"] = sum(it["dcp_max"] * next(s["freq_pct"] for s in rose["sectors"] if s["deg"] == wd) for wd, it in okd.items()) / wsum
        res["natvent"] = natural_vent_hours(w, res["dcp_weighted"], z0)
        res["natvent"].pop("mask", None)
        res["ok"] = True
    return res
