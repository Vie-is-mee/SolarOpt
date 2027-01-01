import math
import numpy as np
import pytest
import shapely
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from app.services.roof_planes import tidy_sense, split_sense


def gable(ragged=True, jump=0., angle=0.):
    seam=[(6.1,0),(5.85,2),(6.15,4),(5.9,6),(6.1,8),(5.9,10)] if ragged else [(6,0),(6,10)]
    left=Polygon([(0,0),*seam,(0,10)]); right=Polygon([*reversed(seam),(12,0),(12,10)])
    planes=[np.array([.4,.4*math.tan(math.radians(angle)),0.]),np.array([-.4,-.4*math.tan(math.radians(angle)),4.8+jump+.8*math.tan(math.radians(angle))*5])]
    faces=[]
    for p,plane in zip((left,right),planes):
        a,b,c=plane; pitch=math.hypot(a,b); faces.append((p,-plane[:2]/pitch,pitch,float(plane@np.array([p.centroid.x,p.centroid.y,1.]))))
    x,y=np.mgrid[.125:12:.25,.125:10:.25].reshape(2,-1); points=np.c_[x,y]
    slopes=np.c_[np.where(x<6,-.4,.4),np.zeros(len(x))]
    return box(0,0,12,10),faces,points,slopes


def tiled(outline,faces):
    shapes=[p for p,*_ in faces]; whole=unary_union(shapes)
    assert all(p.is_valid and not p.interiors for p in shapes)
    assert whole.symmetric_difference(outline).area<1e-6
    assert sum(p.area for p in shapes)-whole.area<1e-6


def gap(faces):
    largest=0.
    for i,(p,d,t,z) in enumerate(faces):
        for q,e,u,w in faces[:i]:
            shared=p.boundary.intersection(q.boundary)
            for line in getattr(shared,'geoms',[shared]):
                for xy in getattr(line,'coords',[]):
                    za=z-(np.array(xy)-np.asarray(p.centroid.coords[0]))@np.asarray(d)*t
                    zb=w-(np.array(xy)-np.asarray(q.centroid.coords[0]))@np.asarray(e)*u
                    largest=max(largest,abs(za-zb))
    return largest


def test_ragged_continuous_gable_is_exact_and_has_fewer_corners():
    outline,faces,points,slopes=gable(); result=tidy_sense(outline,faces,points,slopes,np.ones(len(points)))
    tiled(outline,result); assert len(result)==2 and gap(result)<1e-6
    assert sum(len(p.exterior.coords) for p,*_ in result)<sum(len(p.exterior.coords) for p,*_ in faces)
    assert all(max(abs(x-6) for x,y in p.exterior.coords if 1e-6<x<12-1e-6)<1e-6 for p,*_ in result)


def test_large_height_difference_keeps_every_step_vertex():
    outline,faces,points,slopes=gable(jump=1.2); result=tidy_sense(outline,faces,points,slopes,np.ones(len(points)))
    tiled(outline,result); assert [p.wkb for p,*_ in result]==[p.wkb for p,*_ in faces]
    assert gap(result)>.4


def test_seam_within_seven_degrees_aligns_to_outline():
    outline,faces,points,slopes=gable(ragged=False,angle=3.)
    result=tidy_sense(outline,faces,points,slopes,np.ones(len(points)),price=.002)
    tiled(outline,result); assert gap(result)<1e-6
    normals=[None if d is None else np.array(d)*t for _,d,t,_ in result]
    assert abs(normals[0][1]-normals[1][1])<1e-7


def test_almost_coplanar_faces_merge_only_with_slope_support():
    a,b=box(0,0,6,10),box(6,0,12,10)
    faces=[(a,(-1,0),.2,.6),(b,(-1,0),.205,1.815)]
    x,y=np.mgrid[.125:12:.25,.125:10:.25].reshape(2,-1); points=np.c_[x,y]; slopes=np.c_[np.where(x<6,-.2,-.205),x*0]
    result=tidy_sense(a.union(b),faces,points,slopes,np.ones(len(points)),price=.001)
    assert len(result)==1; tiled(a.union(b),result)
    kept=tidy_sense(a.union(b),faces,points,slopes,np.ones(len(points)),price=0.)
    assert len(kept)==2


def test_geometry_change_that_fits_slopes_worse_is_rejected():
    outline,faces,points,_=gable(); slopes=np.empty_like(points)
    for p,d,t,_ in faces: slopes[shapely.intersects_xy(p,*points.T)]=np.array(d)*t
    result=tidy_sense(outline,faces,points,slopes,np.ones(len(points)),price=0.)
    assert [p.wkb for p,*_ in result]==[p.wkb for p,*_ in faces]


def test_postprocess_does_not_mutate_split_or_its_input():
    outline,faces,points,slopes=gable(); before=[p.wkb for p,*_ in faces]
    tidy_sense(outline,faces,points,slopes,np.ones(len(points)))
    assert [p.wkb for p,*_ in faces]==before
    first=split_sense(outline,points,slopes,np.ones(len(points)),np.zeros(len(points)))
    second=split_sense(outline,points,slopes,np.ones(len(points)),np.zeros(len(points)))
    assert [p.wkb for p,*_ in first]==[p.wkb for p,*_ in second]


@pytest.mark.parametrize('roof,price',[(np.ones(3),.001),(np.ones(1920),-1.)])
def test_bad_measurements_and_prices_raise(roof,price):
    outline,faces,points,slopes=gable()
    with pytest.raises(ValueError): tidy_sense(outline,faces,points,slopes,roof,price=price)


def audit(cache):
    """Freeze maps, price on one Dutch city and report only the other, then swap."""
    import json,sys,time
    from pathlib import Path
    from shapely import wkt
    from ml.roofdetail.bench import score_planes,_sum
    start=time.perf_counter(); prices=(0.,.001,.003); records=[]
    def stats(faces):
        corners=[len(p.exterior.coords)-1 for p,*_ in faces]; total=bad=0.; planes=[]
        for p,d,t,z in faces:
            v=np.zeros(2) if d is None else np.asarray(d)*t
            planes.append(np.r_[-v,z+v@np.asarray(p.centroid.coords[0])])
        for i,(p,*_) in enumerate(faces):
            for j,(q,*_) in enumerate(faces[:i]):
                edge=p.boundary.intersection(q.boundary); delta=planes[i]-planes[j]
                for line in getattr(edge,'geoms',[edge]):
                    if line.geom_type!='LineString': continue
                    for a,b in zip(line.coords,list(line.coords)[1:]):
                        length=math.dist(a,b); za=float(delta@np.r_[a,1.]); zb=float(delta@np.r_[b,1.]); cuts=[0.,1.]
                        if abs(zb-za)>1e-12: cuts.extend(t for value in (-.05,.05) for t in [(value-za)/(zb-za)] if 0<t<1)
                        cuts.sort(); total+=length
                        bad+=sum(length*(v-u) for u,v in zip(cuts,cuts[1:]) if abs(za+(zb-za)*(u+v)/2)>.05+1e-10)
        return corners,total,bad
    files=sorted(Path(cache).glob('*.npz'))
    if len(files)!=160: raise RuntimeError('Expected all 160 frozen development roofs.')
    for index,path in enumerate(files):
        city=path.stem.split('-')[0]
        if city not in ('delft','eindhoven'): raise ValueError('Unexpected cache city')
        with np.load(path,allow_pickle=False) as d:
            outline=wkt.loads(str(d['outline'])); points=d['points']; maps=d['maps']; slopes=maps[:,4:6]*(1,-1); truth=[]
            for shape,vector in zip(d['polys'],d['slopes']):
                tan=float(np.linalg.norm(vector)); truth.append((wkt.loads(str(shape)),vector/tan if tan else None,tan,0.))
            free=split_sense(outline,points,slopes,maps[:,0],maps[:,6])
            variants=[free]+[tidy_sense(outline,free,points,slopes,maps[:,0],price=price) for price in prices]
            records.append(dict(city=city,scores=[score_planes(truth,v) for v in variants],shapes=[stats(v) for v in variants]))
        if (index+1)%20==0: print('audited',index+1,'/160',round(time.perf_counter()-start,1),'s',flush=True)
    def pack(rows,variant):
        score=_sum([r['scores'][variant] for r in rows]); shapes=[r['shapes'][variant] for r in rows]
        score.update(corners=float(np.median([c for shape in shapes for c in shape[0]])),gap_share=sum(s[2] for s in shapes)/max(1e-9,sum(s[1] for s in shapes)))
        return {k:score[k] for k in ('f1','area_right_pct','exact_count_share','median_pitch_error_deg','corners','gap_share')}
    folds=[]
    for city in ('delft','eindhoven'):
        training=[r for r in records if r['city']==city]; test=[r for r in records if r['city']!=city]; baseline=pack(training,0); grid=[]
        for i,price in enumerate(prices,1):
            value=pack(training,i); safe=value['f1']>=baseline['f1']-.005 and value['area_right_pct']>=baseline['area_right_pct']-.5
            grid.append(((safe,baseline['corners']-value['corners'],baseline['gap_share']-value['gap_share'],value['f1'],value['area_right_pct'],-price),i))
        _,chosen=max(grid); before,after=pack(test,0),pack(test,chosen)
        accepted=after['f1']>=before['f1']-.005 and after['area_right_pct']>=before['area_right_pct']-.5 and after['corners']<=before['corners']-1 and after['gap_share']<=before['gap_share']-.01
        fold=dict(train=city,test='eindhoven' if city=='delft' else 'delft',price=prices[chosen-1],houses=len(test),free=before,tidy=after,accepted=accepted)
        folds.append(fold); print(json.dumps(fold),flush=True)
    print('AUDIT',json.dumps(dict(houses=len(records),seconds=time.perf_counter()-start,accepted=all(f['accepted'] for f in folds),region='Netherlands development roofs; not measured Vietnamese accuracy')),flush=True)


if __name__=='__main__':
    import sys
    audit(sys.argv[1])
