"""Continuous, clipped roof surfaces in local metres (x east, y north)."""
from __future__ import annotations
import math
import numpy as np
from shapely import set_precision, union_all
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, unary_union

KINDS = ('flat', 'shed', 'gable', 'hip', 'l_or_t', 'thai', 'sawtooth', 'vault', 'pyramid')

def _xy(p):
    try:
        point = (float(p['x']), float(p['y'])) if isinstance(p, dict) else (float(p.x), float(p.y)) if hasattr(p, 'x') else tuple(map(float, p))
        if len(point) != 2 or not all(math.isfinite(v) for v in point): raise ValueError()
        return point
    except (TypeError, KeyError, ValueError, OverflowError):
        raise ValueError('Tọa độ cần đúng hai số hữu hạn trên mặt phẳng mái.') from None

def _outline(outline):
    try:
        points = [_xy(p) for p in outline]
        if len(points) > 3 and points[0] == points[-1]:
            points.pop()
        if not 3 <= len(points) <= 40 or not all(math.isfinite(v) and abs(v) <= 100000 for p in points for v in p):
            raise ValueError()
        if any(math.dist(a,b) < 1e-8 for a,b in zip(points,points[1:]+points[:1])): raise ValueError()
        # Collinear corners describe one eave, not additional planes.
        changed = True
        while changed and len(points) > 3:
            changed = False
            for i,b in enumerate(points):
                a,c = points[i-1],points[(i+1)%len(points)]
                cross=(b[0]-a[0])*(c[1]-b[1])-(b[1]-a[1])*(c[0]-b[0])
                dot=(b[0]-a[0])*(c[0]-b[0])+(b[1]-a[1])*(c[1]-b[1])
                if abs(cross)<=1e-10*math.dist(a,b)*math.dist(b,c) and dot>0:
                    points.pop(i);changed=True;break
        poly = Polygon(points)
        x0, y0, x1, y1 = poly.bounds
        if not poly.is_valid or poly.area < .05 or max(x1-x0, y1-y0) > 2000 or poly.area / max(poly.length, 1) < .025:
            raise ValueError()
        return orient(poly)
    except (TypeError, KeyError, ValueError, OverflowError):
        raise ValueError('Biên mái cần là đa giác đơn có 3–40 góc, không tự cắt, quá mảnh hoặc quá lớn.') from None

def _parts(g):
    if isinstance(g, Polygon):
        return [g] if g.area > 1e-9 else []
    return [p for child in getattr(g, 'geoms', []) for p in _parts(child)]

def _clip(poly, a, b, c):
    # The bounding rectangle is clipped first so concave outlines can split safely.
    x0,y0,x1,y1 = poly.bounds
    ring = [(x0-1,y0-1),(x1+1,y0-1),(x1+1,y1+1),(x0-1,y1+1)]
    out = []
    for p,q in zip(ring, ring[1:]+ring[:1]):
        u,v = a*p[0]+b*p[1]+c, a*q[0]+b*q[1]+c
        if u <= 1e-9: out.append(p)
        if (u < 0 < v) or (v < 0 < u):
            t = u/(u-v); out.append((p[0]+t*(q[0]-p[0]),p[1]+t*(q[1]-p[1])))
    return poly.intersection(Polygon(out)) if len(out) >= 3 else Polygon()

def _faces(pieces, tilt_from, precision=1e-6):
    # Nearly identical corners make later unions drop whole faces; a micrometre grid removes them.
    pieces = [(q,a,b,c) for p,a,b,c in pieces for q in _parts(set_precision(p, precision))]
    low = min(a*x+b*y+c for p,a,b,c in pieces for x,y in p.exterior.coords)
    out = []
    for p,a,b,c in pieces:
        centre = p.centroid
        out.append({'polygon':[{'x':x,'y':y} for x,y in list(p.exterior.coords)[:-1]],
                    'tilt_deg':math.degrees(math.atan(math.hypot(a,b))),
                    'downhill_deg':math.degrees(math.atan2(-a,-b))%360 if a or b else 180.,
                    'height_above_eave_m':a*centre.x+b*centre.y+c-low,
                    'plane':[a,b,c-low], 'tilt_from':tilt_from})
    return out


_SKELETON_ERROR = 'Chưa hỗ trợ bộ xương thẳng cho biên mái lõm này. Hãy dùng mái chữ A hoặc tự vẽ đường nóc để chia mặt.'


def _surface_ok(poly, pieces):
    if not pieces or any(not p.is_valid or p.interiors for p, *_ in pieces): return False
    shapes = [p for p, *_ in pieces]
    union = unary_union(shapes)
    tolerance = max(1e-7, poly.area * 1e-7)
    if union.symmetric_difference(poly).area > tolerance or sum(p.area for p in shapes)-union.area > tolerance: return False
    for i, (p, a, b, c) in enumerate(pieces):
        for q, u, v, w in pieces[:i]:
            shared = p.boundary.intersection(q.boundary)
            for part in getattr(shared, 'geoms', [shared]):
                if any(abs((a-u)*x+(b-v)*y+c-w) > 1e-6 for x,y in getattr(part, 'coords', [])): return False
    return True


def _hip(poly, slope):
    coords = np.asarray(poly.exterior.coords[:-1])
    directions = np.roll(coords, -1, axis=0)-coords
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    normals = np.column_stack((-directions[:, 1], directions[:, 0]))
    seats = -np.einsum('ij,ij->i', normals, coords)
    if poly.convex_hull.area-poly.area <= poly.area*1e-10:
        pieces = []
        for i, (normal, seat) in enumerate(zip(normals, seats)):
            region = poly
            for j, (other, offset) in enumerate(zip(normals, seats)):
                if i != j and not region.is_empty: region = _clip(region, *(normal-other), seat-offset)
            pieces.extend((p, *(normal*slope), seat*slope) for p in _parts(region))
        return pieces
    groups = {}; canonical = []
    for i,(normal,seat) in enumerate(zip(normals,seats)):
        same=next((j for j in groups if np.linalg.norm(normal-normals[j])<1e-10 and abs(seat-seats[j])<1e-8),i)
        groups.setdefault(same,[]).append(i); canonical.append(same)
    loops = [canonical]; swept = [[] for _ in coords]; now = 0.
    scale = max(poly.bounds[2]-poly.bounds[0], poly.bounds[3]-poly.bounds[1], 1.)
    epsilon = scale*1e-9
    for _ in range(len(coords)*4):
        if not loops: break
        moving = []; events = []
        for loop in loops:
            ns, cs = normals[loop], seats[loop]
            matrices = np.stack((np.roll(ns, 1, axis=0), ns), axis=1)
            if np.any(np.abs(np.linalg.det(matrices))<1e-12): raise ValueError(_SKELETON_ERROR)
            origins = np.linalg.solve(matrices,-np.stack((np.roll(cs,1),cs),axis=1)[...,None])[...,0]
            velocities = np.linalg.solve(matrices,np.ones((len(loop),2,1)))[...,0]
            moving.append((loop, origins, velocities))
            tangents = directions[loop]
            lengths = np.einsum('ij,ij->i', np.roll(origins, -1, axis=0)-origins, tangents)
            rates = np.einsum('ij,ij->i', np.roll(velocities, -1, axis=0)-velocities, tangents)
            events.extend(-lengths[i]/rate for i, rate in enumerate(rates) if rate < -1e-12 and -lengths[i]/rate > now+epsilon*.01)
            for i in range(len(loop)):
                before, after = tangents[i-1], tangents[i]
                if before[0]*after[1]-before[1]*after[0] >= -1e-12: continue
                for j, edge in enumerate(loop):
                    if j in (i, (i-1)%len(loop)): continue
                    rate = float(normals[edge]@velocities[i]-1)
                    if rate >= -1e-12: continue
                    time = -float(normals[edge]@origins[i]+seats[edge])/rate
                    if time <= now+epsilon*.01: continue
                    hit = origins[i]+velocities[i]*time
                    p = origins[j]+velocities[j]*time; q = origins[(j+1)%len(loop)]+velocities[(j+1)%len(loop)]*time
                    along = float((hit-p)@directions[edge]); length = float((q-p)@directions[edge])
                    if -epsilon <= along <= length+epsilon: events.append(time)
        if not events: raise ValueError(_SKELETON_ERROR)
        end = min(events); following = []
        delta = min(epsilon, (end-now)/4)
        for loop, origins, velocities in moving:
            start_ring, end_ring = origins+velocities*now, origins+velocities*end
            for i, edge in enumerate(loop):
                strip = Polygon([start_ring[i], start_ring[(i+1)%len(loop)], end_ring[(i+1)%len(loop)], end_ring[i]])
                if strip.area > 1e-14:
                    swept[edge].extend(_parts(strip.buffer(0)))
            # Between events vertices are affine in time. A tiny miter inset resolves all
            # simultaneous edge/split events; only its edge identities are retained.
            before = Polygon(origins+velocities*(end-delta))
            if not before.is_valid: raise ValueError(_SKELETON_ERROR)
            after = before.buffer(-2*delta, join_style=2, mitre_limit=1e10)
            for part in _parts(after):
                if part.area < epsilon**2: continue
                ring = list(orient(part).exterior.coords); ids = []
                for p, q in zip(ring, ring[1:]):
                    vector = np.subtract(q, p); length = np.linalg.norm(vector)
                    if length < epsilon*.01: continue
                    normal = np.array([-vector[1], vector[0]])/length; middle = (np.array(p)+q)/2
                    errors = np.linalg.norm(normals[loop]-normal,axis=1)*scale+np.abs(normals[loop]@middle+seats[loop]-end-delta)
                    best=int(np.argmin(errors))
                    if errors[best]>scale*1e-6: raise ValueError(_SKELETON_ERROR)
                    edge=loop[best]
                    if not ids or ids[-1]!=edge: ids.append(edge)
                if len(ids)>1 and ids[0]==ids[-1]: ids.pop()
                if len(ids)>=3: following.append(ids)
        loops, now = following, end
    if loops: raise ValueError(_SKELETON_ERROR)
    pieces = []
    for edge,eaves in groups.items():
        face=union_all(swept[edge],grid_size=1e-8)
        tangent=directions[edge]
        intervals=sorted((float(coords[i]@tangent),float(coords[(i+1)%len(coords)]@tangent),i) for i in eaves)
        for k,(lo,hi,i) in enumerate(intervals):
            region=face
            if k: region=_clip(region,*(-tangent),(intervals[k-1][1]+lo)/2)
            if k+1<len(intervals): region=_clip(region,*tangent,-(hi+intervals[k+1][0])/2)
            if not isinstance(region,Polygon) or not region.is_valid or region.interiors: raise ValueError(_SKELETON_ERROR)
            pieces.append((region,*(normals[i]*slope),seats[i]*slope))
    if not _surface_ok(poly, pieces): raise ValueError(_SKELETON_ERROR)
    return pieces


def _crossed_gable(poly, slope):
    from itertools import combinations
    from shapely.affinity import rotate
    error = 'Mái giao chữ A cần biên chữ L hoặc T gồm hai hình chữ nhật. Chưa ghép được 3–4 nhánh: '
    coords = list(poly.exterior.coords)
    p,q = max(zip(coords, coords[1:]), key=lambda pq: math.dist(*pq))
    angle = math.degrees(math.atan2(q[1]-p[1], q[0]-p[0]))
    local = rotate(poly, -angle, origin=(0,0))
    points = np.asarray(local.exterior.coords)
    edges = np.diff(points, axis=0)
    if np.any(np.min(np.abs(edges),axis=1) > np.linalg.norm(edges,axis=1)*math.sin(math.radians(3))+1e-8):
        raise ValueError(error+'có cạnh lệch quá 3 độ so với hai hướng vuông góc.')
    xs = sorted({round(x,7) for x,y in points}); ys = sorted({round(y,7) for x,y in points})
    rectangles = []
    for i,x in enumerate(xs):
        for xx in xs[i+1:]:
            for j,y in enumerate(ys):
                for yy in ys[j+1:]:
                    rect = box(x,y,xx,yy)
                    if rect.area > .01 and rect.difference(local).area < poly.area*1e-8:
                        rectangles.append(rect)
    # Maximal rectangles describe wings; grid cells would invent short ridges at every step.
    maximal = []
    for rect in sorted(rectangles,key=lambda r:-r.area):
        x0,y0,x1,y1 = rect.bounds
        if not any(a<=x0+1e-7 and b<=y0+1e-7 and c>=x1-1e-7 and d>=y1-1e-7 for a,b,c,d in (r.bounds for r in maximal)):
            maximal.append(rect)
    selected = None
    for count in range(2,5):
        covers = [group for group in combinations(maximal,count) if unary_union(group).symmetric_difference(local).area < poly.area*1e-7]
        if covers:
            selected = max(covers,key=lambda group:sum(r.area for r in group)); break
    if selected is None:
        raise ValueError(error+'biên không tách được thành 2–4 hình chữ nhật, hoặc các cạnh chưa thẳng hàng.')
    ordered = sorted(selected,key=lambda r:(min(r.bounds[2]-r.bounds[0],r.bounds[3]-r.bounds[1]),r.area,r.bounds),reverse=True)
    domains = []
    for i,rect in enumerate(ordered):
        x0,y0,x1,y1 = rect.bounds
        horizontal = x1-x0 > y1-y0
        for main in ordered[:i]:
            ax0,ay0,ax1,ay1 = main.bounds
            if horizontal == (ax1-ax0 > ay1-ay0) or rect.intersection(main).area < 1e-8:
                continue
            # A smaller wing stops at the main ridge; it cannot open a new gable across the far eave.
            if horizontal:
                if x1>ax1+1e-6 and x0>=ax0-1e-6: x0=max(x0,(ax0+ax1)/2)
                elif x0<ax0-1e-6 and x1<=ax1+1e-6: x1=min(x1,(ax0+ax1)/2)
            else:
                if y1>ay1+1e-6 and y0>=ay0-1e-6: y0=max(y0,(ay0+ay1)/2)
                elif y0<ay0-1e-6 and y1<=ay1+1e-6: y1=min(y1,(ay0+ay1)/2)
        if x1<=x0 or y1<=y0:
            raise ValueError(error+'một nhánh bị hai nóc chính chặn hết.')
        region = box(x0,y0,x1,y1)
        planes = [(0.,slope,-y0*slope),(0.,-slope,y1*slope)] if horizontal else [(slope,0.,-x0*slope),(-slope,0.,x1*slope)]
        for (a,b,c),(u,v,w) in (planes,planes[::-1]):
            domains.append((_clip(region,a-u,b-v,c-w),a,b,c))
    grouped = {}
    for region,a,b,c in domains:
        grouped.setdefault((a,b,c),[]).append(region)
    domains = [(unary_union(regions),*plane) for plane,regions in grouped.items()]
    pieces = []
    for i,(region,a,b,c) in enumerate(domains):
        for j,(other,u,v,w) in enumerate(domains):
            if i==j or region.is_empty: continue
            overlap = region.intersection(other)
            if not overlap.is_empty:
                region = region.difference(overlap).union(_clip(overlap,u-a,v-b,w-c))
        pieces.extend((p,a,b,c) for p in _parts(region))
    radians=math.radians(angle); co,si=math.cos(radians),math.sin(radians)
    pieces=[(rotate(q,angle,origin=(0,0)),co*a-si*b,si*a+co*b,c) for p,a,b,c in pieces for q in _parts(set_precision(p,1e-8))]
    if any(p.area < .01-1e-8 for p,*_ in pieces):
        raise ValueError(error+'giao nhánh tạo mặt mái nhỏ hơn 0,01 m².')
    if not _surface_ok(poly,pieces):
        raise ValueError(error+'giao nhánh không liên tục hoặc không phủ kín biên mái.')
    return pieces

def fit_shape(outline, kind, ridge_deg=None, tilt_deg=None, params=None):
    poly = _outline(outline); params = params or {}
    if kind not in KINDS: raise ValueError('Dạng mái chưa được hỗ trợ.')
    tilt = 20. if tilt_deg is None else float(tilt_deg)
    if not math.isfinite(tilt) or not 0 <= tilt <= 60: raise ValueError('Độ dốc phải từ 0 đến 60 độ.')
    slope = math.tan(math.radians(tilt))
    if kind == 'flat' or slope == 0: return _faces([(poly,0.,0.,0.)], 'assumed')
    if kind in ('hip','l_or_t'):
        ends = params.get('ends','hip')
        if ends not in ('hip','gable'): raise ValueError('Đầu mái cần là hip hoặc gable.')
        pieces = _crossed_gable(poly,slope) if kind=='l_or_t' and ends=='gable' else _hip(poly,slope)
        return _faces(pieces,'assumed',precision=1e-8 if ends=='gable' else 1e-6)
    rect=list(poly.minimum_rotated_rectangle.exterior.coords)
    p,q=max(zip(rect,rect[1:]),key=lambda pq:math.dist(*pq))
    angle=math.atan2(q[1]-p[1],q[0]-p[0]) if ridge_deg is None else math.radians(float(ridge_deg))
    if not math.isfinite(angle): raise ValueError('Hướng nóc không hợp lệ.')
    ux,uy=-math.sin(angle),math.cos(angle)
    vals=[ux*x+uy*y for x,y in poly.exterior.coords]; lo,hi=min(vals),max(vals); span=hi-lo; mid=(hi+lo)/2
    if kind == 'pyramid':
        vx,vy=math.cos(angle),math.sin(angle); vs=[vx*x+vy*y for x,y in poly.exterior.coords]; vl,vh=min(vs),max(vs)
        peak=min(span,vh-vl)/2*slope
        planes=[(ux*peak/(span/2),uy*peak/(span/2),-lo*peak/(span/2)),(-ux*peak/(span/2),-uy*peak/(span/2),hi*peak/(span/2)),(vx*peak/((vh-vl)/2),vy*peak/((vh-vl)/2),-vl*peak/((vh-vl)/2)),(-vx*peak/((vh-vl)/2),-vy*peak/((vh-vl)/2),vh*peak/((vh-vl)/2))]
        pieces=[]
        for i,(a,b,c) in enumerate(planes):
            region=poly
            for j,(u,v,w) in enumerate(planes):
                if i!=j and not region.is_empty: region=_clip(region,a-u,b-v,c-w)
            pieces.extend((p,a,b,c) for p in _parts(region))
        return _faces(pieces,'assumed')
    count=params.get('count',4 if kind=='vault' else 3)
    if kind in ('sawtooth','vault') and (isinstance(count,bool) or not isinstance(count,(int,float)) or not float(count).is_integer() or not 2 <= count <= 24): raise ValueError('Số nhịp hoặc dải mái phải là số nguyên từ 2 đến 24.')
    if kind=='shed': knots=[(lo,0.),(hi,span*slope)]
    elif kind=='gable': knots=[(lo,0.),(mid,span/2*slope),(hi,0.)]
    elif kind=='thai': knots=[(lo,0.),(lo+span*.25,span*.15*slope),(mid,span*.4*slope),(hi-span*.25,span*.15*slope),(hi,0.)]
    elif kind=='sawtooth': knots=[(lo+span*i/(2*int(count)),(span/(2*int(count))*slope) if i%2 else 0.) for i in range(2*int(count)+1)]
    else: knots=[(lo+span*i/int(count),span*slope/4*(1-(2*i/int(count)-1)**2)) for i in range(int(count)+1)]
    pieces=[]
    for (t0,z0),(t1,z1) in zip(knots,knots[1:]):
        m=(z1-z0)/(t1-t0); c=z0-m*t0
        region=_clip(_clip(poly,-ux,-uy,t0),ux,uy,-t1)
        pieces.extend((p,m*ux,m*uy,c) for p in _parts(region))
    return _faces(pieces,'assumed')

def _equal_folds(outline, lines, slopes=None, tilt_deg=None):
    poly=_outline(outline); segments=[]
    for line in lines:
        if len(line)!=2: raise ValueError('Mỗi đường nóc cần đúng hai đầu mút.')
        try: segment=LineString([_xy(p) for p in line])
        except (TypeError,ValueError): raise ValueError('Đường nóc cần hai tọa độ phẳng hợp lệ.') from None
        if not segment.is_valid or segment.length<.05: raise ValueError('Đường nóc quá ngắn hoặc không hợp lệ.')
        # An end a hand's width from the eave is meant to touch it: push it through and leave it
        # long, because a line cut exactly at the eave can miss it by a rounding error.
        a,b=map(np.asarray,segment.coords); out=(b-a)/segment.length*.3
        if poly.exterior.distance(Point(a))<.15: a=a-out
        if poly.exterior.distance(Point(b))<.15: b=b+out
        segments.append(LineString([a,b]))
    if not segments: return fit_shape(outline,'flat')
    cells=[p for p in polygonize(unary_union([poly.boundary,*segments])) if poly.covers(p.representative_point())]
    if len(cells)<2: raise ValueError('Đường nóc phải chia biên mái thành ít nhất hai mặt; hãy kéo hai đầu chạm biên mái.')
    tilt=20. if tilt_deg is None else float(tilt_deg)
    if not math.isfinite(tilt) or not 0<=tilt<=60: raise ValueError('Độ dốc phải từ 0 đến 60 độ.')
    gradients=[]
    if slopes is not None:
        if len(slopes)!=len(cells): raise ValueError('Cần một cặp độ dốc đo cho mỗi mặt mái.')
        gradients=[_xy(s) for s in slopes]
        if not all(math.isfinite(v) for g in gradients for v in g): raise ValueError('Độ dốc đo không hợp lệ.')
    else:
        pitch=math.tan(math.radians(tilt))
        edges=list(poly.exterior.coords); candidates=[]; shared_edges=[]
        for i,cell in enumerate(cells):
            choices=[]; eaves=[]; folds=[]
            for p,q in zip(edges,edges[1:]):
                edge=LineString([p,q]); length=cell.boundary.intersection(edge).length
                if length>1e-6:
                    dx,dy=q[0]-p[0],q[1]-p[1]; n=np.array([-dy,dx])/math.hypot(dx,dy)
                    eaves.append((n,length));choices.append(n)
            for j,other in enumerate(cells):
                if i==j: continue
                shared=cell.boundary.intersection(other.boundary)
                if shared.length<1e-6: continue
                for part in getattr(shared,'geoms',[shared]):
                    if not hasattr(part,'coords') or part.length<1e-6: continue
                    p,q=np.asarray(part.coords[0]),np.asarray(part.coords[-1]);d=q-p
                    if np.linalg.norm(d)<1e-8: continue
                    normal=np.array([-d[1],d[0]])/np.linalg.norm(d)
                    toward=np.asarray(part.interpolate(.5,normalized=True).coords[0])-np.asarray(cell.representative_point().coords[0])
                    if normal@toward<0: normal=-normal
                    folds.append((normal,part.length));choices.extend([normal,-normal])
                    if j<i: shared_edges.append((i,j,p,q))
            unique=[]
            for n in choices:
                if not any(np.linalg.norm(n-v)<1e-7 for v in unique): unique.append(n)
            # Eaves give downhill direction; folds without an eave alternate across a ridge or valley.
            unique.sort(key=lambda n:sum(float(n@v)*length*4 for v,length in eaves)+sum(float(n@v)*length for v,length in folds),reverse=True)
            candidates.append([n*pitch for n in unique] or [np.zeros(2)])
        neighbours={i:[] for i in range(len(cells))}
        for i,j,p,q in shared_edges:
            neighbours[i].append((j,p,q));neighbours[j].append((i,p,q))
        chosen={}; solution=None; attempts=0
        def search():
            nonlocal solution, attempts
            attempts += 1
            if attempts > 128: return False
            if len(chosen)==len(cells):
                rows=[];values=[]
                for i,j,p,q in shared_edges:
                    for point in (p,q):
                        row=np.zeros(len(cells));row[i]=1;row[j]=-1
                        rows.append(row);values.append((chosen[j]-chosen[i])@point)
                rows.append(np.eye(len(cells))[0]);values.append(0.)
                seats=np.linalg.lstsq(rows,values,rcond=None)[0]
                if np.max(np.abs(np.asarray(rows)@seats-values))<=1e-6:
                    solution=[tuple(chosen[i]) for i in range(len(cells))];return True
                return False
            index=max((i for i in range(len(cells)) if i not in chosen),key=lambda i:(sum(j in chosen for j,_,_ in neighbours[i]),-len(candidates[i])))
            for gradient in candidates[index]:
                if any(abs(float((gradient-chosen[j])@(q-p)))>1e-6*max(1.,np.linalg.norm(q-p)) or pitch>0 and np.linalg.norm(gradient-chosen[j])<1e-7 for j,p,q in neighbours[index] if j in chosen): continue
                chosen[index]=gradient
                if search(): return True
                del chosen[index]
            return False
        if not search(): raise ValueError('Các đường gấp chưa tạo được mái liên tục với một độ dốc; hãy nối các đầu đường, sửa hướng đường gấp hoặc đo độ dốc từng mặt.')
        gradients=solution
    equations=[]; targets=[]
    for i,p in enumerate(cells):
        for j in range(i):
            shared=p.boundary.intersection(cells[j].boundary)
            if shared.length<1e-7: continue
            for part in getattr(shared,'geoms',[shared]):
                if not hasattr(part,'coords'): continue
                for x,y in part.coords:
                    row=np.zeros(len(cells)); row[i]=1;row[j]=-1
                    equations.append(row);targets.append((np.array(gradients[j])-gradients[i])@np.array([x,y]))
    equations.append(np.eye(len(cells))[0]);targets.append(0.)
    seats=np.linalg.lstsq(equations,targets,rcond=None)[0]
    if np.max(np.abs(np.asarray(equations)@seats-targets))>1e-6: raise ValueError('Các độ dốc này không tạo được mái liên tục tại đường gấp; hãy sửa đường nóc hoặc độ dốc.')
    return _faces([(p,*g,float(c)) for p,g,c in zip(cells,gradients,seats)],'measured' if slopes is not None else 'assumed')


def _cell_edges(cells):
    rings = [list(cell.exterior.coords) for cell in cells]; edges = {}; shared = []
    for i,ring in enumerate(rings):
        for a,b in zip(ring,ring[1:]):
            key = tuple(sorted((tuple(round(v,8) for v in a),tuple(round(v,8) for v in b))))
            edges.setdefault(key,[]).append((i,a,b))
    unmatched = []
    for owners in edges.values():
        if len(owners)==2:
            (i,a,b),(j,_,_) = owners; shared.append((i,j,a,b))
        else: unmatched.extend(owners)
    vertices = set((round(x,8),round(y,8)) for ring in rings for x,y in ring); noded = {}
    for i,a,b in unmatched:
        dx,dy = b[0]-a[0],b[1]-a[1]; squared = dx*dx+dy*dy
        if squared < 1e-16: continue
        nodes = [(0.,a),(1.,b)]; tolerance = math.sqrt(squared)*1e-7
        for p in vertices:
            along = (p[0]-a[0])*dx+(p[1]-a[1])*dy
            if 1e-8 < along < squared-1e-8 and abs(dx*(p[1]-a[1])-dy*(p[0]-a[0])) < tolerance: nodes.append((along/squared,p))
        nodes.sort()
        for (_,p),(_,q) in zip(nodes,nodes[1:]):
            key = tuple(sorted((tuple(round(v,8) for v in p),tuple(round(v,8) for v in q))))
            if key in noded and noded[key] != i: shared.append((i,noded[key],p,q))
            else: noded[key] = i
    return shared


def _shared_lines(cells):
    from shapely.geometry import MultiLineString
    from shapely.ops import linemerge
    pairs = {}; lines = []
    for i,j,a,b in _cell_edges(cells): pairs.setdefault(tuple(sorted((i,j))),[]).append((a,b))
    for segments in pairs.values():
        if len(segments)==1:
            lines.append(segments[0]); continue
        shared = linemerge(MultiLineString(segments))
        for part in getattr(shared,'geoms',[shared]):
            if part.length > 1e-7: lines.append((part.coords[0],part.coords[-1]))
    return lines


def _eave_models(poly, cells):
    corners = list(poly.exterior.coords); models = []
    for cell in cells:
        ring = list(cell.exterior.coords); whole = []; partial = []
        for a,b in zip(corners,corners[1:]):
            dx,dy = b[0]-a[0],b[1]-a[1]; length = math.hypot(dx,dy); total = 0.
            for p,q in zip(ring,ring[1:]):
                if abs(dx*(p[1]-a[1])-dy*(p[0]-a[0])) <= length*2e-7 and abs(dx*(q[1]-a[1])-dy*(q[0]-a[0])) <= length*2e-7 and all(-2e-7 <= ((v[0]-a[0])*dx+(v[1]-a[1])*dy)/length <= length+2e-7 for v in (p,q)):
                    total += math.dist(p,q)
            if total > 1e-7:
                normal = np.array([-dy,dx])/length; item = (total,np.array([*normal,-normal@a]))
                partial.append(item)
                if total >= length-2e-7: whole.append(item)
        models.append((max(whole or partial,key=lambda item:item[0])[1],len(whole)==1) if whole or partial else (None,False))
    return models


def tidy_junctions(outline, pieces, max_move):
    # Shared vertex identities preserve topology during plane intersection.
    vertices = {}; rings = []
    corners = list(outline.exterior.coords)[:-1]
    edges = [LineString(edge) for edge in zip(corners,corners[1:]+corners[:1])]
    for i, (shape, *_) in enumerate(pieces):
        ring = []
        for point in list(shape.exterior.coords)[:-1]:
            key = tuple(round(v, 8) for v in point)
            if key not in vertices: vertices[key] = [np.asarray(point), set()]
            vertices[key][1].add(i); ring.append(key)
        rings.append(ring)
    moved = {}; largest = 0.
    for key, (point, faces) in vertices.items():
        rows = []; targets = []; indices = sorted(faces)
        for i in indices[1:]:
            diff = np.subtract(pieces[i][1:], pieces[indices[0]][1:])
            norm = np.linalg.norm(diff[:2])
            if norm < 1e-10:
                if abs(diff[2]) > 1e-7: raise ValueError('Hai mặt mái không gặp nhau.')
                continue
            rows.append(diff[:2]/norm); targets.append(-diff[2]/norm)
        corner = next((c for c in corners if math.dist(c, point) < 1e-7), None)
        if corner is not None:
            value = np.asarray(corner)
        else:
            pt = Point(point); boundary = min(edges, key=lambda edge: edge.distance(pt))
            if boundary.distance(pt) < 1e-7:
                a, b = np.asarray(boundary.coords); normal = np.array([a[1]-b[1], b[0]-a[0]])
                normal /= np.linalg.norm(normal); rows.append(normal); targets.append(normal@a)
            value = point+np.linalg.lstsq(rows, np.asarray(targets)-np.asarray(rows)@point, rcond=None)[0] if rows else point
        if rows and np.max(np.abs(np.asarray(rows)@value-targets)) > 1e-6:
            raise ValueError('Các mặt chưa gặp nhau tại một đỉnh mái.')
        distance = float(np.linalg.norm(value-point)); largest = max(largest, distance)
        if distance > max_move+1e-8: raise ValueError('Đỉnh mái cần nắn quá xa.')
        moved[key] = tuple(value)
    result = [(Polygon([moved[k] for k in ring]), *piece[1:]) for ring, piece in zip(rings, pieces)]
    if any(p.area < 1e-6 for p, *_ in result) or not _surface_ok(outline, result):
        raise ValueError('Các nếp chưa tạo được mái liên tục.')
    return result, largest


def _snap_folds(poly, lines, join=.3):
    from shapely.ops import nearest_points
    corners = list(poly.exterior.coords)[:-1]; ends = []; segments = []
    for line in lines:
        if len(line) != 2: raise ValueError('Mỗi đường nóc cần đúng hai đầu mút.')
        pair = [_xy(p) for p in line]
        if math.dist(*pair) < 1e-7: raise ValueError('Đường nóc cần có hai đầu khác nhau.')
        ends.extend(pair)
    parents = list(range(len(ends)))
    def root(i):
        while parents[i] != i: i = parents[i]
        return i
    # Nearest ends first, and never both ends of one fold: a short ridge must survive the joining.
    pairs = sorted((math.dist(a, b), i, j) for i, a in enumerate(ends) for j, b in enumerate(ends[:i]) if i//2 != j//2)
    for distance, i, j in pairs:
        if distance > join+1e-8: break
        a, b = root(i), root(j)
        if a == b: continue
        folds = [k//2 for k in range(len(ends)) if root(k) in (a, b)]
        if len(folds) == len(set(folds)): parents[a] = b
    groups = {}
    for i, point in enumerate(ends): groups.setdefault(root(i), []).append(point)
    joined = {}
    for key, points in groups.items():
        centre = np.mean(points, axis=0)
        corner = min(corners, key=lambda p: math.dist(p, centre))
        if math.dist(corner, centre) <= join+1e-8: centre = np.asarray(corner)
        elif poly.boundary.distance(Point(centre)) <= join+1e-8: centre = np.asarray(nearest_points(poly.boundary, Point(centre))[0].coords[0])
        joined[key] = tuple(centre)
    snapped = [[joined[root(i)], joined[root(i+1)]] for i in range(0, len(ends), 2)]
    # Project each junction once; repeated projection can create tiny extra cells.
    processed = set()
    for line in list(snapped):
        for point in line:
            if point in processed: continue
            processed.add(point)
            if poly.boundary.distance(Point(point)) < 1e-7 or sum(math.dist(point,p) < 1e-8 for pair in snapped for p in pair) >= 3: continue
            best = (join+1e-8, None)
            for other in snapped:
                if any(math.dist(point,end) < 1e-7 for end in other): continue
                a,b = other; dx,dy = b[0]-a[0],b[1]-a[1]; length = dx*dx+dy*dy
                if length < 1e-14: continue
                t = max(0.,min(1.,((point[0]-a[0])*dx+(point[1]-a[1])*dy)/length))
                hit = (a[0]+t*dx,a[1]+t*dy); distance = math.dist(point,hit)
                if distance < best[0]: best = distance,hit
            if best[1] is not None:
                snapped = [[best[1] if math.dist(v, point) < 1e-8 else v for v in pair] for pair in snapped]
                processed.add(best[1])
    for i, line in enumerate(snapped):
        segment = LineString(line)
        if segment.length < 1e-7: raise ValueError(f'Nếp số {i+1} quá ngắn sau khi nối đầu.')
        for other in segments:
            if segment.crosses(other): raise ValueError(f'Nếp số {i+1} cắt ngang một nếp khác; hãy nối tại đầu nếp.')
        segments.append(segment)
    graph = union_all([poly.boundary, *[s.intersection(poly) for s in segments]], grid_size=1e-8)
    cells = [p for p in polygonize(graph) if poly.covers(p.representative_point())]
    if len(cells) < 2: raise ValueError('Đường nóc phải chia biên mái thành ít nhất hai mặt; hãy kéo hai đầu chạm biên mái.')
    degree = {}; seams = _shared_lines(cells)
    for a, b in seams:
        for point in (a, b):
            key = tuple(round(v, 7) for v in point); degree[key] = degree.get(key, 0)+1
    if len(corners) == 4 and any(n > 4 and poly.boundary.distance(Point(p)) > 1e-6 for p,n in degree.items()):
        raise ValueError('Các nếp hình sao chưa xác định được mái thoát nước.')
    shared = unary_union([LineString(line) for line in seams])
    coverage = shared.buffer(2e-7, quad_segs=1, join_style=2)
    for i, segment in enumerate(segments):
        if segment.intersection(poly).difference(coverage).length > 1e-6:
            raise ValueError(f'Nếp số {i+1} còn đầu chưa nối; hãy nối đầu nếp vào biên hoặc nếp khác.')
    return snapped, cells


def _free_folds(poly, cells, tilt, models, shared):
    corners = list(poly.exterior.coords); bases = []; count = 0; eaves = []
    for i, (basis, _) in enumerate(models):
        if basis is not None:
            bases.append((count, basis[:,None])); eaves.append((i,count)); count += 1
        else:
            bases.append((count, np.eye(3))); count += 3
    if not eaves: raise ValueError('Chưa xác định được mép thoát nước của mái.')
    matrices = []
    for start, basis in bases:
        matrix = np.zeros((3, count)); matrix[:, start:start+basis.shape[1]] = basis; matrices.append(matrix)
    rows = []
    for i,j,a,b in shared:
        for point in (a,b): rows.append(np.array([*point,1.])@(matrices[i]-matrices[j]))
    mean = np.zeros(count)
    for i, column in eaves: mean[column] = cells[i].area/poly.area
    a = np.asarray(rows)
    # A weak common-pitch prior limits noise amplification on short valley branches.
    prior = np.zeros((len(eaves),count))
    for row,(_,column) in zip(prior,eaves): row[column] = 1.; row -= mean/mean.sum()
    span = min(poly.bounds[2]-poly.bounds[0],poly.bounds[3]-poly.bounds[1])
    gram = a.T@a+(.25*span)**2*(prior.T@prior)
    system = np.block([[gram, mean[:, None]], [mean[None, :], np.zeros((1, 1))]])
    solution = np.linalg.lstsq(system, np.r_[np.zeros(count), math.tan(math.radians(tilt))], rcond=None)[0][:-1]
    # Project noisy junctions onto the continuity constraints before intersecting planes.
    nodes = {}
    for i, cell in enumerate(cells):
        for point in list(cell.exterior.coords)[:-1]:
            key = tuple(round(v, 8) for v in point)
            if key not in nodes: nodes[key] = [np.asarray(point), set()]
            nodes[key][1].add(i)
    moving = []; size = count; boundary_edges = [LineString(edge) for edge in zip(corners,corners[1:])]
    for point, incident in nodes.values():
        if len(incident) < 2: continue
        if min(math.dist(point, corner) for corner in corners) < 1e-7: basis = np.zeros((2, 0))
        else:
            pt = Point(point); edge = min(boundary_edges,key=lambda edge:edge.distance(pt))
            if edge.distance(pt) < 1e-7:
                tangent = np.subtract(edge.coords[-1],edge.coords[0]); basis = (tangent/np.linalg.norm(tangent))[:,None]
            else: basis = np.eye(2)
        moving.append((point, sorted(incident), basis, size)); size += basis.shape[1]
    values = np.r_[solution, np.zeros(size-count)]; variance = np.r_[np.full(count, .01**2), np.full(size-count, .3**2)]
    for _ in range(8):
        jacobian = []; residual = []
        for point, incident, basis, start in moving:
            at = point+basis@values[start:start+basis.shape[1]]
            for i in incident[1:]:
                diff = matrices[i]-matrices[incident[0]]; plane = diff@values[:count]
                row = np.zeros(size); row[:count] = np.array([*at,1.])@diff
                row[start:start+basis.shape[1]] = plane[:2]@basis
                if np.linalg.norm(row) < 1e-10: continue
                jacobian.append(row); residual.append(np.array([*at,1.])@plane)
        jacobian.append(np.r_[mean,np.zeros(size-count)]); residual.append(mean@values[:count]-mean@solution)
        if max(map(abs,residual)) < 1e-10: break
        jacobian = np.asarray(jacobian)
        multipliers = np.linalg.lstsq((jacobian*variance)@jacobian.T,residual,rcond=None)[0]
        values -= variance*(jacobian.T@multipliers)
    if max(map(abs,residual)) > 1e-7: raise ValueError('Các mặt chưa gặp nhau tại một đỉnh mái.')
    solution = values[:count]
    planes = np.asarray([matrix@solution for matrix in matrices])
    weights = np.array([p.area for p in cells]); weights /= weights.sum(); norms = np.linalg.norm(planes[:, :2], axis=1)
    lo, hi = 0., 100.
    for _ in range(45):
        scale = (lo+hi)/2
        if float(weights@np.arctan(norms*scale))*180/math.pi < tilt: lo = scale
        else: hi = scale
    planes *= (lo+hi)/2
    pitches = np.degrees(np.arctan(np.linalg.norm(planes[:, :2], axis=1)))
    if np.any(pitches < 3-1e-8) or np.any(pitches > 60+1e-8) or any(solution[column] <= 0 for _, column in eaves):
        raise ValueError('Độ dốc từng mặt cần nằm trong khoảng 3–60 độ.')
    return [(cell, *plane) for cell, plane in zip(cells, planes)]


def _fold_roof(outline, lines, slopes, tilt_deg, details, join):
    poly = _outline(outline)
    tilt = 20. if tilt_deg is None else float(tilt_deg)
    if not math.isfinite(tilt) or not 0 <= tilt <= 60: raise ValueError('Độ dốc phải từ 0 đến 60 độ.')
    if not lines:
        faces = fit_shape(outline, 'flat')
        return dict(faces=faces, lines=[], adjusted=False) if details else faces
    snapped, cells = _snap_folds(poly, lines, join)
    adjusted = False; models = _eave_models(poly,cells); shared = _cell_edges(cells)
    if slopes is None and len(cells)==4 and len(snapped)==4 and not any(whole for _,whole in models):
        corners = list(poly.exterior.coords)[:-1]
        common = any(all(any(math.dist(point,end)<1e-7 for end in line) for line in snapped) for line in snapped for point in line if poly.boundary.distance(Point(point))>1e-7)
        if common and not any(math.dist(point,corner)<1e-7 for line in snapped for point in line for corner in corners):
            raise ValueError('Các nếp hình sao chưa xác định được mái có mép thoát nước cùng cao độ.')

    try:
        # Eave planes give an inexpensive exact trial within the hand-joining tolerance.
        if slopes is None and len(cells)>2 and all(whole for _,whole in models):
            pitch = math.tan(math.radians(20. if tilt_deg is None else float(tilt_deg)))
            pieces = [(cell,*(model*pitch)) for cell,(model,_) in zip(cells,models)]
            pieces,distance = tidy_junctions(poly,pieces,.3)
            faces = _faces(pieces,'assumed',precision=1e-9); adjusted = distance > 1e-7
        else:
            faces = _equal_folds(outline, snapped, slopes, tilt_deg)
        if slopes is None and len(cells) > 2:
            heights = []
            for face in faces:
                shape = Polygon([_xy(p) for p in face['polygon']]); plane = np.asarray(face['plane'])
                model, whole = _eave_models(poly,[shape])[0]
                if whole:
                    if np.linalg.norm(plane[:2]-model[:2]*np.linalg.norm(plane[:2])) > 1e-6:
                        raise ValueError('Mặt mái cần dốc về mép thoát nước.')
                    heights.append(plane[2]-model[2]*np.linalg.norm(plane[:2]))
            if heights and max(heights)-min(heights) > 1e-6: raise ValueError('Các mép thoát nước cần cùng cao độ.')
    except ValueError:
        if slopes is not None: raise
        tilt = 20. if tilt_deg is None else float(tilt_deg)
        if not math.isfinite(tilt) or not 3 <= tilt <= 60: raise ValueError('Độ dốc từng mặt cần nằm trong khoảng 3–60 độ.') from None
        pieces = []
        try:
            pieces = _free_folds(poly, cells, tilt, models, shared)
            rect = list(poly.minimum_rotated_rectangle.exterior.coords)
            limit = max(.5, .06*min(math.dist(a, b) for a, b in zip(rect, rect[1:])))
            pieces, distance = tidy_junctions(poly, pieces, limit)
            weights = np.array([p.area for p, *_ in pieces]); weights /= weights.sum(); norms = np.asarray([math.hypot(a, b) for _, a, b, _ in pieces])
            lo, hi = 0., 100.
            for _ in range(45):
                scale = (lo+hi)/2
                if float(weights@np.arctan(norms*scale))*180/math.pi < tilt: lo = scale
                else: hi = scale
            scale = (lo+hi)/2; pieces = [(p, a*scale, b*scale, c*scale) for p, a, b, c in pieces]
            if any(not 3-1e-7 <= math.degrees(math.atan(math.hypot(a,b))) <= 60+1e-7 for _,a,b,_ in pieces): raise ValueError('Độ dốc từng mặt cần nằm trong khoảng 3–60 độ.')
            faces = _faces(pieces, 'assumed', precision=1e-9); adjusted = True
        except ValueError as error:
            residuals = []
            for line in snapped:
                segment = LineString(line); error_at_line = 0.
                for i, (p, a, b, c) in enumerate(pieces):
                    for q, u, v, w in pieces[:i]:
                        if p.boundary.intersection(q.boundary).intersection(segment.buffer(1e-7)).length > 1e-6:
                            error_at_line = max(error_at_line, *(abs((a-u)*x+(b-v)*y+c-w) for x,y in line))
                residuals.append(error_at_line)
            worst = int(np.argmax(residuals))+1
            raise ValueError(f'Nếp số {worst} chưa khớp: {error} Hãy sửa nếp này hoặc đo độ dốc từng mặt.') from None
    shapes = [Polygon([_xy(p) for p in face['polygon']]) for face in faces]
    rect = list(poly.minimum_rotated_rectangle.exterior.coords)
    limit = max(.5,.06*min(math.dist(a,b) for a,b in zip(rect,rect[1:])))
    vertices = [point for shape in shapes for point in list(shape.exterior.coords)[:-1]]
    near = poly.buffer(.30000001)
    for i,line in enumerate(lines):
        points = [_xy(p) for p in line]
        if any(near.covers(Point(p)) and min(math.dist(p,q) for q in vertices)>limit+1e-7 for p in points):
            raise ValueError(f'Nếp số {i+1} cần nắn quá xa; hãy sửa đầu nếp hoặc đo độ dốc từng mặt.')
    corrected = [[dict(x=float(x), y=float(y)) for x, y in line] for line in _shared_lines(shapes)]
    return dict(faces=faces, lines=corrected, adjusted=adjusted) if details else faces


def folds_to_faces(outline, lines, slopes=None, tilt_deg=None, *, details=False):
    """Join near ends within 0.3 m, or less when that would swallow a genuinely short fold."""
    first = None
    for join in (.3, .15, .05):
        try: return _fold_roof(outline, lines, slopes, tilt_deg, details, join)
        except ValueError as error:
            first = first or error
            if not lines or min(math.dist(*map(_xy, line)) for line in lines if len(line) == 2) > 1.2: break
    raise first
