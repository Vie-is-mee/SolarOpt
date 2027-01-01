import math
import pytest
from shapely.affinity import rotate, scale
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union
from app.services.roof_fit import fit_shape, _surface_ok


def outline_of(kind, width):
    if kind=='U':
        shapes=[box(0,0,16,4),box(0,0,width,14),box(16-width,0,16,14)]
    elif kind=='Z':
        shapes=[box(0,0,12,4),box(8,0,8+width,14),box(8,10,20,14)]
    else:
        shapes=[box(0,0,4,18),box(12,0,16,18),box(0,7,16,7+width)]
    return unary_union(shapes).simplify(1e-8)


@pytest.mark.parametrize('kind',['U','Z','H'])
@pytest.mark.parametrize('width',[4,2.5])
@pytest.mark.parametrize('angle',[0,17])
@pytest.mark.parametrize('mirror',[False,True])
def test_three_wings_cover_and_drain(kind,width,angle,mirror):
    poly=rotate(scale(outline_of(kind,width),xfact=-1 if mirror else 1,origin=(0,0)),angle,origin=(0,0))
    faces=fit_shape(list(poly.exterior.coords)[:-1],'l_or_t',tilt_deg=23,params={'ends':'gable'})
    pieces=[(Polygon([(p['x'],p['y']) for p in f['polygon']]),*f['plane']) for f in faces]
    assert _surface_ok(poly,pieces)
    assert sum(p.area for p,*_ in pieces)==pytest.approx(poly.area,abs=1e-5)
    assert all(p.area>=.01 for p,*_ in pieces)
    assert all(f['tilt_deg']==pytest.approx(23) for f in faces)
    for i,(p,a,b,c) in enumerate(pieces):
        start=p.representative_point(); length=max(poly.bounds[2]-poly.bounds[0],poly.bounds[3]-poly.bounds[1])*3
        norm=math.hypot(a,b); ray=LineString([start,(start.x-a/norm*length,start.y-b/norm*length)])
        hits=p.boundary.intersection(ray)
        target=min((q for q in getattr(hits,'geoms',[hits]) if isinstance(q,Point)),key=lambda q:q.distance(start))
        if target.distance(poly.boundary)<1e-5:
            assert abs(a*target.x+b*target.y+c)<1e-5
        else:
            # At a valley both faces drain towards the shared line, or water crosses into a lower face.
            neighbours=[(q,u,v,w) for j,(q,u,v,w) in enumerate(pieces) if i!=j and q.boundary.distance(target)<1e-5]
            assert neighbours
            beyond=Point(target.x-a/norm*1e-4,target.y-b/norm*1e-4)
            assert any(q.buffer(1e-6).covers(beyond) or p.buffer(1e-7).covers(Point(target.x-u/norm*1e-4,target.y-v/norm*1e-4)) for q,u,v,w in neighbours)


def test_four_wings_and_explicit_refusal_for_oblique_outline():
    poly=unary_union([box(0,0,24,4),box(0,0,4,14),box(10,0,14,14),box(20,0,24,14)]).simplify(1e-8)
    faces=fit_shape(list(poly.exterior.coords)[:-1],'l_or_t',params={'ends':'gable'})
    assert _surface_ok(poly,[(Polygon([(p['x'],p['y']) for p in f['polygon']]),*f['plane']) for f in faces])
    with pytest.raises(ValueError,match='3 độ'):
        fit_shape([(0,0),(14,0),(13,4),(4,4),(4,14),(0,14)],'l_or_t',params={'ends':'gable'})
