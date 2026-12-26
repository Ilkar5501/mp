"""Christmas 2026. Only new raid starts are time limited."""
import json
from dataclasses import replace
from .data import CHAR_BY_ID
from .economy import local_date_key
from .shard_balances import consume,credit

ACE='Bokuto — Ordinary Ace'
TWINS='Atsumu & Osamu — The Unrivalled Twins'
SANTA='Akaashi — Silent Night'
GRINCH='Kuroo — The Grinch'
QUARTET='Christmas Quartet — A Very Silent Night'
HAT='santas_hat'
NAMES=('Jingle Bells','Christmas Ornaments',"Reindeer's Red Nose","Santa's Cookies")
KEYS=('bells','ornaments','nose','cookies')
RECIPES={'akaashi':(SANTA,(120,96,88,72)), 'kuroo':(GRINCH,(96,120,88,72)),
         'quartet':(QUARTET,(184,192,176,216)), 'hat':(HAT,(12,12,8,8))}
LEVELS={'easy':(0,.25,2),'medium':(5,.50,2),'hard':(10,.50,3)}
FUSIONS={'Oikawa — Young Emperor':('Kageyama — King of the Lost Court','Oikawa & Kageyama — Kings of the Playground'),
          'Atsumu — Arrogant Genius':('Osamu — Twin Shadow',TWINS)}

def active():
    return '2026-12-25' <= local_date_key() <= '2027-01-08'

def resolve_card(card,char):
    if char.id!=QUARTET or not card or not card.inherited:return char
    abilities=char.abilities.copy()
    extended=char.extended.copy()
    cd=0
    for dest,(cid,slot) in card.inherited.items():
        donor=CHAR_BY_ID[cid]
        abilities[dest]=donor.abilities[slot]
        extended[dest]=donor.extended.get(slot,'')
        if dest=='U':cd=donor.ult_cd
    return replace(char,abilities=abilities,extended=extended,ult_cd=cd)

def drops(level,hats,rng):
    _,chance,maximum=LEVELS[level]
    rewards={k:rng.randint(1,maximum) for k in NAMES if rng.random()<chance}
    bonuses={}
    if rewards:
        for _ in range(hats):
            material=rng.choice(list(rewards))
            bonuses[material]=bonuses.get(material,0)+1
            rewards[material]+=1
    return rewards,bonuses

async def settle(c,uid,state,rng):
    hats=sum(x['card'].get('equipment_key')==HAT and x['character']['id'] in (SANTA,GRINCH,QUARTET) for x in state['a'])
    amounts,bonuses=drops(state['difficulty'],hats,rng)
    state['materials']=amounts
    state['hat_bonuses']=bonuses
    for material,n in amounts.items():
        await credit(c,uid,'item_shard',material,n)

def cpu(level,fmt):
    from .sealed import team_specs
    if level not in LEVELS or fmt not in (3,6):raise ValueError('Choose Easy, Medium or Hard and 3v3 or 6v6.')
    merge=LEVELS[level][0]
    # Order is one front and two backs for 3v3.
    tank=(GRINCH,'def','spd','open_guard')
    setter=(SANTA,'rec','hp','chocolate_milk')
    ace=("Goshiki — The Future's Ace",'pow','hp','burden_of_expectation')
    custom=(QUARTET,'rec','hp','santas_hat')
    reon=('Reon — Benkei','rec','hp','water_bottle')
    korai=('Korai — Little Giant','jmp','hp','firm_contact')
    if level=='easy':
        lev=('Lev — Young Lion','spd','hp',None)
        komi=('Komi — Energizing Spirit','rec','hp',None)
        party=[lev,setter,komi]
        if fmt==6:party=[tank,('Konoha — Plug and Play','def','hp',None),('Washio — Silent Pillar','def','hp',None),setter,lev,komi]
    elif level=='medium':
        party=[tank,custom,ace]
        if fmt==6:party=[tank,reon,('Washio — Silent Pillar','def','hp',None),custom,ace,korai]
    else:
        party=[tank,custom,ace]
        if fmt==6:party=[tank,reon,korai,custom,ace,('Komi — Energizing Spirit','rec','hp','manager_s_good_luck_charm')]
    result=[]
    for i,(card,char,lane) in enumerate(team_specs('c26',0,[p[0] for p in party])):
        _,boon,bane,item=party[i]
        skills={}
        if char.id==QUARTET:
            skills={'U':['Kenma — Max Level Gamer','U'],'A':['Akaashi — Architect of Calm','A'],'C':[SANTA,'C']}
            if level=='medium' and fmt==6:
                skills={'U':['Kenma — Max Level Gamer','U'],'B':[SANTA,'B'],'C':[SANTA,'C']}
            if level=='hard':
                skills.update(U=[SANTA,'U'],B=['Akaashi — Architect of Calm','B'],S=['Tsuki — Tireless Taunter','B'] if fmt==6 else ['Kenma — Max Level Gamer','B'])
        hard=level=='hard'
        result.append((replace(card,merge_level=merge,boon_stat=boon if hard else None,
                     bane_stat=bane if hard else None,equipment_key=item if hard else None,
                     inherited=skills,original_owner_name='Christmas ’26'),char,lane))
    return result

async def craft(store,uid,username,key):
    if key not in RECIPES:raise ValueError('Choose akaashi, kuroo, quartet or hat.')
    cid,costs=RECIPES[key]
    async with store.tx() as c:
        for name,n in zip(NAMES,costs):await consume(c,uid,'item_shard',name,n)
        if cid==HAT:
            iid=await store._issue_item(c,uid,'equipment',detail=HAT)
            return f"Santa’s Hat • {iid}" if iid else 'Santa’s Hat automatically recycled for 100 Clan Dollars.'
        card=await store._issue_card(c,uid,username,CHAR_BY_ID[cid])
        return f'{cid} • {card.instance_id}'

async def exchange(store,uid,source,target,n):
    if source not in KEYS or target not in KEYS or source==target or not 1<=n<=100000:
        raise ValueError('Choose two different materials and a positive quantity to receive (max. 100,000).')
    async with store.tx() as c:
        await consume(c,uid,'item_shard',NAMES[KEYS.index(source)],2*n)
        await credit(c,uid,'item_shard',NAMES[KEYS.index(target)],n)

async def inherit(store,uid,base,donor,source,dest,*,expected=None):
    if source not in ('U','A','B','C') or not (dest==source or dest=='S' and source!='U'):
        raise ValueError('Match the source slot or put a non-Ultimate skill in S.')
    async with store.tx() as c:
        rows=[]
        for iid in (base,donor):
            r=await store.one(c,'SELECT * FROM cards WHERE owner_id=? AND (instance_id=? OR full_instance_id=?)',(uid,iid,iid))
            if not r:raise ValueError('Both cards must belong to you.')
            rows.append(r)
        q,d=rows
        if q['character_id']!=QUARTET or CHAR_BY_ID[d['character_id']].name not in CHAR_BY_ID[QUARTET].components:
            raise ValueError('Use a Quartet and a Kunimi, Kenma, Akaashi or Tsuki card.')
        if d['locked'] or d['equipped_item_id']:raise ValueError('Unlock and unequip the donor first.')
        await store._require_unused(c,uid,d['instance_id'])
        skills=json.loads(q['inherited'])
        token=(q['instance_id'],q['inherited'],d['instance_id'],d['character_id'],d['merge_level'],d['shiny_slots'])
        choice=[d['character_id'],source]
        if choice in skills.values():raise ValueError('This Quartet already knows that skill.')
        old=resolve_card(store.db._card(q),CHAR_BY_ID[QUARTET]).abilities[dest].name
        new=CHAR_BY_ID[choice[0]].abilities[source].name
        if expected is None:
            return token,f"**{dest}** • {old} → **{new}**\nPermanently consume **{choice[0]} +{d['merge_level']}** ({d['instance_id']}) including its shiny unlocks? This replaces the previous skill on {q['instance_id']}."
        if token!=expected:raise ValueError('These cards changed. Open inheritance again.')
        skills[dest]=choice
        await c.execute('UPDATE cards SET inherited=? WHERE instance_id=?',(json.dumps(skills),q['instance_id']))
        await c.execute('DELETE FROM cards WHERE instance_id=?',(d['instance_id'],))
        return f"Quartet {q['instance_id']} learned **{new}** in slot {dest}."
