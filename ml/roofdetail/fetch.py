"""Raw open data for the close-up roof reader: 320 m squares, 0.1 m pictures, laser heights, roof planes."""
import sys, io, json, random, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'roofsense'))
import build_dataset as B, cv2, numpy as np
B.SPAN,B.GSD,B.PARTS=320,.1,2; B.SIZE=3200
def one(job):
    out,name,k=job; cx,cy,r=(B.TRAIN|B.TEST)[name]; rng=random.Random(f'{name}{k}')
    for t in range(12):
        x0,y0=int(cx+rng.uniform(-r,r)*.6)//10*10,int(cy+rng.uniform(-r,r)*.6)//10*10
        try:
            q=dict(service='WFS',version='2.0.0',request='GetFeature',typeNames='BAG3D:lod22',outputFormat='application/json',srsName='EPSG:28992',bbox=f'{x0},{y0},{x0+320},{y0+320},EPSG:28992',count=40000,propertyName='geom,b3_azimut,b3_hellingshoek,identificatie')
            js=B.get(B.BAG,q).json()
            if len(js['features'])<150: continue
            d=Path(out)/f'{name}-{k}'; d.mkdir(parents=True,exist_ok=True)

            for layer in ('Actueel_orthoHR','2023_orthoHR'):
                try: cv2.imwrite(str(d/f'{layer}.jpg'),B.picture(layer,x0,y0),[cv2.IMWRITE_JPEG_QUALITY,92])
                except Exception as e: print(name,layer,e)
            np.savez_compressed(d/'laser.npz',dsm=raw('dsm_05m',x0,y0),dtm=raw('dtm_05m',x0,y0))
            json.dump(dict(name=name,x0=x0,y0=y0,span=320,gsd=.1),open(d/'area.json','w'))
            json.dump(js,open(d/'planes.json','w'))
            return name,k,len(js['features']),x0,y0
        except Exception as e: err=e
    return name,k,'FAIL',str(err)[:150]
def raw(name,x0,y0):
    from PIL import Image
    r=B.get(B.AHN,[('service','WCS'),('version','2.0.1'),('request','GetCoverage'),('coverageId',name),('format','image/tiff'),('subset',f'x({x0},{x0+320})'),('subset',f'y({y0},{y0+320})')])
    a=np.array(Image.open(io.BytesIO(r.content)),np.float32); a[(a>1000)|(a<-100)]=np.nan; return a
if __name__=='__main__':
    root=Path(sys.argv[1]); hid=Path(sys.argv[2])
    jobs=[(root/'train',n,0) for n in ('utrecht','enschede')]+[(root/'dev',n,k) for n in ('eindhoven','delft') for k in (0,1)]+[(hid,n,k) for n in ('groningen','dordrecht') for k in (0,1)]
    with ThreadPoolExecutor(3) as p:
        for r in p.map(one,jobs): print(r,flush=True)
