"""Map services for the site picker: imagery settings, address search, building footprints and tree detection.

The browser draws satellite tiles straight from the provider; everything here is a small, cached lookup.
Outside services receive only the search text or the coordinates being looked at, never who is asking.
"""
from __future__ import annotations

import base64
import binascii
import math
import os
import re
from contextlib import contextmanager
from functools import lru_cache
from threading import BoundedSemaphore

import cv2
import numpy as np
from shapely.geometry import Polygon
import requests
from fastapi import APIRouter, HTTPException, Query
from pydantic import Field, model_validator
from starlette.concurrency import run_in_threadpool

from app.compute import background_slot
from app.memory import release_memory
from app.schemas import NormalizedPoint, StrictModel
from app.services import roof_sense, roof_outline, roof_detail, roof_fit
from app.services.roof_extract import decode_image
from app.services.roof_objects import find_objects
from app.services.roof_sense import ReadRequest

router = APIRouter(prefix="/api/map")

class RoofFitRequest(StrictModel):
    outline: list[dict[str, float]] = Field(min_length=3, max_length=40)
    kind: str = Field(default='gable', max_length=20)
    ridge_deg: float | None = None
    tilt_deg: float | None = Field(default=None, ge=0, le=60)
    params: dict[str, float | str] = Field(default_factory=dict)
    lines: list[list[dict[str, float]]] | None = Field(default=None, max_length=40)
    slopes: list[dict[str, float]] | None = Field(default=None, max_length=100)

@router.post('/roof-fit')
def fit_roof(req: RoofFitRequest):
    try:
        result = roof_fit.folds_to_faces(req.outline, req.lines, req.slopes, req.tilt_deg, details=True) if req.lines is not None else dict(faces=roof_fit.fit_shape(req.outline, req.kind, req.ridge_deg, req.tilt_deg, req.params))
        measured = req.lines is not None and req.slopes is not None
        notes = [] if measured else ['Độ dốc là giả định có thể sửa; cần đo tại hiện trường.']
        if result.pop('adjusted', False): notes.append('Đã nắn nhẹ các nếp để các mặt khớp nhau')
        return {**result, 'tilt_from': 'measured' if measured else 'assumed', 'notes': notes}
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc

FLOOR_M = 3.3
_outbound = BoundedSemaphore(4)
_OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter")
_ARCGIS_GEOCODE = "https://geocode-api.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates"
_SHORT_LINK = re.compile(r"^https?://(maps\.app\.goo\.gl|goo\.gl/maps)/[A-Za-z0-9_-]{4,60}")


def _headers():
    return {"User-Agent": os.getenv("MAP_USER_AGENT", "rooftop-solar-editor/2.0"), "Accept": "application/json"}


def _key() -> str:
    return os.getenv("ARCGIS_API_KEY", "").strip()


@router.get("/config")
def map_config():
    """Tile addresses for the browser. An ArcGIS key is a browser key by design (limit it to your site's
    address in the ArcGIS dashboard); without one the public World Imagery endpoint is used for evaluation."""
    key = _key()
    if key:
        base = "https://ibasemaps-api.arcgis.com/arcgis/rest/services/{name}/MapServer/tile/{{z}}/{{y}}/{{x}}?blankTile=false&token=" + requests.utils.quote(key, safe="")
    else:
        base = "https://services.arcgisonline.com/ArcGIS/rest/services/{name}/MapServer/tile/{{z}}/{{y}}/{{x}}?blankTile=false"
    # With a key, Esri serves streets from its static tiles service, not from the imagery host.
    street = ("https://static-map-tiles-api.arcgis.com/arcgis/rest/services/static-basemap-tiles-service/v1/arcgis/streets/static/tile/{z}/{y}/{x}?token="
              + requests.utils.quote(key, safe="")) if key else base.format(name="World_Street_Map")
    layers = [
        {"id": "satellite", "label": "Esri World Imagery", "tiles": base.format(name="World_Imagery"), "maxzoom": 19,
         "attribution": "Esri, Vantor, Earthstar Geographics, GIS User Community", "dated": True},
        {"id": "street", "label": "Bản đồ đường phố", "tiles": street, "maxzoom": 19,
         "attribution": "Esri, TomTom, Garmin, OpenStreetMap contributors", "dated": False},
    ]
    custom = os.getenv("MAP_TILE_URL", "").strip()
    if custom.startswith("https://") and all(t in custom for t in ("{z}", "{x}", "{y}")):
        try:
            maxzoom = min(23, max(10, int(os.getenv("MAP_TILE_MAXZOOM", "20"))))
        except ValueError:
            maxzoom = 20
        layers.insert(0, {"id": "custom", "label": os.getenv("MAP_TILE_LABEL", "Ảnh riêng").strip()[:40] or "Ảnh riêng",
                          "tiles": custom, "maxzoom": maxzoom, "attribution": os.getenv("MAP_TILE_ATTRIBUTION", "").strip()[:200], "dated": False})
    return {"layers": layers, "keyed": bool(key), "geocoder": "arcgis" if key else "photon", "reader": roof_sense.available() or roof_detail.available(),
            "outliner": roof_outline.available()}


def _get(url, **kwargs):
    with _outbound:
        response = requests.get(url, headers={**_headers(), **kwargs.pop("headers", {})}, timeout=kwargs.pop("timeout", 12), **kwargs)
    response.raise_for_status()
    return response


def coordinates_in(text: str):
    """Latitude/longitude inside a Google Maps address: the dropped pin wins over the camera centre."""
    for pattern in (r"!3d(-?\d{1,2}\.\d+)!4d(-?\d{1,3}\.\d+)", r"[?&](?:q|query|ll|destination)=(-?\d{1,2}\.\d+)(?:,|%2C)\+?(-?\d{1,3}\.\d+)",
                    r"/search/(-?\d{1,2}\.\d+),\+?(-?\d{1,3}\.\d+)", r"@(-?\d{1,2}\.\d+),(-?\d{1,3}\.\d+)"):
        found = re.search(pattern, text)
        if found:
            lat, lon = float(found[1]), float(found[2])
            if abs(lat) <= 89 and abs(lon) <= 180:
                return lat, lon
    return None


def _arcgis(q, near):
    params = {"SingleLine": q, "f": "json", "maxLocations": 6, "outFields": "Match_addr,Addr_type", "sourceCountry": "VNM", "token": _key()}
    if near:
        params["location"] = f"{near[1]},{near[0]}"
    # The key only answers calls that name one of its allowed sites, including calls made by this server.
    site = os.getenv("ARCGIS_REFERER", "").strip() or "https://solaropt-chi.vercel.app/"
    data = _get(_ARCGIS_GEOCODE, params=params, headers={"Referer": site}).json()
    if "error" in data:
        raise ValueError("geocoder refused")
    return [{"label": c["address"].split(",")[0], "detail": ", ".join(p.strip() for p in c["address"].split(",")[1:]),
             "latitude": c["location"]["y"], "longitude": c["location"]["x"],
             "exact": c.get("attributes", {}).get("Addr_type") in {"PointAddress", "Subaddress", "StreetAddress", "POI"}}
            for c in data.get("candidates", [])]


def _photon(q, near):
    params = {"q": q, "limit": 10}
    if near:
        params.update(lat=near[0], lon=near[1])
    features = _get("https://photon.komoot.io/api/", params=params).json().get("features", [])
    out = []
    for f in features:
        p, (lon, lat) = f.get("properties", {}), f["geometry"]["coordinates"][:2]
        street = " ".join(x for x in (p.get("housenumber"), p.get("street")) if x)
        label = p.get("name") or street or p.get("district") or p.get("city") or q
        parts = [street if street != label else "", p.get("locality"), p.get("district"), p.get("city"), p.get("state"), "" if p.get("countrycode") == "VN" else p.get("country")]
        detail = ", ".join(dict.fromkeys(x for x in parts if x and x != label))
        out.append({"label": label, "detail": detail, "latitude": lat, "longitude": lon,
                    "exact": p.get("type") == "house", "_vn": p.get("countrycode") == "VN"})
    out.sort(key=lambda r: not r["_vn"])   # stable: relevance order kept within Việt Nam and abroad
    seen, unique = set(), []
    for r in out:
        r.pop("_vn")
        key = (r["label"], r["detail"])
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique[:6]


@lru_cache(maxsize=512)
def _search(q, near, keyed):
    answered = False
    if keyed:
        try:
            found, answered = _arcgis(q, near), True
            if found:
                return found
        except (requests.RequestException, ValueError, KeyError):
            pass   # a restricted or expired key must not take the search box down
    try:
        return _photon(q, near)
    except (requests.RequestException, ValueError, KeyError):
        if answered:
            return []   # the first service answered: there is no such address
        raise


@router.get("/search")
async def search(q: str = Query(min_length=2, max_length=300), lat: float | None = Query(None, ge=-89, le=89), lon: float | None = Query(None, ge=-180, le=180)):
    text = q.strip()
    near = (round(lat, 1), round(lon, 1)) if lat is not None and lon is not None else None
    try:
        if _SHORT_LINK.match(text):
            # Fixed hosts and no redirect following: only the address Google answers with is read.
            with _outbound:
                hop = await run_in_threadpool(lambda: requests.get(_SHORT_LINK.match(text)[0], headers=_headers(), timeout=10, allow_redirects=False))
            spot = coordinates_in(requests.utils.unquote(hop.headers.get("Location", "")))
            if not spot:
                raise HTTPException(422, "Liên kết này không chứa tọa độ. Mở nó trong Google Maps, bấm giữ vào ngôi nhà rồi sao chép dãy tọa độ.")
            return {"results": [{"label": f"{spot[0]:.6f}, {spot[1]:.6f}", "detail": "Tọa độ từ liên kết Google Maps", "latitude": spot[0], "longitude": spot[1], "exact": True}]}
        return {"results": await run_in_threadpool(_search, text, near, bool(_key()))}
    except (requests.RequestException, ValueError, KeyError) as exc:
        raise HTTPException(502, "Chưa tìm được địa chỉ lúc này. Bạn vẫn có thể dán tọa độ hoặc kéo bản đồ tới ngôi nhà.") from exc


def _tag_height(tags):
    found = re.match(r"\s*(\d+(?:[.,]\d+)?)", str(tags.get("height") or tags.get("building:height") or ""))
    if found and 1.5 <= float(found[1].replace(",", ".")) <= 500:
        return round(float(found[1].replace(",", ".")), 1), "height"
    found = re.match(r"\s*(\d{1,3})", str(tags.get("building:levels") or ""))
    if found and 1 <= int(found[1]) <= 120:
        return round(int(found[1]) * FLOOR_M, 1), "levels"
    return None, None


def _ring_metres(ring, lat, lon):
    k = 111320 * math.cos(math.radians(lat))
    return [((x - lon) * k, (y - lat) * 110574) for x, y in ring]


@lru_cache(maxsize=512)
def _buildings(lat, lon, radius):
    from shapely.geometry import Point as Dot, Polygon
    query = f'[out:json][timeout:15];way["building"](around:{radius},{lat},{lon});out tags geom 160;'
    elements, error = None, None
    for url in _OVERPASS:
        try:
            with _outbound:
                response = requests.post(url, data={"data": query}, headers=_headers(), timeout=18)
            response.raise_for_status()
            elements = response.json().get("elements", [])
            break
        except (requests.RequestException, ValueError) as exc:
            error = exc
    if elements is None:
        raise error
    out, here = [], Dot(0, 0)
    for e in elements:
        ring = [(g["lon"], g["lat"]) for g in e.get("geometry", [])]
        if len(ring) < 4 or ring[0] != ring[-1]:
            continue
        shape = Polygon(_ring_metres(ring, lat, lon))
        if not shape.is_valid or shape.area < 6:
            continue
        height, basis = _tag_height(e.get("tags", {}))
        out.append({"id": f"osm-{e['id']}", "ring": [[round(x, 7), round(y, 7)] for x, y in ring[:-1]], "height_m": height, "height_basis": basis,
                    "name": str(e["tags"].get("name", ""))[:60], "area_m2": round(shape.area, 1),
                    "distance_m": round(shape.distance(here), 1), "contains": bool(shape.covers(here))})
    out.sort(key=lambda b: (not b["contains"], b["distance_m"], b["area_m2"]))
    return out[:80]


@router.get("/buildings")
async def buildings(lat: float = Query(ge=-89, le=89), lon: float = Query(ge=-180, le=180), radius: int = Query(70, ge=10, le=150)):
    """Mapped building outlines around a point (OpenStreetMap contributors, ODbL), nearest first."""
    try:
        found = await run_in_threadpool(_buildings, round(lat, 5), round(lon, 5), radius)
    except (requests.RequestException, ValueError) as exc:
        raise HTTPException(502, "Chưa lấy được nền nhà từ OpenStreetMap. Hãy khoanh mái trên ảnh.") from exc
    return {"buildings": found, "source": "© OpenStreetMap contributors (ODbL)"}


class TreeRequest(StrictModel):
    image_data_url: str = Field(max_length=18_000_000)
    width_m: float = Field(gt=2, le=600, description="Ground width the image covers")
    # Roof outline in image percent, origin top left: crowns are only looked for outside it.
    exclude: list[NormalizedPoint] = Field(default_factory=list, max_length=100)


def detect_trees(req: TreeRequest):
    """Crowns from colour and texture: vegetation is greener than its brightness explains, and a crown is
    rougher than a lawn. Each blob is split at its distance-transform peaks. Heights are never measured."""
    image = decode_image(req.image_data_url)
    h, w = image.shape[:2]
    scale = min(1.0, 1400 / max(h, w))
    if scale < 1:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        h, w = image.shape[:2]
    mpp = req.width_m / w
    smooth = cv2.GaussianBlur(image, (0, 0), max(.8, .35 / mpp)).astype(np.float32)
    b, g, r = smooth[..., 0], smooth[..., 1], smooth[..., 2]
    total = b + g + r + 1e-3
    green = (2 * g - r - b) / total
    level = total / 3
    # Pools and painted courts are green-blue: leaves never have clearly more blue than red.
    vegetation = (green > .035) & (g > r) & (g > b * 1.02) & (b < r * 1.12 + 4) & (level > 12) & (level < 175)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    k = max(3, int(round(2.2 / mpp)) | 1)
    mean = cv2.blur(gray, (k, k))
    rough = np.sqrt(np.maximum(0, cv2.blur(gray * gray, (k, k)) - mean * mean))
    leafy = (rough > 7.5) | (level < 62)
    crowns = np.uint8(vegetation & leafy)
    centre = (w / 2, h / 2)
    if len(req.exclude) >= 3:
        ring = np.int32([[p.x * w / 100, p.y * h / 100] for p in req.exclude])
        cv2.fillPoly(crowns, [ring], 0)
        centre = tuple(ring.mean(axis=0))
    disc = lambda metres: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (max(1, int(round(metres / mpp)) | 1),) * 2)
    crowns = cv2.morphologyEx(cv2.morphologyEx(crowns, cv2.MORPH_CLOSE, disc(1.0)), cv2.MORPH_OPEN, disc(1.4))
    reach = cv2.GaussianBlur(cv2.distanceTransform(crowns, cv2.DIST_L2, 5), (0, 0), max(.6, .4 / mpp))
    trees, left = [], reach.copy()
    while len(trees) < 90:
        _, radius, _, (cx, cy) = cv2.minMaxLoc(left)
        metres = radius * mpp
        if metres < .9:
            break
        metres = min(metres, 9)
        cv2.circle(left, (cx, cy), max(1, int(round(metres * 1.45 / mpp))), 0, -1)
        if any(math.hypot(cx - t["_x"], cy - t["_y"]) * mpp < .8 * max(metres, t["_r"]) for t in trees):
            continue
        # A lawn or court is only rough along its edges; a crown is rough (or dark) right through.
        k = max(1, int(radius * .55))
        core = leafy[max(0, cy - k):cy + k + 1, max(0, cx - k):cx + k + 1]
        if core.mean() < .8:
            continue
        # The distance peak is the largest circle that fits; real crowns bulge past it.
        trees.append({"_x": cx, "_y": cy, "_r": metres, "x_pct": round(cx / w * 100, 3), "y_pct": round(cy / h * 100, 3), "crown_diameter_m": round(metres * 2 * 1.15, 1)})
    # Shade comes from what stands near the roof, so far trees are dropped first.
    trees.sort(key=lambda t: math.hypot(t["_x"] - centre[0], t["_y"] - centre[1]) * mpp - t["_r"])
    trees = trees[:30]
    return {"trees": [{k: v for k, v in t.items() if k[0] != "_"} for t in trees],
            "cover_pct": round(float(crowns.mean()) * 100, 1),
            "notes": ["Nhận diện theo màu và độ nhám của tán trên ảnh; chiều cao là giả định theo đường kính tán, cần kiểm tra tại chỗ."]}


class OutlineImage(StrictModel):
    image_data_url: str = Field(max_length=8_000_000)
    width_m: float = Field(ge=4, le=320)


class OutlineRequest(OutlineImage):
    at: NormalizedPoint | None = None
    box: tuple[NormalizedPoint, NormalizedPoint] | None = None
    hint: list[NormalizedPoint] | None = Field(None, min_length=3, max_length=200)
    plus: list[NormalizedPoint] = Field(default_factory=list, max_length=12)
    minus: list[NormalizedPoint] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def check_prompt(self):
        if not (self.at or self.box or self.hint):
            raise ValueError("Hãy bấm vào mái, kéo khung hoặc gửi biên mái.")
        if len(self.plus)+len(self.minus)+int(self.at is not None) > 12:
            raise ValueError("Tối đa 12 điểm.")
        if self.box and (self.box[0].x == self.box[1].x or self.box[0].y == self.box[1].y):
            raise ValueError("Khung phải có diện tích.")
        return self


# int16, little endian, 1000 steps per logit. int8 looked enough but moved the straightened outline.
_MASK_BYTES = 2 * 4 * 256 * 256
_MASK_B64_MAX = ((_MASK_BYTES + 2) // 3) * 4


class OutlineAnswer(StrictModel):
    scores: list[float] = Field(min_length=4, max_length=4)
    masks: str = Field(min_length=1, max_length=_MASK_B64_MAX)


class OutlineFinishRequest(OutlineRequest):
    answers: list[OutlineAnswer] = Field(min_length=1, max_length=3)


class OutlinesRequest(OutlineImage):
    houses: list[roof_sense.HouseOutline] = Field(min_length=1, max_length=24)


@contextmanager
def _map_compute(*, release_outline: bool = False):
    """Run map inference inside the shared compute slot, drop outline decoder, then trim memory."""
    try:
        with background_slot():
            try:
                yield
            finally:
                if release_outline:
                    roof_outline.release()
    finally:
        release_memory()


def _decode_outline_image(image_data_url: str):
    try:
        image = decode_image(image_data_url, max_pixels=4096**2)
    except ValueError as exc:
        raise HTTPException(422, "Ảnh không hợp lệ hoặc quá lớn.") from exc
    if image.shape[0] != image.shape[1] or len(image) < 32:
        raise HTTPException(422, "Ảnh vệ tinh cần có dạng vuông, từ 32 điểm ảnh mỗi cạnh.")
    return image


def _outline_response(result):
    return {**result, "notes": []} if result else {
        "ring": None, "notes": ["Chưa thấy rõ mép mái. Hãy kéo khung sát mái hơn hoặc vẽ tay."]}


def _decode_answers(answers: list[OutlineAnswer]):
    decoded = []
    for item in answers:
        try:
            raw = base64.b64decode(item.masks, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(422, "Dữ liệu mặt nạ base64 không hợp lệ.") from exc
        if len(raw) != _MASK_BYTES:
            raise HTTPException(422, f"Dữ liệu mặt nạ phải có đúng {_MASK_BYTES} byte.")
        decoded.append((item.scores, np.frombuffer(raw, dtype="<i2").reshape(4, 256, 256)))
    return decoded


def _outlines(req):
    if not roof_outline.available():
        raise HTTPException(503, "Máy chủ chưa có mô hình khớp mép mái.")
    # Always acquire background_slot before inference_lock to keep a single lock order.
    with _map_compute(release_outline=True), roof_outline.inference_lock:
        image = _decode_outline_image(req.image_data_url)
        batch = isinstance(req, OutlinesRequest)
        maps = roof_outline.roof_maps(image, req.width_m)
        if batch:
            results = roof_outline.outlines(image, req.width_m, req.houses, maps)
            return [{"id": h.id, **_outline_response(r)} for h, r in zip(req.houses, results)]
        return _outline_response(roof_outline.outline(image, req.width_m, maps=maps, at=req.at, box=req.box,
                                                      hint=req.hint, plus=req.plus, minus=req.minus))


@router.post("/outline")
def outline_place(req: OutlineRequest):
    return _outlines(req)


@router.post("/outline/plan")
def outline_plan(req: OutlineRequest):
    """Build crop and prompts for browser-side MobileSAM; only hints need roof_maps."""
    image = _decode_outline_image(req.image_data_url)
    if req.hint is None:
        return roof_outline.plan(image, req.width_m, at=req.at, box=req.box,
                                 hint=None, plus=req.plus, minus=req.minus, maps=None)
    # Always acquire background_slot before inference_lock to keep a single lock order.
    with _map_compute(), roof_outline.inference_lock:
        maps = roof_outline.roof_maps(image, req.width_m)
        return roof_outline.plan(image, req.width_m, at=req.at, box=req.box,
                                 hint=req.hint, plus=req.plus, minus=req.minus, maps=maps)


@router.post("/outline/finish")
def outline_finish(req: OutlineFinishRequest):
    """Score browser-decoded masks and straighten the winning roof outline."""
    answers = _decode_answers(req.answers)
    image = _decode_outline_image(req.image_data_url)
    # Always acquire background_slot before inference_lock to keep a single lock order.
    with _map_compute(), roof_outline.inference_lock:
        maps = roof_outline.roof_maps(image, req.width_m)
        try:
            result = roof_outline.finish(image, req.width_m, answers, at=req.at, box=req.box,
                                         hint=req.hint, plus=req.plus, minus=req.minus, maps=maps)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return _outline_response(result)


@router.post("/outlines")
def outline_places(req: OutlinesRequest):
    return _outlines(req)


def _read_place(req: ReadRequest) -> dict:
    with _map_compute():
        return roof_sense.read_picture(decode_image(req.image_data_url), req)


@router.post("/read", response_model=roof_sense.ReadAnswer)
async def read_place(req: ReadRequest):
    """Roof planes, rooftop objects, trees and neighbours in one straight-down picture (our own network, no outside service)."""
    if not (roof_sense.available() or roof_detail.available()):
        raise HTTPException(503, "Máy chủ chưa có mô hình đọc mái.")
    return await run_in_threadpool(_read_place, req)


class ObjectsRequest(StrictModel):
    image_data_url: str = Field(max_length=18_000_000)
    width_m: float = Field(ge=4, le=220)
    roof: list[NormalizedPoint] = Field(min_length=3, max_length=200)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


def rooftop_objects(req: ObjectsRequest) -> dict:
    with _map_compute():
        image = decode_image(req.image_data_url)
        if roof_detail.available():
            try:
                outline = Polygon([(p.x * req.width_m / 100, p.y * req.width_m / 100) for p in req.roof]).buffer(0)
                detail = roof_detail.read_roof(image, req.width_m, outline)
                if detail is not None:
                    return {"objects": [{"ring": _object_ring(o), "kind_guess": o["kind"], "kind": o["kind"],
                                         "height_m": o["height_m"], "height_from": "guess", "height_assumed": True,
                                         "score": o["confidence"], "seen_by": ["roofdetail"]} for o in detail[1]],
                            "notes": ["Loại vật và chiều cao là giả định có thể sửa; kỹ sư cần xác nhận."]}
            except (ValueError, OSError, RuntimeError, cv2.error):
                pass
        maps = roof_sense.read_maps(image, req.width_m) if roof_sense.available() else None
        return find_objects(image, req.width_m, [p.model_dump() for p in req.roof], req.latitude, req.longitude,
                            None if maps is None else maps[..., 2])


def _object_ring(o):
    angle = -math.radians(o["rotation_deg"])
    cx, cy = o["x_pct"] + o["width_pct"] / 2, o["y_pct"] + o["depth_pct"] / 2
    return [{"x": cx + x * math.cos(angle) - y * math.sin(angle), "y": cy + x * math.sin(angle) + y * math.cos(angle)}
            for x, y in ((-o["width_pct"] / 2, -o["depth_pct"] / 2), (o["width_pct"] / 2, -o["depth_pct"] / 2),
                         (o["width_pct"] / 2, o["depth_pct"] / 2), (-o["width_pct"] / 2, o["depth_pct"] / 2))]


@router.post("/objects")
async def objects(req: ObjectsRequest):
    """What stands on one roof: tanks, stair heads, skylights. A closer picture than /read, one roof at a time."""
    return await run_in_threadpool(rooftop_objects, req)


@router.post("/trees")
async def trees(req: TreeRequest):
    return await run_in_threadpool(detect_trees, req)
