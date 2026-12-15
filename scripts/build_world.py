#!/usr/bin/env python3
"""Generate a Java 1.21.1 flat world from a local OSM XML extract."""
import csv, io, math, os, re, struct, sys, time, xml.etree.ElementTree as ET, zlib, zipfile
from collections import defaultdict
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageChops
import nbtlib as n

SOURCE = Path(sys.argv[1] if len(sys.argv)>1 else 'google_drive/map.osm')
OUT = Path('output/Novokuznetsk-Expanded')
OUT.mkdir(parents=True, exist_ok=True)
(OUT/'region').mkdir(exist_ok=True)
# Screenshot landmarks: theatre and Dom Byta; north is up. This registration
# is approximate; distances themselves use local metre coordinates (1 block/m).
LAT0, LON0 = 53.7572965, 87.1201887
M_LAT, M_LON = 111320.0, 111320.0*math.cos(math.radians(LAT0))
S = 3.0
W,H = 4096,4096
# Expand west and north while keeping the existing area intact.
OFFSET_X, OFFSET_Z = 1536, 832
WALL_HEIGHT = 110
# A clean rectangular boundary replaces the previous irregular outline.
# Coordinates are in the original metre projection, before the offset.
polygon=[(x+OFFSET_X,z+OFFSET_Z) for x,z in [(-1400,-450),(2500,-450),(2500,2850),(-1400,2850)]]
def point(lat,lon): return (round(OFFSET_X+116*S+(lon-LON0)*M_LON),round(OFFSET_Z+270*S+(LAT0-lat)*M_LAT))
mask=Image.new('1',(W,H)); ImageDraw.Draw(mask).polygon(polygon,fill=1)
roads=Image.new('L',(W,H)); markings=Image.new('L',(W,H)); buildings=Image.new('I',(W,H)); floor_counts=Image.new('I',(W,H)); floor_spacing=Image.new('L',(W,H)); building_walls=Image.new('1',(W,H)); wall=Image.new('1',(W,H)); trim=Image.new('1',(W,H))
dr,dm,db,df,ds,dfw,dw,dt=map(ImageDraw.Draw,(roads,markings,buildings,floor_counts,floor_spacing,building_walls,wall,trim))
dt.line(polygon+[polygon[0]], fill=1, width=7, joint='curve')
dw.line(polygon+[polygon[0]], fill=1, width=3, joint='curve')
print('Parsing OSM...',flush=True)
root=ET.parse(SOURCE).getroot()
nodes={e.get('id'):point(float(e.get('lat')),float(e.get('lon'))) for e in root.findall('node')}
# Plaza polygon and a deliberately schematic monument at the mapped location.
plaza=Image.new('1',(W,H)); monument=Image.new('1',(W,H))
plaza_way=root.find("way[@id='1548912238']")
if plaza_way is None: raise ValueError('Mayakovsky Square missing from OSM extract')
plaza_points=[nodes[x.get('ref')] for x in plaza_way.findall('nd') if x.get('ref') in nodes]
if len(plaza_points)<4: raise ValueError('Incomplete Mayakovsky Square geometry')
ImageDraw.Draw(plaza).polygon(plaza_points,fill=1)
if '1298134559' in nodes:
    mx,mz=nodes['1298134559'];ImageDraw.Draw(monument).rectangle((mx-1,mz-1,mx+1,mz+1),fill=1)
ways=[]
for e in root.findall('way'):
    tags={t.get('k'):t.get('v') for t in e.findall('tag')}
    if 'highway' not in tags and 'building' not in tags: continue
    ids=[nd.get('ref') for nd in e.findall('nd')]
    if not all(i in nodes for i in ids): continue
    pts=[nodes[i] for i in ids]
    if not pts or max(p[0] for p in pts)<0 or min(p[0] for p in pts)>=W or max(p[1] for p in pts)<0 or min(p[1] for p in pts)>=H: continue
    ways.append((pts,tags,ids[0]==ids[-1],e.get('id')))
# Пионерский 42А — уточнение форм по 3D-панорамам (сводка пользователя, 2026-12-14):
# ротонда на западном торце корпуса 74863537 и переходы между корпусами (3 эт.).
_tower_c=(53.7592075,87.132451); _tower_r=11.0
_arc=[point(_tower_c[0]+(_tower_r/M_LAT)*math.sin(math.radians(90+180*k/12)),
           _tower_c[1]+(_tower_r/M_LON)*math.cos(math.radians(90+180*k/12))) for k in range(13)]
_u=[point(a,b) for a,b in [(53.759119,87.133171),(53.759285,87.133175),(53.759287,87.132990),
    (53.759234,87.132989),(53.759236,87.132635),(53.759289,87.132636),(53.759291,87.132454)]]
for _i,(_pts,_t,_closed,_oid) in enumerate(ways):
    if _oid=='74863537':
        ways[_i]=(_arc+_u,_t,True,_oid)
ways.append(([point(a,b) for a,b in [(53.759234,87.132815),(53.759234,87.132985),(53.759332,87.132985),
    (53.759332,87.132815),(53.759234,87.132815)]],{'building':'yes'},True,'c42a-linkA'))
ways.append(([point(a,b) for a,b in [(53.759068,87.132985),(53.759068,87.133115),(53.759125,87.133115),
    (53.759125,87.132985),(53.759068,87.132985)]],{'building':'yes'},True,'c42a-linkB'))
# ===== Сити Молл (Кирова, 55; way 257602883): детальная сборка =====
# Пятиуровневое здание (цоколь + 4 этажа) по данным nk-citymall.ru, tcshops.ru,
# планам эвакуации и фото: атриумы со звенящими фонарями, купол на крыше.
from PIL import ImageFilter
MALL_ID='257602883'
_mall_poly=[p for p,t,c,o in ways if o==MALL_ID][0]
def _raster(poly,mode):
    img=Image.new('L',(W,H)); d=ImageDraw.Draw(img)
    if mode=='fill': d.polygon(poly,fill=1)
    else: d.polygon(poly,outline=1)
    return np.asarray(img,dtype=bool)
mall_fp=_raster(_mall_poly,'fill')
mall_perim=_raster(_mall_poly,'line')&mall_fp
# перегородки по планам 2ГИС (5 этажей): data/mall_walls_0..4.png
# (привязка планов и извлечение стен — scripts/mall_walls_from_plans.py)
_mfy,_mfx=np.where(mall_fp)
_mx0,_mx1=int(_mfx.min()),int(_mfx.max())+1
_mz0,_mz1=int(_mfy.min()),int(_mfy.max())+1
wall_plans=[]
for _k in range(5):
    _wm=np.asarray(Image.open(f'data/mall_walls_{_k}.png').convert('L'))>127
    _wf=np.zeros((H,W),bool)
    _wf[_mz0:_mz1,_mx0:_mx1]=_wm
    wall_plans.append(_wf&mall_fp)
def _rot_ellipse(cx,cz,rx,ry,deg):
    th=math.radians(deg); pts=[]
    for k in range(24):
        t=2*math.pi*k/24; dx,dy=rx*math.cos(t),ry*math.sin(t)
        pts.append((cx+dx*math.cos(th)-dy*math.sin(th),cz+dx*math.sin(th)+dy*math.cos(th)))
    return pts
_ax=math.degrees(math.atan2(124,63))   # главная ось комплекса (x — восток, z — юг)
_p0=_mall_poly[0]; _p14=_mall_poly[14]
def _along(t):
    return (_p0[0]+(_p14[0]-_p0[0])*t,_p0[1]+(_p14[1]-_p0[1])*t)
A1=(*_along(0.80),13,13,_ax)   # южный овальный атриум (над ним купол)
A2=(*_along(0.52),26,10,_ax)   # центральная галерея
A3=(*_along(0.20),15,9,_ax)    # северная галерея (у кинотеатра)
_v=Image.new('L',(W,H)); _dv=ImageDraw.Draw(_v)
for _cx,_cz,_rx,_ry,_d in (A1,A2,A3):
    _dv.polygon(_rot_ellipse(_cx,_cz,_rx,_ry,_d),fill=1)
void=np.asarray(_v,dtype=bool)
fp_er=np.asarray(Image.fromarray((mall_fp*255).astype(np.uint8)).filter(ImageFilter.MinFilter(17)),dtype=bool)
void&=fp_er
void_d3=np.asarray(Image.fromarray((void*255).astype(np.uint8)).filter(ImageFilter.MaxFilter(7)),dtype=bool)
void_d9=np.asarray(Image.fromarray((void*255).astype(np.uint8)).filter(ImageFilter.MaxFilter(19)),dtype=bool)
ring=void_d3&~void                      # перила по краю атриумов
gallery=void_d9&~void_d3&mall_fp        # галереи вокруг атриумов
# перегородки магазинов: трассировка планов 2ГИС (wall_plans, см. выше)
# ядра: лестницы/лифты
_perp=(math.cos(math.radians(_ax+90)),math.sin(math.radians(_ax+90)))
def _rect_mask(cx,cz,w,h,deg):
    img=Image.new('L',(W,H)); d=ImageDraw.Draw(img)
    th=math.radians(deg); pts=[]
    for sx,sy in ((-w,-h),(w,-h),(w,h),(-w,h)):
        pts.append((cx+sx*math.cos(th)-sy*math.sin(th),cz+sx*math.sin(th)+sy*math.cos(th)))
    d.polygon(pts,fill=1); return np.asarray(img,dtype=bool)
core=np.zeros((H,W),bool)
for _t,_off in ((0.30,24),(0.62,-22),(0.88,20)):
    _cx,_cz=_along(_t); _cx+=_perp[0]*_off; _cz+=_perp[1]*_off
    core|=_rect_mask(_cx,_cz,3,3,_ax)
core&=fp_er
# каток на 4 этаже (юго-восточное крыло)
ice=_rect_mask(*_along(0.88),14,8,_ax)&fp_er
# кинотеатр «Планета Кино Сити»: 7 залов (тёмные объёмы) вдоль северо-востока
cine=np.zeros((H,W),bool)
for _t in (0.12,0.215,0.31,0.405,0.50,0.595,0.69):
    _cx,_cz=_along(_t); _cx+=_perp[0]*(-27); _cz+=_perp[1]*(-27)
    cine|=_rect_mask(_cx,_cz,7,5,_ax)
cine&=fp_er
# фудкорт у северного атриума: стойки
food=np.zeros((H,W),bool)
for _i in range(6):
    _cx,_cz=_along(0.30); _cx+=_perp[0]*(-16-_i*4); _cz+=_perp[1]*(-16-_i*4)
    food|=_rect_mask(_cx,_cz,1,1,_ax)
food&=fp_er
# входы: разрывы фасада на уровне 1 этажа
entr=np.zeros((H,W),bool)
_de=ImageDraw.Draw(Image.fromarray(entr.astype(np.uint8)*255))
for _t in (0.25,0.50,0.75):
    _cx,_cz=_along(_t)
    _de.line([_cx-_perp[0]*60,_cz-_perp[1]*60,_cx+_perp[0]*60,_cz+_perp[1]*60],fill=1,width=2)
entr&=mall_perim
# въезд-пандус в подземную парковку (юго-восток)
ramp_h=np.full((H,W),-1,np.int8)
_rx,_rz=_along(0.93); _rx+=_perp[0]*30; _rz+=_perp[1]*30
for _k in range(14):
    _x=int(_rx-_perp[0]*_k); _z=int(_rz-_perp[1]*_k)
    for _dx in range(-1,2):
        for _dz in range(-1,2):
            ramp_h[_z+_dz,_x+_dx]=max(0,3-(_k//5))
ramp_h[~(ramp_h>=0)]= -1
ramp_m=ramp_h>=0
# эскалаторы: пары ступеней через атриум (1→2, 2→3, 3→4)
esc={}
def _escalator(x0,z0,dx,dz,base_y):
    for k in range(13):
        y=base_y+min(3,k//4)
        for lane in (0,1):
            x=int(x0+dx*k)
            z=int(z0+dz*k)
            esc[(x+lane*int(-dz),z+lane*int(dx))]=(y,6)
for _by in (5,9,13):
    _cx,_cz=_along(0.52)
    _escalator(_cx+_perp[0]*11,_cz+_perp[1]*11,math.cos(math.radians(_ax)),math.sin(math.radians(_ax)),_by)
    _escalator(_cx-_perp[0]*11,_cz-_perp[1]*11,-math.cos(math.radians(_ax)),-math.sin(math.radians(_ax)),_by)
    _cx2,_cz2=_along(0.80)
    _escalator(_cx2+_perp[0]*11,_cz2+_perp[1]*11,math.cos(math.radians(_ax)),math.sin(math.radians(_ax)),_by)
# купол над южным овалом + фонари над галереями (высота над крышей y=20)
mextra=np.zeros((H,W),dtype=np.uint8)
_yy,_xx=np.indices((H,W))
_dome_cx,_dome_cz,_dr=A1[0],A1[1],13.0
_dd=np.hypot(_xx-_dome_cx,_yy-_dome_cz)
_dome=np.where(_dd<_dr,np.ceil(np.sqrt(np.maximum(0,_dr**2-_dd**2))).astype(np.uint8),0)
mextra=np.maximum(mextra,_dome)
for _a in (A2,A3):
    _cx,_cz,_rx,_ry,_d=_a
    _th=math.radians(_d)
    _ux,_uz=math.cos(_th),math.sin(_th)
    _proj=(_xx-_cx)*_ux+(_yy-_cz)*_uz
    _perpd=np.hypot((_xx-_cx)-_proj*_ux,(_yy-_cz)-_proj*_uz)
    _gable=np.where((_proj/_rx)**2+(_perpd/_ry)**2<1.0,np.maximum(0,4-(_perpd//3)).astype(np.uint8),0)
    mextra=np.maximum(mextra,_gable)
mall_top_extra=mextra
print('Сити Молл: контур',int(mall_fp.sum()),'м2; атриумы',int(void.sum()),'м2; перегородки 1 эт.',int(wall_plans[1].sum()),'блоков; купол до +',int(mextra.max()),'блоков',flush=True)
road_count=building_count=0
roadtypes={'motorway':20,'trunk':18,'primary':16,'secondary':14,'tertiary':12,'unclassified':8,'residential':8,'living_street':7,'service':5,'road':8}
for pts,t,closed,osm_id in ways:
    typ=t.get('highway')
    if typ not in roadtypes or len(pts)<2 or t.get('area')=='yes': continue
    try: width=max(3,min(30,round(float(t.get('width','').split()[0].replace(',','.')))))
    except (ValueError,IndexError):
        try: width=max(roadtypes[typ],min(30,int(t.get('lanes','0'))*3+1))
        except ValueError: width=roadtypes[typ]
    dr.line(pts,fill=1,width=width,joint='curve'); road_count+=1
    if width<7: continue
    # 4 metres painted, 5 metres gap, per OSM road segment; not a claim
    # that these are surveyed real-world road markings.
    offset=0.0
    for a,b in zip(pts,pts[1:]):
        dx,dz=b[0]-a[0],b[1]-a[1]; length=math.hypot(dx,dz)
        if length==0: continue
        s=0.0
        while s<length:
            phase=(offset+s)%9; step=min(length-s, (4-phase if phase<4 else 9-phase))
            if phase<4 and step>0:
                p1=(round(a[0]+dx*s/length),round(a[1]+dz*s/length)); p2=(round(a[0]+dx*(s+step)/length),round(a[1]+dz*(s+step)/length)); dm.line([p1,p2],fill=1,width=1)
            s+=max(step,0.00001)
        offset+=length
# Buildings without documented heights use clearly labelled optional estimates.
# Floor counts are estimates, not measured heights: 3 metres per floor.
def building_height(t):
    raw=t.get('height','').strip().replace(',', '.')
    m=re.fullmatch(r'(\d+(?:\.\d+)?)\s*(?:m|м)?',raw)
    if m and 0<float(m.group(1))<=300:
        return max(1,round(float(m.group(1)))), 'height'
    raw=t.get('building:levels','').strip().replace(',', '.')
    m=re.fullmatch(r'(\d+(?:\.\d+)?)',raw)
    if m and 0<float(m.group(1))<=100:
        return max(1,round(float(m.group(1))*3)), 'levels'
    return 10, 'unknown'
inside=np.asarray(mask,dtype=bool); r=np.asarray(roads,dtype=bool)&inside; mark=np.asarray(markings,dtype=bool)&r
plaza_mask=np.asarray(plaza,dtype=bool)&inside&~r; monument_mask=np.asarray(monument,dtype=bool)&plaza_mask
counts={'height':0,'levels':0,'directory':0,'estimated':0,'unknown':0}
with open('data/floors_openaddress.csv',encoding='utf-8',newline='') as f:
    directory={row['osm_way_id']:row for row in csv.DictReader(f)}
estimates={}
estimate_path=Path('data/estimated_unknown.csv')
if estimate_path.exists():
    with estimate_path.open(encoding='utf-8-sig',newline='') as f:
        estimates={row['osm_way_id']:row for row in csv.DictReader(f)}
# Palette IDs for recognizable, schematic landmarks. These are artistic
# approximations, not a surveyed reconstruction of individual facades.
landmarks={'61475814':9, '79880090':10, '257602883':11,
           '1550992804':12, '34561727':10, '91553419':13,
           '72695311':14, '61453151':10, '33282497':10,
           '61453154':10, '61453148':10}
styles=Image.new('L',(W,H)); dstyle=ImageDraw.Draw(styles)
canopy=Image.new('L',(W,H)); dcanopy=ImageDraw.Draw(canopy)
# Высоты по данным пользователя (2026-12-14): гаражи 3 м, служебные/киоски/бытовки/навесы 4 м,
# подсобные 5–6 м (взято 6 — правило «наибольшее»), крупные 6 м; группа 8 — органично.
# Блоки = метры * 4/3 (4 блока на этаж в 3 м). Навесы — открытая форма (крыша на столбах).
CANOPY_IDS={'35709892','1583935233'}
HOH={
'114666344':4,'1375650816':4,'73159467':4,'439111785':4,'439267716':4,'439901954':4,'1538967269':4,'1375684101':4,
'72695270':4,'90092061':4,'1584516970':4,'78606108':4,'438271876':4,'90092034':4,'439111789':4,'1587049638':4,
'439111784':5,'439111788':5,'439111787':5,'439111781':5,'439111783':5,
'1540988996':5,'1540988998':5,'1540988997':5,'226358992':5,'226358993':5,
'35709892':5,'1583935233':5,
'547824446':5,'1384425727':5,'1384425728':5,'1384425729':5,'1384425730':5,'1559146942':5,'1384406169':5,'82188946':5,
'82188956':5,'709529900':5,'82188929':5,'709529901':5,'439111777':5,'1572382451':5,'1569091273':5,'1578787323':5,
'1583935225':5,'82189010':5,'89533999':5,'89534006':5,'1545095455':5,'1545095454':5,'732975054':5,'82189050':5,
'82189008':8,'89534082':8,'672257917':8,'672257918':8,'89551968':8,'82189041':8,'82188958':8,'82188955':8,
'801338281':8,'90092028':8,'1384425715':8,'89796027':8,'89534080':8,'1533602584':8,'801338280':8,'82188950':8,
'82188936':8,
'89534079':8,'88010644':8,'34561709':8,'34561710':8,'1384406172':8,'1564688116':8,'88010641':8,'1384425713':8,
'88010670':8,'88010646':8,'1557916556':8,'74863550':8,'439267717':8,'89534081':8,'1575818862':8,'87397694':8,
'1384406173':8,'88010649':8,'89534077':8,
'61453147':8,'61453152':16,'61453149':12,'61453153':12,'88010717':8,'82189002':12,'61453146':8,'88010667':8,
'61453158':8,'61475852':20,'216972150':12,'216972148':8,'439111782':6,'107984253':8,'107984248':6,'61475838':5,
'61475843':5,'61475839':5,'89534225':4,'1540058330':5,'61453145':5,'73012090':6,
}
footprints=[]; report=[]
for pts,t,closed,osm_id in ways:
    if 'building' not in t or t['building'] in ('no','roof') or not closed or len(pts)<4: continue
    # Count only footprints with pixels inside the boundary and off the roads.
    x0=max(0,min(p[0] for p in pts)); x1=min(W-1,max(p[0] for p in pts))
    z0=max(0,min(p[1] for p in pts)); z1=min(H-1,max(p[1] for p in pts))
    if x0>x1 or z0>z1: continue
    small=Image.new('1',(x1-x0+1,z1-z0+1)); ImageDraw.Draw(small).polygon([(x-x0,z-z0) for x,z in pts],fill=1)
    if not np.any(np.asarray(small,dtype=bool)&inside[z0:z1+1,x0:x1+1]): continue
    height,source=building_height(t)
    ref=directory.get(osm_id); source_url=''
    if source=='unknown' and ref and ref['street']==t.get('addr:street','') and ref['house_number'].upper()==t.get('addr:housenumber','').upper():
        height=int(ref['floors'])*3; source='directory'; source_url=ref['source_url']
        # A sourced metric height takes precedence over a floor-based estimate.
        raw_ref_height=ref.get('height_m','').strip()
        if raw_ref_height:
            measured=float(raw_ref_height)
            if not 0<measured<=300: raise ValueError(f'Invalid external height for {osm_id}')
            height=round(measured)
    estimate=estimates.get(osm_id)
    if source=='unknown' and estimate and estimate['street']==t.get('addr:street','') and estimate['house_number'].upper()==t.get('addr:housenumber','').upper():
        source='estimated'; height=int(estimate['estimated_height_blocks']); source_url='data/estimated_unknown.csv'
    # Floor count is independent of measured height: never infer it by dividing
    # an OSM height by three. Only whole, explicit above-ground counts are used.
    floor_count=0
    raw_levels=t.get('building:levels','').strip()
    if re.fullmatch(r'\d+(?:\.0+)?',raw_levels) and 0<float(raw_levels)<=100:
        floor_count=int(float(raw_levels))
    elif ref and ref['street']==t.get('addr:street','') and ref['house_number'].upper()==t.get('addr:housenumber','').upper():
        floor_count=int(ref['floors'])
    if source=='estimated':
        floor_count=int(estimate['estimated_floors'])
    if osm_id=='1550992804':
        floor_count=2; height=6; source='directory'; source_url='https://ngs42.ru/text/food/2022/12/28/71931896/'
    if osm_id=='91553419' and source=='estimated':
        # Pool halls do not fit a neighbouring-apartment floor estimate.
        floor_count=0; height=10; source='unknown'; source_url=''
    if osm_id in ('c42a-linkA','c42a-linkB'):
        floor_count=3; height=12; source='directory'; source_url='панорамы пользователя (2026-12-14)'
    if osm_id==MALL_ID:
        floor_count=5; height=20; source='directory'; source_url='https://www.nk-citymall.ru/about/'
    if osm_id in HOH:
        height=HOH[osm_id]; floor_count=0; source='directory'; source_url='данные пользователя (2026-12-14)'
    # Three clear blocks between floor/ceiling slabs, i.e. four per storey.
    # Raising a measured height is a modelling adjustment, not a measurement.
    spacing=4
    if floor_count: height=max(height,spacing*floor_count)
    counts[source]+=1; building_count+=1; footprints.append((height,pts,floor_count,spacing,landmarks.get(osm_id,0),osm_id in CANOPY_IDS))
    report.append([osm_id,t.get('name',''),t.get('addr:street',''),t.get('addr:housenumber',''),t.get('height',''),t.get('building:levels',''),height,source,source_url,floor_count or ''])
# Draw tall footprints last so a smaller overlapping OSM feature cannot hide them.
for height,pts,floor_count,spacing,style,is_canopy in sorted(footprints,key=lambda v:v[0]):
    db.polygon(pts,fill=height)
    df.polygon(pts,fill=floor_count)
    ds.polygon(pts,fill=spacing)
    # Replace the previous outline inside this polygon when footprints overlap.
    dfw.polygon(pts,fill=0,outline=1)
    dstyle.polygon(pts,fill=style)
    if is_canopy: dcanopy.polygon(pts,fill=1)
b=np.asarray(buildings,dtype=np.uint16).copy(); b[~inside]=0
# Buildings win where approximate road widths overlap their footprints. Without
# this, clipping by the road mask can remove an entire side of a house.
r=r & (b==0); mark=mark & r
plaza_mask=plaza_mask & (b==0); monument_mask=monument_mask & plaza_mask
floors=np.asarray(floor_counts,dtype=np.uint16).copy(); floors[b==0]=0
spacings=np.asarray(floor_spacing,dtype=np.uint8)
# Preserve visible contours and close exterior/height-step boundaries even
# after overlapping polygons or clipping at the world boundary.
bw=np.asarray(building_walls,dtype=bool).copy() & (b>0)
padded=np.pad(b,1)
for dz,dx in ((0,1),(0,-1),(1,0),(-1,0)):
    neighbour=padded[1+dz:1+dz+H,1+dx:1+dx+W]
    bw |= (b>0) & (b>neighbour)
# Structural invariant: every exposed footprint pixel must be a wall.
assert not np.any((b>0) & ~bw & ((b>padded[1:H+1,:W]) | (b>padded[1:H+1,2:W+2]) | (b>padded[:H,1:W+1]) | (b>padded[2:H+2,1:W+1])))
# Сквозная проверка стен: периметр каждого дома должен быть сплошной стеной.
# Исключения: навесы (столбы по заказу) и участки, утопленные в соседний объём
# (переходы корпусов 42А, наложения контуров OSM) — там проход/общий объём.
cnt=np.zeros((H,W),dtype=np.uint16)
chk=Image.new('L',(W,H)); dchk=ImageDraw.Draw(chk)
for _h,_pts,_f,_s,_st,_c in footprints:
    _x0=max(0,min(p[0] for p in _pts)-2); _x1=min(W,max(p[0] for p in _pts)+3)
    _y0=max(0,min(p[1] for p in _pts)-2); _y1=min(H,max(p[1] for p in _pts)+3)
    dchk.rectangle([_x0,_y0,_x1,_y1],fill=0); dchk.polygon(_pts,fill=1)
    cnt[_y0:_y1,_x0:_x1]+=np.asarray(chk,dtype=np.uint8)[_y0:_y1,_x0:_x1]
forced=checked=0; forced_ids=[]
for _h,_pts,_f,_s,_st,_c in footprints:
    if _c: continue
    _x0=max(0,min(p[0] for p in _pts)-2); _x1=min(W,max(p[0] for p in _pts)+3)
    _y0=max(0,min(p[1] for p in _pts)-2); _y1=min(H,max(p[1] for p in _pts)+3)
    dchk.rectangle([_x0,_y0,_x1,_y1],fill=0); dchk.polygon(_pts,outline=1)
    _ol=np.asarray(chk,dtype=np.uint8)[_y0:_y1,_x0:_x1]>0
    _rb=b[_y0:_y1,_x0:_x1]; _rw=bw[_y0:_y1,_x0:_x1]; _rc=cnt[_y0:_y1,_x0:_x1]
    _miss=_ol&(_rb>0)&~_rw&(_rc==1)
    checked+=int(_ol.sum()); _n=int(_miss.sum()); forced+=_n
    if _n: forced_ids.append((_n,_x0,_y0))
    bw[_y0:_y1,_x0:_x1]|=_miss
print('Стены: периметров проверено пикселей',checked,'; добор стен',forced,(forced_ids[:10] if forced_ids else ''),flush=True)
assert not np.any((b>0)&(floors>0)&(spacings<4))
style_map=np.asarray(styles,dtype=np.uint8)
canopy_map=np.asarray(canopy,dtype=bool)
w=np.asarray(wall,dtype=bool); tr=np.asarray(trim,dtype=bool)&~w
print('Candidate roads:',road_count,'buildings inside:',building_count,'sources:',counts,'bounds:',W,H,flush=True)
with open('output/building-heights.csv','w',encoding='utf-8-sig',newline='') as f:
    writer=csv.writer(f); writer.writerow(['osm_way_id','name','street','house_number','osm_height_m','osm_levels','built_height_blocks','source','source_url','modeled_floors']); writer.writerows(report)

# Слой Сити Молла по высоте y: перекрытия, перегородки, атриумы, купол, фонари.
def mall_layer(y,sl):
    z0,z1=sl[0].start,sl[0].stop; x0,x1=sl[1].start,sl[1].stop
    fp=mall_fp[sl]; pm=mall_perim[sl]; vo=void[sl]; rg=ring[sl]; co=core[sl]
    ic=ice[sl]; cn=cine[sl]; fd=food[sl]; en=entr[sl]
    rh=ramp_h[sl]; rm=ramp_m[sl]; me=mall_top_extra[sl]
    gx,gz=np.meshgrid(np.arange(x0,x1),np.arange(z0,z1))
    out=np.zeros(fp.shape,np.uint8)
    if y==0:
        out[fp]=8
    elif 1<=y<=3:
        out[((gz%9<2)&(gx%9<2))&fp]=7
        out[wall_plans[0][sl]]=5
        out[rm&(rh>=y-1)]=8
    elif y in (4,8,12,16,20):
        out[fp]=8
        if y in (8,12,16,20): out[vo]=0
        if y==16: out[ic]=13
    elif y in (5,6,7,9,10,11,13,14,15,17,18,19):
        fl=1 if y<=7 else (2 if y<=11 else (3 if y<=15 else 4))
        out[wall_plans[fl][sl]]=5
        out[vo]=0
        out[co]=7; out[rg]=15
        out[pm]=15
        out[pm&((gx+gz)%5==0)]=5
        if y<=7: out[en]=0
        if y>=17:
            out[cn]=4; out[fd]=5
    elif y>20:
        h=y-20
        zone=me>=h
        out[zone]=15
        out[zone&((gx+gz)%4==0)]=5
        out[pm&(h==1)]=5
    for (ex,ez),(ey,blk) in esc.items():
        if ey==y and z0<=ez<z1 and x0<=ex<x1: out[ez-z0,ex-x0]=blk
    return out

# Minecraft's padded packed-long representation.
def longs(a,bits):
    per=64//bits; a=np.asarray(a,dtype=np.uint64).ravel(); a=np.pad(a,(0,(-len(a))%per)); a=a.reshape(-1,per)
    shifts=(np.arange(per,dtype=np.uint64)*np.uint64(bits))[None,:]
    return np.bitwise_or.reduce(a<<shifts,axis=1).view(np.int64)
Sg=n.String; C=n.Compound; I=n.Int; B=n.Byte; L=n.Long
palette=n.List[C]([C({'Name':Sg('minecraft:'+s)}) for s in ['air','bedrock','dirt','grass_block','black_concrete','white_concrete','gray_concrete','polished_deepslate','smooth_stone','light_gray_concrete','white_terracotta','orange_terracotta','green_terracotta','light_blue_terracotta','yellow_terracotta','light_blue_stained_glass']])
biomes=C({'palette':n.List[Sg]([Sg('minecraft:plains')])})
def chunk(cx,cz):
    x,z=cx*16,cz*16; rs=r[z:z+16,x:x+16]; ms=mark[z:z+16,x:x+16]; bs=b[z:z+16,x:x+16]; fs=floors[z:z+16,x:x+16]; ss=spacings[z:z+16,x:x+16]; bws=bw[z:z+16,x:x+16]; ws=w[z:z+16,x:x+16]; ts=tr[z:z+16,x:x+16]; ps=plaza_mask[z:z+16,x:x+16]; mon=monument_mask[z:z+16,x:x+16]
    st=style_map[z:z+16,x:x+16]; cm=canopy_map[z:z+16,x:x+16]; mfp=mall_fp[z:z+16,x:x+16]; zz,xx=np.indices(bs.shape); xx=xx+x; zz=zz+z
    max_height=int(bs.max())
    # Positions are indexed from y=-64. Surface is y=-61 (index 3).
    end_index=max(15,4+max_height, 4+WALL_HEIGHT if np.any(ws|ts) else 0)
    section_count=(end_index+15)//16
    sections=[]
    for section_index in range(section_count):
        v=np.zeros((16,16,16),dtype=np.uint8)
        if section_index==0:
            v[0]=1; v[1:3]=2; v[3]=3; v[3][ps]=8; v[3][rs]=4; v[3][ms]=5; v[3][bs>0]=6
        for ly in range(16):
            y=section_index*16+ly
            if y>=4:
                relative_y=y-3
                active=bs>=relative_y
                # Hollow shells, roof and solid intermediate floor slabs.
                slab=(((ss==3)&(relative_y%3==0)) | ((ss==4)&(relative_y%4==0))) & (relative_y<fs*ss)
                shell=active & (bws | (bs==relative_y) | slab)
                if cm.any():
                    posts=cm & bws & (((xx+zz)%4)==0)
                    shell=(shell & ~cm) | (active & cm & (posts | (bs==relative_y)))
                v[ly][shell]=6
                # Colored walls, glass strips and pale cornices. The patterns
                # intentionally remain schematic and never alter roof/slabs.
                facade=active & bws & (st>0)
                v[ly][facade]=st[facade]
                if relative_y>1 and relative_y%4 in (1,2):
                    windows=facade & (((xx+zz)%5)<3) & (bs>relative_y+1)
                    v[ly][windows]=15
                if relative_y%4==0:
                    v[ly][facade]=5
                if y<=9: v[ly][mon]=6
                if relative_y<=WALL_HEIGHT: v[ly][ts]=7; v[ly][ws]=1
        if mfp.any():
            for ly in range(16):
                y=section_index*16+ly
                lay=mall_layer(y,(slice(z,z+16),slice(x,x+16)))
                v[ly][mfp]=lay[mfp]
        if section_index and not np.any(v): continue
        sections.append(C({'Y':B(-4+section_index),'block_states':C({'palette':palette,'data':n.LongArray(longs(v,4))}),'biomes':biomes}))
    top=np.maximum(4,4+bs+mall_top_extra[z:z+16,x:x+16]).astype(np.uint16); top[ts|ws]=np.maximum(top[ts|ws],4+WALL_HEIGHT); top[mon]=np.maximum(top[mon],10)
    hm=n.LongArray(longs(top,9))
    data=C({'DataVersion':I(3955),'xPos':I(cx),'zPos':I(cz),'yPos':I(-4),'Status':Sg('minecraft:full'),'LastUpdate':L(0),'InhabitedTime':L(0),'sections':n.List[C](sections),'block_entities':n.List[C]([]),'block_ticks':n.List[C]([]),'fluid_ticks':n.List[C]([]),'Heightmaps':C({'WORLD_SURFACE':hm,'OCEAN_FLOOR':hm,'MOTION_BLOCKING':hm,'MOTION_BLOCKING_NO_LEAVES':hm}),'structures':C({'starts':C({}),'References':C({})})})
    buf=io.BytesIO(); n.File(data).write(buf); return zlib.compress(buf.getvalue(),3)
# Anvil regions, sector-aligned; only image rectangle is pregenerated.
for rz in range((H//16+31)//32):
 for rx in range((W//16+31)//32):
    loc=bytearray(4096); stamps=bytearray(4096); bodies=[]; sector=2
    for lz in range(32):
     for lx in range(32):
      cx,cz=rx*32+lx,rz*32+lz
      if cx>=W//16 or cz>=H//16: continue
      payload=chunk(cx,cz); record=struct.pack('>I',len(payload)+1)+b'\x02'+payload; count=(len(record)+4095)//4096
      if count>255: raise RuntimeError('Chunk too large')
      i=lx+lz*32; loc[i*4:i*4+4]=bytes([sector>>16,(sector>>8)&255,sector&255,count]); stamps[i*4:i*4+4]=struct.pack('>I',int(time.time())); bodies.append(record+b'\0'*(count*4096-len(record))); sector+=count
    with open(OUT/'region'/f'r.{rx}.{rz}.mca','wb') as f: f.write(loc+stamps); f.writelines(bodies)
    print('region',rx,rz,flush=True)
# Vanilla flat terrain is generated beyond our prebuilt rectangle.
flat=C({'biome':Sg('minecraft:plains'),'layers':n.List[C]([C({'block':Sg('minecraft:bedrock'),'height':I(1)}),C({'block':Sg('minecraft:dirt'),'height':I(2)}),C({'block':Sg('minecraft:grass_block'),'height':I(1)})]),'features':B(0),'lakes':B(0),'structure_overrides':n.List[Sg]([])})
dims=C({'minecraft:overworld':C({'type':Sg('minecraft:overworld'),'generator':C({'type':Sg('minecraft:flat'),'settings':flat})}),'minecraft:the_nether':C({'type':Sg('minecraft:the_nether'),'generator':C({'type':Sg('minecraft:noise'),'settings':Sg('minecraft:nether'),'biome_source':C({'type':Sg('minecraft:multi_noise'),'preset':Sg('minecraft:nether')})})}),'minecraft:the_end':C({'type':Sg('minecraft:the_end'),'generator':C({'type':Sg('minecraft:noise'),'settings':Sg('minecraft:end'),'biome_source':C({'type':Sg('minecraft:the_end')})})})})
level=C({'DataVersion':I(3955),'Version':C({'Id':I(3955),'Name':Sg('1.21.1'),'Series':Sg('main'),'Snapshot':B(0)}),'LevelName':Sg('Novokuznetsk - Expanded'),'GameType':I(1),'hardcore':B(0),'allowCommands':B(1),'Difficulty':B(1),'initialized':B(1),'SpawnX':I(600+OFFSET_X),'SpawnY':I(-59),'SpawnZ':I(800+OFFSET_Z),'SpawnAngle':n.Float(0),'Time':L(6000),'DayTime':L(6000),'LastPlayed':L(int(time.time()*1000)),'version':I(19133),'WorldGenSettings':C({'seed':L(0),'generate_features':B(0),'bonus_chest':B(0),'dimensions':dims}),'DataPacks':C({'Enabled':n.List[Sg]([Sg('vanilla')]),'Disabled':n.List[Sg]([])}),'enabled_features':n.List[Sg]([Sg('minecraft:vanilla')]),'GameRules':C({'doDaylightCycle':Sg('false'),'doMobSpawning':Sg('false')})})
n.File({'Data':level},gzipped=True).save(OUT/'level.dat')
with zipfile.ZipFile('output/Novokuznetsk-Expanded-1.21.1.zip','w',zipfile.ZIP_DEFLATED,compresslevel=6) as zf:
 for p in OUT.rglob('*'):
  if p.is_file(): zf.write(p,Path(OUT.name)/p.relative_to(OUT))
print('Done:',road_count,'roads,',building_count,'buildings')
