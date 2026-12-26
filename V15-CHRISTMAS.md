# Match Point v15.0.1

## Install on Wispbyte

Stop the bot and back up the current database and server files. If you run v14.0.4, extract the patch into the folder containing bot.py. Preserve the hiq and data subfolders. Older installs should use the full package. Keep your .env and database. Restart with the usual bot command. On startup, the bot adds an inherited column to cards for Quartet skills. No manual database cleanup is needed.

## Permanent additions

- 5★ Bokuto — Ordinary Ace joins normal pulls. His first hit each turn gains 20% of Jmp as damage. Visible penalties and negative statuses cannot stick. In-combat penalties still apply. Allied initiations give him Responsibility, up to three stacks. His next initiation spends the stacks to boost allies.
- Duo Atsumu & Osamu — The Unrivalled Twins. Use `;fuse` with Arrogant Genius and Twin Shadow at equal merges. Unlock, unequip and remove both from teams first. Fusion consumes both cards and costs 100 coins and 25 AF1 Marks times the merge level, with a minimum multiplier of one. The Duo keeps the merge level.
- On their first initiation each turn, teammates with Decoy build Pressure and give Open Net to the opposite row. Pressure caps at six and loses three each turn. Open Net powers the next initiation that turn. The Twins need higher combat Spd for their own follow-up and faster Ultimate charging.
- 55 new shiny slots. Use a Shiny Stone with `;use itemID` to unlock the next artwork. The gallery previews all slots.

## Christmas ’26

Start raids from December 25, 2026 through January 8, 2027 in the configured game timezone. Only new raid starts close. You can keep your materials, craft, exchange, merge and inherit later.

Use `;raid c26` for team and difficulty selection or `;raid c26 6v6 hard 1` to enter directly. The format can also be 3v3. Each difficulty has a fixed team. No rotation or daily shard cap applies. These drops are separate from normal raid rewards.

| Difficulty | Merges | Chance per material | Quantity on success |
|---|---:|---:|---:|
| Easy | +0 | 25% | 1–2 |
| Medium | +5 | 50% | 1–2 |
| Hard | +10 | 50% | 1–3 |

Each material rolls separately. A clear can give zero to four different materials. Each Santa’s Hat adds one to a random successful drop. Hats stack and may boost the same material. The wearer must participate in the raid. The hat also grants +2 to all base stats on Christmas cards. Recycles for 100 Clan Dollars.

### Opponents

| Difficulty | 3v3 front / back | 6v6 front / back |
|---|---|---|
| Easy | Lev / Silent Night, Komi | The Grinch, Konoha, Washio / Silent Night, Lev, Komi |
| Medium | The Grinch / Quartet, Goshiki | The Grinch, Reon, Washio / Quartet, Goshiki, Korai |
| Hard | The Grinch / Quartet, Goshiki | The Grinch, Reon, Korai / Quartet, Goshiki, Komi |

Easy and Medium are neutral and unequipped. Medium’s Quartet uses Sly Dump, Secret Santa and either Smart Serve in 3v3 or Wrapped with Care in 6v6. Hard uses A Perfect Gift, Smart Serve, Weakness Whisperer and Secret Santa, with Mouse Trap in S for 3v3 or Systematic Shut Down in S for 6v6.

| Hard unit | Boon / bane | Equipment |
|---|---|---|
| Kuroo | +Def / −Spd | Open Guard |
| Quartet | +Rec / −HP | Santa’s Hat |
| Goshiki | +Pow / −HP | Burden of Expectation |
| Reon | +Rec / −HP | Water Bottle |
| Korai | +Jmp / −HP | Firm Contact |
| Komi | +Rec / −HP | Manager’s Good Luck Charm |

### Workshop

Use `;c26` to check your balances. Materials also appear under shards in `;inv`. Use `;c26 exchange bells nose 3` to trade six Bells for three Noses. The last number is the amount you receive.

| Command | bells | ornaments | nose | cookies |
|---|---:|---:|---:|---:|
| `;c26 craft akaashi` | 120 | 96 | 88 | 72 |
| `;c26 craft kuroo` | 96 | 120 | 88 | 72 |
| `;c26 craft quartet` | 184 | 192 | 176 | 216 |
| `;c26 craft hat` | 12 | 12 | 8 | 8 |

4★ Akaashi — Silent Night boosts first hits and gives Present to the highest Pow and Qik allies. 4★ Kuroo — The Grinch punishes bonus stacking. His Ultimate adds 15 damage even without visible bonuses and up to 30 more from stolen bonuses.

### 5★ Christmas Quartet — A Very Silent Night

Start with `;inherit` or `;inherit QuartetID DonorID`. Choose an unlocked, unequipped, unused Kunimi, Kenma, Akaashi or Tsuki. Both versions of Akaashi work. Confirmation permanently consumes the donor, including merges and shiny unlocks. Replaced skills are lost.

- U, A, B and C take the matching skill. U also sets the cooldown. S takes any A, B or C. You cannot equip the same skill twice.
- Kunimi’s Full Power needs Energy Conservation to build Reserve. Both are needed for the extra damage on Lazy Tip. Kenma’s Rallying the Troops needs Fatigue to grant its Spd bonus.
- The Quartet cannot share a team with its members. It gains school bonds with Aoba Johsai, Nekoma, Fukurodani and Karasuno.
- Merge with another Quartet only. The surviving card keeps its skills. A universal Merge Copy cannot replace a Quartet.
