import math
import time
import numpy as np
import pytest
import shapely
from shapely.geometry import box
from app.services import roof_choice
from app.services.roof_planes import split_sense


def samples():
    outline=box(0,0,12,8)
    points=np.mgrid[.15:12:.3,.15:8:.3].reshape(2,-1).T
    x,y=points.T
    slopes=np.c_[0*x,np.where(y<4,-.5,.5)]
    height=7+np.minimum(y,8-y)*.5
    return outline,points,slopes,np.ones(len(points)),height


def test_noisy_gable_uses_two_clean_faces_and_two_alternatives():
    outline,points,slopes,weight,height=samples()
    slopes+=np.random.default_rng(9).normal(0,.06,slopes.shape)
    result=roof_choice.choose_roof(outline,points,slopes,weight,height)
    assert len(result['faces'])==2
    assert result['kind']=='gable'
    assert len(result['alternatives'])==2 and result['margin']>=0
    assert shapely.union_all([p for p,*_ in result['faces']]).symmetric_difference(outline).area<1e-5
    assert all(math.degrees(math.atan(t))==pytest.approx(math.degrees(math.atan(.5)),abs=1) for p,d,t,z in result['faces'])


def test_clearly_off_centre_ridge_keeps_the_unchanged_free_split():
    outline,points,slopes,weight,height=samples(); y=points[:,1]
    slopes[:,1]=np.where(y<2,-.5,.5); height=9-.5*abs(y-2)
    pool=roof_choice.candidates(outline,points,slopes,weight,height)
    free=next(c for c in pool if c['kind']=='free')['faces']
    original=split_sense(outline,points,slopes,weight,height)
    assert [(p.wkb,t,z) for p,d,t,z in free]==[(p.wkb,t,z) for p,d,t,z in original]
    assert roof_choice.choose_roof(outline,points,slopes,weight,height)['kind']=='free'


def test_flat_roof_does_not_invent_bands_or_a_pitch():
    outline,points,slopes,weight,height=samples(); slopes[:]=0; height[:]=5
    pool=roof_choice.candidates(outline,points,slopes,weight,height)
    assert not any(c['kind'] in ('sawtooth','vault') for c in pool)
    result=roof_choice.choose_roof(outline,points,slopes,weight,height)
    assert result['kind']=='flat' and len(result['faces'])==1 and result['faces'][0][2]==0


def test_alternating_slopes_offer_repeated_roofs_only_with_evidence():
    outline,points,slopes,weight,height=samples(); y=points[:,1]
    slopes[:,1]=np.where((y%4)<2,-.4,.4)
    pool=roof_choice.candidates(outline,points,slopes,weight,height)
    assert any(c['kind']=='sawtooth' and c['params']['count']==2 for c in pool)
    assert all(2<=c['params']['count']<=6 for c in pool if c['kind'] in ('sawtooth','vault'))


def test_low_confidence_outliers_and_missing_heights_do_not_dominate():
    outline,points,slopes,weight,height=samples(); height[:]=np.nan
    slopes[::20]=[10,-10]; weight[::20]=0
    result=roof_choice.choose_roof(outline,points,slopes,weight,height)
    assert len(result['faces'])==2
    assert all(t==pytest.approx(.5,abs=.02) for p,d,t,z in result['faces'])


def test_validation_empty_inputs_and_sampling_bound():
    outline,points,slopes,weight,height=samples()
    with pytest.raises(ValueError): roof_choice.choose_roof(outline,points,slopes,weight[:-1],height)
    result=roof_choice.choose_roof(outline,[],[],[],[])
    assert not result['sure'] and result['faces']
    sampled=roof_choice._samples(outline,np.tile(points,(10,1)),np.tile(slopes,(10,1)),np.tile(weight,10),np.tile(height,10))
    assert len(sampled[0])==2048


def test_normal_roof_runtime_and_disabled_default():
    start=time.perf_counter(); roof_choice.choose_roof(*samples())
    assert time.perf_counter()-start<.5
    assert roof_choice.ENABLED is False


def test_read_picture_can_use_the_gated_choice(monkeypatch):
    from app.services import roof_sense
    from app.schemas import NormalizedPoint
    maps=np.zeros((80,80,8),np.float32); maps[20:60,20:60,0]=1; maps[...,6]=6
    req=roof_sense.ReadRequest(image_data_url='',width_m=96,roof=[NormalizedPoint(x=x,y=y) for x,y in [(25,25),(75,25),(75,75),(25,75)]])
    called=[]
    def choose(outline,*args):
        called.append(True)
        return dict(faces=[(outline,None,0.,0.)],sure=False,alternatives=[dict(kind='shed'),dict(kind='gable')])
    monkeypatch.setattr(roof_choice,'ENABLED',True); monkeypatch.setattr(roof_choice,'choose_roof',choose)
    result=roof_sense.read_picture(None,req,maps=lambda *_:maps)
    assert called and result['roof_kind']['alternatives']==['shed','gable']


def test_audit_keeps_the_two_cities_disjoint_and_requires_count_gain(tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
    from ml.roofdetail.bench import choice_audit
    cache=tmp_path/'cache'; cache.mkdir(); data=tmp_path/'dev'
    outline,points,slopes,weight,height=samples()
    truth=[box(0,0,12,4),box(0,4,12,8)]
    maps=np.zeros((len(points),8)); maps[:,0]=weight; maps[:,4:6]=slopes*(1,-1); maps[:,6]=height
    for area in ('delft-0','delft-1','eindhoven-0','eindhoven-1'):
        directory=data/area; directory.mkdir(parents=True); (directory/'planes.json').write_text('[]')
        np.savez(cache/(area+'_00.npz'),house=area,group='gable',outline=outline.wkt,points=points,maps=maps,polys=[p.wkt for p in truth],slopes=[[0,-.5],[0,.5]])
    report=choice_audit(cache,tmp_path/'out',data)
    assert report['houses']==4 and not report['accepted']
    assert {(f['train'],f['test']) for f in report['folds']}=={('delft','eindhoven'),('eindhoven','delft')}
    for fold in report['folds']:
        assert fold['training']['houses']==fold['free']['total']['houses']==2
        assert not fold['accepted']
