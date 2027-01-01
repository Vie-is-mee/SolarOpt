"""Continuous, clipped roof surfaces in local metres (x east, y north)."""
from __future__ import annotations
import math
import numpy as np
from shapely import set_precision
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

def _faces(pieces, tilt_from):
    # Nearly identical corners make later unions drop whole faces; a micrometre grid removes them.
    pieces = [(q,a,b,c) for p,a,b,c in pieces for q in _parts(set_precision(p, 1e-6))]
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

def fit_shape(outline, kind, ridge_deg=None, tilt_deg=None, params=None):
    poly = _outline(outline); params = params or {}
    if kind not in KINDS: raise ValueError('Dạng mái chưa được hỗ trợ.')
    tilt = 20. if tilt_deg is None else float(tilt_deg)
    if not math.isfinite(tilt) or not 0 <= tilt <= 60: raise ValueError('Độ dốc phải từ 0 đến 60 độ.')
    slope = math.tan(math.radians(tilt))
    if kind == 'flat' or slope == 0: return _faces([(poly,0.,0.,0.)], 'assumed')
    if kind in ('hip','l_or_t'):
        if poly.convex_hull.area-poly.area > poly.area*1e-8:
            raise ValueError('Chưa hỗ trợ bộ xương thẳng cho biên mái lõm này. Hãy dùng mái chữ A hoặc tự vẽ đường nóc để chia mặt.')
        planes = []
        coords = list(poly.exterior.coords)
        for p,q in zip(coords,coords[1:]):
            dx,dy=q[0]-p[0],q[1]-p[1]; length=math.hypot(dx,dy)
            a,b=-dy/length*slope,dx/length*slope; planes.append((a,b,-a*p[0]-b*p[1]))
        pieces=[]
        for i,(a,b,c) in enumerate(planes):
            region=poly
            for j,(u,v,w) in enumerate(planes):
                if i!=j: region=_clip(region,a-u,b-v,c-w) if not region.is_empty else region
            pieces.extend((p,a,b,c) for p in _parts(region))
        return _faces(pieces,'assumed')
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

def folds_to_faces(outline, lines, slopes=None, tilt_deg=None):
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
        chosen={}; solution=None
        def search():
            nonlocal solution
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
