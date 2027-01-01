"""Compete continuous roof templates with the unchanged free RoofSense split."""
from __future__ import annotations
import math
import numpy as np
import shapely
from shapely.geometry import Polygon
from app.services.roof_fit import fit_shape
from app.services.roof_planes import split_sense

# Kept off until the paired city holdouts meet all three acceptance conditions.
ENABLED = False
PRICES = (.01, .002)


def _median(values, weights):
    order=np.argsort(values); values,weights=np.asarray(values)[order],np.asarray(weights)[order]
    return float(values[min(len(values)-1,np.searchsorted(np.cumsum(weights),weights.sum()/2))]) if len(values) else 0.


def _loss(error):
    error=np.abs(error)
    return np.where(error<=1,error**2,2*error-1)


def _samples(outline, points, slopes, roof, height):
    points,slopes=np.asarray(points,float).reshape(-1,2),np.asarray(slopes,float).reshape(-1,2)
    roof,height=np.asarray(roof,float).ravel(),np.asarray(height,float).ravel()
    if not len(points)==len(slopes)==len(roof)==len(height): raise ValueError('Cần một độ dốc, trọng số và độ cao cho mỗi điểm mái.')
    valid=np.isfinite(points).all(1)&np.isfinite(slopes).all(1)&np.isfinite(roof)
    if valid.any(): valid &= shapely.contains_xy(outline.buffer(1e-8),*points.T)
    points,slopes,roof,height=(a[valid] for a in (points,slopes,roof,height))
    if len(points)>2048:
        take=np.linspace(0,len(points)-1,2048,dtype=int)
        points,slopes,roof,height=(a[take] for a in (points,slopes,roof,height))
    distance=shapely.distance(shapely.points(points),outline.boundary)
    weight=np.clip(distance/.8,.16,1.)*(.4+.6*np.clip(roof,0,1))
    return points,slopes,roof,height,weight


def _labels(faces, points):
    labels=np.full(len(points),-1,int)
    for i,(p,*_) in enumerate(faces): labels[(labels<0)&shapely.contains_xy(p.buffer(1e-7),*points.T)]=i
    return labels


def _score(faces, labels, points, slopes, height, weight, area):
    if np.any(labels<0): return float('inf')
    predicted=np.zeros_like(slopes); levels=np.zeros(len(points))
    for i,(shape,direction,pitch,seat) in enumerate(faces):
        use=labels==i
        if direction is not None: predicted[use]=np.asarray(direction)*pitch
        levels[use]=seat
        if direction is not None: levels[use]-=(points[use]-np.asarray(shape.centroid.coords[0]))@(np.asarray(direction)*pitch)
    size=np.linalg.norm(slopes,axis=1); scale=np.maximum(size,.30)
    error=np.linalg.norm((slopes-predicted)/scale[:,None],axis=1)
    data=float(weight@_loss(error)/max(weight.sum(),1e-9))
    measured=np.isfinite(height)
    if measured.any():
        residual=height[measured]-levels[measured]
        residual-=_median(residual,weight[measured])
        data+=min(.5,5/math.sqrt(area))**2*float(weight[measured]@_loss(residual/3)/weight[measured].sum())
    return data


def _runs(points, slopes, weight, angle):
    across=np.array([-math.sin(angle),math.cos(angle)]); positions=points@across
    if not len(positions) or np.ptp(positions)<1e-8: return 0
    bins=np.minimum(19,((positions-positions.min())/np.ptp(positions)*20).astype(int)); signs=[]
    for i in range(20):
        use=bins==i
        if use.sum()<3: continue
        fall=_median(slopes[use]@across,weight[use])
        if abs(fall)>.06: signs.append(np.sign(fall))
    return 1+int(np.count_nonzero(np.diff(signs))) if signs else 0


def candidates(outline, points, slopes, roof, height):
    free=split_sense(outline,points,slopes,roof,height)
    points,slopes,roof,height,weight=_samples(outline,points,slopes,roof,height)
    if not free: return []
    pool=[dict(kind='free',faces=free,planes=len(free),parameters=3*len(free)+2*max(0,len(free)-1),data=0.)]
    if len(points)<12:
        return pool
    pool[0]['data']=_score(free,_labels(free,points),points,slopes,height,weight,outline.area)
    rect=list(outline.minimum_rotated_rectangle.exterior.coords)
    p,q=max(zip(rect,rect[1:]),key=lambda pair:math.dist(*pair))
    long=math.atan2(q[1]-p[1],q[0]-p[0])
    size=np.linalg.norm(slopes,axis=1); vote=weight*np.minimum(size,1.)**2
    matrix=(slopes/np.maximum(size,.1)[:,None]).T@(vote[:,None]*slopes/np.maximum(size,.1)[:,None])
    _,axes=np.linalg.eigh(matrix); fall=axes[:,-1]; voted=math.atan2(fall[1],fall[0])+math.pi/2
    angles=[]
    for angle in (long,long+math.pi/2,voted):
        if not any(abs(math.sin(angle-other))<1e-5 for other in angles): angles.append(angle)
    specifications=[('flat',long,{}) ,('hip',long,{}),('l_or_t',long,{})]
    for angle in angles:
        specifications.extend((kind,angle,{}) for kind in ('shed','gable','thai','pyramid'))
        runs=_runs(points,slopes,weight,angle)
        if runs>=2: specifications.extend(('vault',angle,{'count':n}) for n in range(2,7))
        specifications.extend(('sawtooth',angle,{'count':n}) for n in range(2,7) if runs>=2*n-1)
    specifications.append(('l_or_t',long,{'ends':'gable'}))
    seen=set()
    for kind,angle,params in specifications:
        try: fitted=fit_shape(list(outline.exterior.coords)[:-1],kind,math.degrees(angle),45.,params)
        except (ValueError,shapely.errors.GEOSException): continue
        faces=[(Polygon([(p['x'],p['y']) for p in f['polygon']]),-np.asarray(f['plane'][:2]),f['height_above_eave_m']) for f in fitted]
        masks=_labels(faces,points); ratios=[]; masses=[]
        for i,(shape,vector,seat) in enumerate(faces):
            use=(masks==i)&(weight>=np.median(weight))
            norm=float(vector@vector)
            if use.sum()>=3 and norm>1e-9:
                ratios.append(_median(slopes[use]@vector/norm,weight[use])); masses.append(float(weight[use].sum()))
        pitch=float(np.clip(_median(ratios,masses),0,math.tan(math.radians(60)))) if ratios else 0.
        result=[]
        for shape,vector,seat in faces:
            norm=float(np.linalg.norm(vector)); tan=norm*pitch
            result.append((shape,vector/norm if tan>1e-8 else None,tan,seat*pitch))
        signature=tuple(sorted((p.normalize().wkb,tuple(np.round(np.zeros(2) if d is None else d*t,6))) for p,d,t,z in result))
        if signature in seen: continue
        seen.add(signature)
        score=_score(result,masks,points,slopes,height,weight,outline.area)
        if not math.isfinite(score): continue
        pool.append(dict(kind=kind,ridge_deg=math.degrees(angle)%180,params=params,faces=result,planes=len(result),parameters=0 if kind=='flat' else 1 if kind in ('hip','l_or_t') and not params else 3 if params else 2,data=score))
    return pool


def rank(pool, prices=PRICES):
    plane,parameter=prices
    return sorted(pool,key=lambda c:(c['data']+plane*max(0,c['planes']-1)+parameter*c['parameters'],c['parameters'],c['kind']))


def choose_roof(outline, points, slopes, roof, height, prices=PRICES):
    pool=candidates(outline,points,slopes,roof,height)
    if not pool: return dict(faces=[],kind='free',alternatives=[],sure=False,margin=0.)
    ordered=rank(pool,prices); best=ordered[0]
    def total(c): return c['data']+prices[0]*max(0,c['planes']-1)+prices[1]*c['parameters']
    margin=max(0.,total(ordered[1])-total(best)) if len(ordered)>1 else 0.
    return dict(faces=best['faces'],kind=best['kind'],alternatives=[dict(kind=c['kind'],ridge_deg=c.get('ridge_deg'),params=c.get('params',{}),faces=c['faces']) for c in ordered[1:3]],sure=margin>.05,margin=margin)
