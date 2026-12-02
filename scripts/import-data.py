"""Build the public source catalogue. Never labels Classic rates as Forever."""
import collections, concurrent.futures, datetime, functools, hashlib, json, pathlib, re, sqlite3, sys, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE = ROOT / '.cache'
CACHE.mkdir(exist_ok=True)
OUT = ROOT / 'src'
OUT.mkdir(exist_ok=True)

def download(name, url):
    path = CACHE / name
    if not path.exists():
        req = urllib.request.Request(url, headers={'User-Agent': 'farmfarmfarm-source-import/1.0'})
        path.write_bytes(urllib.request.urlopen(req, timeout=60).read())
    return path

def split_fields(s):
    out, start, depth, quote, escape = [], 0, 0, None, False
    for i, c in enumerate(s):
        if quote:
            if escape: escape = False
            elif c == '\\': escape = True
            elif c == quote: quote = None
        elif c in "\"'": quote = c
        elif c in '{([': depth += 1
        elif c in '})]': depth -= 1
        elif c == ',' and depth == 0:
            out.append(s[start:i].strip()); start = i+1
    out.append(s[start:].strip())
    return out

URLS = {
 'questie': ('questie-npcs.lua', 'https://raw.githubusercontent.com/Questie/QuestieDB/master/data/Forever/foreverNpcDB.lua'),
 'npcs_fr': ('npcs-fr.lua', 'https://raw.githubusercontent.com/Questie/QuestieDB/master/l10n/Forever/lookupNpcs/frFR.lua'),
 'items_fr': ('items-fr.lua', 'https://raw.githubusercontent.com/Questie/QuestieDB/master/l10n/Forever/lookupItems/frFR.lua'),
 'items': ('items.json', 'https://gblaku.github.io/wow-forever-kb/api/items.json'),
 'meta': ('kb-meta.json', 'https://gblaku.github.io/wow-forever-kb/api/meta.json'),
 'observed': ('observed-drops.ndjson', 'https://data.everloot.app/open-data/2026-11-14T06-03-55-340Z/observed/drop-rates.ndjson'),
 'objects': ('questie-objects.lua', 'https://raw.githubusercontent.com/Questie/QuestieDB/master/data/Forever/foreverObjectDB.lua'),
 'objects_fr': ('objects-fr.lua', 'https://raw.githubusercontent.com/Questie/QuestieDB/master/l10n/Forever/lookupObjects/frFR.lua'),
 'observed_npcs': ('observed-npcs.ndjson', 'https://data.everloot.app/open-data/2026-11-14T06-03-55-340Z/observed/npcs.ndjson'),
}
with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
    paths = dict(zip(URLS, ex.map(lambda kv: download(*kv), URLS.values())))
q = {}
for line in paths['questie'].read_text(encoding='utf8').splitlines():
    m = re.match(r'^\[(\d+)\]\s*=\s*\{(.*)\},?\s*$', line)
    if not m: continue
    f = split_fields(m[2])
    if len(f) < 15: continue
    try: lo, hi = int(f[3]), int(f[4])
    except ValueError: continue
    zones = re.findall(r'\[(\d+)\]\s*=', f[6])
    coords = re.search(r'\{\{([\d.]+),([\d.]+)\}', f[6])
    spawns = {}
    for zid, block in re.findall(r'\[(\d+)\]\s*=\s*\{((?:\{[\d.\-]+,[\d.\-]+\},?)*)\}', f[6]):
        pts = [(float(x), float(y)) for x, y in re.findall(r'\{([\d.\-]+),([\d.\-]+)\}', block) if float(x) >= 0 and float(y) >= 0]
        if pts: spawns[int(zid)] = [round(v, 1) for pt in pts for v in pt]
    q[int(m[1])] = {'name': f[0][1:-1].replace("\\'", "'"), 'lo': lo, 'hi': hi,
        'zone': int(zones[0]) if zones else 0, 'zones': list(map(int,zones)),
        'xy': [float(coords[1]), float(coords[2])] if coords else None,
        'friendly': 'H' in f[12], 'rank': int(f[5]) if f[5].isdigit() else 0, 'spawns': spawns}

con = sqlite3.connect('file:'+str(CACHE/'mangos.sqlite')+'?mode=ro', uri=True)
tables = {}
for key, table in [('creature','creature_loot_template'),('reference','reference_loot_template'),('skinning','skinning_loot_template'),('gameobject','gameobject_loot_template')]:
    d = collections.defaultdict(list)
    for entry,item,chance,group,minimum,maximum,cond in con.execute(
        f'SELECT entry,item,ChanceOrQuestChance,groupid,mincountOrRef,maxcount,condition_id FROM {table} WHERE patch_min<=10 AND patch_max>=10'):
        d[entry].append((item,chance,group,minimum,maximum,cond))
    tables[key] = d

def combine(target, key, p, e):
    old = target.get(key, (0.,0.))
    target[key] = (1-(1-old[0])*(1-p), old[1]+e)

@functools.lru_cache(None)
def resolve(kind, entry, depth=0):
    if depth>8: return {}
    rows=tables[kind].get(entry, [])
    groups=collections.defaultdict(list)
    for r in rows: groups[r[2]].append(r)
    result={}
    for group, rs in groups.items():
        explicit=sum(abs(r[1]) for r in rs if r[1])
        zeros=sum(r[1]==0 for r in rs)
        share=max(0,100-explicit)/zeros if zeros else 0
        group_result={}
        group_conditional=any(r[5] or r[1]<0 for r in rs) if group else False
        for item,chance,_,minimum,maximum,condition in rs:
            c=(share if group and chance==0 else abs(chance))/100
            if not c: continue
            conditional=bool(condition or chance<0 or group_conditional)
            contributions={}
            if minimum<0:
                times=max(1,maximum)
                for (it, subcondition),(p,e) in resolve('reference',-minimum,depth+1).items():
                    contributions[(it,conditional or subcondition)]=(c*(1-(1-p)**times), c*e*times)
            else:
                contributions[(item,conditional)]=(c,c*(max(1,minimum)+max(1,maximum))/2)
            for key,(p,e) in contributions.items():
                if group:
                    op,oe=group_result.get(key,(0,0));group_result[key]=(op+p,oe+e)
                else: combine(result,key,p,e)
        if group:
            for key,(p,e) in group_result.items(): combine(result,key,min(p,1),e)
    return result

# Client items.json gives bonding as text; the engine expects VMangos codes (1 BoP, 2 BoE, 3 BoU, 4 quest item).
BONDING={'':0,'Binds when picked up':1,'Binds when equipped':2,'Binds when used':3,'Quest item':4}
def bonding(value):
    if not isinstance(value,str): return value
    if value.strip() in BONDING: return BONDING[value.strip()]
    print(f'warning: unknown bonding {value!r} kept as is',file=sys.stderr);return value

items={}
for row in con.execute('SELECT entry,name,quality,sell_price,bonding,class,subclass FROM item_template WHERE patch<=10 ORDER BY patch'):
    i,name,qual,sell,bond,cl,sub=row
    items[i]={'n':name,'q':qual,'v':sell,'b':bond,'c':cl,'s':sub,'vs':'classic'}
for row in json.loads(paths['items'].read_text(encoding='utf8')):
    i=row['id'];old=items.setdefault(i,{})
    old.update(n=row['name'],q=row['quality'],v=row.get('sell_price_copper'),b=bonding(row.get('bonding',old.get('b',0))),
        vs='classic' if row.get('estimated') else 'client',known=not bool(row.get('estimated') or row.get('hidden')))

observed=collections.defaultdict(list)
for line in paths['observed'].read_text(encoding='utf8').splitlines():
    r=json.loads(line)
    if r.get('sourceNpcId'):
        observed[r['sourceNpcId']].append([r['itemId'],round(r['rate'],8),None,False,r['lootWindows'],r['installs']])
for line in paths['observed_npcs'].read_text(encoding='utf8').splitlines():
    r=json.loads(line);i=r['npcId']
    if i not in q and r.get('level') and r.get('name'):
        q[i]={'name':r['name'],'lo':r['level'],'hi':r['level'],'zone':0,'zones':[], 'xy':None,'friendly':False,'rank':0,'spawns':{}}

map_types={}
for mid,mt in con.execute('SELECT entry,map_type FROM map_template ORDER BY patch'):map_types[mid]=mt
locations=collections.defaultdict(set)
respawns=collections.defaultdict(list)
world=collections.defaultdict(list)
for cid,mid,wx,wy,rmin,rmax in con.execute('SELECT id,map,position_x,position_y,spawntimesecsmin,spawntimesecsmax FROM creature WHERE patch_min<=10 AND patch_max>=10'):
    locations[cid].add(map_types.get(mid,0)>0)
    if rmin or rmax: respawns[cid].append(((rmin or rmax)+(rmax or rmin))/2)
    world[cid].append((mid,wx,wy))
def median(v):
    v=sorted(v);n=len(v)
    return None if not n else v[n//2] if n%2 else (v[n//2-1]+v[n//2])/2
# Zone size in yards: Questie map percentages matched against VMangos world coordinates (map x = world -y, map y = world -x).
ratios=collections.defaultdict(lambda:([],[]))
for cid,nq in q.items():
    if len(nq['spawns'])!=1 or len({w[0] for w in world.get(cid,[])})!=1: continue
    (zid,flat),=nq['spawns'].items()
    xs,ys=flat[0::2],flat[1::2];wxs=[w[1] for w in world[cid]];wys=[w[2] for w in world[cid]]
    if len(xs)<4 or len(wxs)<4 or abs(len(xs)-len(wxs))>len(xs)//2: continue
    if max(xs)-min(xs)>=2: ratios[zid][0].append((max(wys)-min(wys))/(max(xs)-min(xs))*100)
    if max(ys)-min(ys)>=2: ratios[zid][1].append((max(wxs)-min(wxs))/(max(ys)-min(ys))*100)
zone_size={z:[round(median(w)),round(median(h))] for z,(w,h) in ratios.items() if len(w)>=3 and len(h)>=3}
creatures={}
# Multiplicateur d'XP VMangos (0 = aucune XP) ; stocké seulement s'il diffère de 1.
xp_mult={}
for entry,name,lo,hi,rank,loot,gmin,gmax,skin,xm in con.execute(
 'SELECT entry,name,level_min,level_max,rank,loot_id,gold_min,gold_max,skinning_loot_id,xp_multiplier FROM creature_template WHERE patch<=10 ORDER BY patch'):
    xp_mult[entry]=xm
    if entry not in q: continue
    nq=q[entry]
    if not 1<=nq['lo']<=60 or nq['friendly'] or nq['rank']!=0: continue
    drops=[]
    for (item,cond),(p,e) in resolve('creature',loot).items():
        if p>0 and item in items:
            drops.append([item,round(min(1,p),8),round(e,8),bool(cond or item in (4479,4480,4481))])
    # Dépeçage (Classic 1.12 : seule récolte possible sur les monstres), même format que le butin.
    skins=[[item,round(min(1,p),8),round(e,8),bool(cond)] for (item,cond),(p,e) in (resolve('skinning',skin).items() if skin else []) if p>0 and item in items]
    if drops or observed.get(entry):
        creatures[entry]={'id':entry,'n':nq['name'],'lo':nq['lo'],'hi':nq['hi'],'z':nq['zone'],'zs':nq['zones'],
          'xy':nq['xy'],'r':nq['rank'],'instance':True if locations.get(entry)=={True} else False if locations.get(entry)=={False} else None,'gold':(gmin+gmax)/2,'d':drops,'o':observed.get(entry,[]),'sp':nq['spawns'],'rs':median(respawns.get(entry,[])),'sk':skins}
for i,xm in xp_mult.items():
    if i in creatures and xm is not None and xm!=1: creatures[i]['xm']=int(xm) if float(xm).is_integer() else xm
for i,obs in observed.items():
    if i in creatures or i not in q: continue
    nq=q[i]
    if 1<=nq['lo']<=60 and not nq['friendly'] and nq['rank']==0:
        creatures[i]={'id':i,'n':nq['name'],'lo':nq['lo'],'hi':nq['hi'],'z':nq['zone'],'zs':nq['zones'],
          'xy':nq['xy'],'r':nq['rank'],'instance':None,'gold':None,'d':[],'o':obs,'sp':nq['spawns'],'rs':median(respawns.get(i,[])),'sk':[]}
        xm=xp_mult.get(i)
        if xm is not None and xm!=1: creatures[i]['xm']=int(xm) if float(xm).is_integer() else xm

# Wowhead Classic samples replace stale VMangos chances: per-kill chance = count/outof when outof >= WOWHEAD_MIN looted
# corpses and the item dropped at least WOWHEAD_MIN_COUNT times (rarer items would be inflated by sampling noise:
# one lucky drop in 300 corpses reads as 0.33%); expected quantity per drop, conditions and quest flags stay
# VMangos. Instanced mobs are skipped.
# Wowhead % is per looted corpse (an empty corpse is not looted): no correction applied, see the method page.
from wowhead_rates import load_all as wowhead_load
WOWHEAD_MIN=200;WOWHEAD_MIN_COUNT=10
wh_records,wh_failed=wowhead_load([i for i,m in creatures.items() if m['instance'] is not True and m['d']],CACHE/'wowhead')
wh_mobs=wh_items=0
for i,rec in wh_records.items():
    m=creatures[i];sample={item:(count,outof) for item,count,outof in rec['drops'] if outof>=WOWHEAD_MIN and count>=WOWHEAD_MIN_COUNT}
    seen=collections.Counter(d[0] for d in m['d']);changed=0
    for d in m['d']:
        if d[0] not in sample or seen[d[0]]!=1:continue
        count,outof=sample[d[0]];p=min(1,count/outof)
        per_drop=d[2]/d[1] if d[1] else 1
        # Two significant digits: well under the sampling error, and keeps the shared loot pool deduplicated.
        p=float(f'{p:.2g}');d[1]=p;d[2]=float(f'{p*per_drop:.3g}');changed+=1
    if changed:
        m['wh']=max(outof for _,outof in sample.values());wh_mobs+=1;wh_items+=changed
wh_dates=sorted(r['fetched'] for r in wh_records.values())
print('Wowhead: rates applied to',wh_items,'drops on',wh_mobs,'mobs;',len(wh_records),'pages cached,',len(wh_failed),'failed',wh_failed[:20])
zones={0:'Zone non renseignée',1:'Dun Morogh',3:'Terres ingrates',4:'Terres foudroyées',8:'Marais des Chagrins',10:'Bois de la Pénombre',11:'Les Paluns',12:'Forêt d’Elwynn',14:'Durotar',15:'Marécage d’Âprefange',16:'Azshara',17:'Les Tarides',28:'Maleterres de l’Ouest',33:'Vallée de Strangleronce',36:'Montagnes d’Alterac',38:'Loch Modan',40:'Marche de l’Ouest',41:'Défilé de Deuillevent',44:'Les Carmines',45:'Hautes-terres Arathies',46:'Steppes ardentes',47:'Les Hinterlands',51:'Gorge des Vents brûlants',65:'Désolation des dragons (Classic)',66:'Zul’Drak (Classic)',85:'Clairières de Tirisfal',130:'Forêt des Pins argentés',139:'Maleterres de l’Est',141:'Teldrassil',148:'Sombrivage',215:'Mulgore',267:'Contreforts de Hautebrande',331:'Orneval',357:'Féralas',361:'Gangrebois',400:'Mille pointes',405:'Désolace',406:'Les Serres-Rocheuses',440:'Tanaris',490:'Cratère d’Un’Goro',493:'Reflet-de-Lune',618:'Berceau-de-l’Hiver',1377:'Silithus'}
zones.update({1638:'Les Pitons-du-Tonnerre',209:'Donjon d’Ombrecroc',491:'Kraal de Tranchebauge',717:'La Prison',718:'Cavernes des lamentations',719:'Profondeurs de Brassenoire',721:'Gnomeregan',722:'Souilles de Tranchebauge',796:'Monastère écarlate',1176:'Zul’Farrak',1337:'Uldaman',1477:'Temple englouti',1519:'Hurlevent',1581:'Mortemines',1583:'Pic Rochenoire',1585:'Profondeurs de Rochenoire',1977:'Zul’Gurub',2017:'Stratholme',2057:'Scholomance',2100:'Maraudon',2159:'Repaire d’Onyxia',2257:'Tram des profondeurs',2437:'Gouffre de Ragefeu',2557:'Hache-tripes',2597:'Vallée d’Alterac',2677:'Repaire de l’Aile noire',3428:'Ahn’Qiraj',3429:'Ruines d’Ahn’Qiraj',3456:'Naxxramas'})
# Points de récolte : positions QuestieDB Forever, rendement, réapparition et part active (pools) VMangos.
# Compétences requises : valeurs connues de Classic 1.12 (hypothèse pour Forever).
# Probabilité qu'un point listé porte ce nœud à un instant donné (pools VMangos) :
# un emplacement tire un type parmi ses membres (chances), et le pool mère n'active qu'une partie des emplacements.
pool_limit={e:l for e,l in con.execute('SELECT entry,max_limit FROM pool_template')}
pool_mother={child:mother for child,mother in con.execute('SELECT pool_id,mother_pool FROM pool_pool')}
mother_size=collections.Counter(pool_mother.values())
pool_members=collections.defaultdict(list)
for guid,pool,chance in con.execute('SELECT guid,pool_entry,chance FROM pool_gameobject'):pool_members[pool].append((guid,chance))
guid_pool={guid:pool for pool,members in pool_members.items() for guid,_ in members}
def node_activity(guid):
    pool=guid_pool.get(guid)
    if pool is None: return 1
    members=pool_members[pool];limit=pool_limit.get(pool) or len(members)
    explicit=sum(ch for _,ch in members if ch>0);zeros=sum(1 for _,ch in members if ch<=0)
    chance=dict(members)[guid]
    share=chance/100 if chance>0 else (max(0,100-explicit)/100/zeros if zeros else 0)
    if not explicit: share=1/len(members)
    active=min(1,limit*share)
    mother=pool_mother.get(pool)
    if mother is not None and pool_limit.get(mother): active*=min(1,pool_limit[mother]/mother_size[mother])
    return active
HERB_SKILL={'Peacebloom':1,'Silverleaf':1,'Earthroot':15,'Mageroyal':50,'Briarthorn':70,'Stranglekelp':85,'Bruiseweed':100,'Wild Steelbloom':115,'Grave Moss':120,'Kingsblood':125,'Liferoot':150,'Fadeleaf':160,'Goldthorn':170,"Khadgar's Whisker":185,'Wintersbite':195,'Firebloom':205,'Purple Lotus':210,"Arthas' Tears":220,'Sungrass':230,'Blindweed':235,'Ghost Mushroom':245,'Gromsblood':250,'Golden Sansam':260,'Dreamfoil':270,'Mountain Silversage':280,'Plaguebloom':285,'Icecap':290,'Black Lotus':300}
MINE_SKILL={'Copper Vein':1,'Tin Vein':65,'Incendicite Mineral Vein':65,'Silver Vein':75,'Lesser Bloodstone Deposit':75,'Iron Deposit':125,'Indurium Mineral Vein':150,'Gold Vein':155,'Mithril Deposit':175,'Truesilver Deposit':230,'Dark Iron Deposit':230,'Small Thorium Vein':245,'Thorium Vein':245,'Rich Thorium Vein':275,'Hakkari Thorium Vein':275}
gather={}
for line in paths['objects'].read_text(encoding='utf8').splitlines():
    m=re.match(r'^\[(\d+)\]\s*=\s*\{(.*)\},?\s*$',line)
    if not m: continue
    f=split_fields(m[2])
    if len(f)<4 or not f[0].startswith('"'): continue
    name=f[0][1:-1].replace("\\'","'")
    base=name.replace('Ooze Covered ','')
    kind='herb' if name in HERB_SKILL else 'mine' if re.search(r'(Vein|Deposit)$',name) else None
    if not kind: continue
    spawns={}
    for zid,block in re.findall(r'\[(\d+)\]\s*=\s*\{((?:\{[\d.\-]+,[\d.\-]+\},?)*)\}',f[3]):
        pts=[(float(x),float(y)) for x,y in re.findall(r'\{([\d.\-]+),([\d.\-]+)\}',block) if float(x)>=0 and float(y)>=0]
        if pts: spawns[int(zid)]=[round(v,1) for pt in pts for v in pt]
    entry=int(m[1])
    row=con.execute('SELECT data1 FROM gameobject_template WHERE entry=? AND type=3 ORDER BY patch DESC LIMIT 1',(entry,)).fetchone()
    if not spawns or not row or not row[0]: continue
    yields=[[item,round(min(1,p),8),round(e,8),bool(cond)] for (item,cond),(p,e) in resolve('gameobject',row[0]).items() if p>0 and item in items]
    if not yields: continue
    respawn=[];active=[]
    for guid,rmin,rmax in con.execute('SELECT guid,spawntimesecsmin,spawntimesecsmax FROM gameobject WHERE id=? AND patch_min<=10 AND patch_max>=10',(entry,)):
        if rmin or rmax: respawn.append(((rmin or rmax)+(rmax or rmin))/2)
        active.append(node_activity(guid))
    gather[entry]={'id':entry,'n':name,'fr':None,'k':kind,'req':(HERB_SKILL if kind=='herb' else MINE_SKILL).get(base),
        'rs':median(respawn),'act':round(sum(active)/len(active),3) if active else None,'sp':spawns,'y':yields}
# Part d'emplacements occupés par type de récolte (un emplacement partagé par plusieurs minerais compte une fois).
fill={}
for kind in ('herb','mine'):
    total=0.0;spots=set()
    for g in gather.values():
        if g['k']!=kind:continue
        for (guid,) in con.execute('SELECT guid FROM gameobject WHERE id=? AND patch_min<=10 AND patch_max>=10',(g['id'],)):
            total+=node_activity(guid);pool=guid_pool.get(guid)
            spots.add(('pool',pool) if pool in pool_mother else ('guid',guid))
    fill[kind]=round(total/len(spots),4) if spots else None
print('Part occupée',fill)
print('Points de récolte',len(gather),'types ;',sum(len(v)//2 for g in gather.values() for v in g['sp'].values()),'positions')
used={d[0] for m in creatures.values() for d in m['d']+m['o']+m['sk']}|{d[0] for g in gather.values() for d in g['y']}
for i in used:
    if i not in items:items[i]={'n':f'Objet #{i}','q':1,'v':None,'b':None,'vs':'unknown','known':False}
item_fr={7069:'Air élémentaire',7068:'Feu élémentaire',7070:'Eau élémentaire',7067:'Terre élémentaire',4480:'Charme foudroyant',4479:'Charme ardent',4481:'Charme déferlant',2589:'Étoffe de lin',2592:'Étoffe de laine',4306:'Étoffe de soie',4338:'Étoffe de tisse-mage',14047:'Étoffe runique',7075:'Noyau de terre',7080:'Essence d’eau',7078:'Essence de feu',7082:'Essence d’air',7076:'Essence de terre'}
for i,n in item_fr.items():
    if i in items:items[i]['fr']=n
def localized_names(path):
    names={}
    for line in path.read_text(encoding='utf8').splitlines():
        match=re.match(r'^\[(\d+)\]\s*=\s*\{?("(?:[^"\\]|\\.)*")',line)
        if match:
            names[int(match[1])]=json.loads(match[2])
    return names
for i,n in localized_names(paths['items_fr']).items():
    if i in items:items[i]['fr']=n
mob_fr=localized_names(paths['npcs_fr'])
for i,n in localized_names(paths['objects_fr']).items():
    if i in gather:gather[i]['fr']=n
for i,n in mob_fr.items():
    if i in creatures:creatures[i]['fr']=n
print('French NPCs',sum(bool(m.get('fr')) for m in creatures.values()),'/',len(creatures))
drop_count=sum(len(m['d']) for m in creatures.values())
pool=[];pool_index={}
for m in creatures.values():
    for field in ('d','sk'):
        refs=[]
        for d in m[field]:
            key=tuple(d)
            if key not in pool_index:pool_index[key]=len(pool);pool.append(d)
            refs.append(pool_index[key])
        m[field]=refs
zones_en={0:'Unknown zone',1:'Dun Morogh',3:'Badlands',4:'Blasted Lands',8:'Swamp of Sorrows',10:'Duskwood',11:'Wetlands',12:'Elwynn Forest',14:'Durotar',15:'Dustwallow Marsh',16:'Azshara',17:'The Barrens',28:'Western Plaguelands',33:'Stranglethorn Vale',36:'Alterac Mountains',38:'Loch Modan',40:'Westfall',41:'Deadwind Pass',44:'Redridge Mountains',45:'Arathi Highlands',46:'Burning Steppes',47:'The Hinterlands',51:'Searing Gorge',65:'Dragonblight (Classic)',66:'Zul’Drak (Classic)',85:'Tirisfal Glades',130:'Silverpine Forest',139:'Eastern Plaguelands',141:'Teldrassil',148:'Darkshore',215:'Mulgore',267:'Hillsbrad Foothills',331:'Ashenvale',357:'Feralas',361:'Felwood',400:'Thousand Needles',405:'Desolace',406:'Stonetalon Mountains',440:'Tanaris',490:'Un’Goro Crater',493:'Moonglade',618:'Winterspring',1377:'Silithus',1638:'Thunder Bluff',209:'Shadowfang Keep',491:'Razorfen Kraul',717:'The Stockade',718:'Wailing Caverns',719:'Blackfathom Deeps',721:'Gnomeregan',722:'Razorfen Downs',796:'Scarlet Monastery',1176:'Zul’Farrak',1337:'Uldaman',1477:'Sunken Temple',1519:'Stormwind City',1581:'The Deadmines',1583:'Blackrock Spire',1585:'Blackrock Depths',1977:'Zul’Gurub',2017:'Stratholme',2057:'Scholomance',2100:'Maraudon',2159:'Onyxia’s Lair',2257:'Deeprun Tram',2437:'Ragefire Chasm',2557:'Dire Maul',2597:'Alterac Valley',2677:'Blackwing Lair',3428:'Ahn’Qiraj',3429:'Ruins of Ahn’Qiraj',3456:'Naxxramas'}
out={'meta':{'generated':datetime.datetime.now(datetime.timezone.utc).isoformat(),'build':json.loads(paths['meta'].read_text())['client_build'],'classic':'VMangos 70e38cd / patch 1.12','observedAt':'2026-11-14T06:00:15.090Z','npcCount':len(creatures),'dropCount':sum(len(m['d']) for m in creatures.values()),'observedNpcCount':sum(bool(m['o']) for m in creatures.values()),'wowhead':{'source':'Wowhead Classic NPC drop samples (Era/HC/SoD/Anniversary mixed), per looted corpse','minSample':WOWHEAD_MIN,'minCount':WOWHEAD_MIN_COUNT,'mobs':wh_mobs,'drops':wh_items,'fetched':[wh_dates[0],wh_dates[-1]] if wh_dates else None},'warnings':['Taux Classic non vérifiés sur Forever','Taux Wowhead Classic par cadavre fouillé (au moins 200 cadavres et 10 drops), sinon VMangos','Positions Questie héritées et corrigées : validation en jeu non garantie','Observations par fenêtre de butin ; quantités non disponibles dans cet export']},'zones':zones,'zonesEn':zones_en,'mobs':list(creatures.values()),'items':{i:items[i] for i in used}}
for g in gather.values():
    refs=[]
    for d in g['y']:
        key=tuple(d)
        if key not in pool_index:pool_index[key]=len(pool);pool.append(d)
        refs.append(pool_index[key])
    g['y']=refs
out['nodes']=list(gather.values())
out['gatherFill']=fill
out['loot']=pool
out['zoneSize']=zone_size
# Courbe d'XP 1.12 (VMangos player_xp_for_level) : xpCurve[niveau-1] = XP pour passer au niveau suivant.
out['xpCurve']=[xp for _,xp in con.execute('SELECT lvl,xp_for_next_level FROM player_xp_for_level WHERE lvl BETWEEN 1 AND 60 ORDER BY lvl')]
out['meta']['skinnableCount']=sum(bool(m['sk']) for m in creatures.values())
out['meta']['spawnCount']=sum(len(v)//2 for m in creatures.values() for v in m['sp'].values())
out['meta']['dropCount']=drop_count
(OUT/'catalog.json').write_text(json.dumps(out,ensure_ascii=False,separators=(',',':')),encoding='utf8')
print(json.dumps(out['meta'],ensure_ascii=False));print('catalog bytes', (OUT/'catalog.json').stat().st_size)
