import math
import random
import pytest
from shapely.geometry import MultiPoint, Polygon
from shapely.ops import unary_union
from app.services.roof_fit import KINDS, fit_shape, folds_to_faces

RECT=[(0,0),(8,0),(8,12),(0,12)]
CONCAVE=[(0,0),(12,0),(12,4),(5,4),(5,10),(0,10)]
def check_surface(outline,faces):
    expected=Polygon(outline)
    polygons=[Polygon([(p['x'],p['y']) for p in f['polygon']]) for f in faces]
    assert faces and all(p.is_valid and p.area>0 for p in polygons)
    union=unary_union(polygons)
    assert union.symmetric_difference(expected).area<=expected.area*.001
    assert abs(sum(p.area for p in polygons)-union.area)<=expected.area*1e-7
    for i,(a,pa) in enumerate(zip(faces,polygons)):
        assert 0<=a['tilt_deg']<=60
        assert all(math.isfinite(v) for v in a['plane'])
        for b,pb in zip(faces[:i],polygons[:i]):
            shared=pa.boundary.intersection(pb.boundary)
            for part in getattr(shared,'geoms',[shared]):
                for x,y in getattr(part,'coords',[]):
                    za=a['plane'][0]*x+a['plane'][1]*y+a['plane'][2]
                    zb=b['plane'][0]*x+b['plane'][1]*y+b['plane'][2]
                    assert za==pytest.approx(zb,abs=1e-6)

@pytest.mark.parametrize('seed',range(200))
def test_seeded_outlines_all_kinds(seed):
    rng=random.Random(seed)
    hull=MultiPoint([(rng.uniform(-20,20),rng.uniform(-15,15)) for _ in range(12)]).convex_hull
    outline=list(hull.exterior.coords)[:-1]
    for kind in KINDS:
        faces=fit_shape(outline,kind,tilt_deg=20,params={'count':4})
        check_surface(outline,faces)
        assert all(f['tilt_deg']<=20+1e-7 for f in faces)
        if kind in ('shed','gable','hip','l_or_t','sawtooth'): assert all(f['tilt_deg']==pytest.approx(20) for f in faces)

@pytest.mark.parametrize('kind',KINDS)
def test_zero_pitch_is_one_flat_face(kind):
    faces=fit_shape(RECT,kind,tilt_deg=0)
    assert len(faces)==1 and faces[0]['tilt_deg']==0
    check_surface(RECT,faces)

@pytest.mark.parametrize('kind',['hip','l_or_t'])
def test_collinear_eaves_do_not_duplicate_faces(kind):
    outline=[(0,0),(4,0),(8,0),(8,12),(0,12)]
    faces=fit_shape(outline,kind,tilt_deg=20)
    assert len(faces)==4
    check_surface(outline,faces)

@pytest.mark.parametrize('kind',KINDS)
def test_concave_outline_is_clipped_or_explicitly_refused(kind):
    if kind in ('hip','l_or_t'):
        with pytest.raises(ValueError,match='biên mái lõm'): fit_shape(CONCAVE,kind)
    else: check_surface(CONCAVE,fit_shape(CONCAVE,kind))

@pytest.mark.parametrize('outline',[[(0,0),(8,8),(0,8),(8,0)],[(0,0),(10000,0),(0,10)],[(0,0),(10,0),(10,.001),(0,.001)],[(0,0),(8,0),(8,0),(8,12),(0,12)],[(0,0,1),(8,0,1),(8,12,1)]])
def test_bad_outlines_raise_vietnamese_value_error(outline):
    with pytest.raises(ValueError,match='Biên mái'): fit_shape(outline,'hip')

def test_single_fold_and_measured_slopes_are_continuous():
    line=[(-2,6),(10,6)]
    faces=folds_to_faces(RECT,[line],tilt_deg=25)
    check_surface(RECT,faces)
    assert len(faces)==2 and all(f['tilt_from']=='assumed' for f in faces)
    measured=folds_to_faces(RECT,[line],slopes=[(0,.4),(0,-.4)])
    check_surface(RECT,measured)
    assert all(f['tilt_from']=='measured' for f in measured)

@pytest.mark.parametrize('lines',[[[(30,30),(40,40)]],[[(1,1),(2,2)]],[[(1,1),(1,1)]],[[(0,0,5),(8,8,5)]],[[(0,6),(8,6)],[(4,0),(4,12)]]])
def test_invalid_folds_are_refused(lines):
    with pytest.raises(ValueError): folds_to_faces(RECT,lines)

def test_incompatible_measured_gradients_are_refused():
    with pytest.raises(ValueError,match='liên tục'): folds_to_faces(RECT,[[(-1,6),(9,6)]],slopes=[(1,0),(0,0)])

@pytest.mark.parametrize('line',[[(.1,5),(7.9,7)],[(-.1,6),(8,6)],[(0,1e-9),(8,12-1e-9)]])
def test_hand_drawn_ends_near_the_eave_still_split_the_roof(line):
    faces=folds_to_faces(RECT,[line],tilt_deg=20)
    check_surface(RECT,faces)
    assert len(faces)==2

def test_fold_keeps_splitting_while_a_corner_is_dragged():
    for seed in range(200):
        rng=random.Random(seed); dx,dy=rng.uniform(-3,3),rng.uniform(-3,3); t,u=rng.uniform(.2,.8),rng.uniform(.2,.8)
        outline=[(0,0),(18+dx,dy),(18,-19),(0,-19)]
        ends=[((18+dx)*(1-t)+18*t,dy*(1-t)-19*t),(0,-19*u)]
        faces=folds_to_faces(outline,[ends],tilt_deg=30)
        check_surface(outline,faces); assert len(faces)==2

@pytest.mark.parametrize('outline,kind,params',[(RECT,'hip',{}),(CONCAVE,'gable',{}),(RECT,'sawtooth',{'count':2})])
def test_multiple_assumed_folds_rebuild_the_original_surface(outline,kind,params):
    original=fit_shape(outline,kind,tilt_deg=23,params=params)
    polygons=[Polygon([(p['x'],p['y']) for p in face['polygon']]) for face in original]
    lines=[]
    for i,poly in enumerate(polygons):
        for other in polygons[:i]:
            shared=poly.boundary.intersection(other.boundary)
            for part in getattr(shared,'geoms',[shared]):
                if hasattr(part,'coords') and part.length>1e-5:
                    lines.append([part.coords[0],part.coords[-1]])
    rebuilt=folds_to_faces(outline,lines,tilt_deg=23)
    check_surface(outline,rebuilt)
    assert len(rebuilt)==len(original)
    assert all(abs(f['tilt_deg']-23)<=1 for f in rebuilt)
    for face,poly in zip(original,polygons):
        match=max(rebuilt,key=lambda f:poly.intersection(Polygon([(p['x'],p['y']) for p in f['polygon']])).area)
        assert Polygon([(p['x'],p['y']) for p in match['polygon']]).symmetric_difference(poly).area<=poly.area*.001
        error=abs((match['downhill_deg']-face['downhill_deg']+180)%360-180)
        assert error<=1
