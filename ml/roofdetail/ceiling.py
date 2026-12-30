"""Ceiling: both splitters on exact label slopes, then on laser slopes; which part of the loss is the splitter's?"""
import sys,time; sys.path[:0]=['.','backend']
import numpy as np,cv2,pathlib
from shapely.affinity import affine_transform
from ml.roofdetail import bench as B
from ml.roofdetail.labels import make
from ml.roofdetail.spec import *
from ml.roofdetail.planes_before import split_planes,DIRECTIONS
from app.services.roof_planes import split_roof
area=pathlib.Path('lab/dev')/sys.argv[1]; d=make(area); L,_=B._laser_vectors(area,d); rng=np.random.default_rng(1); T={}
hs=[h for h in d['houses'] if h['known'] and h['polygon'].area*.0225>=30 and h['polygon'].geom_type=='Polygon']
print('nhà',len(hs),'nhiều phần rời',sum(h['polygon'].geom_type!='Polygon' for h in d['houses']))
for i in rng.permutation(len(hs))[:40]:
    h=hs[i]; g=B._group(h,d); m=(d['house']==h['id']); yy,xx=np.nonzero(cv2.erode(m.astype(np.uint8),np.ones((3,3),np.uint8)))
    k=np.linspace(0,len(xx)-1,min(4000,len(xx))).astype(int); yy,xx=yy[k],xx[k]; p=np.c_[(xx+.5)*GSD,-(yy+.5)*GSD]; o=affine_transform(h['polygon'],[GSD,0,0,-GSD,0,0])
    tr=[(affine_transform(q['polygon'],[GSD,0,0,-GSD,0,0]),None,0) for q in h['planes']]
    dx,dy=h['shift']; lx=np.clip(((xx-dx)*GSD*2).astype(int),0,639); ly=np.clip(((yy-dy)*GSD*2).astype(int),0,639)
    for s,v in (('đúng',d['slope'][yy,xx].astype(float)*(1,-1)),('laser',L[ly,lx]*(1,-1))):
        for n,f in (('cũ',lambda:[(a,None,0) for a,_,_ in split_planes(o,p,v)] or [(o,None,0)]),('mới',lambda:[(q[0],None,0) for q in split_roof(o,p,v)])):
            r=B.score_planes(tr,f())
            for G in (g,'tất cả'): t=T.setdefault((s,n,G),[0,0,0,0.,0.]); t[0]+=r['tp'];t[1]+=r['true'];t[2]+=r['predicted'];t[3]+=r['right_area'];t[4]+=r['true_area']
for k,t in sorted(T.items()): print(k,'F1 %.2f'%(2*t[0]/(t[1]+t[2])),'mặt thật/đoán',t[1],t[2],'diện tích đúng %.0f%%'%(100*t[3]/t[4]))
