import math
import discord
from discord.ext import commands
from ..gameplay_store import GameplayStore
from ..items import ITEM_BY_KEY
from ..ui import SafeView,PURPLE


class OwnedView(SafeView):
    def __init__(self,uid):super().__init__(timeout=300);self.uid=uid
    async def interaction_check(self,i):
        if i.user.id!=self.uid:await i.response.send_message('Open your own menu to make changes.',ephemeral=True);return False
        return True


class DismantleConfirm(OwnedView):
    def __init__(self,store,uid,iid):super().__init__(uid);self.store=store;self.iid=iid
    @discord.ui.button(label='Dismantle permanently',style=discord.ButtonStyle.danger)
    async def confirm(self,i,button):
        char,amount=await self.store.dismantle_card(self.uid,self.iid,confirm=True)
        self.stop();await i.response.edit_message(content=f'Dismantled **{char.name} — {char.title}** for **{amount} character shards**.',embed=None,view=None)
    @discord.ui.button(label='Cancel')
    async def cancel(self,i,button):self.stop();await i.response.edit_message(content='Dismantle cancelled.',embed=None,view=None)


class AutocleanView(OwnedView):
    def __init__(self,store,uid,selected):
        super().__init__(uid);self.store=store;self.selected=selected;self.page=0
        self.items=sorted(ITEM_BY_KEY.values(),key=lambda x:x['name']);self.build()
    def embed(self):
        names=[i['name'] for i in self.items if i['key'] in self.selected]
        return discord.Embed(title='Automatic equipment recycling',description='Selected items are recycled for Clan Dollars whenever a new copy is created. Existing inventory and trade transfers are unchanged. Unselect an item to keep future copies.\n\n**Enabled:** '+(', '.join(names) or 'None'),color=PURPLE)
    def build(self):
        self.clear_items();page=self.items[self.page*25:self.page*25+25];keys=[i['key'] for i in page]
        select=discord.ui.Select(placeholder='Select equipment to recycle automatically',min_values=0,max_values=len(page),options=[discord.SelectOption(label=i['name'],value=i['key'],default=i['key'] in self.selected) for i in page])
        async def choose(i):
            await self.store.set_autoclean_page(self.uid,keys,select.values)
            self.selected.difference_update(keys);self.selected.update(select.values);self.build()
            await i.response.edit_message(embed=self.embed(),view=self)
        select.callback=choose;self.add_item(select)
        for label,d in [('Previous',-1),('Next',1)]:
            button=discord.ui.Button(label=label,row=1,disabled=not 0<=self.page+d<math.ceil(len(self.items)/25))
            async def nav(i,delta=d):self.page+=delta;self.build();await i.response.edit_message(embed=self.embed(),view=self)
            button.callback=nav;self.add_item(button)


class GameplayCog(commands.Cog):
    def __init__(self,bot):self.bot=bot;self.store=GameplayStore(bot.db)
    @commands.hybrid_command(name='dismantle',description='Turn an unused, unlocked character card into character shards.')
    async def dismantle(self,ctx,card_id:str):
        try:char,n=await self.store.dismantle_card(ctx.author.id,card_id)
        except ValueError as error:await ctx.send(str(error));return
        await ctx.send(f'Permanently dismantle **{char.name} — {char.title}** for **{n} character shards**? This cannot be undone.',view=DismantleConfirm(self.store,ctx.author.id,card_id))
    @commands.hybrid_command(name='autoclean',aliases=['aclean'],description='Choose equipment to recycle automatically when created.')
    async def autoclean(self,ctx):
        view=AutocleanView(self.store,ctx.author.id,await self.store.autoclean(ctx.author.id))
        await ctx.send(embed=view.embed(),view=view)
    @commands.hybrid_command(name='use',description='Use an inventory consumable by its item ID.')
    async def use(self,ctx,item_id:str):
        try:
            item=next((it for it in await self.store.items(ctx.author.id) if it['id']==item_id),None)
            if not item:raise ValueError('That item is not in your inventory.')
            if item['kind']=='shiny_stone':
                from .youth_menus import StoneView
                from ..data import CHAR_BY_ID
                cards=[c for c in await self.bot.db.get_cards(ctx.author.id) if len(c.shiny_slots)<len(CHAR_BY_ID[c.character_id].shiny_arts)]
                if not cards:raise ValueError('None of your cards have another shiny artwork to unlock. Your stone was kept.')
                await ctx.send('Choose a card to unlock its next shiny artwork.',view=StoneView(self.store,ctx.author.id,item_id,cards));return
            if item['kind']!='pvpshield':raise ValueError('Use ;open for packs or ;bless for blessings. ;use accepts PvP Shields and Shiny Stones.')
            until,reusable=await self.store.use_shield(ctx.author.id,item_id)
            await ctx.send(f'PvP Shield activated until <t:{int(until)}:F>. You cannot initiate or be selected for PvP while protected. Your next shield is available <t:{int(reusable)}:F>.')
        except ValueError as error:await ctx.send(str(error))
    @commands.hybrid_command(name='c26',description='Christmas material balances, crafting and 2-for-1 exchange.')
    async def c26(self,ctx,action:str='',source:str='',target:str='',quantity:int=1):
        from .christmas_ui import workshop
        try:await workshop(self.store,ctx,action,source,target,quantity)
        except ValueError as exc:await ctx.send(str(exc))

    @commands.hybrid_command(name='inherit',description='Choose a donor skill for your Christmas Quartet.')
    async def inherit(self,ctx,quartet:str='',donor:str=''):
        from .christmas_ui import Inheritance
        from ..christmas import QUARTET,CHAR_BY_ID
        cards={key:c for c in await self.bot.db.get_cards(ctx.author.id) for key in (c.instance_id,c.full_instance_id)}
        if not donor and (not quartet or quartet in cards and cards[quartet].character_id==QUARTET):
            from .christmas_ui import CardPicker
            owned=[c for key,c in cards.items() if key==c.instance_id]
            bases=[c for c in owned if c.character_id==QUARTET]
            donors=[c for c in owned if not c.locked and not c.equipped_item_id and CHAR_BY_ID[c.character_id].name in CHAR_BY_ID[QUARTET].components]
            if not bases or not donors:return await ctx.send('You need a Quartet and an unlocked, unequipped Kunimi, Kenma, Akaashi or Tsuki.')
            return await ctx.send('Choose a Quartet and a donor. Confirming consumes the donor.',view=CardPicker(self.store,ctx.author.id,bases+donors,cards.get(quartet)))
        if quartet not in cards or cards[quartet].character_id!=QUARTET or donor not in cards or CHAR_BY_ID[cards[donor].character_id].name not in CHAR_BY_ID[QUARTET].components:
            return await ctx.send('Use `;inherit QuartetID DonorID` with Kunimi, Kenma, Akaashi or Tsuki. The donor is consumed on confirmation.')
        await ctx.send('Choose the skill to transfer. S accepts any non-Ultimate skill.',view=Inheritance(self.store,ctx.author.id,quartet,donor,CHAR_BY_ID[cards[donor].character_id]))

    @commands.hybrid_command(name='fuse',description='Fuse Oikawa and Kageyama or Atsumu and Osamu at matching merges.')
    async def fuse(self,ctx):
        from .youth_menus import FuseView
        from ..christmas import FUSIONS
        pool=[c for c in await self.bot.db.get_cards(ctx.author.id) if not c.locked and not c.equipped_item_id]
        pairs={(c.character_id,c.merge_level) for c in pool}
        partners={pair[0] for pair in FUSIONS.values()}
        cards=[c for c in pool if c.character_id in partners or (c.character_id in FUSIONS and (FUSIONS[c.character_id][0],c.merge_level) in pairs)]
        if not any(c.character_id in FUSIONS for c in cards):
            return await ctx.send('Use Young Emperor + King of the Lost Court or Arrogant Genius + Twin Shadow. Match merges, unlock and unequip both cards.')
        await ctx.send('Choose both ingredients. The Duo keeps their merge level. Cost: 100 coins + 25 AF1 Marks × max(1, merge level). Cards assigned to teams or active activities must be removed first.',view=FuseView(self.store,ctx.author.id,cards))
    @commands.hybrid_command(name='buy',description='Buy a PvP Shield or Shiny Stone with coins.')
    async def buy(self,ctx,item:str,quantity:int=1):
        key={'shield':'pvpshield','pvpshield':'pvpshield','stone':'shiny_stone','shinystone':'shiny_stone'}.get(item.casefold().replace('_',''))
        try:
            ids,cost=await self.store.buy_consumable(ctx.author.id,key,quantity)
            await ctx.send(f'Purchased {quantity} item(s) for {cost:,} coins. Use `;inv` for IDs and `;use ID` to activate.')
        except ValueError as error:await ctx.send(str(error))


async def setup(bot):await bot.add_cog(GameplayCog(bot))
