import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,AsyncMock
from hiq import christmas as x
from hiq.battle.engine import BattleEngine
from hiq.battle.types import CombatContext
from hiq.data import CHAR_BY_ID
from hiq.database import Database
from hiq.gameplay_store import GameplayStore
from hiq.raid_store import RaidStore
from hiq.shard_balances import credit,balance
from hiq.sealed import team_specs
from hiq.items import ITEM_BY_KEY,can_equip
from hiq.tournament import snapshot_specs,restore_specs
from hiq.lineups import validate_duos
from hiq.cogs.item_browser import ItemBrowser
from hiq.cogs.christmas_ui import Inheritance
from hiq.cogs.youth_menus import FuseView

def specs(*ids):
    return team_specs('check',1,ids)

def duel(cid,foe='Kai — Serene Sage'):
    e=BattleEngine(specs(cid),specs(foe),seed=42)
    a,d=e.team_a.units[0],e.team_b.units[0]
    return e,a,d,CombatContext(e,a,d,a,d)

class Winter(unittest.TestCase):
    def test_dates(self):
        for day,answer in [('2026-12-24',False),('2026-12-25',True),('2027-01-08',True),('2027-01-09',False)]:
            with patch.object(x,'local_date_key',return_value=day):self.assertEqual(x.active(),answer)

    def test_all_stages(self):
        for level in x.LEVELS:
            for fmt in (3,6):
                team=x.cpu(level,fmt)
                self.assertEqual(len(team),fmt)
                for card,char,_ in team:
                    self.assertEqual(card.merge_level,x.LEVELS[level][0])
                    if level=='hard':
                        self.assertTrue(card.boon_stat and card.bane_stat)
                        self.assertTrue(can_equip(ITEM_BY_KEY[card.equipment_key],char))
                for seed in range(5):
                    other=x.cpu('medium',fmt)
                    e=BattleEngine(restore_specs(snapshot_specs(team)),other,seed=seed)
                    self.assertIn(e.run().winner_side,['A','B','draw'])

    def test_hat(self):
        for i in range(100):
            raw,_=x.drops('hard',False,random.Random(i))
            for hats in (0,1,2):
                boosted,bonuses=x.drops('hard',hats,random.Random(i))
                self.assertEqual(set(raw),set(boosted))
                self.assertEqual(sum(bonuses.values()),hats if raw else 0)
                for key in raw:
                    self.assertEqual(boosted[key],raw[key]+bonuses.get(key,0))

    def test_quartet_schools(self):
        q=CHAR_BY_ID[x.QUARTET]
        self.assertEqual(set(q.schools),{'Aoba Johsai','Nekoma','Fukurodani','Karasuno'})
        for c in CHAR_BY_ID.values():
            self.assertEqual(q.shares_school(c),c is q or c.school in q.schools)
            self.assertEqual(c.shares_school(q),q.shares_school(c))
        self.assertEqual(CHAR_BY_ID[x.SANTA].school,'Fukurodani')
        self.assertEqual(CHAR_BY_ID[x.GRINCH].school,'Nekoma')

    def test_ace(self):
        e,a,d,ctx=duel(x.ACE)
        e.start_turn()
        self.assertEqual(a.cd,0)
        a.add_status('Coal',False)
        a.add_debuff('pow',-7)
        self.assertFalse(a.visible_debuffs or a.statuses)
        a.add_status('Charged',True)
        self.assertFalse(e.followup(ctx,a,d,True))
        e.combat(ctx)
        self.assertEqual(a.attacks_made,1)
        self.assertTrue(a.ult_triggered_this_combat)

    def test_twins(self):
        e,a,d,ctx=duel(x.TWINS)
        e.start_turn()
        a.base['spd']=100
        self.assertTrue(e.followup(ctx,a,d,True))
        a.base['spd']=0
        self.assertFalse(e.followup(ctx,a,d,True))
        a.base['spd']=100
        e.combat(ctx)
        self.assertTrue(a.ult_triggered_this_combat)
        e.winter_after(ctx)
        self.assertGreater(e.pressure['A'],0)
        e.pressure['A']=6
        e.start_turn()
        self.assertEqual(e.pressure['A'],3)

    def test_opposite_row_and_responsibility(self):
        team=specs(x.TWINS,x.ACE,'Suna — Coiled Serpent')
        team[1]=(*team[1][:2],'back')
        e=BattleEngine(team,specs(x.GRINCH),seed=4)
        e.start_turn()
        t,b,s=e.team_a.units
        d=e.team_b.units[0]
        ctx=CombatContext(e,t,d,t,d)
        ctx.temp_flags['blocked']=15
        e.winter_after(ctx)
        self.assertIn('Open Net',b.statuses)
        self.assertNotIn('Open Net',s.statuses)
        self.assertEqual(e.pressure['A'],2)
        e.winter_after(ctx)
        self.assertEqual(e.pressure['A'],2)
        e.winter_after(ctx)
        self.assertEqual(e.responsibility[b.uid],3)
        ctx=CombatContext(e,b,d,b,d)
        e.winter_start(ctx)
        self.assertEqual(ctx.temp_flags['open_net'],2)
        e.winter_after(ctx)
        self.assertEqual(e.responsibility[b.uid],0)
        self.assertEqual(t.visible_bonus('jmp'),5)
        self.assertNotIn('Open Net',b.statuses)

    def test_steal(self):
        def damage(amt):
            e,a,d,ctx=duel(x.GRINCH)
            a.cd=0
            if amt:d.add_buff('def',amt)
            e.resolve_hit(ctx,a,d)
            self.assertTrue(a.ult_triggered_this_combat)
            if amt:self.assertTrue(d.visible_buffs)
            e.winter_after(ctx)
            self.assertFalse(d.visible_buffs)
            return a.damage_dealt
        self.assertGreater(damage(0),0)
        self.assertEqual(damage(60)-damage(0),30)

    def test_kunimi_inheritance_with_s_slot(self):
        t=specs(x.QUARTET)
        t[0][0].inherited={dest:['Kunimi — Energy Saver',slot] for dest,slot in [('S','A'),('B','B'),('U','U')]}
        e=BattleEngine(t,specs(x.GRINCH),seed=4)
        a,d=e.team_a.units[0],e.team_b.units[0]
        e.start_turn()
        e.start_turn()
        ctx=CombatContext(e,a,d,a,d)
        e.combat(ctx)
        self.assertEqual(ctx.temp_flags['kunimi_full_power'],3)
        self.assertEqual(d.attacks_made,0)

    def test_team_conflicts(self):
        for cid in (x.QUARTET,x.TWINS):
            for name in CHAR_BY_ID[cid].components:
                for c in CHAR_BY_ID.values():
                    if c.name==name:
                        with self.assertRaises(ValueError):validate_duos([CHAR_BY_ID[cid],c])

    def test_quartet_slots(self):
        for donor in CHAR_BY_ID.values():
            if donor.name not in CHAR_BY_ID[x.QUARTET].components:continue
            for slot in 'UABC':
                for dest in ([slot,'S'] if slot!='U' else [slot]):
                    t=specs(x.QUARTET)
                    t[0][0].inherited={dest:[donor.id,slot]}
                    e=BattleEngine(t,specs(x.ACE),seed=23)
                    self.assertEqual(e.team_a.units[0].character.abilities[dest],donor.abilities[slot])
                    e.run()

class WinterStore(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=Database(Path(self.tmp.name)/'test.sqlite3')
        await self.db.init()
        await self.db.ensure_user(1)
        self.store=GameplayStore(self.db)

    async def asyncTearDown(self):self.tmp.cleanup()

    async def issue(self,cid):
        async with self.store.tx() as c:return await self.store._issue_card(c,1,'Tester',CHAR_BY_ID[cid])

    async def test_transfer(self):
        q=await self.issue(x.QUARTET)
        d=await self.issue(x.SANTA)
        view=Inheritance(self.store,1,q.instance_id,d.instance_id,CHAR_BY_ID[x.SANTA])
        self.assertEqual(len(view.children[0].options),7)
        args=(self.store,1,q.instance_id,d.instance_id)
        with self.assertRaises(ValueError):await x.inherit(*args,'U','S')
        token,_=await x.inherit(*args,'B','S')
        self.assertEqual(len(await self.db.get_cards(1)),2)
        await x.inherit(*args,'B','S',expected=token)
        with self.assertRaises(ValueError):await x.inherit(*args,'B','S',expected=token)
        q,=await self.db.get_cards(1)
        self.assertEqual(q.inherited,{'S':[x.SANTA,'B']})
        d=await self.issue(x.SANTA)
        with self.assertRaises(ValueError):await x.inherit(self.store,1,q.instance_id,d.instance_id,'B','B')

    async def test_workshop(self):
        async with self.store.tx() as c:
            for m in x.NAMES:await credit(c,1,'item_shard',m,500)
        await x.exchange(self.store,1,'bells','nose',4)
        for k in x.RECIPES:await x.craft(self.store,1,'Tester',k)
        self.assertEqual(len(await self.db.get_cards(1)),3)
        async with self.db.connect() as c:
            self.assertEqual(await balance(c,1,'item_shard',x.NAMES[0]),80)
        view=ItemBrowser(None,1,list(ITEM_BY_KEY.values()),{})
        view.page=len(view.result_pages)-1
        self.assertLessEqual(len(view.embed().description),4096)

    async def test_settle_once(self):
        store=RaidStore(self.db)
        with patch.object(store,'_team_snapshot',AsyncMock(return_value=snapshot_specs(x.cpu('hard',3)))),patch.object(x,'active',return_value=True):
            row=await store.start(1,'Test',1,1,3,'c26',difficulty='easy')
        with patch.object(x,'drops',return_value=({x.NAMES[0]:3},{x.NAMES[0]:1})) as drop:
            await store.finish(row['id'],{'winner_side':'A'})
            self.assertEqual(drop.call_args.args[1],1)
            with self.assertRaises(ValueError):await store.finish(row['id'],{'winner_side':'A'})
        async with self.db.connect() as c:self.assertEqual(await balance(c,1,'item_shard',x.NAMES[0]),3)

    async def test_two_hats_one_drop(self):
        team=x.cpu('hard',3)
        team[0][0].equipment_key=x.HAT
        state=dict(a=snapshot_specs(team),difficulty='hard')
        from unittest.mock import Mock
        rng=Mock()
        rng.random.side_effect=[0,1,1,1]
        rng.randint.return_value=1
        rng.choice.return_value=x.NAMES[0]
        async with self.store.tx() as c:
            await x.settle(c,1,state,rng)
            self.assertEqual(await balance(c,1,'item_shard',x.NAMES[0]),3)
        self.assertEqual(state['hat_bonuses'],{x.NAMES[0]:2})

    async def test_fusion(self):
        await self.db.set_user_fields(1,coins=1500)
        async with self.store.tx() as c:await c.execute('INSERT INTO event_wallets(owner_id,af1_marks) VALUES(1,100)')
        for left,(right,target) in x.FUSIONS.items():
            a,b=await self.issue(left),await self.issue(right)
            self.assertTrue(FuseView(self.store,1,[a,b]).children)
            card=await self.store.fuse(1,a.instance_id,b.instance_id,confirm=True)
            self.assertEqual(card.character_id,target)

    async def test_locked_team_through_raid(self):
        from hiq.cogs.christmas_ui import EventRaid,CardPicker
        from types import SimpleNamespace
        q=await self.issue(x.QUARTET)
        d=await self.issue(x.SANTA)
        k=await self.issue(x.GRINCH)
        b=await self.issue(x.ACE)
        self.assertTrue(CardPicker(self.store,1,[q,d]).children)
        args=(self.store,1,q.instance_id,d.instance_id,'U','U')
        token,_=await x.inherit(*args)
        await x.inherit(*args,expected=token)
        duplicate=await self.issue(x.QUARTET)
        merged=await self.store.merge_many(1,q.instance_id,[duplicate.instance_id])
        self.assertEqual(merged.inherited['U'],[x.SANTA,'U'])
        await self.db.ensure_saved_team(1,1)
        with self.assertRaises(ValueError):
            other=await self.issue(x.SANTA)
            await self.db.replace_saved_team(1,1,k.instance_id,q.instance_id,other.instance_id)
        async with self.store.tx() as c:
            hat=await self.store._issue_item(c,1,'equipment',detail=x.HAT)
        store=RaidStore(self.db)
        await store.equip(1,q.instance_id,hat)
        await self.db.replace_saved_team(1,1,k.instance_id,q.instance_id,b.instance_id,loadout_locked=True)
        view=EventRaid(None,SimpleNamespace(author=SimpleNamespace(id=1)),await self.db.list_saved_teams(1))
        self.assertEqual(len(view.children),4)
        with patch.object(x,'active',return_value=False):
            with self.assertRaises(ValueError):await store.start(1,'Tester',9,1,3,'c26',difficulty='hard')
        with patch.object(x,'active',return_value=True):
            row=await store.start(1,'Tester',9,1,3,'c26',difficulty='hard')
        st=row['state']
        engine=BattleEngine(restore_specs(st['a']),restore_specs(st['b']),seed=9)
        self.assertEqual(engine.team_a.units[1].character.abilities['U'].name,'A Perfect Gift')
        self.assertEqual(engine.team_a.units[1].card.equipment_key,x.HAT)
        from dataclasses import asdict
        done=await store.finish(row['id'],asdict(engine.run()))
        self.assertEqual(done['status'],'complete')

    async def test_shiny_order(self):
        card=await self.issue(x.TWINS)
        for slot in range(1,9):
            async with self.store.tx() as c:
                iid=await self.store._issue_item(c,1,'shiny_stone')
            self.assertEqual(await self.store.use_stone(1,iid,card.instance_id),slot)
        latest=await self.db.get_card(card.instance_id)
        self.assertEqual(len(latest.shiny_slots),8)
        self.assertIsNone(latest.bane_stat)
        from hiq.cogs.raids import EquipmentView
        self.assertTrue(EquipmentView(None,1,latest,[]).children)
