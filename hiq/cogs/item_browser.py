"""Searchable three-item catalogue with per-player daily shard progress."""
import math
import discord
from ..items import HAT,ITEMS,SIGNATURE_ITEMS,find_items
from ..raid_store import RaidStore
from ..ui import SafeView,PURPLE


class ItemSearch(discord.ui.Modal,title='Search equipment'):
    query=discord.ui.TextInput(label='Item name',placeholder='Enter a name or part of a name',required=False,max_length=100)
    def __init__(self,view):super().__init__();self.view=view
    async def on_submit(self,i):
        self.view.matches=sorted(find_items(str(self.query),include_signatures=True),key=lambda x:(bool(x.get('signature')),x['name']))
        self.view.page=0;self.view.menu_page=0
        await self.view.refresh(i)


class ItemBrowser(SafeView):
    def __init__(self,bot,uid,matches,progress):
        super().__init__(timeout=600)
        self.bot=bot;self.uid=uid;self.matches=matches;self.progress=progress;self.page=0;self.menu_page=0
        self.catalogue=sorted(ITEMS+SIGNATURE_ITEMS+[HAT],key=lambda x:(bool(x.get('signature')),x['name']))
        self.build()

    async def interaction_check(self,i):
        if i.user.id!=self.uid:
            await i.response.send_message('This item browser belongs to another player.',ephemeral=True);return False
        return True

    async def refresh(self,i):
        self.progress=await RaidStore(self.bot.db).shard_progress(self.uid)
        self.build();await i.response.edit_message(embed=self.embed(),view=self)

    def embed(self):
        blocks=[]
        for it in self.result_pages[self.page]:
            if it['key']=='santas_hat':
                blocks.append(f"> **Santa’s Hat**\n> {it['effect']}\n> Christmas ’26 cards only • 12 Bells, 12 Ornaments, 8 Noses, 8 Cookies • `;c26 craft hat` • Recycle for 100 Clan Dollars")
                continue
            cost=it['shard_cost'];days=self.progress.get('_days',1)
            daily_cap=25 if it.get('signature') else it['daily_cap']
            cap=daily_cap*days;earned=self.progress.get(it['key'],0)
            price=(f"{cost} Item shards + {it['character_shards']} {it.get('character_shard_label','character')} shards + {it['coin_cost']} coins" if it.get('signature') else str(cost))
            raid_type=('Tiny Titans '+it['eligible'].split(' — ')[0]+' Challenge' if it.get('signature') else it['theme'].title())
            blocks.append(f'> **{it["name"]} — {it.get("emoji","🏐")}**\n> **`{it["effect"]}`**\n> -# Item Cost: {price}\n> -# Raid Type: *{raid_type}*\n> -# Who can equip: *{it["eligible"]}*\n> -# Accrued Shard Allowance: {days/7:.0%} | {earned/cap:.0%} ({earned}/{cap}) • +{daily_cap}/day; expires weekly\n> -# Recycle Value: {it.get("recycle_value",cost)} Clan Dollars')
            if it.get('extended'):blocks[-1]+='\n> -# '+it['extended']
        e=discord.Embed(title='Equipment Items',description='\n\n'.join(blocks) or 'No matching items. Try another search or browse all items.',color=PURPLE)
        e.set_footer(text=f'Page {self.page+1}/{len(self.result_pages)} • {len(self.matches)} items • ;craft name • ;allcraft')
        return e

    def build(self):
        self.clear_items()
        regular=[it for it in self.matches if not it.get('signature')]
        unique=[it for it in self.matches if it.get('signature')]
        self.result_pages=[regular[start:start+3] for start in range(0,len(regular),3)]
        if unique:self.result_pages.append(unique)
        if not self.result_pages:self.result_pages=[[]]
        self.page=min(self.page,len(self.result_pages)-1)
        search=discord.ui.Button(label='Search',emoji='🔎',row=0)
        async def search_cb(i):await i.response.send_modal(ItemSearch(self))
        search.callback=search_cb;self.add_item(search)
        all_button=discord.ui.Button(label='All items',row=0)
        async def show_all(i):self.matches=list(self.catalogue);self.page=0;await self.refresh(i)
        all_button.callback=show_all;self.add_item(all_button)
        pages=len(self.result_pages)
        if pages>1:
            for delta,emoji in [(-1,'◀️'),(1,'▶️')]:
                button=discord.ui.Button(emoji=emoji,row=0,disabled=self.page==0 if delta<0 else self.page==pages-1)
                async def nav(i,d=delta):self.page+=d;await self.refresh(i)
                button.callback=nav;self.add_item(button)
        options=[discord.SelectOption(label=it['name'],value=it['key']) for it in self.catalogue[self.menu_page*23:self.menu_page*23+23]]
        if self.menu_page:options.append(discord.SelectOption(label='Previous item choices',value='__prev__'))
        if (self.menu_page+1)*23<len(self.catalogue):options.append(discord.SelectOption(label='More item choices',value='__next__'))
        select=discord.ui.Select(placeholder='Choose an item to view',options=options,row=1)
        async def choose(i):
            key=select.values[0]
            if key in ('__prev__','__next__'):self.menu_page+=1 if key=='__next__' else -1
            else:self.matches=[next(it for it in self.catalogue if it['key']==key)];self.page=0
            await self.refresh(i)
        select.callback=choose;self.add_item(select)
