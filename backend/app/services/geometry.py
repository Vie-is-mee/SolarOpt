from __future__ import annotations
import math
from dataclasses import dataclass,field,replace
from functools import lru_cache
from shapely.affinity import rotate,scale
from shapely.geometry import MultiPoint,Polygon,Point,box
from shapely.ops import unary_union
from app.schemas import ProjectConfig,RectObstacle,RoofFace,SunPosition

@dataclass
class Surface:
    id:str
    label:str
    polygon:Polygon
    elevation:float
    tilt:float
    azimuth:float
    origin_x:float=0
    origin_y:float=0
    installable:bool=True
    group:str|None=None
    # Panel mounting on a flat face: None (flush), 'tilted_rack' or 'tracker'; set by build_context.
    mount:str|None=None
    mount_tilt:float=0
    mount_azimuth:float=180
    # A raised top hides the plane below, but its supports still stand on that original plane.
    support_planes:list[Surface]|None=field(default=None,repr=False,compare=False)

@dataclass
class GeometryContext:
    roof:Polygon
    usable_roof:Polygon
    obstacle_union:Polygon|None
    shadow_union:Polygon|None
    forbidden:Polygon|None
    surfaces:list[Surface]=field(default_factory=list)
    shadows:list[dict]=field(default_factory=list)

def obstacle_polygon(o:RectObstacle)->Polygon:
    if o.shape=='polygon' and o.points:
        p=Polygon([(o.x+t.x,o.y+t.y) for t in o.points])
    elif o.shape=='ellipse':
        p=scale(Point(o.x+o.width_m/2,o.y+o.depth_m/2).buffer(1,quad_segs=12),o.width_m/2,o.depth_m/2)
    else:p=box(o.x,o.y,o.x+o.width_m,o.y+o.depth_m)
    return rotate(p,o.rotation_deg,origin=(o.x+o.width_m/2,o.y+o.depth_m/2)) if o.rotation_deg else p

def roof_polygon(config:ProjectConfig)->Polygon:
    p=Polygon([(t.x,t.y) for t in config.roof_polygon]) if config.roof_polygon else box(0,0,config.roof_width_m,config.roof_height_m)
    if config.roof_openings:p=p.difference(unary_union([Polygon([(t.x,t.y) for t in hole]) for hole in config.roof_openings]))
    return p

def surfaces(config:ProjectConfig)->list[Surface]:
    roof=roof_polygon(config);result=[];used=[]
    for f in config.roof_faces:
        p=Polygon([(t.x,t.y) for t in f.polygon]).intersection(roof)
        if not p.is_empty:
            center=p.centroid
            result.append(Surface(f.id,f.label,p,f.elevation_m,f.tilt_deg,f.azimuth_deg,center.x,center.y,f.installable,f.group));used.append(p)
    remaining=roof.difference(unary_union(used)) if used else roof
    if remaining.area>1e-8:result.append(Surface('base','Mái cơ sở',remaining,config.roof_elevation_m,config.roof_tilt_deg,config.roof_azimuth_deg))
    return result

def slopes(tilt,azimuth,rotation):
    bearing=math.radians(azimuth-rotation);gradient=-math.tan(math.radians(tilt))
    return gradient*math.sin(bearing),gradient*math.cos(bearing)

def roof_slopes(config):return slopes(config.roof_tilt_deg,config.roof_azimuth_deg,config.north_rotation_deg)

def surface_z(s,x,y,config):
    gx,gy=slopes(s.tilt,s.azimuth,config.north_rotation_deg)
    return s.elevation+gx*(x-s.origin_x)+gy*(y-s.origin_y)

def _parts(shape):
    if shape.is_empty:return []
    if shape.geom_type=='Polygon':return [shape]
    return [p for g in getattr(shape,'geoms',[]) for p in _parts(g)]


def direct_sun_reaches(surface,sun,config):
    if sun is None or sun.altitude_deg<=0:return False
    bearing=math.radians(sun.azimuth_deg-config.north_rotation_deg)
    gx,gy=slopes(surface.tilt,surface.azimuth,config.north_rotation_deg)
    return math.tan(math.radians(sun.altitude_deg))-gx*math.sin(bearing)-gy*math.cos(bearing)>1e-8


def _above_receiver(poly,top_z,receiver):
    """Clip affine prism top against the receiver's height half-plane.

    Intersecting a convex clipping box with the source preserves concavity,
    holes and disjoint parts. Buried vertices must not become shadow sources.
    """
    xmin,ymin,xmax,ymax=poly.bounds
    ring=[(xmin,ymin),(xmax,ymin),(xmax,ymax),(xmin,ymax)]
    height=lambda p:top_z(*p)-receiver(*p)
    values=[height(p) for p in ring]
    if max(values)<=1e-8:return Polygon()
    if min(values)>=0:return poly
    clipped=[]
    for i,a in enumerate(ring):
        b=ring[(i+1)%4];ha,hb=values[i],values[(i+1)%4]
        if ha>=0:clipped.append(a)
        if (ha>=0)!=(hb>=0):
            t=ha/(ha-hb);clipped.append((a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])))
    return poly.intersection(Polygon(clipped)) if len(clipped)>=3 else Polygon()

def _is_convex(poly):
    return poly.convex_hull.area-poly.area<=1e-9*max(1.0,poly.area)


def _project_prism(base,top_z,target,sun,config,bottom_z=None):
    if sun is None or sun.altitude_deg<=0:return None
    angle=math.radians(sun.azimuth_deg-config.north_rotation_deg);ux,uy=math.sin(angle),math.cos(angle)
    gx,gy=slopes(target.tilt,target.azimuth,config.north_rotation_deg)
    denominator=math.tan(math.radians(sun.altitude_deg))-gx*ux-gy*uy
    # This face has no incident direct sun. It must not be attributed as a
    # full-roof shadow from each unrelated obstacle; diffuse light is separate.
    if denominator<=1e-8:return None
    z0,ox,oy=target.elevation,target.origin_x,target.origin_y
    def receiver(x,y):return z0+gx*(x-ox)+gy*(y-oy)
    pieces=[]
    exposed=[_above_receiver(poly,top_z,receiver) for poly in _parts(base)]
    exposed=exposed[0] if len(exposed)==1 else unary_union(exposed)
    for poly in _parts(exposed):
        rings=[list(poly.exterior.coords)[:-1]]+[list(r.coords)[:-1] for r in poly.interiors]
        if bottom_z:
            # The bottom may cross the receiver between vertices. Insert that
            # crossing so clamping to the receiver remains piecewise affine.
            refined=[]
            for ring in rings:
                points=[]
                for i,a in enumerate(ring):
                    b=ring[(i+1)%len(ring)];points.append(a)
                    ha=bottom_z(*a)-receiver(*a)
                    hb=bottom_z(*b)-receiver(*b)
                    if (ha>0)!=(hb>0) and abs(ha-hb)>1e-12:
                        t=ha/(ha-hb)
                        if 1e-10<t<1-1e-10:points.append((a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])))
                refined.append(points)
            rings=refined
        projected_rings=[];bottom_rings=[];above=False
        for coords in rings:
            projected=[];bottom=[]
            for x,y in coords:
                height=top_z(x,y)-receiver(x,y)
                above=above or height>1e-6
                distance=min(10000,max(0,height)/denominator)
                projected.append((x-distance*ux,y-distance*uy))
                lower_height=bottom_z(x,y)-receiver(x,y) if bottom_z else 0
                lower_distance=min(10000,max(0,lower_height)/denominator)
                bottom.append((x-lower_distance*ux,y-lower_distance*uy))
            projected_rings.append(projected);bottom_rings.append(bottom)
        if not above:continue
        if len(rings)==1 and _is_convex(poly):
            # A convex solid cut by the receiver's plane stays convex, so its shadow is the hull of its projected
            # corners: same outline as the union below, without merging one quad per side (round tree crowns).
            pieces.append(MultiPoint(projected_rings[0]+bottom_rings[0]).convex_hull);continue
        lower=Polygon(bottom_rings[0],bottom_rings[1:])
        if not lower.is_valid:lower=lower.buffer(0)
        pieces.append(lower)
        shifted=Polygon(projected_rings[0],projected_rings[1:])
        if not shifted.is_valid:shifted=shifted.buffer(0)
        pieces.append(shifted)
        for coords,projected in zip(bottom_rings,projected_rings):
            for i,a in enumerate(coords):
                j=(i+1)%len(coords)
                side=Polygon([a,coords[j],projected[j],projected[i]])
                if not side.is_valid:side=side.buffer(0)
                pieces.append(side)
    if not pieces:return None
    return pieces[0] if len(pieces)==1 and pieces[0].is_valid else unary_union(pieces)

TOP_PREFIX='top-'


def _supports(planes):
    return next((s.support_planes for s in planes if s.support_planes is not None),planes)


def obstacle_source_surface(o,config,all_surfaces=None):
    base=obstacle_polygon(o)
    # An obstacle stands on the roof below it, never on the installable top derived from itself.
    return next((s for s in _supports(all_surfaces or surfaces(config)) if not s.id.startswith(TOP_PREFIX) and s.polygon.covers(base.centroid)),
        Surface('base','Mái cơ sở (ngoại suy)',roof_polygon(config),config.roof_elevation_m,config.roof_tilt_deg,config.roof_azimuth_deg))


def obstacle_base_z(o,x,y,source,config):
    return o.base_elevation_m if o.base_elevation_m is not None else (0 if o.scope=='neighbor' else surface_z(source,x,y,config))


def roof_under(o,config,planes):
    """Heights of the roof really under a roof object's footprint, or [] when it stands on nothing there.
    A plane peaks at a corner, so the corners of each overlap are enough."""
    footprint=obstacle_polygon(o)
    return [surface_z(s,x,y,config) for s in _supports(planes) if not s.id.startswith(TOP_PREFIX)
            for part in _parts(footprint.intersection(s.polygon)) for x,y in part.exterior.coords]


def obstacle_seat_z(o,config,planes):
    """Level a roof object stands at: the highest roof point under it, so its top stays flat and the roof
    never swallows it. None for objects with their own level or standing on the ground."""
    if o.scope!='roof' or o.base_elevation_m is not None:return None
    under=roof_under(o,config,planes)
    return max(under) if under else None


def obstacle_elevations(config,obstacles,planes=None):
    planes=_supports(planes or surfaces(config));roof=roof_polygon(config);records=[]
    for o in obstacles:
        footprint=obstacle_polygon(o);source=obstacle_source_surface(o,config,planes)
        bases=[obstacle_base_z(o,x,y,source,config) for x,y in footprint.exterior.coords]
        under=bases
        if o.scope=='roof' and o.base_elevation_m is None:
            under=roof_under(o,config,planes) or bases
        warnings=[]
        if o.scope=='roof' and o.base_elevation_m is None:
            if not roof.buffer(1e-7).covers(footprint):warnings.append('Mặt bằng vượt biên mái hoặc khoảng trống; cao độ mặc định có phần ngoại suy. Cần kiểm tra hoặc nhập cao độ chân riêng.')
            if sum(footprint.intersection(s.polygon).area>1e-6 for s in planes)>1:warnings.append('Vật thể bắc qua nhiều phần mái. Cao độ chân đang theo mặt mái chứa tâm vật thể; cần đo và xác nhận riêng.')
        if min(bases)<-1e-6:warnings.append('Cao độ chân có điểm thấp hơn mặt đất; kiểm tra cao độ và hướng dốc.')
        records.append({'id':o.id,'label':o.label,'base_source':'explicit' if o.base_elevation_m is not None else 'ground' if o.scope=='neighbor' else 'roof',
            'source_label':'Cao độ nhập riêng' if o.base_elevation_m is not None else 'Mặt đất' if o.scope=='neighbor' else source.label,
            'base_min_m':round(min(bases),3),'base_max_m':round(max(bases),3),'top_min_m':round(min(bases)+o.height_m,3),'top_max_m':round(max(bases)+o.height_m,3),'roof_min_m':round(min(under),3),'roof_max_m':round(max(under),3),'height_m':o.height_m,'warnings':warnings})
    return records


def shadow_polygon(o:RectObstacle,sun:SunPosition|None,config:ProjectConfig|None=None,target:Surface|None=None,all_surfaces=None,seat=None):
    cfg=config or ProjectConfig(roof_elevation_m=0)
    target=target or Surface('base','Mái',roof_polygon(cfg),cfg.roof_elevation_m,cfg.roof_tilt_deg,cfg.roof_azimuth_deg)
    base=obstacle_polygon(o)
    source=obstacle_source_surface(o,cfg,all_surfaces)
    if seat is None:seat=obstacle_seat_z(o,cfg,all_surfaces or surfaces(cfg))
    def top(x,y):
        # Same flat top as the 3D view and an installable top.
        return (seat if seat is not None else obstacle_base_z(o,x,y,source,cfg))+o.height_m
    clear=min(o.clear_height_m,max(0,o.height_m-.1))
    return _project_prism(base,top,target,sun,cfg,lambda x,y:obstacle_base_z(o,x,y,source,cfg)+clear)

def top_installable_obstacles(config:ProjectConfig,obstacles:list[RectObstacle]):
    roof=roof_polygon(config)
    return [o for o in obstacles if o.top_installable and o.scope=='roof' and o.height_m>0 and roof.covers(obstacle_polygon(o).centroid)]


def with_obstacle_tops(config:ProjectConfig,obstacles:list[RectObstacle])->ProjectConfig:
    """Add each flat, installable obstacle top as a horizontal roof face at its top elevation.
    The obstacle itself still blocks the roof below and casts its shadow."""
    tops=top_installable_obstacles(config,obstacles)
    if not tops:return config
    planes=surfaces(config);faces=list(config.roof_faces)
    for o in tops:
        footprint=obstacle_polygon(o);source=obstacle_source_surface(o,config,planes)
        seat=obstacle_seat_z(o,config,planes)
        top=(seat if seat is not None else max(obstacle_base_z(o,x,y,source,config) for x,y in footprint.exterior.coords))+o.height_m
        coords=list(footprint.exterior.coords)[:-1]
        faces.append(RoofFace(id=TOP_PREFIX+o.id,label=f'Nóc {o.label}',polygon=[{'x':x,'y':y} for x,y in coords],
                              elevation_m=min(300,top),tilt_deg=0,azimuth_deg=180,installable=True))
    return config.model_copy(update={'roof_faces':faces})


def _exposed_planes(original,config):
    planes=surfaces(config)
    if config is original:return planes
    # Only the uppermost surface can receive light or a panel at a given position.
    supports=surfaces(original)
    top_ids={face.id for face in config.roof_faces[len(original.roof_faces):]}
    tops=sorted((s for s in planes if s.id in top_ids),key=lambda s:-s.elevation)
    covered=Polygon();visible=[]
    for s in tops:
        exposed=s.polygon.difference(covered)
        if exposed.area>1e-8:visible.append(replace(s,polygon=exposed,support_planes=supports))
        covered=covered.union(s.polygon)
    # Preserve each face's original datum even when clipping shifts its centroid.
    lower=[replace(s,polygon=s.polygon.difference(covered)) for s in supports]
    return [s for s in lower if s.polygon.area>1e-8]+visible


# Fire Police guidance 3288/C07-P4 (Cục Cảnh sát PCCC & CNCH, 08/9/2020) for rooftop solar, replaced by 207/C07-P4 (09/8/2024):
# groups ≤ 40 × 40 m and 1,5 m gaps are confirmed in reporting on 207; 3 m from roof exits and 2,5 m from a parapet come from 3288.
FIRE_EXIT_M=3.0       # no panels within 3 m of roof exits (stair housings, fire ladders, hatches)
FIRE_BLOCK_M=40.0     # panel groups at most 40 × 40 m ...
FIRE_BREAK_M=1.5      # ... at least 1,5 m apart
FIRE_PARAPET_M=2.5    # 2,5 m from a railing around the roof perimeter
_EXIT_WORDS=('thang','cửa sập','lối lên','lối ra mái','hatch')


def is_roof_exit(o:RectObstacle)->bool:
    if o.scope!='roof':return False
    if o.roof_exit is not None:return o.roof_exit
    text=(o.label or '').lower()
    return o.kind in ('stair','hatch') or any(w in text for w in _EXIT_WORDS)


def fire_breaks(roof:Polygon)->list[Polygon]:
    """1,5 m strips splitting the roof into groups of at most 40 m along each drawing axis."""
    minx,miny,maxx,maxy=roof.bounds;strips=[]
    for lo,hi,vertical in ((minx,maxx,True),(miny,maxy,False)):
        span=hi-lo
        if span<=FIRE_BLOCK_M:continue
        n=math.ceil((span+FIRE_BREAK_M)/(FIRE_BLOCK_M+FIRE_BREAK_M));block=(span-(n-1)*FIRE_BREAK_M)/n
        for i in range(1,n):
            a=lo+i*block+(i-1)*FIRE_BREAK_M
            strips.append(box(a,miny-1,a+FIRE_BREAK_M,maxy+1) if vertical else box(minx-1,a,maxx+1,a+FIRE_BREAK_M))
    return strips


def fire_keepout(config:ProjectConfig,obstacles:list[RectObstacle],roof:Polygon|None=None):
    """Area the fire rules keep free of panels, or None when there is none."""
    roof=roof if roof is not None else roof_polygon(config)
    parts=[obstacle_polygon(o).buffer(FIRE_EXIT_M) for o in obstacles if is_roof_exit(o)]
    if config.parapet:parts.append(roof.difference(roof.buffer(-FIRE_PARAPET_M,join_style=2)))
    parts+=fire_breaks(roof)
    return unary_union(parts) if parts else None


def installable_regions(planes,margin):
    """Usable part of each installable face. Grouped faces (one continuous surface split into strips)
    are set back only from the group's outer edge, never along their shared seams."""
    groups={}
    for s in planes:
        if s.installable and s.group:groups.setdefault(s.group,[]).append(s.polygon)
    shrunk={g:unary_union(parts).buffer(-margin,join_style=2) for g,parts in groups.items()}
    return [(s,s.polygon.intersection(shrunk[s.group]) if s.group else s.polygon.buffer(-margin,join_style=2)) for s in planes if s.installable]


def build_context(config:ProjectConfig,obstacles:list[RectObstacle],sun:SunPosition|None)->GeometryContext:
    original=config
    config=with_obstacle_tops(config,obstacles)
    roof=roof_polygon(config);planes=_exposed_planes(original,config)
    if config.mounting!='flush':
        for s in planes:
            if s.installable and s.tilt<=SLOPED_TILT:
                s.mount=config.mounting
                # Trackers rotate about a N-S axis; an east-facing virtual plane gives that row direction.
                s.mount_tilt,s.mount_azimuth=(config.rack_tilt_deg,config.rack_azimuth_deg) if config.mounting=='tilted_rack' else (0.0,90.0)
    usable_parts=[region for _,region in installable_regions(planes,config.setback_m)]
    usable=unary_union(usable_parts) if usable_parts else Polygon()
    if config.fire_code:
        keep=fire_keepout(config,obstacles,roof)
        if keep is not None:usable=usable.difference(keep)
    tops={s.id for s in planes if s.support_planes is not None}
    def blocked(o):
        shape=obstacle_polygon(o).buffer(config.obstacle_clearance_m,join_style=2)
        # Installable top: only the clearance ring and the top's own edge setback stay blocked.
        return shape.difference(obstacle_polygon(o).buffer(-config.setback_m,join_style=2)) if o.top_installable and TOP_PREFIX+o.id in tops else shape
    obstacle_shapes=[blocked(o) for o in obstacles]
    records=[]
    for o in obstacles:
        shapes=[];seat=obstacle_seat_z(o,config,planes)
        for target in planes:
            shadow=shadow_polygon(o,sun,config,target,planes,seat)
            if shadow is not None:shapes.append(shadow.intersection(target.polygon))
        records.append({'id':o.id,'label':o.label,'shape':unary_union(shapes) if shapes else None})
    for source in planes:
        shapes=[]
        for target in planes:
            if target.id==source.id:continue
            shadow=_project_prism(source.polygon,lambda x,y:surface_z(source,x,y,config),target,sun,config)
            if shadow is not None:shapes.append(shadow.intersection(target.polygon))
        records.append({'id':'face-'+source.id,'label':source.label,'shape':unary_union(shapes) if shapes else None})
    obstacle_union=unary_union(obstacle_shapes) if obstacle_shapes else None
    shadow_shapes=[r['shape'] for r in records if r['shape'] is not None and not r['shape'].is_empty]
    shadow_union=unary_union(shadow_shapes) if shadow_shapes else None
    pieces=[g for g in [obstacle_union,shadow_union] if g is not None and not g.is_empty]
    return GeometryContext(roof,usable,obstacle_union,shadow_union,unary_union(pieces) if pieces else None,planes,records)

SLOPED_TILT=1.0


def contour_angle(surface,config):
    """Drawing direction (degrees, CCW from +x, mod 180) along which panel rows stay level: the face
    contour, or for racks/trackers on a flat face the row direction of the mounting."""
    azimuth=surface.mount_azimuth if getattr(surface,'mount',None) else surface.azimuth
    return (-(azimuth-config.north_rotation_deg))%180


def own_grid(surface):
    """Faces whose panels follow their own row direction instead of the roof-wide grid."""
    return surface.tilt>SLOPED_TILT or getattr(surface,'mount',None) is not None


def footprint_dims(width,height,angle,surface,config):
    """Plan footprint of a physical width x height panel, its local x axis at angle.
    On a sloped face or a tilted rack the side running down the fall line shrinks by cos(tilt);
    trackers keep the full footprint (flat at noon). Such panels are laid only along or across the
    row direction; any other angle returns None."""
    if surface is None or not own_grid(surface):return width,height
    mount=getattr(surface,'mount',None)
    tilt=surface.mount_tilt if mount=='tilted_rack' else 0.0 if mount=='tracker' else surface.tilt
    c=math.cos(math.radians(tilt))
    d=abs((angle-contour_angle(surface,config)+90)%180-90)
    if d<.01:return width,height*c
    if abs(d-90)<.01:return width*c,height
    return None


def rack_row_pitch(slope_len,config):
    """Row pitch (plan, along the rack azimuth) so the row in front casts no shadow on the next row
    on the winter solstice between 9:00 and 15:00, the usual design window for fixed racks."""
    return _rack_pitch(round(slope_len,6),config.latitude,config.longitude,config.rack_tilt_deg,config.rack_azimuth_deg)


@lru_cache(maxsize=512)
def _rack_pitch(slope_len,latitude,longitude,tilt,azimuth):
    from datetime import date
    from app.schemas import SunRequest
    from app.services.energy import site_timezone_name
    from app.services.solar import sun_position
    beta=math.radians(tilt);height=slope_len*math.sin(beta)
    day=date(2026,12,21) if latitude>=0 else date(2026,6,21)
    tz=site_timezone_name(longitude)
    shadow=0.0
    for step in range(13):
        sun=sun_position(SunRequest(latitude=latitude,longitude=longitude,date=day,hour_local=9+step*.5,timezone=tz))
        if sun.altitude_deg<=1:continue
        facing=math.cos(math.radians(sun.azimuth_deg-azimuth))
        if facing>0:shadow=max(shadow,height*facing/math.tan(math.radians(sun.altitude_deg)))
    return slope_len*math.cos(beta)+shadow


def row_spacing(width,height,angle,surface,config):
    """(sx, sy) grid steps for a panel at angle: gap between panels along a row, and the row pitch
    across rows (rack shading pitch, tracker 1/GCR spacing, or plain gap otherwise)."""
    dims=footprint_dims(width,height,angle,surface,config)
    if dims is None:return None
    pw,ph=dims;gap=config.panel_gap_m
    mount=getattr(surface,'mount',None) if surface is not None else None
    if mount is None:return pw+gap,ph+gap
    across_rows_y=abs((angle-contour_angle(surface,config)+90)%180-90)<.01   # local y runs across rows
    slope_len=height if across_rows_y else width
    pitch=rack_row_pitch(slope_len,config) if mount=='tilted_rack' else slope_len/config.tracker_gcr
    pitch=max(pitch,(ph if across_rows_y else pw)+gap)
    return (pw+gap,pitch) if across_rows_y else (pitch,ph+gap)


def panel_shape(x,y,width,height,rotation_deg=0):
    shape=box(x,y,x+width,y+height)
    return rotate(shape,rotation_deg,origin=(x+width/2,y+height/2)) if rotation_deg else shape

def panel_shapes(xs,ys,width,height,rotation_deg=0):
    """Array form of panel_shape for a whole grid. Coordinates are bit-identical to panel_shape:
    the same box corners and the same arithmetic as shapely.affinity.rotate about each centre."""
    import numpy as np
    import shapely
    xs,ys=np.asarray(xs,dtype=float),np.asarray(ys,dtype=float)
    minx,miny,maxx,maxy=xs,ys,xs+width,ys+height
    if not rotation_deg:return shapely.box(minx,miny,maxx,maxy)
    angle=rotation_deg*math.pi/180.0;cosp,sinp=math.cos(angle),math.sin(angle)
    if abs(cosp)<2.5e-16:cosp=0.0
    if abs(sinp)<2.5e-16:sinp=0.0
    x0,y0=xs+width/2,ys+height/2
    xoff,yoff=x0-x0*cosp+y0*sinp,y0-x0*sinp-y0*cosp
    cx=np.stack([maxx,maxx,minx,minx,maxx],1);cy=np.stack([miny,maxy,maxy,miny,miny],1)
    xp=cosp*cx+-sinp*cy+xoff[:,None];yp=sinp*cx+cosp*cy+yoff[:,None]
    return shapely.polygons(np.stack([xp,yp],2))


def overlap_ratio(shape,other):
    if other is None or other.is_empty or shape.area<=0:return 0.0
    if not other.intersects(shape):return 0
    return max(0,min(1,shape.intersection(other).area/shape.area))


def overlap_ratios(shapes,other):
    """overlap_ratio for an array of shapes against one (prepared) geometry, same results."""
    import numpy as np
    import shapely
    out=np.zeros(len(shapes))
    if other is None or other.is_empty or not len(shapes):return out
    area=shapely.area(shapes);hit=(area>0)&shapely.intersects(other,shapes)
    if hit.any():out[hit]=np.clip(shapely.area(shapely.intersection(shapes[hit],other))/area[hit],0,1)
    return out
