"""Christmas skills and the two permanent additions."""
from ..christmas import ACE, GRINCH, QUARTET, SANTA, TWINS

def owns(u,cid,slot):
    if u.char_id==cid:return True
    if u.char_id!=QUARTET or not u.card:return False
    return any(key==cid and origin==slot for key,origin in (u.card.inherited or {}).values())

class WinterEffects:
    def winter_turn(self,u,forced=False):
        team=self.team(u)
        if u.char_id==ACE and self.skill_enabled(u,'B'):
            u.cd=max(0,u.cd-(2 if self.turn==1 or team.hp<self.enemy_team(u).hp else 1))
        if u.char_id==TWINS and self.skill_enabled(u,'C') and not forced:
            self.pressure[u.side]=max(0,self.pressure[u.side]-3)
            for ally in self.effect_recipients(u,include_self=True):
                ally.add_status('Decoy',True,end_turn=self.turn,source=(u.uid,'C'))
        if not self.skill_enabled(u,'C'):return
        gift=owns(u,SANTA,'C')
        if not gift and u.char_id!=GRINCH:return
        candidates=self.effect_recipients(u) if gift else self.enemy_team(u).units
        targets=[]
        for stat in ('pow','qik'):
            group=[a for a in candidates if a.offense_key==stat]
            if group:
                target=max(group,key=lambda a:a.noncombat_stat(stat))
                name='Present' if gift else 'Coal'
                target.add_status(name,gift,through_next_action=True,source=(u.uid,'C'))
                if name in target.statuses:targets.append(target)
        if targets:self.log_target_effect(u,'C',targets,'Present' if gift else 'Coal')

    def winter_start(self,ctx):
        a,d=ctx.attacker,ctx.defender
        f=ctx.temp_flags
        if 'Open Net' in a.statuses:
            f['open_net']=self.pressure[a.side]
        if any(u.char_id==GRINCH or 'Coal' in u.statuses for u in (a,d)):
            stats=self.combat_stats(ctx)
            for u in (a,d):
                f['gifts',u.uid]=len(self.distinct_bonuses(ctx,u,stats))
        if ACE in (a.char_id,d.char_id):
            u=a if a.char_id==ACE else d
            f['ace_power']=self.followup(ctx,u,d if u is a else a,u is a,check_grant=True)

    def winter_mods(self,ctx,u,foe,us,fs,initiated,m):
        if initiated:
            p=ctx.temp_flags.get('open_net',0)
            m['pow']+=p
            m['qik']+=p
            if u.char_id==TWINS:
                m['qik']+=5
                m['spd']+=5
        if u.char_id==ACE:
            m['pow']+=3*self.responsibility[u.uid]+5*int(ctx.temp_flags.get('ace_power',False))
            if initiated:
                m['pow']+=6
                m['jmp']+=6
        if owns(u,SANTA,'A'):
            m['pow']+=5
            m['rec']+=5
        if owns(foe,SANTA,'A') and fs['rec']>=us['rec']:
            for stat in ('pow','qik'):
                if stat not in ctx.temp_flags.get(('neutral_bonuses',u.uid),()):
                    m[stat]-=u.visible_bonus(stat)//(2 if 'Coal' in u.statuses else 1)
        if u.char_id==GRINCH and not initiated:
            for stat in ('def','rec','jmp'):m[stat]+=5
        if foe.char_id==GRINCH:
            penalty=min(8,2*ctx.temp_flags.get(('gifts',u.uid),0))
            for stat in ('pow','qik','spd'):m[stat]-=penalty

    def winter_after(self,ctx):
        a,d=ctx.attacker,ctx.defender
        f=ctx.temp_flags
        a.statuses.pop('Open Net',None)
        if a.statuses.pop('Decoy',None):
            self.pressure[a.side]=min(6,self.pressure[a.side]+1+int(f.get('blocked',0)>=15))
            recipients=[u for u in self.team(a).units if u.lane!=a.lane]
            for u in recipients:u.add_status('Open Net',True,end_turn=self.turn)
            self._log(f'{self._unit_label(a)} draws the block • Pressure {self.pressure[a.side]}/6 • Open Net: '+', '.join(u.name for u in recipients))
        for u in self.team(a).units:
            if u.char_id!=ACE or not self.skill_enabled(u,'C') or not self.source_allowed(ctx,u):continue
            if u is a:
                n=2+self.responsibility.pop(u.uid,0)
                for ally in self.effect_recipients(u):
                    for stat in ('pow','qik','spd','jmp'):ally.add_buff(stat,n,source=(u.uid,'C'))
                self._log(f'Give Me the Last Ball • allies gain Pow/Qik/Spd/Jmp+{n}.')
            else:self.responsibility[u.uid]=min(3,self.responsibility[u.uid]+1)
        for u,foe in ((a,d),(d,a)):
            if u.char_id==GRINCH and f.get(('heist',u.uid)) and self.foe_effect_allowed(foe,u):
                foe.visible_buffs.clear()
            if 'Coal' in u.statuses:
                amount=min(15,5*f.get(('gifts',u.uid),0))
                if amount:self.postcombat_damage(ctx,self.team(u),amount,source=foe)
            if owns(u,SANTA,'U') and self.trigger_ultimate(u,ctx,'post'):
                for ally in self.effect_recipients(u,include_self=True):ally.cd=max(0,ally.cd-1)
                self.heal_team(u,15)
