"""Drawn Vietnamese street priors. These synthetic labels are not real-roof accuracy."""
import argparse
import math
from pathlib import Path

import cv2
import numpy as np

from ml.roofdetail.spec import ALL_BITS, GSD, SIZE, ROOF, FOLD, STEP, bit
from ml.roofdetail.objects import paste

ROOF_TYPES = ('flat', 'mono', 'gable_long', 'gable_cross', 'hip', 'cross_l',
              'cross_t', 'thai', 'sawtooth', 'vault', 'terrace', 'irregular')
# BGR: painted sheet, aged zinc, concrete and fired tile, chosen by eye only.
COLOURS = np.float32([(188, 202, 194), (202, 218, 208), (214, 222, 218),
                      (169, 187, 180), (180, 199, 198), (160, 177, 164),
                      (165, 184, 193), (151, 169, 165), (129, 147, 142),
                      (103, 125, 119), (91, 109, 140), (151, 124, 88)])


def _roof(kind, u, v, width, depth, eave, pitch):
    """Piecewise affine heights and exact gradients in a lot's metric frame."""
    inside = (np.abs(u) <= width / 2) & (np.abs(v) <= depth / 2)
    planes = []

    def face(a, b, c):
        planes.append((a, b, c))
        return a * u + b * v + c

    if kind == 'flat':
        z = face(0., 0., eave); which = np.zeros(u.shape, np.int16)
    elif kind == 'mono':
        z = face(0., pitch, eave + pitch * depth / 2); which = np.zeros(u.shape, np.int16)
    elif kind in ('gable_long', 'gable_cross', 'hip', 'irregular'):
        along = kind == 'gable_cross'
        extent = depth if along else width
        values = [face(0. if along else s * pitch, s * pitch if along else 0., eave + pitch * extent / 2) for s in (-1, 1)]
        if kind in ('hip', 'irregular'):
            values += [face(0., s * pitch, eave + pitch * depth / 2) for s in (-1, 1)]
        values = np.stack(values); which = values.argmin(0); z = np.take_along_axis(values, which[None], 0)[0]
        if kind == 'irregular':
            # A clipped corner and a rear notch make a seven-corner lot.
            inside &= (u + v < (width + depth) / 2 - width * .3) & ~((u < -width * .17) & (v > depth * .22))
    elif kind in ('cross_l', 'cross_t'):
        stem = np.abs(u) < width * .24
        bar = (v < -depth * .12) if kind == 'cross_t' else ((v < -depth * .05) & (u > -width * .15))
        inside &= stem | bar
        values = np.stack([face(s * pitch, 0., eave + pitch * width * .24) for s in (-1, 1)] +
                          [face(0., s * pitch, eave + pitch * depth * .23 + s * pitch * depth * .27) for s in (-1, 1)])
        first, second = values[:2].min(0), values[2:].min(0)
        use = np.where(stem & bar, second > first, bar)
        which = np.where(use, values[2:].argmin(0) + 2, values[:2].argmin(0))
        z = np.take_along_axis(values, which[None], 0)[0]
    elif kind == 'thai':
        values = np.stack([face(s * pitch, 0., eave + pitch * width / 2) for s in (-1, 1)] +
                          [face(0., s * pitch, eave + pitch * depth / 2) for s in (-1, 1)])
        which = values.argmin(0); z = np.take_along_axis(values, which[None], 0)[0]
        upper = (np.abs(u) < width * .34) & (np.abs(v) < depth * .34)
        values2 = np.stack([face(s * pitch, 0., eave + 1.3 + pitch * width * .34) for s in (-1, 1)] +
                           [face(0., s * pitch, eave + 1.3 + pitch * depth * .34) for s in (-1, 1)])
        which = np.where(upper, values2.argmin(0) + 4, which)
        z = np.where(upper, values2.min(0), z)
    elif kind in ('sawtooth', 'vault'):
        strips = 4 if kind == 'sawtooth' else 8
        edges = np.linspace(-depth / 2, depth / 2, strips + 1)
        which = np.clip(np.searchsorted(edges, v, side='right') - 1, 0, strips - 1)
        for lo, hi in zip(edges[:-1], edges[1:]):
            if kind == 'sawtooth':
                face(0., pitch, eave - pitch * lo)
            else:
                radius = depth / 2
                h0, h1 = .26 * math.sqrt(max(0., radius**2 - lo**2)), .26 * math.sqrt(max(0., radius**2 - hi**2))
                b = (h1 - h0) / (hi - lo); face(0., b, eave + h0 - b * lo)
        pp = np.asarray(planes, np.float32); z = pp[which, 1] * v + pp[which, 2]
    elif kind == 'terrace':
        z = face(0., 0., eave); which = np.zeros(u.shape, np.int16)
        tum = (u > -width * .4) & (u < width * .3) & (v > depth * .12) & (v < depth * .43)
        canopy = v < -depth * .22
        top = face(0., .04, eave + 2.7)
        which = np.where(tum, 1, which); z = np.where(tum, top, z)
        top = face(0., pitch, eave + .7 + pitch * depth / 2)
        which = np.where(canopy, 2, which); z = np.where(canopy, top, z)
    else:
        raise ValueError('Unknown roof type: ' + str(kind))
    return inside, z.astype(np.float32), which, np.asarray(planes, np.float32)


def _geometry(rng, size, gsd):
    """Ground-frame z buffer. Each record retains z=ax+by+c in metres."""
    yy, xx = np.mgrid[:size, :size].astype(np.float32)
    theta = float(rng.uniform(-math.pi, math.pi)); ca, sa = math.cos(theta), math.sin(theta)
    rotation = np.float32([[ca, -sa], [sa, ca]])
    xy = np.stack(((xx - size / 2) * gsd, (yy - size / 2) * gsd), -1)
    uv = xy @ rotation
    height = np.zeros((size, size), np.float32); plane = np.zeros((size, size), np.int32)
    owner = np.zeros((size, size), np.int32); material = np.zeros((size, size), np.int16)
    records = [dict(coeff=np.zeros(3, np.float32), owner=0, kind='ground', colour=np.zeros(3), material='ground')]
    lots = []; road = float(rng.uniform(4., 7.5)); span = size * gsd
    for side in (-1, 1):
        at = -span * .76
        while at < span * .76:
            width, depth = float(rng.uniform(3.5, 6)), float(rng.uniform(10, 25))
            if rng.random() < .08: width = float(rng.uniform(9, 16))
            kind = str(rng.choice(ROOF_TYPES, p=[.13,.14,.16,.08,.08,.035,.035,.04,.035,.035,.16,.07]))
            if not lots: kind = ROOF_TYPES[int(rng.integers(len(ROOF_TYPES)))]
            if kind in ('sawtooth', 'vault'): depth = float(rng.uniform(23, 34)); width = max(width, 9.)
            centre = np.float32([at + width / 2, side * (road / 2 + depth / 2 + rng.uniform(.1, .8))])
            lots.append((centre, width - .08, depth, kind))
            # Rear houses close the block without borrowing any real pixels.
            rear = centre.copy(); rear[1] += side * (depth + rng.uniform(.15, 1.2))
            lots.append((rear, width - .12, depth, str(rng.choice(('flat','mono','gable_long','terrace')))))
            at += width + (float(rng.uniform(1.3, 3)) if rng.random() < .15 else .05)
    # Some neighbourhoods have a crossing alley; others keep the long factory intact.
    alley = (np.abs(uv[..., 0] - span * .12) < 1.) if rng.random() < .45 else np.zeros((size,size),bool)
    used = []
    for hid, (centre, width, depth, kind) in enumerate(lots, 1):
        corners = (np.float32([[-width/2,-depth/2],[width/2,-depth/2],
                               [width/2,depth/2],[-width/2,depth/2]]) + centre) @ rotation.T / gsd + size / 2
        x0,y0 = np.maximum(0,np.floor(corners.min(0))-1).astype(int)
        x1,y1 = np.minimum(size,np.ceil(corners.max(0))+2).astype(int)
        if x1 <= x0 or y1 <= y0: continue
        box = np.s_[y0:y1,x0:x1]
        local = uv[box] - centre; u,v = local[...,0],local[...,1]
        mask = (np.abs(u) <= width / 2 + .1) & (np.abs(v) <= depth / 2 + .1) & ~alley[box]
        if np.count_nonzero(mask) < 30: continue
        tile = kind in ('hip', 'cross_l', 'cross_t', 'thai')
        pitch = math.tan(math.radians(float(rng.uniform(25, 45) if tile else rng.uniform(3, 15))))
        eave = float(rng.uniform(4., 15.))
        inside, z, which, pp = _roof(kind, u, v, width, depth, eave, pitch)
        inside &= mask & (z > height[box])
        if not inside.any(): continue
        colour = np.float32([66, 87, 149]) + rng.uniform(-15,15,3) if tile else COLOURS[int(rng.integers(len(COLOURS)))].copy()
        surface = 'tile' if tile else ('concrete' if kind in ('flat','terrace') else 'sheet')
        base = len(records)
        for a, b, c in pp:
            ab = rotation @ np.float32([a,b]); offset = c - np.float32([a,b]) @ centre - ab @ np.float32([size/2*gsd,size/2*gsd])
            records.append(dict(coeff=np.float32([*ab,offset]), owner=hid, kind=kind, colour=colour + rng.uniform(-5,5,3), material=surface, phase=float(rng.uniform(0,10)), box=(x0,y0,x1,y1)))
        plane[box][inside] = (base + which[inside]).astype(np.int32)
        height[box][inside] = z[inside]; owner[box][inside] = hid
        material[box][inside] = 1 if surface == 'sheet' else 2 if tile else 3
        used.append(kind)
    return dict(height=height, plane=plane, owner=owner, records=records, xy=xy, uv=uv, types=tuple(used), road=road)


def _edges(plane, records, gsd):
    """Classify at shared pixel centres, eliminating raster-induced false steps."""
    flags = (plane > 0).astype(np.uint16) * bit(ROOF)
    coefficients = np.asarray([r['coeff'] for r in records], np.float32)
    owners = np.asarray([r['owner'] for r in records])
    for axis in (0, 1):
        first = np.s_[:-1, :] if axis == 0 else np.s_[:, :-1]
        last = np.s_[1:, :] if axis == 0 else np.s_[:, 1:]
        a, b = plane[first], plane[last]
        y, x = np.nonzero((a != b) & (a > 0) & (b > 0))
        aa, bb = a[y,x], b[y,x]
        points = np.c_[(x + (axis == 1) * .5) * gsd, (y + (axis == 0) * .5) * gsd, np.ones(len(x))]
        jump = np.abs(np.sum((coefficients[aa] - coefficients[bb]) * points, axis=1))
        difference = np.linalg.norm(coefficients[aa,:2]-coefficients[bb,:2],axis=1)
        fold = (jump <= .75*gsd*difference+1e-4) & (difference > .001) & (owners[aa] == owners[bb])
        step = jump > .4
        for view in (first, last):
            flags[view][y[fold],x[fold]] |= bit(FOLD)
            flags[view][y[step],x[step]] |= bit(STEP)
    return flags


def _shift(source, dx, dy, fill=0):
    return cv2.warpAffine(source, np.float32([[1,0,dx],[0,1,dy]]), source.shape[1::-1], flags=cv2.INTER_NEAREST, borderValue=fill)


def _render(rng, size=SIZE, gsd=GSD, objects=True):
    if size < 32 or not np.isfinite(gsd) or gsd <= 0:
        raise ValueError('Expected size >= 32 and positive gsd')
    geo = _geometry(rng,size,gsd); height,plane,records = (geo[k] for k in ('height','plane','records'))
    yy,xx = np.mgrid[:size,:size].astype(np.float32)
    direction = float(rng.uniform(-math.pi,math.pi)); sun = np.float32([math.cos(direction),math.sin(direction)])
    altitude = float(rng.uniform(.60,1.18)); camera = np.float32([math.cos(direction+.8),math.sin(direction+.8)]) * np.float32(rng.uniform(0,.35))
    noise = cv2.resize(rng.normal(0,1,(max(2,size//12),max(2,size//12))).astype(np.float32),(size,size),interpolation=cv2.INTER_LINEAR)
    fine = cv2.resize(rng.normal(0,1,(max(2,size//3),max(2,size//3))).astype(np.float32),(size,size),interpolation=cv2.INTER_LINEAR)
    image = np.full((size,size,3),(76,88,80),np.float32) + noise[...,None]*13 + fine[...,None]*5
    road = np.abs(geo['uv'][...,1]) < geo['road']/2
    image[road] = np.float32([67,74,77]) + noise[road,None]*6
    coeff = np.asarray([r['coeff'] for r in records],np.float32)
    gradients = coeff[plane,:2]; a,b = gradients[...,0],gradients[...,1]
    norm = np.maximum(.01,np.hypot(a,b)); across=(-b*xx+a*yy)*gsd/norm; along=(a*xx+b*yy)*gsd/norm
    phases = np.float32([r.get('phase',0) for r in records])[plane]
    materials = np.uint8([{'ground':0,'sheet':1,'tile':2,'concrete':3}[r['material']] for r in records])[plane]
    colours = np.float32([r['colour'] for r in records])[plane]
    texture = noise*10 + fine*2
    sheet = materials==1; tile = materials==2
    ribs = np.cos(across*2*math.pi/.31+phases)
    texture[sheet] += (3*ribs - 6*(np.mod(along+phases,3.5)<.12))[sheet]
    texture[tile] += (5*np.cos(along*2*math.pi/.32)+2*np.cos(across*2*math.pi/.22))[tile]
    # Sheet batches age independently; these seams are appearance, never folds.
    batches = np.sin(np.floor((across+phases)/rng.uniform(.8,1.4))*13.17+phases)*15
    texture[sheet] += batches[sheet]
    repairs = np.sin(np.floor((along+phases)/3.8)*19.13+phases)*9
    texture[sheet] += repairs[sheet]
    texture += np.maximum(0,noise-.1)*rng.uniform(-12,8)
    diffuse = .44+.56*np.maximum(0,(-a*sun[0]-b*sun[1])*math.cos(altitude)+math.sin(altitude))/np.sqrt(1+a*a+b*b)
    cover = plane>0; image[cover] = (colours*diffuse[...,None]+texture[...,None])[cover]
    shadow = np.zeros((size,size),bool)
    length = min(size*.65,float(height.max())/math.tan(altitude)/gsd)
    for distance in np.arange(2.,length+1,3.):
        occluder = _shift(height,*(sun*distance))
        shadow |= occluder > height+distance*gsd*math.tan(altitude)+.12
    image[shadow] *= .25
    flags = _edges(plane,records,gsd)
    image=np.clip(image,0,255).astype(np.uint8)
    # Rasterize projected silhouettes at 2x, then area-filter only the photograph.
    output = cv2.resize(image,(size*2,size*2),interpolation=cv2.INTER_LINEAR)
    out_plane = np.zeros_like(plane); out_flags = np.zeros_like(flags); zbuffer = np.zeros_like(height)
    for t in (.2,.5,.8):
        mapx=(xx-camera[0]*height*t/gsd).astype(np.float32); mapy=(yy-camera[1]*height*t/gsd).astype(np.float32)
        wall=(cv2.remap(cover.astype(np.uint8),mapx,mapy,cv2.INTER_NEAREST)>0)&~cover
        output[np.repeat(np.repeat(wall,2,0),2,1)] = np.float32([67,72,63])*(.65+.25*t)
    for pid,record in enumerate(records[1:],1):
        x0,y0,x1,y1 = record['box']; src=np.s_[y0:y1,x0:x1]
        support=(plane[src]==pid).astype(np.uint8)
        if not support.any(): continue
        a,b,c=record['coeff']; matrix=np.eye(2,dtype=np.float32)+np.outer(camera,[a,b]); move=camera*c/gsd
        corners=np.float32([[x0,y0],[x1,y0],[x1,y1],[x0,y1]])@matrix.T+move
        dx0,dy0=np.maximum(0,np.floor(corners.min(0))-1).astype(int)
        dx1,dy1=np.minimum(size,np.ceil(corners.max(0))+1).astype(int)
        if dx1<=dx0 or dy1<=dy0: continue
        mat=np.c_[matrix,matrix@np.float32([x0,y0])+move-[dx0,dy0]].astype(np.float32)
        shape=(int(dx1-dx0),int(dy1-dy0)); dst=np.s_[dy0:dy1,dx0:dx1]
        hi_shape=(shape[0]*2,shape[1]*2); hi_mat=mat*2
        contours,_=cv2.findContours(support,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        smooth=np.zeros(hi_shape[::-1],np.uint8)
        for contour in contours:
            polygon=cv2.approxPolyDP(contour,.65,True).reshape(-1,2)
            if len(polygon)>2:
                transformed=(polygon@hi_mat[:,:2].T+hi_mat[:,2]).round().astype(np.int32)
                cv2.fillPoly(smooth,[transformed],1)
        mask=cv2.resize(smooth,shape,interpolation=cv2.INTER_NEAREST)>0
        qy,qx=np.mgrid[dy0:dy1,dx0:dx1].astype(np.float32)
        inverse=np.linalg.inv(matrix); wx=inverse[0,0]*(qx-move[0])+inverse[0,1]*(qy-move[1]); wy=inverse[1,0]*(qx-move[0])+inverse[1,1]*(qy-move[1])
        z=(a*wx+b*wy)*gsd+c; visible=z>=zbuffer[dst]
        patch=cv2.warpAffine(image[src],hi_mat,hi_shape,flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
        high=(smooth>0)&cv2.resize(visible.astype(np.uint8),hi_shape,interpolation=cv2.INTER_NEAREST).astype(bool)
        cv2.copyTo(patch,high.astype(np.uint8),output[dy0*2:dy1*2,dx0*2:dx1*2])
        labels=cv2.warpAffine(flags[src],mat,shape,flags=cv2.INTER_NEAREST)
        mask &= visible
        out_plane[dst][mask]=pid; out_flags[dst][mask]=labels[mask]|bit(ROOF); zbuffer[dst][mask]=z[mask]
    output=cv2.resize(output,(size,size),interpolation=cv2.INTER_AREA)
    result=dict(image=np.clip(output,0,255).astype(np.uint8),flags=out_flags,known=np.full((size,size),ALL_BITS,np.uint16),
                slope=(-coeff[out_plane,:2]).astype(np.float16),plane=out_plane)
    if objects:
        result['image'],result['flags'],result['known']=paste(*(result[k] for k in ('image','flags','known','slope','plane')),rng,gsd,sun=(sun,altitude),max_objects=4,max_planes=12)
    # Cars and small yards break up exposed ground without becoming roof objects.
    ground=(out_plane==0); ry,rx=np.nonzero(road&ground)
    for _ in range(int(rng.integers(5,14))):
        if not len(rx): break
        j=int(rng.integers(len(rx))); cx,cy=int(rx[j]),int(ry[j])
        car=np.zeros((size,size),np.uint8)
        angle=math.degrees(math.atan2(float(geo['uv'][0,1,1]-geo['uv'][0,0,1]),float(geo['uv'][1,0,1]-geo['uv'][0,0,1])))
        polygon=cv2.boxPoints(((float(cx),float(cy)),(1.6/gsd,3.7/gsd),angle)).round().astype(np.int32)
        cv2.fillPoly(car,[polygon],1); support=(car>0)&ground
        result['image'][support]=rng.choice(np.float32([[172,182,178],[210,214,202],[52,60,63],[88,91,134]]))
        cv2.line(result['image'],(cx,cy-2),(cx,cy+2),(39,49,48),max(1,round(.5/gsd)))
    # Trees occlude both the photograph and its visible-surface labels.
    canopy=np.zeros((size*2,size*2),np.uint8)
    for _ in range(int(rng.integers(8,16))):
        x,y=rng.integers(0,size*2,2); radius=int(rng.uniform(1.8,5.5)/gsd*2)
        for _ in range(12):
            q=tuple((np.array([x,y])+rng.integers(-radius//2,radius//2+1,2)).astype(int))
            cv2.circle(canopy,q,max(2,int(radius*rng.uniform(.3,.65))),255,-1)
    alpha=cv2.resize(canopy,(size,size),interpolation=cv2.INTER_AREA).astype(np.float32)/255
    leaves=np.float32([20,39,22])+np.clip(noise,-2,2)[...,None]*12+fine[...,None]*11
    tree_shadow=_shift(alpha,*(sun*float(rng.uniform(1.5,4.))/gsd))*.68
    result['image']=np.rint(result['image']*(1-tree_shadow[...,None])).astype(np.uint8)
    result['image']=np.clip(result['image']*(1-alpha[...,None])+leaves*alpha[...,None],0,255).astype(np.uint8)
    hidden=alpha>=.5; result['plane'][hidden]=0; result['flags'][hidden]=0; result['slope'][hidden]=0; zbuffer[hidden]=0
    # Wires cross several roofs and cast a thin displaced shadow.
    for _ in range(int(rng.integers(1,5))):
        y=int(rng.integers(0,size)); delta=int(rng.integers(-size//3,size//3))
        cv2.line(result['image'],(0,y+2),(size-1,y+delta+2),(48,55,46),1,cv2.LINE_AA)
        cv2.line(result['image'],(0,y),(size-1,y+delta),(103,111,100),1,cv2.LINE_AA)
    # Shared scene exposure affects roofs, objects and ground together.
    sigma=float(rng.uniform(.45,.9)); picture=cv2.GaussianBlur(result['image'],(0,0),sigma)
    picture=np.clip((picture.astype(np.float32)-105)*rng.uniform(1.05,1.30)+110,0,255)
    picture*=np.float32([.94,1.01,1.02]); picture=np.clip(picture,0,255).astype(np.uint8)
    ok,encoded=cv2.imencode('.jpg',picture,[cv2.IMWRITE_JPEG_QUALITY,int(rng.integers(62,91))])
    if not ok: raise RuntimeError('Could not simulate scene compression')
    result['image']=cv2.imdecode(encoded,cv2.IMREAD_COLOR)
    geo.update(camera=camera,sun=sun,altitude=altitude,projected_height=zbuffer)
    return result,geo


def row_of(seed):
    """One scene as the four training arrays, for a worker process that needs no torch."""
    cv2.setNumThreads(1)
    crop = scene(np.random.default_rng(seed))
    return dict(image=crop['image'], flags=crop['flags'], known=crop['known'], slope=crop['slope'].astype(np.float16))


def scene(rng, size=SIZE, gsd=GSD):
    """Return BGR uint8 image and fully known flags, slope and plane maps."""
    return _render(rng,size,gsd)[0]


def contact_sheet(path='var/look/streets.jpg', seed=6111):
    """Twenty-four drawn scenes beside eight viewed, unlabelled real references."""
    rng = np.random.default_rng(seed); tiles=[]
    real = sorted(Path('lab/vn').glob('*.jpg'))
    for row in range(8):
        for _ in range(3):
            data=scene(rng); tile=data['image'].copy()
            for channel,colour in ((FOLD,(20,240,240)),(STEP,(40,50,245))):
                tile[data['flags']&bit(channel)!=0]=colour
            cv2.putText(tile,'DRAWN / synthetic labels',(8,18),cv2.FONT_HERSHEY_SIMPLEX,.42,(255,255,255),1)
            tiles.append(tile)
        if real:
            # A 640 px real reference covers 64 m; crop 57.6 m, then match scale.
            im=cv2.imread(str(real[row%len(real)])); extent=min(im.shape[:2]); side=round(extent*SIZE*GSD/64)
            top=(extent-side)//2; im=cv2.resize(im[top:top+side,top:top+side],(SIZE,SIZE),interpolation=cv2.INTER_AREA)
            cv2.putText(im,'REAL VN / no labels',(8,18),cv2.FONT_HERSHEY_SIMPLEX,.42,(255,255,255),1)
            tiles.append(im)
        else:
            raise ValueError('Eight real lab/vn references are required')
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    if not cv2.imwrite(str(path),np.vstack([np.hstack(tiles[i:i+4]) for i in range(0,32,4)])):
        raise RuntimeError('Could not write street contact sheet')
    return path


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--out',default='var/look/streets.jpg')
    args=parser.parse_args(); cv2.setNumThreads(1); print(contact_sheet(args.out))
