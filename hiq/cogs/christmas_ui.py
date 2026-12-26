import discord
from .. import christmas as x
from ..data import CHAR_BY_ID
from ..shard_balances import balance
from .gameplay import OwnedView

class EventRaid(OwnedView):
    def __init__(self,cog,ctx,teams):
        super().__init__(ctx.author.id)
        self.ctx=ctx
        self.cog=cog
        self.teams=teams
        self.page=0
        self.team=None
        self.build()

    def build(self):
        self.clear_items()
        picker=discord.ui.Select(placeholder='Choose a saved team',options=[
            discord.SelectOption(label=f'{t.slot} • {t.team_format}v{t.team_format} • {t.name}'[:100],value=str(t.slot),default=t==self.team)
            for t in self.teams[self.page*25:self.page*25+25]])
        async def choose(i):
            self.team=next(t for t in self.teams if t.slot==int(picker.values[0]))
            self.build()
            await i.response.edit_message(view=self)
        picker.callback=choose
        self.add_item(picker)
        for level in x.LEVELS:
            btn=discord.ui.Button(label=level.title(),style=discord.ButtonStyle.primary,disabled=not self.team,row=1)
            async def start(i,d=level):
                try:run=await self.cog.store.start(self.uid,str(i.user),self.ctx.channel.id,self.team.slot,self.team.team_format,'c26',difficulty=d)
                except ValueError as exc:return await i.response.send_message(str(exc),ephemeral=True)
                self.stop()
                self.cog.launch(run['id'])
                await i.response.edit_message(content=f'Christmas ’26 • {d.title()} • Slot {self.team.slot} • {run["id"]}',embed=None,view=None)
            btn.callback=start
            self.add_item(btn)
        if len(self.teams)>25:
            for name,step in [('Previous',-1),('Next',1)]:
                btn=discord.ui.Button(label=name,row=2,disabled=not 0<=(self.page+step)*25<len(self.teams))
                async def move(i,n=step):
                    self.page+=n
                    self.team=None
                    self.build()
                    await i.response.edit_message(view=self)
                btn.callback=move
                self.add_item(btn)

async def raid(cog,ctx,fmt,difficulty,slot):
    if not x.active():return await ctx.send('Christmas raids run Dec 25, 2026 – Jan 8, 2027. Craft and exchange anytime with `;c26`.')
    if fmt.lower() in x.LEVELS and difficulty.lower() in ('3','6','3v3','6v6'):fmt,difficulty=difficulty,fmt
    if slot is not None:
        try:
            fmt={'3':3,'6':6,'3v3':3,'6v6':6}.get(fmt.lower())
            run=await cog.store.start(ctx.author.id,str(ctx.author),ctx.channel.id,int(slot),fmt,'c26',difficulty=difficulty.lower())
        except ValueError as exc:return await ctx.send(str(exc))
        cog.launch(run['id'])
        return await ctx.send(f'Christmas ’26 • {difficulty.title()} • Slot {slot} • {run["id"]}')
    teams=[t for t in await cog.bot.db.list_saved_teams(ctx.author.id) if t.complete]
    if not teams:return await ctx.send('Save a complete 3v3 or 6v6 team first.')
    e=discord.Embed(title='Christmas ’26',color=0x186453,description=(
        'Each material rolls separately. No daily limit. Each Santa’s Hat in your lineup adds 1 to a random material that dropped. Hats stack.\n\n'
        '**Easy +0** • 25% each, 1–2 • Silent Night (plus Kuroo in 6v6)\n'
        '**Medium +5** • 50% each, 1–2 • Quartet with three skills\n'
        '**Hard +10** • 50% each, 1–3 • Full Quartet, equipment and natures\n\n'
        '`;raid c26 6v6 hard 1` • `;c26` for recipes and exchange'))
    await ctx.send(embed=e,view=EventRaid(cog,ctx,teams))

async def workshop(store,ctx,action,source,target,quantity):
    uid=ctx.author.id
    action,source,target=action.lower(),source.lower(),target.lower()
    if action=='craft':return await ctx.send(await x.craft(store,uid,str(ctx.author),source))
    if action=='exchange':
        await x.exchange(store,uid,source,target,quantity)
        return await ctx.send(f'Exchanged {2*quantity} {source} for {quantity} {target}.')
    async with store.db.connect() as conn:
        counts=[await balance(conn,uid,'item_shard',key) for key in x.NAMES]
    e=discord.Embed(title='Christmas ’26 • Workshop',color=0x186453,description='\n'.join(f'**{key}** • {n}' for key,n in zip(x.NAMES,counts)))
    e.add_field(name='Bells / Ornaments / Nose / Cookies',value='\n'.join(f'**{name.title()}** • '+ ' / '.join(map(str,costs)) for name,(_,costs) in x.RECIPES.items()))
    e.add_field(name='Commands',inline=False,value='`;raid c26` • Dec 25 – Jan 8\n`;c26 craft akaashi` • akaashi, kuroo, quartet or hat\n`;c26 exchange bells nose 3` • spend 6 bells for 3 noses\n`;inherit QuartetID DonorID` • permanently consumes the donor')
    await ctx.send(embed=e)

class Inheritance(OwnedView):
    def __init__(self,store,uid,q,d,donor):
        super().__init__(uid)
        self.store=store
        opts=[]
        for slot in 'UABC':
            for dest in ([slot] if slot=='U' else [slot,'S']):
                opts.append(discord.SelectOption(label=f'{slot} → {dest} • {donor.abilities[slot].name}',value=slot+dest))
        pick=discord.ui.Select(placeholder='Choose an inherited skill and destination',options=opts)
        async def choose(i):
            args=(store,uid,q,d,*pick.values[0])
            try:token,msg=await x.inherit(*args)
            except ValueError as exc:return await i.response.send_message(str(exc),ephemeral=True)
            self.stop()
            await i.response.edit_message(content=msg,view=Confirm(uid,args,token))
        pick.callback=choose
        self.add_item(pick)

class Confirm(OwnedView):
    def __init__(self,uid,args,token):
        super().__init__(uid)
        self.args=args
        self.token=token

    @discord.ui.button(label='Consume donor',style=discord.ButtonStyle.danger)
    async def confirm(self,i,button):
        try:message=await x.inherit(*self.args,expected=self.token)
        except ValueError as exc:message=str(exc)
        self.stop()
        await i.response.edit_message(content=message,view=None)

    @discord.ui.button(label='Cancel')
    async def cancel(self,i,button):
        self.stop()
        await i.response.edit_message(content='Inheritance cancelled.',view=None)

class CardPicker(OwnedView):
    """Pick both copies by ID, including when there are more than 25 duplicates."""
    def __init__(self,store,uid,cards,q=None):
        super().__init__(uid)
        self.store=store
        self.cards=cards
        self.q=q
        self.page=0
        self.build()

    def build(self):
        self.clear_items()
        choices=[card for card in self.cards if (card.character_id==x.QUARTET)==(self.q is None)]
        page=choices[self.page*25:self.page*25+25]
        menu=discord.ui.Select(placeholder='Choose the Quartet' if not self.q else 'Choose a donor to consume',
            options=[discord.SelectOption(label=f'{c.character_id} +{c.merge_level}',value=c.instance_id,
                description=f'{c.instance_id} • {len(c.shiny_slots)} shiny unlocks') for c in page])
        async def choose(i):
            selected=next(c for c in page if c.instance_id==menu.values[0])
            if not self.q:
                self.q=selected
                self.page=0
                self.build()
                await i.response.edit_message(content=f'Quartet {selected.instance_id} • choose the donor.',view=self)
            else:
                self.stop()
                await i.response.edit_message(content=f'{selected.character_id} • choose a skill. S accepts any non-Ultimate skill.',
                    view=Inheritance(self.store,self.uid,self.q.instance_id,selected.instance_id,CHAR_BY_ID[selected.character_id]))
        menu.callback=choose
        self.add_item(menu)
        for label,delta in [('Previous',-1),('Next',1)]:
            button=discord.ui.Button(label=label,row=1,disabled=not 0<=(self.page+delta)*25<len(choices))
            async def nav(i,n=delta):
                self.page+=n
                self.build()
                await i.response.edit_message(view=self)
            button.callback=nav
            self.add_item(button)
