import math
import random
import numpy as np
import pytest
from shapely import contains_xy
from shapely.geometry import MultiPoint, Polygon, box
from shapely.ops import unary_union
from app.services import roof_fit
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
    check_surface(CONCAVE,fit_shape(CONCAVE,kind))


BENT = [CONCAVE, [(0,0),(14,0),(14,4),(9,4),(9,12),(5,12),(5,4),(0,4)],
        [(0,0),(14,0),(14,12),(10,12),(10,4),(4,4),(4,12),(0,12)],
        [(4,0),(8,0),(8,4),(12,4),(12,8),(8,8),(8,12),(4,12),(4,8),(0,8),(0,4),(4,4)],
        [(0,0),(12,0),(12,4),(8,4),(8,8),(0,8),(0,4),(4,4),(4,3),(0,3)],
        [(0,0),(18,0),(18,18),(11,18),(11,3),(7,3),(7,18),(0,18)]]


BENT.append([(4,0),(14,0),(14,3),(10,3),(10,9),(0,9),(0,6),(4,6)])


def random_outline(seed, rectilinear):
    rng = random.Random(93281+seed)
    if rectilinear:
        strips=[]; x=0.
        for _ in range(rng.randint(2,8)):
            width=rng.uniform(1,5)
            strips.append(box(x,rng.uniform(0,3),x+width,rng.uniform(7,12))); x+=width
        return list(unary_union(strips).simplify(1e-9).exterior.coords)[:-1]
    n=rng.randint(4,16)
    angles=[(i+rng.uniform(-.25,.25))*2*math.pi/n for i in range(n)]
    return [(radius*math.cos(a),radius*math.sin(a)) for a in angles for radius in [rng.uniform(4,16)]]


@pytest.mark.parametrize('outline',BENT)
def test_bent_hips_have_one_equal_pitch_face_per_eave(outline):
    faces=fit_shape(outline,'hip',tilt_deg=23)
    check_surface(outline,faces)
    assert len(faces)==len(outline)
    assert all(f['tilt_deg']==pytest.approx(23) for f in faces)


def test_600_seeded_bent_hips():
    refused=[]
    for rectilinear in (True,False):
        for seed in range(300):
            outline=random_outline(seed,rectilinear)
            try: faces=fit_shape(outline,'hip',tilt_deg=20)
            except ValueError as error:
                assert 'biên mái lõm' in str(error)
                refused.append((rectilinear,seed)); continue
            check_surface(outline,faces)
            assert len(faces)==len(outline)
            assert all(f['tilt_deg']==pytest.approx(20) for f in faces)
    print('Straight skeleton refusals / 600:',len(refused),refused)
    assert len(refused)<12


@pytest.mark.parametrize('rectilinear,seed',[(r,s) for r in (True,False) for s in range(10)])
def test_event_heights_against_slow_raster_wavefront(rectilinear,seed):
    accepted=[]
    for candidate in range(300):
        outline=random_outline(candidate,rectilinear)
        try: faces=fit_shape(outline,'hip',tilt_deg=20)
        except ValueError: continue
        accepted.append((outline,faces))
        if len(accepted)>seed: break
    assert len(accepted)>seed
    outline,faces=accepted[seed]; poly=Polygon(outline); check_surface(outline,faces)
    x0,y0,x1,y1=poly.bounds
    xx,yy=np.meshgrid(np.linspace(x0,x1,29)[1:-1],np.linspace(y0,y1,29)[1:-1])
    inside=contains_xy(poly,xx,yy); x,y=xx[inside],yy[inside]
    exact=np.full(len(x),np.nan)
    for face in faces:
        shape=Polygon([(p['x'],p['y']) for p in face['polygon']])
        mask=contains_xy(shape.buffer(1e-7),x,y)
        a,b,c=face['plane']; exact[mask]=(a*x[mask]+b*y[mask]+c)/math.tan(math.radians(20))
    assert np.isfinite(exact).all()
    # A uniform, deliberately slow raster erosion has no event queue or fitted faces.
    dt=max(x1-x0,y1-y0)/1000; front=poly; arrival=np.full(len(x),np.nan)
    for tick in range(1,1002):
        front=front.buffer(-dt,join_style=2,mitre_limit=1e10)
        reached=~contains_xy(front,x,y)&np.isnan(arrival)
        arrival[reached]=tick*dt
        if np.isfinite(arrival).all(): break
    assert np.isfinite(arrival).all()
    assert np.max(np.abs(exact-arrival))<=dt*1.02+2e-6


@pytest.mark.parametrize('delta',[0.,1e-8,1e-6])
def test_simultaneous_events_nearly_parallel_and_collinear(delta):
    outline=[(0,0),(6,0),(12,delta),(12,4),(5,4),(5,10),(0,10)]
    faces=fit_shape(outline,'hip',tilt_deg=20)
    check_surface(outline,faces)


@pytest.mark.parametrize('outline',BENT[:2])
def test_crossed_gables_are_continuous_with_a_valley(outline):
    faces=fit_shape(outline,'l_or_t',tilt_deg=23,params={'ends':'gable'})
    check_surface(outline,faces)
    assert len(faces)==(4 if len(outline)==6 else 5)
    assert all(f['tilt_deg']==pytest.approx(23) for f in faces)
    assert len({round(f['downhill_deg']) for f in faces})==4
    assert fit_shape(outline,'l_or_t')==fit_shape(outline,'l_or_t',params={'ends':'hip'})


@pytest.mark.parametrize('angle',[17,90,137,270])
def test_crossed_gables_rotated_and_translated(angle):
    from shapely.affinity import rotate, translate
    outline=list(translate(rotate(Polygon(CONCAVE),angle,origin=(0,0)),21,-13).exterior.coords)[:-1]
    check_surface(outline,fit_shape(outline,'l_or_t',tilt_deg=23,params={'ends':'gable'}))


def test_crossed_gable_request_accepts_the_ends_parameter():
    from app.geo import RoofFitRequest, fit_roof
    request=RoofFitRequest(outline=[dict(x=x,y=y) for x,y in CONCAVE],kind='l_or_t',params={'ends':'gable'})
    result=fit_roof(request)
    check_surface(CONCAVE,result['faces'])
    assert len(result['faces'])==4 and result['tilt_from']=='assumed'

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


def fold_fixture(outline, faces):
    from app.services.roof_fit import _shared_lines
    shapes = [Polygon([(p['x'],p['y']) for p in face['polygon']]) for face in faces]
    return _shared_lines(shapes)


def unequal_hip(outline, keep=(0,1,2,3)):
    from app.services.roof_fit import _clip, _faces, _outline, _parts
    poly = _outline(outline); points = list(poly.exterior.coords); planes = []
    for (p,q), factor in zip(zip(points,points[1:]), [1.16,.94,1.09,1.01]):
        d = np.subtract(q,p); n = np.array([-d[1],d[0]])/np.linalg.norm(d)*.46*factor
        planes.append((*n,-n@p))
    pieces = []
    planes = [p for i,p in enumerate(planes) if i in keep]
    for i,(a,b,c) in enumerate(planes):
        region = poly
        for j,(u,v,w) in enumerate(planes):
            if i != j: region = _clip(region,a-u,b-v,c-w)
        pieces.extend((p,a,b,c) for p in _parts(region))
    return _faces(pieces,'assumed',precision=1e-9)


def shake_lines(lines, seed):
    rng = random.Random(41003+seed); moved = {}
    for line in lines:
        for point in line:
            key = tuple(round(v,7) for v in point)
            if key not in moved:
                angle = rng.uniform(0,2*math.pi); radius = rng.uniform(0,.3)
                moved[key] = (point[0]+radius*math.cos(angle),point[1]+radius*math.sin(angle))
    return [[moved[tuple(round(v,7) for v in p)] for p in line] for line in lines]


@pytest.mark.parametrize('shape',['hip_rect','hip_quad','gable_rect','gable_quad','half_hip','half_quad','valley'])
def test_300_hand_drawn_roofs_from_known_planes(shape):
    rect = [(0,0),(18,0),(18,23),(0,23)]
    quad = [(0,0),(18,1.5),(16,23),(-1,21)]
    outline = quad if shape.endswith('quad') else CONCAVE if shape == 'valley' else rect
    if shape.startswith('hip'): truth = unequal_hip(outline)
    elif shape.startswith('half'): truth = unequal_hip(outline, (1,2,3))
    elif shape.startswith('gable'): truth = unequal_hip(outline, (1,3))
    else: truth=fit_shape(outline,'l_or_t',tilt_deg=23,params={'ends':'gable'})
    check_surface(outline,truth); lines=fold_fixture(outline,truth)
    weights=[Polygon([(p['x'],p['y']) for p in f['polygon']]).area for f in truth]
    tilt=float(np.average([f['tilt_deg'] for f in truth],weights=weights)); accepted=0; errors=[]; pitch_errors=[]; fall_errors=[]
    for seed in range(300):
        try: result=folds_to_faces(outline,shake_lines(lines,seed),tilt_deg=tilt,details=True)
        except ValueError as error: errors.append((seed,str(error))); continue
        faces=result['faces']; check_surface(outline,faces); assert len(faces)==len(truth), (shape,seed)
        for original in truth:
            poly=Polygon([(p['x'],p['y']) for p in original['polygon']])
            match=max(faces,key=lambda f:poly.intersection(Polygon([(p['x'],p['y']) for p in f['polygon']])).area)
            pitch_errors.append((abs(match['tilt_deg']-original['tilt_deg']),seed))
            fall_errors.append((abs((match['downhill_deg']-original['downhill_deg']+180)%360-180),seed))
        mean=np.average([f['tilt_deg'] for f in faces],weights=[Polygon([(p['x'],p['y']) for p in f['polygon']]).area for f in faces])
        assert abs(mean-tilt)<1e-6
        accepted+=1
    print(shape,'accepted',accepted,'/ 300; first refusals',errors[:4])
    print('max pitch / fall errors',max(pitch_errors,default=(0,0)),max(fall_errors,default=(0,0)))
    assert accepted>=285, errors[:10]
    assert max(pitch_errors)[0]<=4
    assert max(fall_errors)[0]<=3


def test_reviewers_hand_drawn_hip_returns_corrected_lines_and_note():
    from app.geo import RoofFitRequest, fit_roof
    outline=[(0,0),(17.85,0),(17.85,-18.63),(0,-18.63)]
    top,bottom=(8.92,-8.02),(8.92,-10.61)
    lines=[[outline[0],top],[outline[1],top],[outline[2],bottom],[outline[3],bottom],[top,bottom]]
    result=fit_roof(RoofFitRequest(outline=[dict(x=x,y=y) for x,y in outline],lines=[[dict(x=x,y=y) for x,y in line] for line in lines],tilt_deg=20))
    check_surface(outline,result['faces']); assert len(result['faces'])==4 and len(result['lines'])==5
    assert 'Đã nắn nhẹ các nếp để các mặt khớp nhau' in result['notes']


@pytest.mark.parametrize('lines',[[[(0,0),(4,6)],[(8,0),(4,6)],[(8,12),(4,6)],[(0,12),(4,6)],[(4,0),(4,6)]], [[(0,6),(8,6)],[(4,0),(4,12)]]])
def test_nonsense_fold_stars_and_crossings_still_refused(lines):
    with pytest.raises(ValueError): folds_to_faces(RECT,lines,tilt_deg=20)


def test_nearby_fold_ends_join_corners_other_ends_and_segments():
    lines=[[(.1,.1),(4.05,4.1)],[(7.9,.1),(4.1,4.05)],[(.1,11.9),(4,8)],[(7.9,11.9),(4,8)],[(4,4),(4,8)]]
    check_surface(RECT,folds_to_faces(RECT,lines,tilt_deg=23))
    from app.services.roof_fit import _snap_folds
    snapped,cells=_snap_folds(Polygon(RECT),[[(0,6),(8,6)],[(4,0),(4,5.8)]])
    assert snapped[1][1]==(4,6) and len(cells)==3


def test_twelve_face_hand_drawn_solve_under_50ms():
    import time
    outline=BENT[3]; truth=fit_shape(outline,'hip',tilt_deg=23); lines=fold_fixture(outline,truth)
    durations=[]
    for seed in range(20):
        start=time.perf_counter(); faces=folds_to_faces(outline,shake_lines(lines,seed),tilt_deg=23); durations.append(time.perf_counter()-start)
        check_surface(outline,faces); assert len(faces)==12
    print('12-face seconds median / max',np.median(durations),max(durations))
    if max(durations)>=.05:
        print('12-face samples',durations)
        import cProfile, pstats
        profile=cProfile.Profile(); profile.runcall(folds_to_faces,outline,shake_lines(lines,int(np.argmax(durations))),tilt_deg=23)
        pstats.Stats(profile).sort_stats('cumulative').print_stats(20)
    assert np.median(durations)<.05


def test_excessive_junction_correction_names_the_fold():
    outline=[(0,0),(18,0),(18,23),(0,23)]; a,b=(3,6),(15,17)
    lines=[[outline[0],a],[outline[1],a],[outline[2],b],[outline[3],b],[a,b]]
    with pytest.raises(ValueError,match='Nếp số'): folds_to_faces(outline,lines,tilt_deg=23)


@pytest.mark.parametrize('tilt',[float('nan'),float('inf'),-1,61])
def test_fold_pitch_is_validated_before_intersection(tilt):
    with pytest.raises(ValueError,match='Độ dốc'): folds_to_faces(RECT,[[(0,6),(8,6)]],tilt_deg=tilt)


def test_mid_edge_star_has_no_level_eaves():
    centre=(4,6); lines=[[point,centre] for point in [(4,0),(8,6),(4,12),(0,6)]]
    with pytest.raises(ValueError): folds_to_faces(RECT,lines,tilt_deg=23)


@pytest.mark.parametrize('ring,accepted', [
    ([(0,0),(14,0),(14,6),(6.5,6),(6.5,12),(0,12)], 19),
    ([(0,0),(16,0),(16,6),(11,6),(11,12),(5.5,12),(5.5,6),(0,6)], 17),
    ([(0,0),(18,0),(18,12),(12,12),(12,6),(6.5,6),(6.5,12),(0,12)], 19)])
def test_short_hand_drawn_folds_survive_joining_on_winged_hips(ring, accepted):
    import random
    outline = [dict(x=x, y=y) for x, y in ring]
    true = roof_fit.fit_shape(outline, 'l_or_t', None, 25, {'ends': 'hip'})
    lines = roof_fit._shared_lines([Polygon([(p['x'], p['y']) for p in f['polygon']]) for f in true])
    good = 0
    for seed in range(20):
        rng = random.Random(seed)
        drawn = [[dict(x=p[0]+rng.uniform(-.1, .1), y=p[1]+rng.uniform(-.1, .1)) for p in line] for line in lines]
        try: faces = roof_fit.folds_to_faces(outline, drawn, None, 25)
        except ValueError: continue
        good += len(faces) == len(true) and max(abs(f['tilt_deg']-25) for f in faces) < 3
    assert good >= accepted
