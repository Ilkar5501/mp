"""Raid item catalogue. Effects are implemented by battle.equipment."""
from __future__ import annotations
import json,re
from difflib import SequenceMatcher
from .config import DATA_DIR

ITEMS=json.loads((DATA_DIR/'items.json').read_text(encoding='utf-8'))
SIGNATURE_ITEMS=json.loads((DATA_DIR/'signature_items.json').read_text(encoding='utf-8'))
ITEM_BY_KEY={i['key']:i for i in ITEMS+SIGNATURE_ITEMS}
HAT=dict(key='santas_hat',name="Santa’s Hat",eligible="Christmas ’26",signature=True,
         eligible_character_ids=['Kuroo — The Grinch','Akaashi — Silent Night','Christmas Quartet — A Very Silent Night'],
         effect="Grants all base stats +2. Each participating wearer adds 1 to a random Christmas material that dropped. Hats stack and can boost the same material.",
         shard_cost=40,recycle_value=100,theme='c26',aliases=['Santa Hat','Santas Hat'])
ITEM_BY_KEY[HAT['key']]=HAT
THEMES=('tactics','offense','defense','tempo','recovery')
CHARACTER_SHARD_COST={1:1,2:3,3:5,4:7,5:9}

def normalize(text):return re.sub(r'[^a-z0-9]+',' ',text.casefold().replace("'","").replace('’','')).strip()

def find_items(text='',*,include_signatures=False):
    catalogue=ITEMS+SIGNATURE_ITEMS+[HAT] if include_signatures else ITEMS
    q=normalize(text)
    if not q:return list(catalogue)
    exact=[i for i in catalogue if q in (normalize(i['name']),normalize(i['key']),*(normalize(a) for a in i.get('aliases',[])))]
    if exact:return exact
    partial=[i for i in catalogue if q in normalize(i['name'])]
    if partial:return partial
    scores=[(SequenceMatcher(None,q,normalize(i['name'])).ratio(),i) for i in catalogue]
    best=max(score for score,_ in scores)
    return [i for score,i in sorted(scores,key=lambda pair:-pair[0]) if score>=max(.68,best-.06)]

def can_equip(item,char):
    if 'eligible_character_ids' in item:return char.id in item['eligible_character_ids']
    if 'eligible_positions' in item:return char.position in item['eligible_positions']
    if item['eligible']=='Anyone':return True
    names=[normalize(n) for n in item['eligible'].split(',')]
    return normalize(char.name) in names or normalize(f'{char.name} {char.title}') in names

def inventory_label(item):
    key=item.get('detail','');kind=item['kind']
    if kind=='blessing' and item.get('stars')==6:return 'Duo Blessing'
    if kind=='pvpshield':return 'PvP Shield'
    if kind=='shiny_stone':return 'Shiny Stone'
    if kind=='equipment':return ITEM_BY_KEY.get(key,{}).get('name',key)
    if kind=='item_shard':return ITEM_BY_KEY.get(key,{}).get('name',key)+' Shard'
    if kind=='character_shard':return key+' Shard'
    return None
