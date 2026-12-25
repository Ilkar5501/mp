from __future__ import annotations

import math
import random
import weakref
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from ..stats import permanent_stats
from ..config import GAME_CONFIG
from ..data import CHAR_BY_ID, CHARACTERS
from ..models import CardInstance, CharacterDef
from .types import BattleResult, BattleTeam, BattleUnit, CombatContext
from .equipment import EquipmentEffects,add_base_equipment,equipment_key
from .talent import ProdigiousTalentEffects
from .expansion import ExpansionEffects
from .anchor import AnchorEffects
from .sakusa import SakusaEffects
from .youth import YouthEffects,YOUTH_TITLES
from .semi import SemiEffects
from .nisekyu import NisekyuEffects,SCHOOL,CHITOGE,TSUGUMI,KOSAKI,MARIKA
from .effect_guards import ShieldEffects,effect_owner
from ..christmas import ACE, TWINS, SANTA, GRINCH, QUARTET, resolve_card
from .winter import WinterEffects, owns
from .roster_update import RosterUpdateEffects,WALL,KUNIMI

STATS = ('pow','qik','def','rec','spd','jmp')

class SpeedBonuses(defaultdict):
    """Track positive in-combat Spd grants independently of penalties."""
    def __init__(self):super().__init__(int);self.positive_spd=0
    def __setitem__(self,key,value):
        if key=='spd':self.positive_spd+=max(0,value-self.get(key,0))
        super().__setitem__(key,value)


def floori(v: float) -> int:
    return int(math.floor(v + 1e-9))


def pct(hp: int, max_hp: int) -> float:
    return 100.0 * hp / max_hp if max_hp else 0.0


def has(u: BattleUnit, name: str, title: str | None = None) -> bool:
    if title is None and u.char_id in (WALL,ACE,SANTA,GRINCH):return False
    return u.name == name and (u.title == title if title is not None else u.title not in YOUTH_TITLES)


class BattleEngine(WinterEffects, NisekyuEffects, RosterUpdateEffects, ShieldEffects, SemiEffects, YouthEffects, SakusaEffects, AnchorEffects, ExpansionEffects, ProdigiousTalentEffects, EquipmentEffects):
    """Deterministic-enough 3v3 / 6v6 simulator for the current HiQ Battler rules.

    The spreadsheet remains the display/source-of-truth. Character-specific mechanics that cannot
    be represented by generic stat rules are implemented here as explicit hooks.
    """

    def __init__(self, team_a_specs, team_b_specs, *, owner_a: int | None = None,
                 owner_b: int | None = None, name_a: str = 'Player', name_b: str = 'Opponent',
                 mode: str = 'battle', seed: int | None = None):
        from ..lineups import validate_duos
        validate_duos([c for _,c,_ in team_a_specs]);validate_duos([c for _,c,_ in team_b_specs])
        self.rng = random.Random(seed)
        self.mode = mode
        self.turn = 0
        self.log: list[str] = []
        self.tie_seed: dict[tuple[str,...], int] = {}
        self.crit_reward_used: dict[tuple[int,str], int] = defaultdict(int)
        self.extra_action_used: set[tuple[int,str]] = set()
        self.team_a = self._build_team('A', team_a_specs, owner_a, name_a)
        self.team_b = self._build_team('B', team_b_specs, owner_b, name_b)
        self.teams = {'A': self.team_a, 'B': self.team_b}
        self.units = self.team_a.units + self.team_b.units
        for unit in self.units:unit.engine_ref=weakref.ref(self)
        self.previous_turn_damage: dict[str, int] = {}
        self.turn_start_damage: dict[str, int] = {}
        self.siphon_used: set[str] = set()
        self.kanoka_persistence_used: set[tuple[int,str]] = set()
        self.kiryu_pressure_used: dict[tuple[int,str], int] = defaultdict(int)
        self.talent_tempo_used = defaultdict(int)
        self.talent_previous_target = {}
        self.bonus_event = 0
        self.max_turns = int(GAME_CONFIG['battle']['max_turns'])
        self.pressure=defaultdict(int)
        self.responsibility=defaultdict(int)
        self.ace_hit={}
        self.expansion_init()

    @classmethod
    def from_cards(cls, team_a_cards: list[tuple[CardInstance, str]], team_b_cards: list[tuple[CardInstance, str]], **kwargs):
        a = [(c, CHAR_BY_ID[c.character_id], lane) for c,lane in team_a_cards]
        b = [(c, CHAR_BY_ID[c.character_id], lane) for c,lane in team_b_cards]
        return cls(a,b,**kwargs)

    @classmethod
    def cpu_team(cls, rng: random.Random | None = None, size: int = 3) -> list[tuple[None, CharacterDef, str]]:
        """Generate three neutral templates and put the strongest selected Tank in front.

        The spreadsheet's Class column is authoritative. Any class containing ``Tank`` qualifies;
        if multiple selected units qualify, the highest-BST tank takes frontline. If the random
        trio contains no tank, the best DEF+REC profile is used as a sensible fallback.
        """
        rng = rng or random.Random()
        if size not in (3,6): raise ValueError('CPU size must be 3 or 6.')
        if size==6:
            chosen=[];names=set()
            while len(chosen)<6:
                c=rng.choice([c for c in CHARACTERS if not c.components])
                if c.name not in names:chosen.append(c);names.add(c.name)
            ranking=sorted(chosen,key=lambda c:('tank' in (c.role_class or '').casefold(),
                c.bst if 'tank' in (c.role_class or '').casefold() else c.stats['def']+c.stats['rec'],c.bst,c.id),reverse=True)
            fronts=ranking[:3];backs=[c for c in chosen if c not in fronts]
            return [(None,c,'front') for c in fronts]+[(None,c,'back') for c in backs]
        pool = [c for c in CHARACTERS if not c.components]
        chosen = []
        names = set()
        while len(chosen) < 3:
            c = rng.choice(pool)
            if c.name in names:
                continue
            chosen.append(c)
            names.add(c.name)
        tanks = [c for c in chosen if 'tank' in (c.role_class or '').casefold()]
        if tanks:
            front = max(tanks, key=lambda c: (c.bst, c.stats.get('def', 0) + c.stats.get('rec', 0), c.id))
        else:
            front = max(chosen, key=lambda c: (c.stats.get('def', 0) + c.stats.get('rec', 0), c.bst, c.id))
        backs = [c for c in chosen if c is not front]
        return [(None, front, 'front'), (None, backs[0], 'back'), (None, backs[1], 'back')]

    def _build_team(self, side, specs, owner_id, owner_name) -> BattleTeam:
        units: list[BattleUnit] = []
        for i,(card,char,lane) in enumerate(specs):
            char=resolve_card(card,char)
            stats = permanent_stats(char, card.merge_level, card.boon_stat, card.bane_stat) if card else {k:int(char.stats.get(k,0)) for k in ('hp','pow','qik','def','rec','spd','jmp')}
            stats=add_base_equipment(stats,equipment_key(card))
            units.append(BattleUnit(
                uid=f'{side}{i}:{char.id}', card=card, character=char, side=side, lane=lane,
                original_lane=lane, base=stats, max_cd=max(0,int(char.ult_cd)+int(equipment_key(card)=="weighted_wristbands")), cd=max(0,int(char.ult_cd)+int(equipment_key(card)=="weighted_wristbands")),
            ))
        # Same-school synergy is permanent and applies to all listed stats, including HP.
        schools={'Aoba Johsai','Nekoma','Fukurodani','Karasuno'}
        for u in units:
            bonus=sum(1 for a in units if a is not u and (a.character.school==u.character.school
                or (u.char_id==QUARTET and a.character.school in schools)
                or (a.char_id==QUARTET and u.character.school in schools)))
            if u.character.school==SCHOOL and any(equipment_key(a.card)=='raku_s_locket' for a in units):bonus*=2
            if bonus:
                for stat in ('hp','pow','qik','def','rec','spd','jmp'):
                    u.base[stat] += bonus
        max_hp = sum(u.base['hp'] for u in units)
        return BattleTeam(side=side, owner_id=owner_id, owner_name=owner_name, units=units, hp=max_hp, max_hp=max_hp)

    def team(self, u: BattleUnit) -> BattleTeam:
        return self.teams[u.side]

    def enemy_team(self, u: BattleUnit) -> BattleTeam:
        return self.team_b if u.side == 'A' else self.team_a

    def team_hp_pct(self, u: BattleUnit) -> float:
        t = self.team(u); return pct(t.hp,t.max_hp)

    def enemy_hp_pct(self, u: BattleUnit) -> float:
        t = self.enemy_team(u); return pct(t.hp,t.max_hp)

    def start_hp_pct(self, ctx: CombatContext, u: BattleUnit) -> float:
        snap=ctx.temp_flags.get('start_hp_pct')
        if snap is not None: return float(snap[u.side])
        return self.team_hp_pct(u)

    def start_enemy_hp_pct(self, ctx: CombatContext, u: BattleUnit) -> float:
        other='B' if u.side=='A' else 'A'
        snap=ctx.temp_flags.get('start_hp_pct')
        if snap is not None: return float(snap[other])
        return self.enemy_hp_pct(u)

    def allied(self, u: BattleUnit, name: str) -> bool:
        return any(x.name == name for x in self.team(u).units)

    def external_skills_allowed(self, ctx: CombatContext) -> bool:
        return not (has(ctx.attacker,'Fukunaga') or has(ctx.defender,'Fukunaga'))

    def source_allowed(self, ctx: CombatContext, source: BattleUnit) -> bool:
        if self.external_skills_allowed(ctx):
            return True
        return source in (ctx.attacker, ctx.defender)

    def skill_enabled(self, unit: BattleUnit, slot: str) -> bool:
        """Ordinary units have every slot; special modes can restrict supports."""
        return True

    def effect_recipients(self, source, *, include_self=False):
        return [u for u in self.team(source).units if include_self or u is not source]

    def support_target_lane(self, source: BattleUnit, target: BattleUnit) -> str:
        return target.lane

    def received_targeting_redirect(self, ctx: CombatContext, unit: BattleUnit) -> bool:
        """Saves replace a defender; draw skills modify ordinary target selection."""
        if unit is not ctx.defender:return False
        if ctx.save_triggered:return True
        if ctx.override_targeting:return False
        foe=ctx.original_actor
        return ((owns(unit,'Tsuki — Tireless Taunter','A') and unit.lane=='front' and foe.offense_key=='pow') or
                (has(unit,'Komi') and unit.lane=='back' and foe.offense_key=='qik') or
                (has(unit,'Iwaizumi') and foe.offense_key=='qik'))

    def _unit_label(self, u: BattleUnit) -> str:
        return f'[{self.team(u).owner_name}] {u.name}'

    def _log(self, text: str):
        self.log.append(text)

    def log_target_effect(self, source, slot, targets, effect, *, phase='start of turn', name=None):
        """Describe resolved recipients; never select targets or change battle state."""
        targets=list(targets)
        if not targets:return
        ids={u.uid for u in targets}
        team=self.team(source);enemy=self.enemy_team(source)
        if ids=={u.uid for u in enemy.units}:group='all foes: '
        elif ids=={u.uid for u in team.units}:group='all allies (including self): '
        elif ids=={u.uid for u in team.units if u is not source}:group='all other allies: '
        else:group=''
        def unit_label(unit):
            own=self.team(unit).units
            label=self._unit_label(unit)
            if sum(a.name==unit.name for a in own)>1:
                index=next(i for i,a in enumerate(own,1) if a is unit)
                label+=f' — {unit.title} (slot {index})'
            return label
        label=name or source.character.abilities[slot].name or slot
        recipients=', '.join(unit_label(u) for u in targets)
        self._log(f'[{self.turn} · {phase}] {unit_label(source)} — {label}: {effect} → {group}{recipients}.')

    # ---------- match / turn lifecycle ----------
    def apply_match_start(self):
        self.equipment_match_start()
        # Daichi permanently accelerates his own Ultimate.
        for u in self.units:
            if has(u,'Daichi') and self.skill_enabled(u,'B'):
                u.max_cd = max(0,u.max_cd-1); u.cd = min(u.cd,u.max_cd)
        # Shirabu designates the highest-POW ally and permanently reduces their max CD by 1.
        for u in self.units:
            if has(u,'Shirabu') and self.skill_enabled(u,'A'):
                allies = [a for a in self.team(u).units if a is not u]
                if allies:
                    target = max(allies, key=lambda x:(x.noncombat_stat('pow'), x.uid))
                    u.designated_uid = target.uid
                    target.max_cd = max(0,target.max_cd-1); target.cd = min(target.cd,target.max_cd)
                    self._log(f'{self._unit_label(u)} designates {self._unit_label(target)}; {target.name} max Ultimate CD is reduced by 1.')

    def start_turn(self):
        self.previous_turn_damage = {u.uid: u.damage_dealt - self.turn_start_damage.get(u.uid, u.damage_dealt) for u in self.units}
        self.turn_start_damage = {u.uid: u.damage_dealt for u in self.units}
        self.siphon_used.clear()
        self.turn += 1
        self._log(f'— Turn {self.turn}: start-of-turn effects —')
        self.crit_reward_used = defaultdict(int)
        for u in self.units:
            u.acted_this_turn = False; u.extra_actions_this_turn = 0
        # True start-of-turn abilities resolve in pre-effect Speed order.
        pre = self._action_order(use_current_turn_buffs=True, for_start_turn=True)
        for u in pre:
            self._turn_start_owner(u)
        return self._action_order(use_current_turn_buffs=True, for_start_turn=False)

    def _action_order(self, use_current_turn_buffs=True, for_start_turn=False):
        groups = defaultdict(list)
        for u in self.units:
            groups[u.noncombat_stat('spd')].append(u)
        order=[]
        for speed in sorted(groups, reverse=True):
            group=groups[speed]
            if len(group)==1:
                order.extend(group); continue
            key=tuple(sorted(x.uid for x in group))
            if key not in self.tie_seed:
                self.tie_seed[key]=self.rng.randrange(len(group))
            offset=(self.tie_seed[key]+(self.turn-1))%len(group)
            ordered=sorted(group,key=lambda x:x.uid)
            order.extend(ordered[offset:]+ordered[:offset])
        return order

    @effect_owner
    def _turn_start_owner(self, u: BattleUnit, *, forced=False):
        if forced:self._log(f'[{self.turn}] Repeating start-of-turn abilities for {self._unit_label(u)}.')
        self.begin_bonus_event()
        self.winter_turn(u,forced)
        self.nisekyu_turn_start(u)
        self.roster_turn_start(u)
        self.talent_turn_start(u)
        if not forced: self.equipment_turn_start(u)
        self.expansion_turn_start(u)
        self.youth_turn(u)
        self.semi_turn_start(u)
        team=self.team(u); enemy=self.enemy_team(u)
        # Kanbayashi supports himself and one randomly selected ally among the
        # lowest current Def+Rec ties. Each buff lasts through its recipient's next action.
        if has(u,'Kanbayashi') and pct(team.hp,team.max_hp)<=90:
            for stat in ('def','rec'): u.add_buff(stat,4,source=(u.uid,'A'))
            allies=[a for a in team.units if a is not u]
            if allies:
                lowest=min(a.noncombat_stat('def')+a.noncombat_stat('rec') for a in allies)
                tied=[a for a in allies if a.noncombat_stat('def')+a.noncombat_stat('rec')==lowest]
                target=self.rng.choice(tied)
                for stat in ('def','rec'): target.add_buff(stat,4,source=(u.uid,'A'))
                target.cd=max(0,target.cd-1)
                self.log_target_effect(u,'A',[u,target],'Def/Rec+4 through next action')
                self.log_target_effect(u,'A',[target],'remaining Ultimate CD −1')
            else:self.log_target_effect(u,'A',[u],'Def/Rec+4 through next action')
        if has(u,'Tenma Udai'):
            row_allies=[a for a in team.units if a is not u and a.lane==u.lane]
            for ally in row_allies or [u]:
                for stat in ('def','rec'): ally.add_buff(stat,4,source=(u.uid,'C'))
            self.log_target_effect(u,'C',row_allies or [u],'Def/Rec+4 through next action')
        # Ushijima
        if has(u,'Ushijima') and self.turn % 2 == 1:
            for a in team.units: a.add_buff('jmp',6,source=(u.uid,'C'))
            self.log_target_effect(u,'C',team.units,'Jmp+6 through next action')
        # Shirabu
        if has(u,'Shirabu'):
            allies=[a for a in team.units if a is not u]
            if allies:
                target=self.rng.choice(allies)
                for x in (u,target):
                    x.add_buff('pow',6,source=(u.uid,'C')); x.add_buff('qik',6,source=(u.uid,'C'))
                self.log_target_effect(u,'C',[u,target],'Pow/Qik+6 through next action')
            if self.allied(u,'Ushijima'):
                for ally in allies:
                    if has(ally,'Ushijima'):
                        ally.add_buff('pow',6,source=(u.uid,'C'))
                        self.log_target_effect(u,'C',[ally],'Pow+6 through next action')
                    if ally.character.school=='Shiratorizawa':
                        ally.clear_debuffs()
                        self.log_target_effect(u,'C',[ally],'removes visible penalties')
        # Hirugami
        if has(u,'Hirugami') and u.lane=='front':
            for a in team.units:
                if a is u or a.character.position=='MB': a.add_buff('def',4,source=(u.uid,'C'))
            self.log_target_effect(u,'C',[a for a in team.units if a is u or a.character.position=='MB'],'Def+4 through next action')
        # Aone
        if has(u,'Aone'):
            for a in team.units:
                if a is not u and a.character.school=='Date Tech':
                    for s in ('pow','qik','spd'): a.add_buff(s,4,source=(u.uid,'C'))
            self.log_target_effect(u,'C',[a for a in team.units if a is not u and a.character.school=='Date Tech'],'Pow/Qik/Spd+4 through next action')
        # Lev
        if has(u,'Lev'):
            allies=[a for a in team.units if a is not u]
            if allies:
                target=max(allies,key=lambda x:x.noncombat_stat('rec'));target.add_buff('rec',6,source=(u.uid,'C'))
                self.log_target_effect(u,'C',[target],'Rec+6 through next action')
        # Suna
        if has(u,'Suna'):
            allies=[a for a in team.units if a is not u]
            if allies:
                target=max(allies,key=lambda x:x.noncombat_stat('spd'));target.add_buff('spd',6,source=(u.uid,'C'))
                self.log_target_effect(u,'C',[target],'Spd+6 through next action')
        # Washio / Komi
        if has(u,'Washio'):
            for a in team.units:
                if a is not u and a.lane=='front': a.add_buff('def',3,source=(u.uid,'C'))
            self.log_target_effect(u,'C',[a for a in team.units if a is not u and a.lane=='front'],'Def+3 through next action')
        if has(u,'Komi'):
            for a in team.units:
                if a is not u and a.lane=='back': a.add_buff('rec',3,source=(u.uid,'C'))
            self.log_target_effect(u,'C',[a for a in team.units if a is not u and a.lane=='back'],'Rec+3 through next action')
        # Konoha
        if has(u,'Konoha'):
            for a in team.units:
                if a is not u: a.add_buff('jmp',3,source=(u.uid,'C'))
            self.log_target_effect(u,'C',[a for a in team.units if a is not u],'Jmp+3 through next action')
        # Bokuto
        if has(u,'Bokuto') and pct(team.hp,team.max_hp)<=75:
            u.add_debuff('def',-3); u.add_debuff('rec',-3)
            self.log_target_effect(u,'C',[u],'Def/Rec−3 through next action')
            for a in team.units:
                if a is not u: a.add_buff('def',3,source=(u.uid,'C')); a.add_buff('rec',3,source=(u.uid,'C'))
            self.log_target_effect(u,'C',[a for a in team.units if a is not u],'Def/Rec+3 through next action')
        # Usuri converts visible bonuses before foes take their next actions.
        if has(u,'Usuri'):
            affected=[]
            for f in enemy.units:
                if any(mod.value>0 for mod in f.visible_buffs.values()):affected.append(f)
                for stat, mod in list(f.visible_buffs.items()):
                    if not self.foe_effect_allowed(f,u):continue
                    if mod.value > 0:
                        f.add_debuff(stat, -mod.value)
                        f.visible_buffs.pop(stat, None)
            self.log_target_effect(u,'C',affected,'converts visible bonuses to penalties')
        # Kenma
        if owns(u,'Kenma — Max Level Gamer','B'):
            target=max(enemy.units,key=lambda x:x.noncombat_stat('jmp'))
            target.add_debuff('jmp',-7)
            self.log_target_effect(u,'B',[target],'Jmp−7 through next action')
        if owns(u,'Kenma — Max Level Gamer','C'):
            for a in team.units:
                if a.lane=='front': a.add_buff('pow',4,source=(u.uid,'C')); a.add_buff('qik',4,source=(u.uid,'C'))
            self.log_target_effect(u,'C',[a for a in team.units if a.lane=='front'],'Pow/Qik+4 through next action')
            if any(int(x.statuses.get('Fatigue').payload or 0)>=3 for x in enemy.units if x.statuses.get('Fatigue')):
                for a in team.units: a.add_buff('spd',3,source=(u.uid,'C'))
                self.log_target_effect(u,'C',team.units,'Spd+3 through next action')
        # Suga's visible opening support.
        if has(u,'Suga'):
            signature=self.suga_signature(u)
            allies=self.effect_recipients(u,include_self=signature)
            if allies:
                targets=self.rng.sample(allies,min(2,len(allies))) if signature else [self.rng.choice(allies)]
                for target in targets:
                    for stat in ('pow','qik','spd'): target.add_buff(stat,6,source=(u.uid,'C'))
                self.log_target_effect(u,'C',targets,'Pow/Qik/Spd+6 through next action')
        # Aran
        if has(u,'Aran'):
            allies=[a for a in team.units if a is not u]
            if allies:
                target=max(allies,key=lambda x:x.noncombat_stat('pow'));target.add_buff('pow',6,source=(u.uid,'C'))
                self.log_target_effect(u,'C',[target],'Pow+6 through next action')
        # Tanaka cooldown priming
        if has(u,'Tanaka') and u.cd==u.max_cd: u.cd=max(0,u.cd-1)
        # Yaku turn-1 priming
        if has(u,'Yaku') and self.turn==1: u.cd=max(0,u.cd-2)
        # Koganegawa
        if has(u,'Koganegawa'):
            for a in team.units:
                if a is not u and a.character.school=='Date Tech':
                    for s in ('def','rec','jmp'): a.add_buff(s,4,source=(u.uid,'C'))
            self.log_target_effect(u,'C',[a for a in team.units if a is not u and a.character.school=='Date Tech'],'Def/Rec/Jmp+4 through next action')
        # Futakuchi: chip then convert visible bonuses to penalties.
        if has(u,'Futakuchi'):
            self.damage_team(enemy,20,source=u)
            self.log_target_effect(u,'C',enemy.units,'20 damage to opposing team; converts visible bonuses to penalties')
            for f in enemy.units:
                for stat,mod in list(f.visible_buffs.items()):
                    if not self.foe_effect_allowed(f,u):continue
                    if mod.value>0:
                        f.add_debuff(stat,-mod.value); f.visible_buffs.pop(stat,None)
        # Goshiki
        if has(u,'Goshiki'):
            ep=pct(enemy.hp,enemy.max_hp)
            if ep<=75: u.add_buff('jmp',4,source=(u.uid,'C'))
            if ep<=50: u.cd=max(0,u.cd-1)
        # Tendo
        if has(u,'Tendo'):
            affected=[]
            for f in enemy.units:
                if f.lane==u.lane and f.base['hp']<=u.base['hp']:
                    if any(mod.value>0 for mod in f.visible_buffs.values()):affected.append(f)
                    for stat,mod in list(f.visible_buffs.items()):
                        if not self.foe_effect_allowed(f,u):continue
                        if mod.value>0:
                            f.add_debuff(stat,-mod.value); f.visible_buffs.pop(stat,None)
            self.log_target_effect(u,'C',affected,'converts visible bonuses to penalties')
        # Yamagata
        if has(u,'Yamagata'):
            if pct(team.hp,team.max_hp)<=75: u.cd=max(0,u.cd-1)
            if pct(team.hp,team.max_hp)<=50:
                for a in team.units: a.barrier += floori(a.base['hp']*0.10); a.barrier_sources.add((u.uid,'C'))
                self.log_target_effect(u,'C',team.units,'grants a barrier equal to 10% of recipient base HP')
        # Gao
        if has(u,'Gao'):
            for a in team.units:
                if a.noncombat_stat('def')>a.noncombat_stat('rec'): a.cd=max(0,a.cd-1)
            self.log_target_effect(u,'C',[a for a in team.units if a.noncombat_stat('def')>a.noncombat_stat('rec')],'remaining Ultimate CD −1 (minimum 0)')

    def action_start(self, actor: BattleUnit):
        self.nisekyu_action_start(actor)
        # Visible penalties affect the remaining queue after this action resolves.
        if has(actor,'Daisho'):
            foes=self.enemy_team(actor).units
            unacted=[f for f in foes if not f.acted_this_turn]
            targets=[self.rng.choice(unacted)] if unacted else foes
            for f in targets:
                f.add_debuff('spd',-5); f.add_debuff('jmp',-5)
            self.log_target_effect(actor,'B',targets,'Spd/Jmp−5 through next action',phase='start of action')
        # Akaashi grants charge accel to debuffed allies at the start of their action.
        for a in self.team(actor).units:
            if owns(a,'Akaashi — Architect of Calm','C') and a is not actor and actor.visible_debuffs:
                actor.add_status('AkaashiCharge',True,payload=[x.uid for x in self.team(actor).units if owns(x,'Akaashi — Architect of Calm','C') and x is not actor])
                actor.statuses['AkaashiCharge'].expires_after_action=actor.actions_taken+1
                self.log_target_effect(a,'C',[actor],'grants Ultimate cooldown charge +1 when attacking this action',phase='start of action')

    def end_turn(self):
        self.nisekyu_end_turn()
        self.roster_end_turn()
        for u in self.units:
            u.expire_end_turn(self.turn)
            u.statuses.pop('Hunted',None)
            u.statuses.pop('UltimateDisabled',None)
        for u in self.units:
            if has(u,'Kiryu','Last Hope') and self.skill_enabled(u,'B'):
                gain=2 if self.allied(u,'Usuri') else 1
                old=u.burden_stacks; u.burden_stacks=min(10,u.burden_stacks+gain)
                if u.burden_stacks>old:
                    self._log(f'{self._unit_label(u)} gains {u.burden_stacks-old} Burden ({u.burden_stacks}/10).')

    # ---------- targeting ----------
    def targeting_distribution(self, defending_team: BattleTeam, offense_key: str, candidates: list[BattleUnit] | None = None, *, actor: BattleUnit | None = None) -> dict[str, float]:
        """Return the defensive targeting distribution for POW or QIK attackers.

        HiQ uses a shared-X solver, not proportional normalization:
          Frontline = X + 10 + applicable modifiers
          Backlines = X + applicable modifiers
        with one equal X solved so the active candidate weights total exactly 100.
        The method is intentionally offense-specific so every team has a distinct
        targeting_vs_POW and targeting_vs_QIK state at any moment.
        """
        units=[u for u in (candidates if candidates is not None else defending_team.units)
               if self.attack_target_allowed(u)]
        if not units:
            return {}
        offense_key=offense_key.casefold()
        offsets=[]
        for unit in units:
            modifier=10.0 if unit.lane=='front' else 0.0
            if actor is not None and has(actor,'Tenma Udai') and unit.lane=='front':
                modifier += 10.0
            if offense_key=='pow' and owns(unit,'Tsuki — Tireless Taunter','A') and unit.lane=='front':
                modifier += 30.0
            if offense_key=='qik' and has(unit,'Komi') and unit.lane=='back':
                modifier += 30.0
            if offense_key=='qik' and has(unit,'Iwaizumi'):
                modifier += 30.0
            offsets.append(modifier)
        x=(100.0-sum(offsets))/len(units)
        weights=[max(0.0, x+off) for off in offsets]
        # If an extreme future modifier set ever drives X below zero, preserve the
        # relative legal weights and normalize only as a safety fallback. A six-unit roster can
        # need this branch when several targeting modifiers stack.
        total=sum(weights)
        if total <= 0:
            weights=[100.0/len(units)]*len(units)
        elif abs(total-100.0) > 1e-9:
            weights=[w*100.0/total for w in weights]
        return {unit.uid: weight for unit,weight in zip(units,weights)}

    def targeting_states(self, defending_team: BattleTeam) -> dict[str, dict[str, float]]:
        return {
            'pow': self.targeting_distribution(defending_team,'pow'),
            'qik': self.targeting_distribution(defending_team,'qik'),
        }

    def choose_target(self, actor: BattleUnit) -> tuple[BattleUnit,bool]:
        enemies=[e for e in self.enemy_team(actor).units if self.attack_target_allowed(e)]
        if not enemies: return None, False
        # Hunted has absolute priority.
        hunted=[e for e in enemies if 'Hunted' in e.statuses]
        if hunted:
            return hunted[0], True
        # Teradomari forces lowest Def+Rec.
        if has(actor,'Teradomari'):
            return min(enemies,key=lambda x:x.noncombat_stat('def')+x.noncombat_stat('rec')), True
        # Gao can only target back line.
        candidates=enemies
        if has(actor,'Gao'):
            backs=[e for e in enemies if e.lane=='back']
            if backs: candidates=backs
        distribution=self.targeting_distribution(self.enemy_team(actor), actor.offense_key, candidates, actor=actor)
        weights=[distribution[e.uid] for e in candidates]
        target=self.rng.choices(candidates,weights=weights,k=1)[0]
        return target, False

    def maybe_replace_attacker(self, actor: BattleUnit, target: BattleUnit) -> tuple[BattleUnit,bool]:
        # Kyotani replaces the allied unit with the lowest active offense if his Ultimate is ready.
        team=self.team(actor)
        ky=next((a for a in team.units if has(a,'Kyotani')),None)
        if ky and ky is not actor and ky.cd==0 and 'UltimateDisabled' not in ky.statuses:
            lowest=min([a for a in team.units if a is not ky], key=lambda x:x.noncombat_stat(x.offense_key))
            if actor is lowest:
                self.trigger_ultimate(ky,None,'intercept')
                return ky, True
        return actor, False

    def maybe_save(self, attacker: BattleUnit, intended: BattleUnit) -> tuple[BattleUnit,bool]:
        # Anti-save effects: Reluctant Titan Kiryu initiation or Free Ball on intended target.
        if has(attacker,'Kiryu','Reluctant Titan') or 'Free Ball' in intended.statuses:
            return intended, False
        team=self.team(intended)
        eligible=[]
        for u in team.units:
            if u is intended or u.cd!=0 or 'UltimateDisabled' in u.statuses or not self.attack_target_allowed(u): continue
            if has(u,'Hirugami') or has(u,'Konoha') or (has(u,'Nishinoya') and attacker.offense_key=='qik'):
                eligible.append(u)
        if not eligible: return self.passive_save(attacker,intended)
        savior=max(eligible,key=lambda x:x.noncombat_stat('spd'))
        self.trigger_ultimate(savior,None,'save')
        return savior, True

    # ---------- combat stat layer ----------
    def _base_combat_stats(self,u: BattleUnit, foe: BattleUnit | None = None, ctx: CombatContext | None = None) -> dict[str,int]:
        neutral_bonus=set(); neutral_penalty=set()
        if foe is not None:
            if has(foe,'Shirabu'): neutral_bonus.update(STATS)
            if has(foe,'Ushijima'): neutral_bonus.update(('pow','def'))
            if has(foe,'Kuroo'): neutral_bonus.update(('pow','qik','jmp'))
            if has(foe,'Kita'): neutral_bonus.update(('pow','qik'))
            if has(foe,'Suwa') and ctx and ctx.defender is foe: neutral_bonus.update(('pow','qik'))
            if has(foe,'Teradomari') and ctx and ctx.attacker is foe: neutral_bonus.update(STATS)
            if has(foe,'Futakuchi') and u.visible_buffs: neutral_bonus.update(('pow','def','spd'))
            if has(foe,'Kiryu','Last Hope') and ctx and ctx.attacker is foe and foe.burden_stacks>=5:
                neutral_bonus.update(STATS)
        if foe is not None and self.gear(foe,'seam_finder'):neutral_bonus.update(('def','rec'))
        if foe is not None and foe.name=='Akifumi' and ctx and (ctx.attacker is foe or self.start_enemy_hp_pct(ctx,foe)>=50):neutral_bonus.update(('spd','rec'))
        if has(u,'Kita') and ctx and ctx.defender is u: neutral_penalty.update(('def','rec'))
        if has(u,'Asahi') and self.team_hp_pct(u)<=75: neutral_penalty.update(('pow','jmp'))
        if has(u,'Tenma Udai'): neutral_penalty.update(STATS)
        if has(u,'Unnan') and self.skill_enabled(u,'C'):neutral_penalty.update(STATS)
        if has(u,'Iizuna') and ctx and ctx.attacker is u:
            neutral_penalty.update(('qik','def','rec'))
        if has(u,'Kiryu','Last Hope') and ctx and ctx.attacker is u and u.burden_stacks>=5:
            neutral_penalty.update(STATS)
        if ctx is not None:ctx.temp_flags[('neutral_bonuses',u.uid)]=neutral_bonus
        out={}
        for s in STATS:
            out[s]=u.noncombat_stat(s, neutralize_bonus=(s in neutral_bonus), neutralize_penalty=(s in neutral_penalty))
            if s not in neutral_bonus and 'Coal' in u.statuses:out[s]-=(u.visible_bonus(s)+1)//2
        # Kenma's Fatigue is an in-combat penalty that persists independently of visible debuffs.
        f=u.statuses.get('Fatigue')
        if f:
            n=int(f.payload or 0)
            out['spd']-=n; out['jmp']-=n
            out['pow']-=max(n-1,0); out['qik']-=max(n-1,0)
            out['def']-=max(n-2,0); out['rec']-=max(n-2,0)
        self.expansion_base_stats(u,foe,ctx,out)
        return out

    def combat_stats(self, ctx: CombatContext, temp: dict[str,dict[str,int]] | None = None) -> dict[str,dict[str,int]]:
        temp=temp or {}
        ctx.temp_flags['ally_stat_impacts']={}
        # Fixed-point passes let live conditions such as Suga's Jmp check respond to an Ultimate modifier.
        stats={ctx.attacker.uid:self._base_combat_stats(ctx.attacker,ctx.defender,ctx),ctx.defender.uid:self._base_combat_stats(ctx.defender,ctx.attacker,ctx)}
        for _ in range(4):
            ctx.temp_flags['ally_stat_impacts']={}
            ctx.temp_flags['item_bonus_stats']=stats
            new={uid:dict(v) for uid,v in stats.items()}
            for u,foe,initiated in [(ctx.attacker,ctx.defender,True),(ctx.defender,ctx.attacker,False)]:
                base=self._base_combat_stats(u,foe,ctx)
                # Tendo swaps original Speed values at combat start.
                if has(u,'Tendo'):
                    base['spd'] += foe.base['spd'] - u.base['spd']
                elif has(foe,'Tendo'):
                    base['spd'] += foe.base['spd'] - u.base['spd']  # foe's Tendo takes unit's speed; this unit takes Tendo's original speed
                mods=self._combat_mods(ctx,u,foe,stats.get(u.uid,base),stats.get(foe.uid,self._base_combat_stats(foe,u,ctx)),initiated)
                for s in STATS: base[s]+=mods.get(s,0)
                for s,v in temp.get(u.uid,{}).items(): base[s]=base.get(s,0)+v
                new[u.uid]=base
            if new==stats: break
            stats=new
        return stats

    def _combat_mods(self,ctx,u,foe,us,fs,initiated):
        m=SpeedBonuses() if self.aran_signature(u) else defaultdict(int)
        team=self.team(u)
        self.winter_mods(ctx,u,foe,us,fs,initiated,m)
        self.nisekyu_mods(ctx,u,m)
        self.roster_mods(ctx,u,us,m)
        if u.name=='Semi' and initiated and self.skill_enabled(u,'A'):m['qik']+=5;m['spd']+=5
        for stat,mod in u.next_combat_bonuses.items():
            m[stat]+=mod.value
            ctx.temp_flags.setdefault('ally_stat_impacts',{}).setdefault(u.uid,set()).update(mod.sources)
        if has(u,'Sakusa'):
            for stat in ('pow','rec','jmp'):m[stat]+=self.sakusa_stacks(u)
        if has(u,'Iizuna') and initiated:
            for stat in ('qik','def','rec'):m[stat]+=4
        # Own skills
        if has(u,'Hinata','Wings of Dawn') and initiated: m['qik']+=4; m['spd']+=4
        if has(u,'Kageyama','Crown of Precision') and initiated: m['pow']+=6
        if has(u,'Hinata','Miracle Maker') and not initiated: m['def']+=3; m['rec']+=3
        if has(u,'Ushijima'):
            m['pow']+=3+sum(u.visible_bonus(s) for s in STATS)
        if has(u,'Nishinoya') and not initiated: m['def']+=4; m['spd']+=4; m['jmp']+=4
        if has(u,'Nishinoya') and u.lane=='back': m['rec']+=4
        if has(u,'Hirugami') and not initiated:
            acted=sum(1 for x in self.enemy_team(u).units if x.acted_this_turn)
            val=min(5,1+acted); m['pow']+=val; m['def']+=val
        if has(u,'Tenma Udai') and initiated: m['jmp']+=8
        if has(u,'Kosuke') and not initiated:
            for stat in ('qik','rec','jmp'): m[stat]+=4
        if has(u,'Kanoka'): m['pow']+=5; m['spd']+=5
        if has(u,'Kuroo') and u.lane=='front': m['def']+=2; m['rec']+=2
        if has(u,'Aone') and foe.lane=='front': m['def']+=4; m['rec']+=4; m['jmp']+=4
        if has(u,'Lev') and initiated: m['spd']+=5
        if has(u,'Suna') and initiated: m['jmp']+=10; m['spd']+=6
        if has(u,'Washio'):
            m['def']+=6
            if any(a.visible_debuffs for a in team.units): m['pow']+=3; m['def']+=3
        if has(u,'Komi') and self.start_hp_pct(ctx,u)>=50: m['qik']+=5; m['rec']+=5
        if has(u,'Konoha') and not initiated: m['def']+=4; m['rec']+=4
        if has(u,'Konoha') and fs.get('spd',0)+5>=us.get('spd',0): m['jmp']+=7
        if owns(u,'Akaashi — Architect of Calm','A') and initiated:m['pow']+=6
        if owns(u,'Akaashi — Architect of Calm','B'):
            for s in ('pow','qik','spd','def','rec','jmp'):
                m[s]+=2*abs(min(0,u.visible_penalty(s)))
        if has(u,'Atsumu'): m['spd']+=self.turn+1
        if has(u,'Osamu'):
            if initiated: m['qik']+=3; m['spd']+=3
            if self.skill_spd(u,us)>self.skill_spd(foe,fs): m['jmp']+=4
        if has(u,'Aran') and initiated: m['pow']+=6
        if has(u,'Kita') and not initiated: m['def']+=5; m['rec']+=5
        if has(u,'Kita') and not (foe.visible_bonus('pow') or foe.visible_bonus('qik')): m['def']+=3; m['rec']+=3
        if has(u,'Akagi') and self.start_hp_pct(ctx,u)<=75:
            for s in ('qik','def','rec','spd','jmp'): m[s]+=4
        if has(u,'Yamamoto'):
            if initiated: m['pow']+=4; m['jmp']+=4
            if us.get('rec',u.noncombat_stat('rec'))>fs.get('rec',foe.noncombat_stat('rec')): m['jmp']+=3
        if has(u,'Fukunaga') and self.start_hp_pct(ctx,u)>=25:
            for s in ('pow','spd','def','rec'): m[s]+=5
        if has(u,'Yaku'):
            for s in ('qik','def','rec','spd','jmp'): m[s]+=u.visible_bonus(s)
        if has(u,'Kai'):
            m['rec']+=3
            if not initiated: m['def']+=5; m['rec']+=5
            if not initiated and any(a is not u and (
                (owns(a,'Tsuki — Tireless Taunter','A') and a.lane=='front' and foe.offense_key=='pow' and not has(foe,'Gao')) or
                (has(a,'Komi') and a.lane=='back' and foe.offense_key=='qik') or
                (has(a,'Iwaizumi') and foe.offense_key=='qik')
            ) for a in team.units) and not (ctx.override_targeting or ctx.save_triggered or ctx.kyotani_intercept):
                m['def']+=5; m['rec']+=5
        if has(u,'Asahi'):
            m['pow']+=min(8,1+2*u.actions_taken)
            if self.start_hp_pct(ctx,u)<=75: m['jmp']+=4
            if self.start_hp_pct(ctx,u)<=50: m['pow']+=6
        if has(u,'Daichi') and self.start_hp_pct(ctx,u)<=50:
            for s in ('pow','def','rec','jmp'): m[s]+=5
        if has(u,'Suga'):
            m['spd']-=5
            if fs.get('jmp',foe.noncombat_stat('jmp'))>us.get('jmp',u.noncombat_stat('jmp')):
                m['pow']+=3; m['def']+=3
        if has(u,'Tanaka') and initiated: m['pow']+=4; m['def']+=8
        if has(u,'Oikawa'):
            m['jmp']+=7
            if initiated: m['pow']+=5; m['jmp']+=5
        if has(u,'Iwaizumi') and not initiated: m['rec']+=6
        if has(u,'Kyotani') and initiated and (u.visible_buffs or u.has_positive_status()): m['pow']+=4; m['def']+=4
        if has(u,'Koganegawa') and not initiated: m['def']+=5; m['jmp']+=5
        if has(u,'Futakuchi') and foe.visible_debuffs: m['pow']+=5; m['def']+=5
        if has(u,'Goshiki') and initiated: m['pow']+=4; m['jmp']+=4
        if has(foe,'Tendo'): m['pow']-=3; m['qik']-=3
        if has(u,'Yamagata') and self.start_hp_pct(ctx,u)<=99: m['def']+=3; m['rec']+=3; m['jmp']+=3
        if has(u,'Reon'):
            if initiated: m['pow']+=4; m['jmp']+=4
            else: m['def']+=4; m['rec']+=4
        if has(u,'Teradomari') and initiated: m['pow']+=3; m['jmp']+=3
        if has(u,'Gao'):
            if initiated: m['pow']+=6
            else: m['def']+=4; m['jmp']+=4
        if has(u,'Korai'):
            if u.lane=='front': m['pow']+=4; m['def']+=4; m['jmp']+=4
            else: m['pow']+=4; m['rec']+=4; m['spd']+=4
        if has(u,'Kiryu','Reluctant Titan') and initiated: m['pow']+=6
        if has(u,'Kiryu','Last Hope') and initiated:
            if any(a is not u and a.lane==u.lane and a.character.position=='S' for a in team.units):
                m['pow']+=3; m['def']+=3; m['rec']+=3
            burden_bonus=u.burden_stacks+1
            m['pow']+=burden_bonus; m['def']+=burden_bonus; m['rec']+=burden_bonus
        if has(u,'Unnan') and not initiated: m['pow']+=0  # foe debuff handled below
        if has(u,'Daisho') and initiated: m['pow']+=4; m['spd']+=4

        if has(u,'Kageyama','Prodigious Talent'):
            m['pow']+=3; m['jmp']+=3
        if 'Open Play' in u.statuses:
            for stat in ('pow','qik','spd','def','rec','jmp'): m[stat]+=3

        # Enemy effects on this unit
        if has(foe,'Bokuto') and foe.visible_debuffs:
            m['def']-=1; m['rec']-=1
        if has(foe,'Ushijima'):
            m['pow']-=3; m['def']-=3
        if has(foe,'Kuroo'):
            m['pow']-=2; m['qik']-=2; m['jmp']-=2
        if has(foe,'Unnan') and initiated: m['pow']-=6; m['qik']-=6
        if has(foe,'Koganegawa') and initiated: m['pow']-=4; m['qik']-=4; m['jmp']-=4

        # External ally auras are disabled in Fukunaga's isolated duel.
        if self.external_skills_allowed(ctx):
            for a in team.units:
                if a is u: continue
                before=dict(m)
                if has(a,'Hinata','Miracle Maker'):
                    if self.support_target_lane(a,u)=='front': m['pow']+=3; m['qik']+=3; m['spd']+=3
                    else: m['def']+=3; m['rec']+=3
                if has(a,'Kuroo') and u.lane=='back': m['rec']+=4
                if has(a,'Nishinoya') and u.lane=='back': m['rec']+=4
                if has(a,'Washio') and u.visible_debuffs: m['def']+=3
                if has(a,'Komi') and u.visible_debuffs: m['rec']+=3
                if has(a,'Konoha') and u.visible_debuffs: m['jmp']+=3
                if owns(a,'Akaashi — Architect of Calm','B'):
                    for s in ('pow','qik','spd','def','rec','jmp'):
                        pen=abs(min(0,u.visible_penalty(s)))
                        m[s]+=2*pen
                if has(a,'Atsumu'): m['spd']+=self.turn+1
                if has(a,'Kita'):
                    m['def']+=2; m['rec']+=2
                    if not u.visible_buffs: m['pow']+=2; m['qik']+=2
                if has(a,'Osamu') and self.skill_spd(u,us)>self.skill_spd(foe,fs): m['jmp']+=4
                if has(a,'Yamamoto') and a.noncombat_stat('rec')>foe.noncombat_stat('rec'): m['jmp']+=3
                if has(a,'Kai'):
                    m['rec']+=3
                    if a.lane=='back' and u.lane=='front': m['def']+=3
                if has(a,'Oikawa'): m['jmp']+=7
                if has(a,'Kyotani'): m['pow']+=3
                if has(a,'Reon') and not initiated: m['def']+=3; m['rec']+=3
                if has(a,'Korai'):
                    if a.lane=='front' and self.support_target_lane(a,u)=='back': m['def']+=3; m['jmp']+=3
                    elif a.lane=='back' and self.support_target_lane(a,u)=='front': m['rec']+=3; m['spd']+=3
                if any(m.get(stat,0)!=before.get(stat,0) for stat in STATS):
                    ctx.temp_flags.setdefault('ally_stat_impacts',{}).setdefault(u.uid,set()).add((a.uid,'B' if owns(a,'Akaashi — Architect of Calm','B') or has(a,'Reon') else 'C'))
                if has(a,'Kai') and self.skill_enabled(a,'B') and self.received_targeting_redirect(ctx,u):
                    m['def']+=5; m['rec']+=5
                    ctx.temp_flags.setdefault('ally_stat_impacts',{}).setdefault(u.uid,set()).add((a.uid,'B'))
        # Usuri supports one ally, selected from previous-turn damage (Kiryu priority).
        for source in team.units:
            if has(source,'Usuri') and self.skill_enabled(source,'B') and self.source_allowed(ctx,source):
                allies = [ally for ally in team.units if ally is not source]
                kiryu = next((ally for ally in allies if has(ally,'Kiryu')), None)
                target = kiryu or (max(allies, key=lambda ally:self.previous_turn_damage.get(ally.uid,0)) if allies else None)
                if u is target:
                    amount = min(5,self.turn+2)
                    m['pow'] += amount; m['jmp'] += amount
                    if source is not u:
                        ctx.temp_flags.setdefault('ally_stat_impacts',{}).setdefault(u.uid,set()).add((source.uid,'B'))
        # Combat-local Kyotani intercept steroid
        if ctx.kyotani_intercept and u is ctx.attacker and has(u,'Kyotani'): m['jmp']+=8
        self.youth_mods(ctx,u,foe,us,fs,initiated,m)
        self.expansion_mods(ctx,u,foe,us,fs,initiated,m)
        self.equipment_mods(ctx,u,foe,initiated,m)
        if self.aran_signature(u):
            fatigue=u.statuses.get('Fatigue');n=int(fatigue.payload or 0) if fatigue else 0
            active=self._base_combat_stats(u,foe,ctx)
            visible=0 if 'spd' in ctx.temp_flags.get(('neutral_bonuses',u.uid),set()) else u.visible_bonus('spd')
            m['jmp']+=visible+m.positive_spd
        return m

    def ally_skill_impacts(self,ctx,u,stats=None):
        """Distinct source/slot pairs currently benefiting the unit; own skills/bonds excluded."""
        stats=stats or self.combat_stats(ctx)
        foe=ctx.defender if u is ctx.attacker else ctx.attacker
        impacts=set(ctx.temp_flags.get('ally_stat_impacts',{}).get(u.uid,set()))
        allowed={a.uid for a in self.team(u).units if a is not u and self.source_allowed(ctx,a)}
        # Visible bonuses count only if they survive this foe's neutralization.
        active=self._base_combat_stats(u,foe,ctx)
        fatigue=u.statuses.get('Fatigue')
        n=int(fatigue.payload or 0) if fatigue else 0
        fatigue_penalties={'spd':n,'jmp':n,'pow':max(n-1,0),'qik':max(n-1,0),'def':max(n-2,0),'rec':max(n-2,0)}
        for stat,mod in u.visible_buffs.items():
            if active[stat]==u.noncombat_stat(stat)-fatigue_penalties[stat]-self.expansion_bond_penalty(ctx,u): impacts.update(mod.sources)
        if u.barrier>0: impacts.update(u.barrier_sources)
        for status in u.statuses.values():
            if status.positive:
                impacts.update(source for source in status.sources if not status.source_expiries or status.source_expiries.get(source,0)>u.actions_taken)
        charge=u.statuses.get('AkaashiCharge')
        if charge: impacts.update((uid,'C') for uid in (charge.payload or []))
        for source in self.team(u).units:
            if source.uid not in allowed: continue
            if has(source,'Usuri') and self.skill_enabled(source,'A') and ctx.attacker is u and ctx.temp_flags.get('siphon'):
                impacts.add((source.uid,'A'))
            if has(source,'Kageyama','Crown of Precision') and ctx.attacker is u and self.team_hp_pct(u)<=75 and self.skill_spd(u,stats[u.uid])>=self.skill_spd(foe,stats[foe.uid])+3 and self.followup(ctx,u,foe,True):
                impacts.add((source.uid,'B'))
            if has(source,'Atsumu') and self.skill_enabled(source,'B') and self.named_buff_active(ctx,u,'Excellence') and self.skill_spd(u,stats[u.uid])>self.skill_spd(foe,stats[foe.uid]): impacts.add((source.uid,'B'))
            if has(source,'Iwaizumi') and ctx.temp_flags.get('offensive_crit_uid')==u.uid and not self.crits_disabled(ctx) and not has(foe,'Kanoka'): impacts.add((source.uid,'C'))
        return {(uid,slot) for uid,slot in impacts if uid in allowed and slot in ('U','A','B','C')}

    # ---------- permissions / followups ----------
    def can_counter(self, ctx, defender, attacker, stats=None):
        if attacker is ctx.attacker and ctx.temp_flags.get('kunimi_full_power')==3:return False
        if ctx.attacker is attacker and self.lev_signature(attacker):
            st=stats or self.combat_stats(ctx)
            if self.skill_spd(attacker,st[attacker.uid])>self.skill_spd(defender,st[defender.uid]):return False
        if 'Cannot Counter' in defender.statuses: return False
        if ctx.attacker is attacker and self.expansion_memory[attacker.uid].get('initiations',{}).get(self.turn,0)>=2 and any(a.name=='Akifumi' and self.source_allowed(ctx,a) for a in self.team(attacker).units):return False
        if 'Intimidation' in attacker.statuses and ctx.attacker is attacker: return False
        if has(attacker,'Kiryu','Last Hope') and ctx.attacker is attacker and defender.character.position in ('MB','Li'):
            st=stats or self.combat_stats(ctx)
            if st[attacker.uid]['pow']>=st[defender.uid][defender.offense_key]+3: return False
        if has(attacker,'Lev') and attacker.offense_key=='qik' and defender.offense_key=='qik':
            st=stats or self.combat_stats(ctx)
            if self.skill_spd(attacker,st[attacker.uid])>self.skill_spd(defender,st[defender.uid]): return False
        if has(defender,'Lev') and attacker.offense_key=='qik' and defender.offense_key=='qik':
            st=stats or self.combat_stats(ctx)
            if self.skill_spd(defender,st[defender.uid])>self.skill_spd(attacker,st[attacker.uid]): return False
        universal = (defender.char_id==GRINCH and ctx.temp_flags.get(('gifts',attacker.uid),0)>=3) or self.nisekyu_counter(ctx,defender) or (defender.title=='Kings of the Playground' and self.skill_enabled(defender,'A')) or any(has(defender,n) for n in ('Hirugami','Kuroo','Yaku','Daichi','Yamagata'))
        if has(defender,'Nishinoya'): universal=True
        if has(defender,'Tendo'):
            st=stats or self.combat_stats(ctx)
            if self.skill_spd(defender,st[defender.uid])>self.skill_spd(attacker,st[attacker.uid]): universal=True
        if has(defender,'Kosuke'): universal=True
        if has(defender,'Nozawa'):
            st=stats or self.combat_stats(ctx)
            if st[defender.uid]['rec']>st[attacker.uid]['rec']: universal=True
        if defender.lane=='front' and defender.character.school=='Date Tech':
            for ally in self.team(defender).units:
                if ally is not defender and has(ally,'Kosuke') and self.source_allowed(ctx,ally):
                    universal=True
        return universal or defender.offense_key==attacker.offense_key

    def attacks_twice(self,ctx,u):
        if has(u,'Sakusa'):return u is ctx.attacker and bool(ctx.temp_flags.get('sakusa_twice:'+u.uid))
        if has(u,'Suga'): return True
        if has(u,'Hinata','Wings of Dawn') and self.allied(u,'Kageyama'): return True
        return False

    def followup(self,ctx,u,foe,initiated,check_grant=False):
        if u.char_id==ACE and not check_grant:return False
        st=self.combat_stats(ctx); us,fs=st[u.uid],st[foe.uid]
        guaranteed=has(u,'Kageyama','Prodigious Talent') and initiated and len(self.distinct_bonuses(ctx,u,st))>=4
        guaranteed=guaranteed or (u is ctx.attacker and bool(ctx.temp_flags.get('sakusa_followup:'+u.uid)))
        guaranteed=guaranteed or self.nisekyu_promise(ctx,u)
        prevented=False
        if has(u,'Hinata','Wings of Dawn') and not self.allied(u,'Kageyama') and self.skill_spd(u,us)>=self.skill_spd(foe,fs)+5: guaranteed=True
        if has(u,'Nishinoya') and not initiated and self.skill_spd(u,us)>=self.skill_spd(foe,fs)+5: guaranteed=True
        if u.char_id==TWINS and initiated and self.skill_spd(u,us)>self.skill_spd(foe,fs):guaranteed=True
        if has(u,'Osamu') and initiated and self.skill_spd(u,us)>self.skill_spd(foe,fs): guaranteed=True
        if has(u,'Bokuto') and initiated: guaranteed=True
        if has(u,'Akagi') and False: pass
        if has(u,'Asahi') and self.start_hp_pct(ctx,u)<=25: guaranteed=True
        if has(u,'Koganegawa') and not initiated and self.start_hp_pct(ctx,u)<=75: guaranteed=True
        if has(u,'Daisho') and ctx.temp_flags.get(f'{u.uid}:daisho_followup'): guaranteed=True
        if has(u,'Takeru') and fs['def']+fs['rec']>us['def']+us['rec']: guaranteed=True
        if has(u,'Kiryu','Last Hope') and initiated and u.burden_stacks>=3 and self.can_counter(ctx,foe,u,st): guaranteed=True
        if 'Charged' in u.statuses: guaranteed=True
        if 'Fun Memory' in u.statuses and not initiated and self.start_hp_pct(ctx,u)>=25:guaranteed=True
        if initiated and self.gear(foe,'open_guard'):guaranteed=True
        if initiated and self.gear(u,'last_rally') and self.start_hp_pct(ctx,u)<=50 and self.can_counter(ctx,foe,u,st):guaranteed=True
        if self.gear(u,'flashy_new_shoes') and not initiated and self.start_hp_pct(ctx,u)>=75 and self.can_counter(ctx,u,foe,st):guaranteed=True
        # Kageyama aura
        for a in self.team(u).units:
            if has(a,'Kageyama','Crown of Precision') and a is not u and self.source_allowed(ctx,a) and self.team_hp_pct(u)<=75 and initiated and self.skill_spd(u,us)>=self.skill_spd(foe,fs)+3:
                guaranteed=True
        # Shirabu high-HP lock
        if check_grant:return guaranteed
        if (has(u,'Shirabu') or has(foe,'Shirabu')):
            shir= u if has(u,'Shirabu') else foe
            if self.start_hp_pct(ctx,shir)>=50: prevented=True
        # Aone prevents foe followup when Def threshold met
        if has(foe,'Aone') and st[foe.uid]['def']>=us['def']+3: prevented=True
        if has(ctx.defender,'Nozawa'): prevented=True
        if self.echigo_followup_support(ctx,u): prevented=False
        if self.lev_signature(u) and self.skill_spd(u,us)>self.skill_spd(foe,fs):prevented=False
        if self.lev_signature(foe) and self.skill_spd(foe,fs)>self.skill_spd(u,us):guaranteed=False
        # Futakuchi neutralizes guaranteed followup on penalized foe (not hard prevention)
        if has(foe,'Futakuchi') and u.visible_debuffs: guaranteed=False
        if self.gear(u,'rigorous_film_study') or self.gear(foe,'rigorous_film_study'):guaranteed=False
        return guaranteed and not prevented

    def desperation(self,ctx,u):
        if u.char_id==TWINS and ctx.attacker is u:
            stats=self.combat_stats(ctx)
            if self.skill_spd(u,stats[u.uid])>self.skill_spd(ctx.defender,stats[ctx.defender.uid]):return True
        return (has(u,'Osamu') and self.start_hp_pct(ctx,u)<=75) or (ctx.attacker is u and ctx.defender.title=='Kings of the Playground' and self.skill_enabled(ctx.defender,'A'))

    def vantage(self,ctx,u,foe):
        return ((has(u,'Suga') and self.start_hp_pct(ctx,u)<=75) or (has(u,'Ezota') and self.start_enemy_hp_pct(ctx,u)<=75)) and self.can_counter(ctx,u,foe)

    # ---------- Ultimate helpers ----------
    def ultimates_suppressed(self,ctx):
        return has(ctx.attacker,'Fukunaga') or has(ctx.defender,'Fukunaga')

    @effect_owner
    def trigger_ultimate(self,u:BattleUnit,ctx:CombatContext|None,kind:str):
        if not self.skill_enabled(u,'U'):return False
        if u.cd!=0 or 'UltimateDisabled' in u.statuses: return False
        if ctx and self.ultimates_suppressed(ctx): return False
        u.cd=u.max_cd; u.ult_triggered_this_combat=True
        self._log(f'{self._unit_label(u)} triggers {u.character.abilities["U"].name or "Ultimate"}!')
        # External reactions to an Ultimate trigger.
        self.equipment_ultimate(u)
        if ctx and u is ctx.attacker and kind in ('offense','defense'):
            ctx.temp_flags['initiator_ultimate']=u.uid
        if ctx:
            for a in self.team(u).units:
                if has(a,'Daichi') and (kind not in ('offense','defense') or self.source_allowed(ctx,a)):
                    for ally in self.team(u).units: ally.clear_debuffs()
        # Shirabu recurring cooldown on designated ally occurs after reset.
        for a in self.team(u).units:
            if has(a,'Shirabu') and a.designated_uid==u.uid and (not ctx or kind not in ('offense','defense') or self.source_allowed(ctx,a)):
                u.cd=max(0,u.cd-1)
        # Character-specific reaction statuses.
        if has(u,'Atsumu') and ctx:
            foe=ctx.defender if u is ctx.attacker else ctx.attacker
            foe.add_status('UltimateDisabled',False,end_turn=self.turn)
        if has(u,'Yamagata'):
            u.add_buff('def',4); u.add_buff('rec',4)
        if has(u,'Teradomari'):
            foes=self.enemy_team(u).units
            target=min(foes,key=lambda x:x.noncombat_stat('def')+x.noncombat_stat('rec'))
            target.add_status('Hunted',False,end_turn=self.turn)
        if has(u,'Kiryu','Reluctant Titan'):
            foes=self.enemy_team(u).units
            target=max(foes,key=lambda x:x.noncombat_stat('def')+x.noncombat_stat('rec'))
            target.add_status('Exposed',False,through_next_action=True)
        return True

    def offensive_ult_ready(self,u,foe,ctx):
        if u.char_id==MARIKA:return False
        if u.cd!=0 or 'UltimateDisabled' in u.statuses or self.ultimates_suppressed(ctx): return False
        if owns(u,SANTA,'U') or (u.char_id==QUARTET and not (u.card and u.card.inherited and 'U' in u.card.inherited)):return False
        if u.title=='Young Emperor' or u.name=='Semi' or u.char_id==WALL:return False
        # Postcombat/save/defensive Ultimates do not trigger on own attack.
        if u.name in ('Echigo','Watari','Ezota','Himekawa','Akifumi'): return False
        if has(u,'Kageyama') or has(u,'Bokuto') or has(u,'Fukunaga') or has(u,'Tendo'): return False
        if has(u,'Nishinoya') or has(u,'Hirugami') or has(u,'Konoha') or has(u,'Kyotani'): return False
        if has(u,'Hinata','Miracle Maker') or has(u,'Kita') or has(u,'Yaku') or has(u,'Unnan') or has(u,'Yamagata') or has(u,'Kosuke'): return False
        if has(u,'Takeru'):
            st=self.combat_stats(ctx)
            return self.skill_spd(u,st[u.uid])>=self.skill_spd(foe,st[foe.uid])-4
        return True

    def defensive_ult_ready(self,u,attacker,ctx):
        if u.cd!=0 or 'UltimateDisabled' in u.statuses or self.ultimates_suppressed(ctx): return False
        if u.char_id in (WALL,MARIKA):return True
        if has(u,'Hinata','Miracle Maker') or has(u,'Kita') or has(u,'Yaku') or has(u,'Yamagata'): return True
        if has(u,'Unnan'): return attacker.offense_key=='qik'
        if has(u,'Kosuke') or has(u,'Ezota'): return True
        if has(u,'Takeru'):
            st=self.combat_stats(ctx)
            return self.skill_spd(u,st[u.uid])>=self.skill_spd(attacker,st[attacker.uid])-4
        return False

    # ---------- damage helpers ----------
    def charge_delta(self,ctx,u,foe,is_attacking):
        delta=1
        st=self.combat_stats(ctx)
        # These accelerate the unit per combat hit while the condition is active.
        if has(u,'Hinata','Miracle Maker') and ctx.defender is u: delta+=1
        if u.char_id==GRINCH and ctx.defender is u:delta+=1
        if has(u,'Kuroo') and ctx.defender is u: delta+=1
        if owns(u,'Tsuki — Tireless Taunter','B') and self.start_hp_pct(ctx,u)>=50: delta+=1
        if has(u,'Tenma Udai') and self.skill_spd(u,st[u.uid])>self.skill_spd(foe,st[foe.uid]): delta+=1
        # These explicitly accelerate only the unit's own attacks.
        if is_attacking:
            if has(u,'Lev') and self.skill_spd(u,st[u.uid])>self.skill_spd(foe,st[foe.uid]): delta+=1
            if u.char_id==TWINS and u is ctx.attacker and self.skill_spd(u,st[u.uid])>self.skill_spd(foe,st[foe.uid]):delta+=1
            if has(u,'Atsumu') and self.skill_spd(u,st[u.uid])>self.skill_spd(foe,st[foe.uid]): delta+=1
            if has(u,'Kyotani') and st[u.uid]['pow']>st[foe.uid]['pow']: delta+=1
            if 'AkaashiCharge' in u.statuses: delta+=1
        # Guard-type effects from opponent / allies.
        if u.title=='King of the Lost Court' and ctx.defender is u and self.skill_enabled(u,'B'):delta+=1
        acceleration=delta-1
        if owns(foe,'Tsuki — Tireless Taunter','B') and self.start_hp_pct(ctx,foe)>=50: delta-=1
        if has(foe,'Konoha') and ctx.defender is foe: delta-=1
        if has(foe,'Iwaizumi') and ctx.defender is foe: delta-=1
        if self.external_skills_allowed(ctx):
            for a in self.team(foe).units:
                if has(a,'Reon') and a is not foe and ctx.attacker is u: delta-=1
        guard=1+acceleration-delta
        acceleration,guard=self.expansion_charge(ctx,u,foe,is_attacking,acceleration,guard)
        return self.equipment_charge(ctx,u,foe,is_attacking,acceleration,guard,st)

    def crit_multiplier(self,ctx,u):
        if any(has(a,'Iwaizumi') and self.source_allowed(ctx,a) for a in self.team(u).units): return 1.5
        return 1.2

    def crits_disabled(self,ctx):
        return has(ctx.attacker,'Fukunaga') or has(ctx.defender,'Fukunaga')

    def resolve_hit(self,ctx,attacker,defender,*,followup=False,hit_index=0):
        if self.team(defender).hp<=0: return
        attacker.ult_triggered_this_combat = attacker.ult_triggered_this_combat
        defender.ult_triggered_this_combat = defender.ult_triggered_this_combat

        present=attacker.statuses.pop('Present',None)
        gift_damage=10 if present and attacker.cd==0 else 0
        if present:attacker.cd=max(0,attacker.cd-1)
        # Unnan delays the initiating foe's first ready offensive Ultimate.
        if has(defender,'Unnan') and ctx.defender is defender and attacker.uid not in ctx.first_attack_by:
            st=self.combat_stats(ctx)
            if st[defender.uid]['def']>=st[attacker.uid]['def'] and self.offensive_ult_ready(attacker,defender,ctx):
                self.inflict_cooldown(defender,attacker)
        ctx.first_attack_by.add(attacker.uid)
        off_trigger=False; def_trigger=False
        temp={}
        if self.offensive_ult_ready(attacker,defender,ctx):
            daisho_penalty=any(mod.value<0 for mod in defender.visible_debuffs.values())
            # Suga's Pow/Jmp+12 is part of the Ultimate payload and therefore affects live checks/crit.
            if has(attacker,'Suga'): temp[attacker.uid]={'pow':12,'jmp':12}
            off_trigger=self.trigger_ultimate(attacker,ctx,'offense')
            if has(attacker,'Usuri') and off_trigger:
                defender.barrier = 0
                defender.add_status('Heal Block',False,through_next_action=True)
                if defender is ctx.original_actor and 'Heal Block' in defender.statuses:
                    defender.statuses['Heal Block'].expires_after_action = defender.actions_taken + 2
            if has(attacker,'Daisho') and off_trigger and daisho_penalty: ctx.temp_flags[f'{attacker.uid}:daisho_followup']=True
        if self.defensive_ult_ready(defender,attacker,ctx):
            def_trigger=self.trigger_ultimate(defender,ctx,'defense')

        heist=off_trigger and attacker.char_id==GRINCH
        if heist:
            stolen=min(30,sum(mod.value for mod in defender.visible_buffs.values()))
            ctx.temp_flags['heist',attacker.uid]=True
            held=defender.visible_buffs
            defender.visible_buffs={}
            try:stats=self.combat_stats(ctx,temp)
            finally:defender.visible_buffs=held
        else:stats=self.combat_stats(ctx,temp)
        a=stats[attacker.uid]; d=stats[defender.uid]
        for source in self.wall_sources(ctx,defender,'B',d):
            ctx.temp_flags.setdefault('wall_attacked',{}).setdefault(source.uid,set()).add((defender.uid,attacker.uid))
        attack_stat=a[attacker.offense_key]
        def_stat=d['def'] if attacker.offense_key=='pow' else d['rec']

        # Adaptive defense selection.
        adaptive = has(attacker,'Suna') or has(attacker,'Akagi') or (has(attacker,'Aone') and defender.offense_key=='pow') or self.equipment_adaptive(attacker)
        if has(defender,'Hirugami'):
            if attacker.offense_key=='qik': def_stat=d['def']
            adaptive=False
        if adaptive: def_stat=min(d['def'],d['rec'])

        # Crit check comes before percentage transformations.
        offensive_crit=defensive_crit=False
        if not self.crits_disabled(ctx):
            diff=a['jmp']-d['jmp']
            rate=int(GAME_CONFIG['battle']['crit_per_jmp_difference_percent'])
            off_chance=min(100,max(0,diff)*rate+self.critical_bonus(attacker)+self.youth_crit_bonus(attacker))
            def_chance=min(100,max(0,-diff)*rate+self.critical_bonus(defender)+self.youth_crit_bonus(defender))
            if off_chance>0 and self.rng.random()<off_chance/100:
                offensive_crit=True
                if not has(defender,'Kanoka'): attack_stat=floori(attack_stat*self.crit_multiplier(ctx,attacker))
                attacker.crits+=1
            if (not offensive_crit or self.youth_crit_bonus(attacker)>0 or self.youth_crit_bonus(defender)>0) and def_chance>0 and self.rng.random()<def_chance/100:
                defensive_crit=True
                if not has(attacker,'Kanoka'): def_stat=floori(def_stat*1.2)

        if defensive_crit:
            ctx.temp_flags.setdefault('defensive_crit_uids',set()).add(defender.uid)
        self.anchor_critical(ctx,attacker,defender,defensive_crit)
        critical_unit=attacker if offensive_crit else defender if defensive_crit else None
        if critical_unit is not None:
            ctx.temp_flags.setdefault('critical_unit_uids',set()).add(critical_unit.uid)
        if offensive_crit:
            ctx.temp_flags.setdefault('offensive_crit_uids',set()).add(attacker.uid)

        ctx.temp_flags['offensive_crit_uid']=attacker.uid if offensive_crit else None

        # Defense penetration / replacement.
        penetration=0.0
        if off_trigger:
            if attacker.name in ('Nozawa','Maruyama'): penetration=max(penetration,0.50)
            if has(attacker,'Hinata','Wings of Dawn'): penetration=max(penetration,0.30)
            if attacker.char_id==TWINS:penetration=max(penetration,.30)
            if has(attacker,'Kuroo'): penetration=max(penetration,0.50)
            if has(attacker,'Sakusa'): penetration=max(penetration,0.50)
            if has(attacker,'Osamu'): penetration=max(penetration,0.70 if self.allied(attacker,'Atsumu') else 0.50)
            if has(attacker,'Aran'): penetration=max(penetration,0.30)
            if has(attacker,'Yamamoto'): penetration=max(penetration,0.20)
            if has(attacker,'Iwaizumi'): penetration=max(penetration,0.30)
            if has(attacker,'Kiryu','Reluctant Titan'): penetration=max(penetration,0.50)
            if has(attacker,'Tenma Udai'): penetration=max(penetration,0.30)
            if has(attacker,'Kanoka'): penetration=max(penetration,0.60)
        if has(attacker,'Goshiki') and self.start_enemy_hp_pct(ctx,attacker)<=75: penetration=max(penetration,0.25)
        if has(attacker,'Korai') and attacker.lane=='back' and self.skill_spd(attacker,a)>self.skill_spd(defender,d): penetration=max(penetration,0.20)
        if 'Open Play' in attacker.statuses: penetration=max(penetration,0.20)
        if off_trigger and attacker.title in ('Old Friend','Kings of the Playground'):penetration=max(penetration,.30)
        if off_trigger and attacker.char_id==CHITOGE and self.has_key(attacker):penetration=max(penetration,.30)
        effective_def=floori(def_stat*(1-penetration))
        if off_trigger and has(attacker,'Matsukawa'): attack_stat=floori(attack_stat*1.5)
        attack_power_before_def=attack_stat
        raw=max(0,attack_power_before_def-effective_def)

        bonus=self.expansion_damage_bonus(ctx,attacker,stats)+self.anchor_damage_bonus(ctx,attacker,stats)
        if self.lev_signature(attacker):bonus+=max(0,floori(a['qik']*.15))
        if off_trigger and has(attacker,'Iizuna'):bonus+=max(0,floori(a['rec']*.8))
        if self.gear(attacker,'firm_contact') and hit_index==0:bonus+=3
        if off_trigger and self.gear(attacker,'ultimate_impact'):bonus+=attacker.max_cd*4
        if has(attacker,'Kageyama','Prodigious Talent') and len(self.distinct_bonuses(ctx,attacker,stats))>=6: bonus+=5
        if 'Open Play' in attacker.statuses and attacker.name=='Hinata': bonus+=floori(a['spd']*0.15)
        if has(attacker,'Tenma Udai') and self.skill_spd(attacker,a)>self.skill_spd(defender,d): bonus+=5
        if has(attacker,'Kosuke'):
            bonus+=sum(1 for ally in self.team(attacker).units if ally is not attacker and
                       (stats[ally.uid]['def']>stats[ally.uid]['rec'] if ally.uid in stats else
                        ally.noncombat_stat('def')>ally.noncombat_stat('rec')))
        # Always-on / live bonus damage.
        for ally in self.team(attacker).units:
            if has(ally,'Atsumu') and self.skill_enabled(ally,'B') and self.named_buff_active(ctx,attacker,'Excellence') and self.source_allowed(ctx,ally) and self.skill_spd(attacker,a)>self.skill_spd(defender,d):
                bonus+=floori((self.skill_spd(attacker,a)-self.skill_spd(defender,d))*0.70)
        if has(attacker,'Yamamoto'):
            fatigue=defender.statuses.get('Fatigue'); n=int(fatigue.payload or 0) if fatigue else 0
            bonus+=min(14,3*n)
        if has(attacker,'Kiryu','Reluctant Titan') and ctx.attacker is attacker:
            bonus+=floori(d['def']*0.30)
        if has(attacker,'Bokuto') and ctx.attacker is attacker:
            impacts=self.ally_skill_impacts(ctx,attacker,stats)
            bonus+=min(10,2*len(impacts))
            self._log(f'{self._unit_label(attacker)} A: {len(impacts)} active ally skills, +{min(10,2*len(impacts))} damage.')
        bonus+=self.youth_damage_bonus(ctx,attacker,stats)
        if off_trigger and attacker.title=='Furious Upstart':bonus+=floori(a['spd']*.30)
        if 'Exposed' in defender.statuses: bonus+=5
        if attacker.stored_attack_bonus:
            bonus+=attacker.stored_attack_bonus
            attacker.stored_attack_bonus=0
        if ctx.next_attack_bonus.get(attacker.uid,0):
            bonus+=ctx.next_attack_bonus.pop(attacker.uid)

        # Ultimate bonus damage / stat-scaling.
        damage_mult=1.2 if self.gear(attacker,'block_breaker') and defender.character.position=='MB' else 1.0
        neutralize_percent_dr=(has(attacker,'Kiryu','Last Hope') and ctx.attacker is attacker and attacker.burden_stacks>=5)
        if off_trigger:
            if owns(attacker,KUNIMI,'U'):
                damage_mult*=1.5
            if attacker.title=='King of the Lost Court':damage_mult*=2.5
            if has(attacker,'Shibayama'): damage_mult*=1.5
            if has(attacker,'Atema'): bonus+=floori(a['def']*.5)
            if has(attacker,'Ushijima'):
                attack_power_before_def=floori(attack_stat*1.5); raw=max(0,attack_power_before_def-effective_def)
            if has(attacker,'Lev'): damage_mult*=1.5
            if has(attacker,'Suna'): bonus+=floori(a['spd']*0.40)+10
            if has(attacker,'Aone'): bonus+=floori(a['def']*0.50)
            if has(attacker,'Washio'): bonus+=floori(a['def']*0.80)
            if has(attacker,'Komi'): bonus+=floori(a['rec']*0.80)
            if has(attacker,'Usuri'): bonus+=floori(a['pow']*0.50)
            if has(attacker,'Atsumu'): bonus+=15 if self.allied(attacker,'Osamu') else 10
            if has(attacker,'Akagi'): damage_mult*=1.5
            if has(attacker,'Yamamoto'): bonus+=floori(a['pow']*0.10); neutralize_percent_dr=True
            if has(attacker,'Kai'): bonus+=floori(a['rec']*0.50)
            if has(attacker,'Asahi'): bonus+=floori(a['pow']*0.30)
            if has(attacker,'Suga'): damage_mult*=1.10
            if has(attacker,'Tanaka'): damage_mult*=1.5
            if has(attacker,'Oikawa'): damage_mult*=2.5
            if has(attacker,'Koganegawa'): bonus+=floori(a['def']*0.50)
            if has(attacker,'Futakuchi'): bonus+=15+(10 if defender.visible_debuffs else 0)
            if has(attacker,'Goshiki'):
                ep=self.enemy_hp_pct(attacker); bonus+=30 if ep<=50 else 20 if ep<=75 else 10
            if has(attacker,'Reon') or owns(attacker,'Kenma — Max Level Gamer','U'): bonus+=floori(a['rec']*0.50)
            if has(attacker,'Teradomari'):
                attack_power_before_def=floori(attack_stat*1.30); raw=max(0,attack_power_before_def-effective_def)
            if has(attacker,'Gao'): bonus+=floori(a['def']*0.80)
            if has(attacker,'Korai'): bonus+=floori((a['jmp'] if attacker.lane=='front' else a['spd'])*0.40)
            if has(attacker,'Kiryu','Reluctant Titan'): bonus+=10
            if has(attacker,'Kiryu','Last Hope'): bonus+=25+(10 if defensive_crit else 0)
            if has(attacker,'Daisho'): bonus+=15
            if has(attacker,'Takeru'): bonus+=floori(a['spd']*0.15)
        elif has(attacker,'Takeru') and not self.ultimates_suppressed(ctx) and (attacker.cd==0 or attacker.ult_triggered_this_combat) and self.skill_spd(attacker,a)>=self.skill_spd(defender,d)-4:
            bonus+=floori(a['spd']*0.15)

        if off_trigger and attacker.char_id==CHITOGE:damage_mult*=1.5
        if off_trigger and attacker.char_id==TSUGUMI:bonus+=floori(a['spd']*.40)
        neutralize_percent_dr=neutralize_percent_dr or self.nisekyu_promise(ctx,attacker)
        bonus+=gift_damage
        if heist:bonus+=15+stolen
        if attacker.char_id==ACE:
            if self.ace_hit.get(attacker.uid)!=self.turn:
                bonus+=a['jmp']//5
                self.ace_hit[attacker.uid]=self.turn
            if off_trigger:damage_mult*=2
        if attacker.char_id==TWINS and off_trigger:
            bonus+=floori(.4*a['spd'])
            neutralize_percent_dr=True
        if attacker is ctx.attacker and not followup and not hit_index and any(
            owns(u,SANTA,'B') and self.skill_enabled(u,'B') and self.source_allowed(ctx,u) for u in self.team(attacker).units):
            multi=self.attacks_twice(ctx,attacker) or self.followup(ctx,attacker,defender,True)
            damage_mult*=1.20 if multi else 1.35
        potential_damage=floori((attack_power_before_def+bonus)*damage_mult)
        damage=floori((raw+bonus)*damage_mult)
        if off_trigger and attacker is ctx.attacker and owns(attacker,KUNIMI,'U') and ctx.temp_flags.get('kunimi_full_power'):damage+=10

        pre_reduction=damage
        opening=ctx.temp_flags.get('open_net',0) if attacker is ctx.attacker else 0
        # Percentage damage reduction.
        drs=[];wall_dr_index=None
        if has(defender,'Hinata','Miracle Maker') and self.skill_spd(defender,d)>self.skill_spd(attacker,a):
            drs.append(min(0.40,(self.skill_spd(defender,d)-self.skill_spd(attacker,a))*0.04))
        first_attack_action = attacker.attacks_this_combat == 0
        if has(defender,'Komi') and self.start_hp_pct(ctx,defender)>=50 and self.followup(ctx,attacker,defender,True) and first_attack_action:
            drs.append(0.50)
        if has(defender,'Korai') and defender.lane=='front' and d['jmp']>a['jmp'] and first_attack_action:
            drs.append(0.30)
            if hit_index==0: ctx.next_attack_bonus[defender.uid]=ctx.next_attack_bonus.get(defender.uid,0)+5
        if defender.title=='Kings of the Playground' and ctx.defender is defender and self.skill_enabled(defender,'A') and self.followup(ctx,attacker,defender,True):drs.append(.30)
        ultimate_start=len(drs)
        if def_trigger:
            if defender.char_id==WALL:wall_dr_index=len(drs);drs.append(.40)
            if defender.char_id==MARIKA:drs.append(.40)
            if has(defender,'Ezota'): drs.append(0.30)
            if has(defender,'Hinata','Miracle Maker'): drs.append(0.30)
            if has(defender,'Kita'): drs.append(0.30)
            if has(defender,'Yaku'): drs.append(0.40)
            if has(defender,'Unnan'): drs.append(0.55)
            if has(defender,'Takeru'): drs.append(0.40)
            if has(defender,'Kosuke'): drs.append(0.40)
        ultimate_end=len(drs)
        if offensive_crit and has(defender,'Washio') and d['def']>a['def']:
            drs.append(min(0.40,(d['def']-a['def'])*0.04))
        if offensive_crit and any(has(source,'Kanbayashi') and source.lane==defender.lane and self.source_allowed(ctx,source)
                                  for source in self.team(defender).units):
            drs.append(0.30)
        item_dr=self.equipment_hit_reduction(ctx,attacker,defender)
        if item_dr:drs.append(item_dr)
        receiving=self.anchor_receiving(ctx,attacker,defender,stats)
        if receiving and followup:drs.append(.30)
        if 'Inspiration' in attacker.statuses:
            drs=[dr if ultimate_start<=index<ultimate_end else dr*.5 for index,dr in enumerate(drs)]
        if opening>=4:drs=[dr if ultimate_start<=index<ultimate_end else dr*.5 for index,dr in enumerate(drs)]
        if 'Perfect Window' in attacker.statuses or (attacker.char_id==ACE and off_trigger):
            drs=drs[ultimate_start:ultimate_end]
            if wall_dr_index is not None:wall_dr_index-=ultimate_start
        if neutralize_percent_dr: drs=[]
        for index,dr in enumerate(drs):
            reduced=floori(damage*(1-dr))
            if index==wall_dr_index:
                prevented=ctx.temp_flags.setdefault('wall_prevented',{})
                prevented[defender.uid]=prevented.get(defender.uid,0)+damage-reduced
            damage=reduced

        # Flat reduction.
        flat=self.expansion_flat_reduction(ctx,defender,attacker,stats)
        if receiving:flat+=max(0,floori(d['rec']*.15))
        if def_trigger and has(defender,'Yaku'): flat+=5
        if def_trigger and has(defender,'Unnan'): flat+=5
        if has(defender,'Koganegawa') and ctx.defender is defender and d['jmp']>a['jmp']:
            flat+=floori(d['def']*0.10)
        flat+=self.roster_flat_reduction(ctx,defender,d,flat)
        remaining=50 if attacker.char_id==TWINS else 100-20*self.responsibility[attacker.uid] if attacker.char_id==ACE else 100
        flat=flat*remaining*(100-15*opening)//10000
        damage=max(0,damage-flat)
        if attacker is ctx.attacker:
            ctx.temp_flags['blocked']=ctx.temp_flags.get('blocked',0)+pre_reduction-damage
        if def_trigger and has(defender,'Yamagata'): damage=1

        # Barrier is tied to the targeted/defending unit but protects team HP.
        if defender.barrier>0 and damage>0:
            absorbed=min(defender.barrier,damage); defender.barrier-=absorbed; damage-=absorbed
        t=self.team(defender); self.damage_team(t,damage)
        attacker.attacks_made += 1
        defender.attacks_tanked += 1
        attacker.damage_dealt+=damage; defender.damage_taken+=damage
        defender.damage_mitigated += max(0, potential_damage - damage)
        crit_label=' CRIT' if offensive_crit else ' [DEF CRIT]' if defensive_crit else ''
        self._log(f'{self._unit_label(attacker)} → {self._unit_label(defender)}: {damage} damage{crit_label}. ({t.hp}/{t.max_hp} defending team HP)')

        # Post-damage Ultimate healing/effects.
        if off_trigger:
            if has(attacker,'Shirabu') or owns(attacker,'Tsuki — Tireless Taunter','U'): self.heal_team(attacker,floori(damage*0.50))
            if has(attacker,'Kuroo'): self.heal_team(attacker,floori(damage*0.50))
            if has(attacker,'Sakusa'): self.heal_team(attacker,floori(damage*0.50))
            if owns(attacker,'Akaashi — Architect of Calm','U'): self.heal_team(attacker,floori(damage*0.30))
            if has(attacker,'Kai'): self.heal_team(attacker,floori(damage*0.30))
            if has(attacker,'Daichi'): self.heal_team(attacker,floori(damage*0.50))
            if has(attacker,'Kanoka'): self.heal_team(attacker,floori(damage*0.60))
            if has(attacker,'Kanbayashi'): self.heal_team(attacker,floori(a['rec']*0.75))
        if off_trigger and attacker.char_id==KOSAKI:self.heal_team(attacker,damage//2)
        if off_trigger and attacker.title=='Kings of the Playground':self.heal_team(attacker,floori(damage*.30))
        if attacker.title=='Furious Upstart' and self.skill_enabled(attacker,'B'):self.heal_team(attacker,max(0,a['spd']-d['spd']))
        if def_trigger and has(defender,'Kosuke'): self.heal_team(defender,10)
        if def_trigger and has(defender,'Hinata','Miracle Maker') and defender.lane=='back':
            defender.stored_attack_bonus+=floori(d['spd']*0.40)

        self.expansion_hit_result(ctx,attacker,defender,damage,offensive_crit,off_trigger,def_trigger)
        self.anchor_ultimate_result(ctx,attacker,defender,off_trigger)
        self.sakusa_hit_result(ctx,attacker,defender,offensive_crit,followup=followup)

        # Oikawa crit reward happens only if an offensive crit dealt damage.
        if offensive_crit and damage>0:
            for ally in self.team(attacker).units:
                if has(ally,'Oikawa') and self.source_allowed(ctx,ally):
                    key=(self.turn,attacker.uid); cap=2 if attacker is ally else 1
                    if self.crit_reward_used[key]<cap:
                        attacker.cd=max(0,attacker.cd-1); self.crit_reward_used[key]+=1

        # Cooldown charge after the hit. Triggering side does not also charge from that hit.
        if not off_trigger:
            attacker.cd=max(0,attacker.cd-self.charge_delta(ctx,attacker,defender,True))
        if not def_trigger:
            defender.cd=max(0,defender.cd-self.charge_delta(ctx,defender,attacker,False))

        # Reactions resolve after this hit. They can prime a later hit, never the same hit.
        if offensive_crit and has(attacker,'Tenma Udai') and ctx.attacker is attacker:
            for foe in self.enemy_team(attacker).units: foe.add_debuff('def',-6)
        critical_unit=attacker if offensive_crit else defender if defensive_crit else None
        if critical_unit is not None:
            self._kanoka_critical_reaction(ctx,critical_unit)

    def _kanoka_critical_reaction(self,ctx,critical_unit):
        for unit in self.enemy_team(critical_unit).units:
            if not has(unit,'Kanoka') or not self.source_allowed(ctx,unit): continue
            unit.cd=max(0,unit.cd-1)
            key=(self.turn,unit.uid)
            if unit.cd==0 and key not in self.kanoka_persistence_used:
                self.kanoka_persistence_used.add(key)
                unit.clear_debuffs()
                for stat in ('pow','def','rec','spd'):
                    unit.add_buff(stat,6,source=(unit.uid,'B'))
                    mod=unit.visible_buffs[stat]
                    if unit is ctx.original_actor and (unit.uid,'B') in mod.sources:
                        mod.expires_after_action=unit.actions_taken+2
                self._log(f'{self._unit_label(unit)} B: debuffs removed; Pow/Def/Rec/Spd+6 through next action.')

    def _new_unit_after_combat(self,ctx):
        self.effect_context=ctx;self.in_post_combat=True
        # Keep these reactions available even when the last hit depleted a team's HP.
        if ctx.temp_flags.get('new_unit_after_combat_resolved'): return
        ctx.temp_flags['new_unit_after_combat_resolved']=True
        self.nisekyu_after_combat(ctx)
        self.semi_after_combat(ctx)
        self.equipment_after_combat(ctx)
        self.talent_after_combat(ctx)
        self.expansion_after_combat(ctx)
        self.anchor_after_combat(ctx)
        critical_uids=ctx.temp_flags.get('critical_unit_uids',set())
        for source in self.units:
            self.effect_source=source
            if not has(source,'Kiryu','Last Hope') or not self.source_allowed(ctx,source): continue
            foe=next((u for u in (ctx.attacker,ctx.defender) if u.side!=source.side and u.uid in critical_uids),None)
            key=(self.turn,source.uid)
            if foe is None or self.kiryu_pressure_used[key]>=2: continue
            self.kiryu_pressure_used[key]+=1
            # Clan Contest's C-only Kiryu support ignores Burden entirely.
            if self.skill_enabled(source,'B'):source.burden_stacks=min(10,source.burden_stacks+1)
            for stat in ('def','rec','spd'): foe.add_debuff(stat,-4)
            burden=f'gains 1 Burden ({source.burden_stacks}/10); ' if self.skill_enabled(source,'B') else ''
            self._log(f'{self._unit_label(source)} C: {burden}{foe.name} Def/Rec/Spd-4 through next action.')

        # Burden recoil uses the updated stack count, including a C-slot stack
        # earned from this combat, and applies after every Kiryu initiation.
        if has(ctx.attacker,'Kiryu','Last Hope'):
            amount=ctx.attacker.burden_stacks
            team=self.team(ctx.attacker); damaged=self.postcombat_damage(ctx,team,amount,source=ctx.attacker)
            if amount and damaged:
                self._log(f'{self._unit_label(ctx.attacker)} takes {amount} Burden damage after combat.')

        offensive_uids=ctx.temp_flags.get('offensive_crit_uids',set())
        for source in self.units:
            self.effect_source=source
            if not has(source,'Kanbayashi') or not self.source_allowed(ctx,source): continue
            if any(foe.uid in offensive_uids for foe in self.enemy_team(source).units):
                self.heal_team(source,6)

        crit_uids=ctx.temp_flags.get('defensive_crit_uids',set())
        for side in (self.team_a,self.team_b):
            if any(u.uid in crit_uids for u in side.units):
                for source in side.units:
                    if has(source,'Kosuke') and self.source_allowed(ctx,source):
                        self.heal_team(source,8)
                        foe_team=self.enemy_team(source)
                        if not(ctx.temp_flags.get('relay_teradomari') and foe_team.side==ctx.attacker.side):
                            self.postcombat_damage(ctx,foe_team,5,source=source)
                            self._log(f'{self._unit_label(source)} C: 5 after-combat damage to {foe_team.owner_name}.')
        for unit in (ctx.attacker,ctx.defender):
            if has(unit,'Kanoka'):
                for foe in self.enemy_team(unit).units:self.inflict_cooldown(unit,foe)
                self._log(f'{self._unit_label(unit)} C: all foes remaining Ultimate CD +1 (up to maximum).')
        self.roster_after_combat(ctx)
        for unit in (ctx.attacker,ctx.defender):unit.next_combat_bonuses.clear()

    def damage_team(self,team,amount,*,source=None):
        team.hp=max(0,team.hp-max(0,amount))

    def heal_team(self,u,amount):
        if amount<=0:return
        t=self.team(u)
        # Healing effects cannot revive a team after lethal damage.
        if t.hp<=0:return
        context=getattr(self,'effect_context',None)
        if context and self.clean_receive_blocks_healing(context,u):return
        if context and self.gear(context.attacker,'recovery_denial') and u.side==context.defender.side:
            if getattr(self,'in_post_combat',False):return
            amount=floori(amount*.5)
        if any('Heal Block' in ally.statuses for ally in t.units):
            self._log(f'{self._unit_label(u)} cannot restore team HP while Heal Block is active.')
            return
        before=t.hp; t.hp=min(t.max_hp,t.hp+amount)
        if t.hp>before:self._log(f'{self._unit_label(u)} restores {t.hp-before} team HP.')

    # ---------- combat sequence ----------
    def attack_action(self,ctx,attacker,defender,followup=False):
        if followup and attacker.char_id==TWINS:attacker.cd=max(0,attacker.cd-1)
        hits=2 if self.attacks_twice(ctx,attacker) else 1
        for i in range(hits):
            if self.team(defender).hp<=0: break
            self.resolve_hit(ctx,attacker,defender,followup=followup,hit_index=i)
        attacker.attacks_this_combat+=1

    def combat(self,ctx:CombatContext):
        a,d=ctx.attacker,ctx.defender
        self.effect_context=ctx;self.in_post_combat=False
        ctx.temp_flags['start_team_hp']={team.side:team.hp for team in (self.team_a,self.team_b)}
        initiations=self.expansion_memory[a.uid].setdefault('initiations',{})
        initiations[self.turn]=initiations.get(self.turn,0)+1
        ctx.temp_flags['start_hp_pct']={'A':pct(self.team_a.hp,self.team_a.max_hp),'B':pct(self.team_b.hp,self.team_b.max_hp)}
        for u in (a,d): u.ult_triggered_this_combat=False; u.attacks_this_combat=0
        self.winter_start(ctx)
        self.nisekyu_combat_start(ctx)
        self.semi_precombat(ctx)
        if not self.team(a).living() or not self.team(d).living():return
        ctx.temp_flags['start_team_hp']={team.side:team.hp for team in (self.team_a,self.team_b)}
        ctx.temp_flags['start_hp_pct']={'A':pct(self.team_a.hp,self.team_a.max_hp),'B':pct(self.team_b.hp,self.team_b.max_hp)}
        self.expansion_combat_start(ctx)
        self.anchor_combat_start(ctx)
        self.sakusa_precheck(ctx)
        # Siphon applies to each ally's first initiation this turn, once after combat.
        if a.uid not in self.siphon_used and any(has(source,'Usuri') and self.skill_enabled(source,'A') and source is not a and self.source_allowed(ctx,source) for source in self.team(a).units):
            self.siphon_used.add(a.uid)
            ctx.temp_flags['siphon'] = True
        self.youth_start_combat(ctx)
        self.roster_combat_start(ctx)
        ctx.temp_flags['tendo_attacks_before']=d.attacks_tanked
        canctr=self.can_counter(ctx,d,a)
        used_vantage=False
        if canctr and self.vantage(ctx,d,a):
            self.attack_action(ctx,d,a); used_vantage=True
            if self.team(a).hp<=0:return

        self.attack_action(ctx,a,d)
        if self.team(d).hp<=0:return
        af=self.followup(ctx,a,d,True)
        if af and self.desperation(ctx,a):
            self.attack_action(ctx,a,d,followup=True); af=False
            if self.team(d).hp<=0:return
        if canctr and not used_vantage:
            self.attack_action(ctx,d,a)
            if self.team(a).hp<=0:return
        df=self.followup(ctx,d,a,False)
        if canctr and df:
            self.attack_action(ctx,d,a,followup=True)
            if self.team(a).hp<=0:return
        if af:
            self.attack_action(ctx,a,d,followup=True)

    def resolve_siphon(self,ctx):
        a,d=ctx.attacker,ctx.defender
        if ctx.temp_flags.pop('siphon',False):
            a.cd = max(0,a.cd-1)
            self.inflict_cooldown(a,d)
            self._log(f'{self._unit_label(a)} uses Siphon: own remaining CD −1; {d.name} remaining CD +1.')

    def after_combat(self,ctx):
        self.effect_context=ctx;self.in_post_combat=True
        self.begin_bonus_event()
        self.sakusa_after_combat(ctx)
        self.youth_after_combat(ctx)
        a,d=ctx.attacker,ctx.defender
        self.resolve_siphon(ctx)
        ctx.next_attack_bonus.clear()
        # Wings Hinata decoy debuff
        for x in (a,d):
            self.effect_source=x
            if has(x,'Hinata','Wings of Dawn'):
                xstat=self.skill_spd(x,self.combat_stats(ctx)[x.uid])
                for f in self.enemy_team(x).units:
                    if self.skill_spd(f)<xstat: f.add_debuff('spd',-3); f.add_debuff('jmp',-3)
            if has(x,'Kageyama','Crown of Precision'):
                for f in self.enemy_team(x).units: f.add_debuff('def',-4); f.add_debuff('rec',-4)
                target = d if x is a else a
                target.add_debuff('spd',-3)
                if target is ctx.original_actor and target.visible_debuffs.get('spd'):
                    target.visible_debuffs['spd'].expires_after_action = target.actions_taken + 2
        # Nishinoya heal
        if has(d,'Nishinoya'): self.heal_team(d,6)
        # Konoha heal whenever he fought
        if has(a,'Konoha') or has(d,'Konoha'):
            self.heal_team(a if has(a,'Konoha') else d,6)
        # Bokuto self+target debuffs if Bokuto attacked
        for boku,foe in ((a,d),(d,a)):
            self.effect_source=boku
            if has(boku,'Bokuto') and boku.attacks_this_combat>0:
                for x in (boku,foe):
                    for s in ('pow','jmp','spd'): x.add_debuff(s,-6)
        # Kenma Fatigue after any foe combat, if support not disabled.
        for foe in (a,d):
            enemy_team=self.enemy_team(foe)
            for k in enemy_team.units:
                self.effect_source=k
                if owns(k,'Kenma — Max Level Gamer','A') and self.skill_enabled(k,'A'):
                    st=foe.statuses.get('Fatigue'); n=(int(st.payload or 0)+1) if st else 1
                    # The PvP command caps stacks; other battle modes remain uncapped.
                    if self.mode == 'pvp':n=min(n,8)
                    foe.add_status('Fatigue',False,payload=n)
        # Aran cooldown refund
        for x in (a,d):
            self.effect_source=x
            if has(x,'Aran') and x.ult_triggered_this_combat: x.cd=max(0,x.cd-2)
            if owns(x,'Tsuki — Tireless Taunter','C'):
                target=d if x is a else a
                for foe in self.enemy_team(x).units:
                    if foe is target or foe.lane=='front':self.inflict_cooldown(x,foe)
        # Kita heal if defensive Ultimate triggered
        if has(d,'Kita') and d.ult_triggered_this_combat: self.heal_team(d,6)
        # Akagi cannot-counter spread
        for x in (a,d):
            self.effect_source=x
            if has(x,'Akagi') and x.attacks_this_combat>0:
                for f in self.enemy_team(x).units: f.add_status('Cannot Counter',False,through_next_action=True)
        # Yaku target debuff
        if has(a,'Yaku') or has(d,'Yaku'):
            y=a if has(a,'Yaku') else d; target=d if y is a else a
            self.effect_source=y
            target.add_debuff('pow',-4); target.add_debuff('qik',-4)
        # Daichi post-Ult flat heal
        for x in (a,d):
            self.effect_source=x
            if has(x,'Daichi') and x.ult_triggered_this_combat: self.heal_team(x,10)
        # Tanaka ally buff
        for x in (a,d):
            self.effect_source=x
            if has(x,'Tanaka'):
                for ally in self.team(x).units:
                    if ally is not x or self.tanaka_signature(x):
                        for s in (STATS if self.tanaka_signature(x) else ('pow','qik','spd','def','rec')): ally.add_buff(s,4 if self.tanaka_signature(x) else 2,source=(x.uid,'B'))
        # Iwaizumi Charged
        if has(d,'Iwaizumi') and a.offense_key=='qik': d.add_status('Charged',True,through_next_action=True)
        # Koganegawa Ultimate support
        for x in (a,d):
            self.effect_source=x
            if has(x,'Koganegawa') and x.ult_triggered_this_combat:
                for f in self.team(x).units:
                    if f.lane=='front': f.add_buff('def',4,source=(x.uid,'U')); f.add_buff('jmp',4,source=(x.uid,'U'))
        # Koganegawa turns a blocked defensive follow-up into Intimidation for his next action.
        if has(d,'Koganegawa') and self.start_hp_pct(ctx,d)<=75 and not (self.can_counter(ctx,d,a) and self.followup(ctx,d,a,False)):
            d.add_status('Intimidation',True,through_next_action=True)
        # Tendo self-chip after being attacked
        if has(d,'Tendo') and d.attacks_tanked > ctx.temp_flags.get('tendo_attacks_before',d.attacks_tanked):
            target,amount=(d,5) if self.skill_spd(d)>self.skill_spd(a) else (a,10)
            if not(ctx.temp_flags.get('relay_teradomari') and target.side==a.side):
                damaged=self.postcombat_damage(ctx,self.team(target),amount,source=d)
                if damaged:self._log(f'{self._unit_label(d)} A: {amount} after-combat damage to {self.team(target).owner_name}.')
        if has(d,'Unnan') and not d.ult_triggered_this_combat: self.heal_team(d,6)
        # Reon heal
        for x in (a,d):
            self.effect_source=x
            if has(x,'Reon') and x.ult_triggered_this_combat:self.heal_team(x,5)
        # Teradomari speed + self team damage
        if has(a,'Teradomari'):
            a.add_buff('spd',3)
            self.postcombat_damage(ctx,self.team(a),6,source=a)
        # Unnan team-wide Jmp debuff
        if has(a,'Unnan') or has(d,'Unnan'):
            un=a if has(a,'Unnan') else d
            self.effect_source=un
            for f in self.enemy_team(un).units:f.add_debuff('jmp',-3)
        # Daisho Free Ball
        for x in (a,d):
            self.effect_source=x
            if has(x,'Daisho'):
                for f in self.enemy_team(x).units:f.add_status('Free Ball',False,through_next_action=True)
        # Takeru heal / swap when his Ultimate triggered
        if has(a,'Takeru') and a.ult_triggered_this_combat:
            self.heal_team(a,20); self._swap_enemy_formation(a)
        if has(d,'Takeru') and d.ult_triggered_this_combat:
            self.heal_team(d,20); self._swap_enemy_formation(d)
        # Restoration requires Korai's Ultimate in this combat.
        for k in (a,d):
            if has(k,'Korai') and k.ult_triggered_this_combat:
                for ally in self.team(k).units: ally.lane=ally.original_lane

        self.expansion_after_combat(ctx)

        # Postcombat Ultimates.
        extra=False
        for x,initiated in ((a,True),(d,False)):
            self.effect_source=x
            if x.cd!=0 or 'UltimateDisabled' in x.statuses: continue
            if has(x,'Kageyama','Prodigious Talent'):
                if self.trigger_ultimate(x,ctx,'post'): self.talent_ultimate(x)
            elif has(x,'Kageyama','Crown of Precision'):
                if self.trigger_ultimate(x,ctx,'post'):
                    for ally in self.team(x).units:
                        for stat in ('pow','qik'):
                            ally.add_buff(stat,6,source=(x.uid,'U'))
                            if ally is ctx.original_actor:
                                ally.visible_buffs[stat].expires_after_action = ally.actions_taken + 2
            elif has(x,'Tendo'):
                if self.trigger_ultimate(x,ctx,'post'):
                    for f in self.enemy_team(x).units:f.add_debuff('pow',-6);f.add_debuff('qik',-6)
            elif initiated and x.name=='Akifumi':
                key=(self.turn,x.uid)
                allies=[ally for ally in self.team(x).units if ally is not x and ally.acted_this_turn]
                if allies and key not in self.extra_action_used and self.trigger_ultimate(x,ctx,'post'):
                    self.extra_action_used.add(key)
                    hp=min(ally.character.stats['hp'] for ally in allies)
                    ctx.temp_flags['akifumi_action']=self.rng.choice([ally for ally in allies if ally.character.stats['hp']==hp])
            elif initiated and (has(x,'Bokuto') or x.name in ('Fukunaga','Himekawa')):
                key=(self.turn,x.uid)
                if key not in self.extra_action_used and self.trigger_ultimate(x,ctx,'post'):
                    self.extra_action_used.add(key); extra=True
        # Tanaka postcombat primer
        if has(a,'Tanaka') and a.cd==a.max_cd:a.cd=max(0,a.cd-1)
        if has(d,'Tanaka') and d.cd==d.max_cd:d.cd=max(0,d.cd-1)
        self.winter_after(ctx)
        self._new_unit_after_combat(ctx)
        return extra

    def _swap_enemy_formation(self,u):
        enemy=self.enemy_team(u); fronts=[x for x in enemy.units if x.lane=='front' and self.foe_effect_allowed(x,u)]; backs=[x for x in enemy.backs() if self.foe_effect_allowed(x,u)]
        if fronts and backs:
            f=fronts[0] if len(fronts)==1 else self.rng.choice(fronts)
            b=self.rng.choice(backs); f.lane='back'; b.lane='front'

    def perform_action(self,actor:BattleUnit, *, extra=False, relay_source=None, relay_teradomari=False):
        if not self.team(actor).living() or not self.enemy_team(actor).living(): return False
        actor.action_in_progress=True
        if self.transfer_action(actor): return True
        self.action_start(actor)
        target,override=self.choose_target(actor)
        if target is None:
            self._log(f'{self._unit_label(actor)} has no legal attack target.')
            actor.actions_taken+=1; actor.acted_this_turn=True; actor.action_in_progress=False; actor.expire_after_action()
            return True
        attacker,ky=self.maybe_replace_attacker(actor,target)
        defender,saved=self.maybe_save(attacker,target)
        ctx=CombatContext(self,attacker,defender,actor,target,override_targeting=override,kyotani_intercept=ky,save_triggered=saved)
        ctx.temp_flags['relay_source']=relay_source
        ctx.temp_flags['relay_teradomari']=relay_teradomari and attacker is actor
        self._log(f'[{self.turn}] {self._unit_label(attacker)} attacks {self._unit_label(defender)}.')
        self.combat(ctx)
        self.resolve_siphon(ctx)
        extra_action=False
        if self.team_a.living() and self.team_b.living(): extra_action=self.after_combat(ctx)
        else: self._new_unit_after_combat(ctx)
        actor.actions_taken+=1; actor.acted_this_turn=True; actor.action_in_progress=False; actor.expire_after_action()
        self.effect_context=None;self.in_post_combat=False
        recipient=ctx.temp_flags.get('akifumi_action')
        if recipient and self.team(actor).living() and self.enemy_team(actor).living():self.perform_action(recipient,extra=True)
        if extra_action and attacker is actor and self.team(actor).living() and self.enemy_team(actor).living():
            self._log(f'{self._unit_label(actor)} gains another action!')
            self.perform_action(actor,extra=True)
        return True

    def run(self) -> BattleResult:
        self.apply_match_start()
        for _ in range(self.max_turns):
            order=self.start_turn()
            self._log(f'— Turn {self.turn} (initial order): ' + ' → '.join(self._unit_label(u) for u in order))
            pending={u.uid for u in order}
            while pending and self.team_a.living() and self.team_b.living():
                # Re-sort visible Speed after each complete action; completed units stay out.
                actor=next(u for u in self._action_order() if u.uid in pending)
                pending.remove(actor.uid)
                self.perform_action(actor)
            self.end_turn()
            if not self.team_a.living() or not self.team_b.living(): break
        if self.team_a.hp==self.team_b.hp:
            winner='draw'
        else:
            winner='A' if self.team_a.hp>self.team_b.hp else 'B'
        stats={u.uid:{'damage_dealt':u.damage_dealt,'damage_taken':u.damage_taken,'damage_mitigated':u.damage_mitigated,'crits':u.crits,'actions':u.actions_taken,'attacks_made':u.attacks_made,'attacks_tanked':u.attacks_tanked,'lane':u.original_lane,'character_id':u.character.id} for u in self.units}
        return BattleResult(self.equipment_winner(winner),self.mode,self.turn,self.team_a.hp,self.team_b.hp,self.log,stats)
