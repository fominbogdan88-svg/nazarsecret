#!/usr/bin/env python3
"""Generate a Java 1.21.1 flat world from a local OSM XML extract."""
import csv, io, math, os, re, struct, sys, time, xml.etree.ElementTree as ET, zlib, zipfile
from collections import defaultdict
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageChops
import nbtlib as n

SOURCE = Path(sys.argv[1] if len(sys.argv)>1 else 'google_drive/map.osm')
OUT = Path('output/Novokuznetsk-floors')
OUT.mkdir(parents=True, exist_ok=True)
(OUT/'region').mkdir(exist_ok=True)
# Screenshot landmarks: theatre and Dom Byta; north is up. This registration
# is approximate; distances themselves use local metre coordinates (1 block/m).
LAT0, LON0 = 53.7572965, 87.1201887
M_LAT, M_LON = 111320.0, 111320.0*math.cos(math.radians(LAT0))
S = 3.0
W,H = 2560,2464
poly_px=[(36,70),(70,59),(200,60),(340,64),(470,50),(535,48),(590,69),(625,99),(660,147),(705,175),(737,188),(770,245),(798,273),(797,311),(779,337),(739,343),(245,790),(218,779),(176,750),(128,733),(106,722),(103,679),(90,645),(75,643),(33,656),(15,637),(12,595),(4,522),(12,446),(26,390),(26,321),(17,285),(17,241),(24,197),(38,130),(49,70)]
polygon=[(round(x*S),round(z*S)) for x,z in poly_px]
def point(lat,lon): return (round(116*S+(lon-LON0)*M_LON),round(270*S+(LAT0-lat)*M_LAT))
mask=Image.new('1',(W,H)); ImageDraw.Draw(mask).polygon(polygon,fill=1)
roads=Image.new('L',(W,H)); markings=Image.new('L',(W,H)); buildings=Image.new('I',(W,H)); wall=Image.new('1',(W,H)); trim=Image.new('1',(W,H))
dr,dm,db,dw,dt=map(ImageDraw.Draw,(roads,markings,buildings,wall,trim))
dt.line(polygon+[polygon[0]], fill=1, width=7, joint='curve')
dw.line(polygon+[polygon[0]], fill=1, width=3, joint='curve')
print('Parsing OSM...',flush=True)
root=ET.parse(SOURCE).getroot()
nodes={e.get('id'):point(float(e.get('lat')),float(e.get('lon'))) for e in root.findall('node')}
ways=[]
for e in root.findall('way'):
    tags={t.get('k'):t.get('v') for t in e.findall('tag')}
    if 'highway' not in tags and 'building' not in tags: continue
    ids=[nd.get('ref') for nd in e.findall('nd')]
    if not all(i in nodes for i in ids): continue
    pts=[nodes[i] for i in ids]
    if not pts or max(p[0] for p in pts)<0 or min(p[0] for p in pts)>=W or max(p[1] for p in pts)<0 or min(p[1] for p in pts)>=H: continue
    ways.append((pts,tags,ids[0]==ids[-1],e.get('id')))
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
# Buildings without documented height remain at the previous provisional 10 blocks.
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
counts={'height':0,'levels':0,'directory':0,'unknown':0}
with open('data/floors_openaddress.csv',encoding='utf-8',newline='') as f:
    directory={row['osm_way_id']:row for row in csv.DictReader(f)}
footprints=[]; report=[]
for pts,t,closed,osm_id in ways:
    if 'building' not in t or t['building'] in ('no','roof') or not closed or len(pts)<4: continue
    # Count only footprints with pixels inside the boundary and off the roads.
    x0=max(0,min(p[0] for p in pts)); x1=min(W-1,max(p[0] for p in pts))
    z0=max(0,min(p[1] for p in pts)); z1=min(H-1,max(p[1] for p in pts))
    if x0>x1 or z0>z1: continue
    small=Image.new('1',(x1-x0+1,z1-z0+1)); ImageDraw.Draw(small).polygon([(x-x0,z-z0) for x,z in pts],fill=1)
    if not np.any(np.asarray(small,dtype=bool)&inside[z0:z1+1,x0:x1+1]&~r[z0:z1+1,x0:x1+1]): continue
    height,source=building_height(t)
    ref=directory.get(osm_id); source_url=''
    if source=='unknown' and ref and ref['street']==t.get('addr:street','') and ref['house_number'].upper()==t.get('addr:housenumber','').upper():
        height=int(ref['floors'])*3; source='directory'; source_url=ref['source_url']
    counts[source]+=1; building_count+=1; footprints.append((height,pts))
    report.append([osm_id,t.get('name',''),t.get('addr:street',''),t.get('addr:housenumber',''),t.get('height',''),t.get('building:levels',''),height,source,source_url])
# Draw tall footprints last so a smaller overlapping OSM feature cannot hide them.
for height,pts in sorted(footprints,key=lambda v:v[0]): db.polygon(pts,fill=height)
b=np.asarray(buildings,dtype=np.uint16).copy(); b[~inside|r]=0
w=np.asarray(wall,dtype=bool); tr=np.asarray(trim,dtype=bool)&~w
print('Candidate roads:',road_count,'buildings inside:',building_count,'sources:',counts,'bounds:',W,H,flush=True)
with open('output/building-heights.csv','w',encoding='utf-8-sig',newline='') as f:
    writer=csv.writer(f); writer.writerow(['osm_way_id','name','street','house_number','osm_height_m','osm_levels','built_height_blocks','source','source_url']); writer.writerows(report)

# Minecraft's padded packed-long representation.
def longs(a,bits):
    per=64//bits; a=np.asarray(a,dtype=np.uint64).ravel(); a=np.pad(a,(0,(-len(a))%per)); a=a.reshape(-1,per)
    shifts=(np.arange(per,dtype=np.uint64)*np.uint64(bits))[None,:]
    return np.bitwise_or.reduce(a<<shifts,axis=1).view(np.int64)
Sg=n.String; C=n.Compound; I=n.Int; B=n.Byte; L=n.Long
palette=n.List[C]([C({'Name':Sg('minecraft:'+s)}) for s in ['air','bedrock','dirt','grass_block','black_concrete','white_concrete','gray_concrete','polished_deepslate']])
biomes=C({'palette':n.List[Sg]([Sg('minecraft:plains')])})
def chunk(cx,cz):
    x,z=cx*16,cz*16; rs=r[z:z+16,x:x+16]; ms=mark[z:z+16,x:x+16]; bs=b[z:z+16,x:x+16]; ws=w[z:z+16,x:x+16]; ts=tr[z:z+16,x:x+16]
    max_height=int(bs.max())
    # Positions are indexed from y=-64. Surface is y=-61 (index 3).
    end_index=max(15,4+max_height)
    section_count=(end_index+15)//16
    sections=[]
    for section_index in range(section_count):
        v=np.zeros((16,16,16),dtype=np.uint8)
        if section_index==0:
            v[0]=1; v[1:3]=2; v[3]=3; v[3][rs]=4; v[3][ms]=5
        for ly in range(16):
            y=section_index*16+ly
            if y>=4:
                v[ly][bs>=y-3]=6
                if y<15: v[ly][ts]=7; v[ly][ws]=1
        if section_index and not np.any(v): continue
        sections.append(C({'Y':B(-4+section_index),'block_states':C({'palette':palette,'data':n.LongArray(longs(v,4))}),'biomes':biomes}))
    top=np.maximum(4,4+bs).astype(np.uint16); top[ts|ws]=np.maximum(top[ts|ws],15)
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
level=C({'DataVersion':I(3955),'Version':C({'Id':I(3955),'Name':Sg('1.21.1'),'Series':Sg('main'),'Snapshot':B(0)}),'LevelName':Sg('Novokuznetsk - floors'),'GameType':I(1),'hardcore':B(0),'allowCommands':B(1),'Difficulty':B(1),'initialized':B(1),'SpawnX':I(600),'SpawnY':I(-59),'SpawnZ':I(800),'SpawnAngle':n.Float(0),'Time':L(6000),'DayTime':L(6000),'LastPlayed':L(int(time.time()*1000)),'version':I(19133),'WorldGenSettings':C({'seed':L(0),'generate_features':B(0),'bonus_chest':B(0),'dimensions':dims}),'DataPacks':C({'Enabled':n.List[Sg]([Sg('vanilla')]),'Disabled':n.List[Sg]([])}),'enabled_features':n.List[Sg]([Sg('minecraft:vanilla')]),'GameRules':C({'doDaylightCycle':Sg('false'),'doMobSpawning':Sg('false')})})
n.File({'Data':level},gzipped=True).save(OUT/'level.dat')
with zipfile.ZipFile('output/Novokuznetsk-floors-1.21.1.zip','w',zipfile.ZIP_DEFLATED,compresslevel=6) as zf:
 for p in OUT.rglob('*'):
  if p.is_file(): zf.write(p,Path(OUT.name)/p.relative_to(OUT))
 zf.write('output/building-heights.csv','building-heights.csv')
print('Done:',road_count,'roads,',building_count,'buildings')
