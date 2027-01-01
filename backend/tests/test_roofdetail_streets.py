"""Independent geometry checks for drawn streets, never real-image accuracy."""
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from ml.roofdetail import streets
from ml.roofdetail.spec import ALL_BITS, ROOF, FOLD, STEP, OBJECT, bit


def test_seed_shapes_known_and_sprites():
    a=streets.scene(np.random.default_rng(6111),128)
    b=streets.scene(np.random.default_rng(6111),128)
    assert set(a)=={'image','flags','known','slope','plane'}
    assert a['image'].shape==(128,128,3) and a['image'].dtype==np.uint8
    assert a['slope'].shape==(128,128,2) and np.isfinite(a['slope']).all()
    assert a['plane'].dtype==np.int32 and a['flags'].dtype==np.uint16
    assert np.all(a['known']==ALL_BITS)
    assert all(np.array_equal(a[k],b[k]) for k in a)
    assert np.array_equal(a['plane']>0,a['flags']&bit(ROOF)!=0)
    assert not np.any((a['flags']&bit(OBJECT)!=0)&(a['plane']==0))


@pytest.mark.parametrize('kind',streets.ROOF_TYPES)
def test_roof_height_and_slope_are_affine(kind):
    y,x=np.mgrid[-10:10.01:.15,-4:4.01:.15].astype(np.float32)
    mask,z,plane,coeff=streets._roof(kind,x,y,8.,20.,8.,.35)
    predicted=coeff[plane,0]*x+coeff[plane,1]*y+coeff[plane,2]
    np.testing.assert_allclose(z[mask],predicted[mask],atol=2e-6)
    assert mask.any() and np.isfinite(z).all()


def test_fold_and_step_geometry_at_shared_boundary():
    # A ridge lies at x=12.5 px; parallel decks have no fold at any exposure.
    plane=np.ones((20,26),np.int32); plane[:,13:]=2
    records=[dict(coeff=np.zeros(3),owner=0),dict(coeff=np.array([.5,0,2.]),owner=1),
             dict(coeff=np.array([-.5,0,3.875]),owner=1)]
    flags=streets._edges(plane,records,.15)
    y,x=np.nonzero(flags&bit(FOLD))
    assert len(x)>0 and np.all(np.abs(x-12.5)<=1)
    assert not np.any(flags&bit(STEP))
    records[2]['coeff']=np.array([.5,0,2.3])
    flags=streets._edges(plane,records,.15)
    assert not np.any(flags&(bit(FOLD)|bit(STEP)))
    records[2]['coeff']=np.array([.5,0,2.6])
    flags=streets._edges(plane,records,.15)
    assert np.any(flags&bit(STEP)) and not np.any(flags&bit(FOLD))


def test_projected_slopes_and_fold_visibility():
    result,geo=streets._render(np.random.default_rng(17),192,objects=False)
    coefficients=np.asarray([r['coeff'] for r in geo['records']])
    np.testing.assert_allclose(result['slope'],-coefficients[result['plane'],:2],atol=.0005)
    # Invert the camera independently; every visible plane sample has its own height.
    y,x=np.nonzero(result['plane'])
    for pid in np.unique(result['plane'][y,x]):
        select=result['plane'][y,x]==pid; a,b,c=coefficients[pid]
        q=np.c_[x[select],y[select]]
        world=(q-geo['camera']*c/.15)@np.linalg.inv(np.eye(2)+np.outer(geo['camera'],[a,b])).T
        expected=world@np.array([a,b])*.15+c
        # Nearest raster support followed by bilinear heights has subpixel uncertainty.
        actual=geo['projected_height'][y[select],x[select]]
        assert np.percentile(np.abs(actual-expected),95)<.3
    assert not np.any((result['flags']&(bit(FOLD)|bit(STEP))!=0)&(result['plane']==0))


def test_all_types_occur_in_200_scenes():
    seen=set()
    for seed in range(200):
        geo=streets._geometry(np.random.default_rng(seed),96,.6)
        seen.update(geo['types'])
    assert seen==set(streets.ROOF_TYPES)


@pytest.mark.parametrize('size,gsd',[(20,.15),(64,0),(64,-1),(64,float('nan'))])
def test_bad_dimensions(size,gsd):
    with pytest.raises(ValueError): streets.scene(np.random.default_rng(0),size,gsd)


def test_streets_validation_does_not_select_weights():
    from ml.roofdetail.train import score
    from ml.roofdetail.train import CHANNELS
    real={'iou':{k:0. for k in CHANNELS},'pitch_mae_deg':2.,'direction_mae_deg':3.}
    validation={'real_labels':real,'pasted_objects':real,'streets':{'iou':{'roof':1.}}}
    before=score(validation); validation['streets']={'nonsense':'ignored'}
    assert score(validation)==before


def test_scene_bank_holds_the_scenes_and_turns_keep_the_slopes(tmp_path):
    from ml.roofdetail.train import BANK, street_bank, turned
    folder=street_bank(tmp_path/'bank',2,40,1)
    bank={k:np.load(folder/f'{k}.npy') for k in BANK}
    fresh=streets.scene(np.random.default_rng(41))
    for k in BANK: assert np.array_equal(bank[k][1],fresh[k].astype(bank[k].dtype))
    # A surface z(x, y) with known gradients: turning the picture must turn the vectors with it.
    y,x=np.mgrid[:32,:32].astype(np.float32); z=.3*x+.02*x*y-.1*y*y/9
    gy,gx=np.gradient(z)
    crop=dict(image=np.repeat(z[...,None],3,2),flags=x,known=y,slope=np.stack((gx,gy),-1))
    for seed in range(40):
        out=turned(crop,np.random.default_rng(seed)); ty,tx=np.gradient(out['image'][...,0])
        assert np.allclose(out['slope'][2:-2,2:-2],np.stack((tx,ty),-1)[2:-2,2:-2],atol=1e-4)
