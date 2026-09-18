Designed & Developed by RahulBerwal
 Alias: Selestian
This document defines the currently locked game rules and architecture requirements for Mafiamadness.
Do not invent, simplify, reinterpret, or silently change a rule.
If existing code conflicts with this specification, report the conflict rather than changing the rule.
If a requirement is ambiguous or not specified here, stop and request clarification rather than inventing behavior.
Configuration files and engine code must implement these rules; they must not silently redefine them.
Mafiamadness is a social-deduction Mafia/Werewolf-style game.
A human God/Game Master remains responsible for storytelling, announcements, moderation, and final decisions in genuine simultaneous or ambiguous situations.
The web application handles game mechanics, hidden state, role powers, voting, bookkeeping, validation, resolution, and persistence.
Discord may be used for player discussion and announcements, but the application does not integrate with Discord.
The game is intended to support persistent stories in which players may join or leave during an ongoing game.
The global game state machine is:
- LOBBY 
- ROLE_ASSIGNMENT 
- DAY 
- NIGHT 
- MORNING 
- VICTORY_CHECK 
- PAUSED 
- GAME_OVER 
- CANCELLED 
Round number is maintained separately.
Normal flow:
LOBBY → ROLE_ASSIGNMENT → ROUND 0 DAY → NIGHT → MORNING → VICTORY CHECK → DAY → NIGHT → ...
Round 0:
-  Powers are disabled. 
-  Players discuss. 
-  The first voteout occurs. 
-  No normal role powers are usable. 
After Round 0, normal day/night mechanics begin.
The backend owns the authoritative game state.
Clients submit intentions/actions; clients are never authoritative for hidden game state.
God may pause, force-end phases, override genuine simultaneous or ambiguous situations, remove players, arrange replacements, or cancel a game.
God overrides must be recorded in the event history.
Timers may be timer-based or manually controlled by God.
Hard maximum number of players in one game: 40.
Largest standard Mafia + Villager core: 34 players.
Approved starting Mafia:Villager configurations:
-  2:6 
-  3:9 
-  4:9 or 10 
-  5:10 or 11 
-  6:11 or 12 
-  7:13 or 14 
-  8:15 or 16 
-  9:17 
-  10:19 
-  11:21 
-  12:22 
Minimum game start:
-  2 Mafia 
-  6 Villagers 
Neutral roles are optional and do not count toward the starting Mafia:Villager configuration.
God may add/select zero or more Neutral roles.
Starting Mafia count means total Mafia-aligned players, including Mafia Outsiders such as Assassin and Joker Hunter.
Example: a 5-Mafia setup may contain any combination of Group Mafia and Mafia Outsiders totaling exactly 5 Mafia-aligned players.
If more than 34 players are present during Round 0, additional players may be handled by:
1.  Giving the extra player a Neutral role. 
2.  God converting an existing player to Neutral and assigning the former role to the newcomer. 
3.  God selecting a shuffle group containing at least two existing players plus the newcomer; the engine randomly reassigns the selected role pool and required Neutral role. 
The engine must not hardcode a particular shuffle-group size. The UI may recommend a size such as 3–5.
There is no global reshuffle after Round 0.
After Round 0, a new player replaces an existing player selected by God.
A player who leaves after Round 0 is removed, not killed:
-  no death trigger 
-  no death announcement 
-  no role reveal caused by leaving 
-  no resurrection 
-  no kill event 
Their historical game record remains.
Their vacant role/seat may later be filled through a God-selected replacement.
Disconnecting is not the same as leaving or dying.
A disconnected player retains their identity and game state.
The reconnection window is 5 minutes.
Server-generated secure reconnect token/session is the primary identity mechanism.
IP address and device signals may be secondary signals only and must not be treated as hard identity.
During the first five minutes, reconnecting restores the same player seat, role, state, and game identity.
After five minutes, the player is still not automatically dead.
God may keep, remove, or replace the player.
Previously submitted actions and votes persist.
Missing actions remain missing.
Missing votes remain missing until resolution/closure.
God disconnecting must not stop the game; backend state remains authoritative.
Alignments:
- VILLAGER 
- MAFIA 
- NEUTRAL 
Teams:
- VILLAGER 
- GROUP_MAFIA 
- MAFIA_OUTSIDER 
- NEUTRAL 
- NONE 
Effective Mafia count:
-  Normal Mafia = 1 
-  Don = 2 
Neutrals are excluded from Mafia/Villager victory-ratio calculations.
Villagers win when all effective Mafia are eliminated.
Mafia wins when:
living Villagers <= 3 × effective living Mafia
Victory checks occur only at the beginning of a day, after all morning announcements and automatic morning effects have completed, and before daytime powers/voting.
Small-game activation:
-  If starting Mafia + Villager core is greater than 13, activate the small-game victory check when living Mafia + Villager total becomes 10 or fewer. 
-  If starting Mafia + Villager core is 13 or fewer, activate it when living Mafia + Villager total becomes 7 or fewer. 
The 2:6 setup has 8 core players and satisfies the 1:3 condition. Its first victory check occurs after the Round 0 voteout and its consequences, then at subsequent mornings.
There is no rescue-after-victory-check behavior unless explicitly revisited and changed later.
Kill = nighttime death caused by Mafia group kill or a killing power.
Elimination = daytime voteout or special daytime elimination such as King.
Night-kill protection does not stop ordinary daytime voteout.
King elimination is an elimination, not a kill.
Suicide Bomber is a daytime kill, not a voteout and not a nighttime kill.
Deaths resolve sequentially through a death/event queue until dependent effects are exhausted.
Multiple killers targeting the same victim produce one final death event while preserving killer-specific consequences.
Protection/defensive effects established before killing resolution remain valid regardless of action submission order.
The engine distinguishes:
1.  Attempt 
2.  Successful effect 
3.  Final state 
If a target is already dead when an action resolves, the action was attempted/submitted but its successful effect is false.
The conceptual night resolution order is:
1.  Validate actions 
2.  Bus Driver redirection 
3.  Brainwashing 
4.  Alcoholic blocking 
5.  Thief stealing 
6.  Parasite control 
7.  Protection/immunity establishment 
8.  Investigations 
9.  Killing 
10.  Death state creation 
11.  Death-trigger effects 
12.  Transformations 
13.  Secondary/chain events 
14.  Final state cleanup 
15.  Morning 
This is conceptual rather than a requirement to implement rigid global batches.
The engine should construct a resolution plan/event queue so dependent effects resolve correctly.
God starts voting in the application.
Discussion occurs outside the application, normally through Discord.
Players may vote for multiple players and themselves during the normal vote.
The highest-vote players form the Top Group.
Normally this means the Top 2, but a maximum-vote tie includes all tied players.
The Top Group discusses before final voting.
Final voting occurs among the legal Top Group candidates.
A final tie triggers another vote among the tied players.
If the tie persists, all remaining tied players may be eliminated.
Missing votes are ignored at resolution.
Submitted votes may be changed until voting closes.
Survivor has a special Top Group replacement power.
Survivor may replace themselves with another legal living player only if Survivor is in the Top Group.
The replacement takes Survivor's final-vote slot.
King may still eliminate Survivor.
Survivor replacement does not bypass Lawyer protection or other candidate legality rules.
Once per game, during the previous night, Pollster chooses two players.
On the next day, the normal voting candidate pool is restricted to those two.
This overrides the normal Top-2 selection process.
King and Suicide Bomber may still override normal voting through their special daytime mechanics.
Once per round, Lawyer protects one player from normal daytime elimination.
The protected player:
-  cannot be voted for in normal voting 
-  is excluded from the legal normal candidate pool 
Lawyer protection cannot stop King elimination.
When Lawyer and Pollster restrictions both apply, Lawyer's protection has priority: a Lawyer-protected player is not a legal normal candidate even if Pollster selected them.
King has a once-per-day daytime elimination.
King may eliminate any living player except themselves.
King elimination:
-  is an elimination, not a kill 
-  cannot be stopped by Lawyer 
-  cannot be stopped by ordinary protection 
-  publicly reveals King 
-  ends the current day 
-  transitions the game to Night 
-  transforms King into Normal Villager 
While the player is still King:
-  only Jack and Sergeant can kill King at night 
-  King cannot be brainwashed 
-  King cannot be corrupted 
-  Brainwasher cannot target King 
Suicide Bomber is a daytime power.
It uses a public countdown:
7 → 6 → 5 → 4 → 3 → 2 → 1 → 0
Suicide Bomber chooses a living legal target.
Suicide Bomber cannot target:
-  King 
-  Joker 
King and Joker therefore have explicit target-legality protection from Suicide Bomber rather than merely ordinary protection.
Suicide Bomber activation is irreversible.
If the target has explicit Suicide Bomber immunity, Suicide Bomber dies alone.
Otherwise:
-  target dies 
-  normal death-chain effects resolve 
-  the day ends 
-  game proceeds to Night 
If Suicide Bomber kills Jester, Jester dies.
Suicide Bomber killing Granny does not trigger Granny's nighttime retaliation because Granny's retaliation is explicitly a nighttime mechanic.
If King and Suicide Bomber both activate:
-  first accepted activation wins 
-  if genuinely simultaneous, God decides 
-  the losing activation is cancelled because the day has ended 
Group Mafia members share a private Mafia interface/chat.
Group Mafia can see the current Group Mafia members and roles.
Group Mafia cannot target themselves through the group kill.
Group Mafia vote for one target.
The highest vote count wins without requiring a majority.
If the maximum is tied:
-  second vote occurs among tied targets only 
-  if the second vote is also tied, no group kill occurs 
Votes may be changed until closure.
Missing votes are ignored.
Assassin and Joker Hunter are Mafia Outsiders and are not part of the Group Mafia kill.
They are not revealed as Group Mafia through the Group Mafia interface.
Joker Hunter knows Group Mafia names but not their roles.
Joker Hunter does not know Group Mafia roles or private Group Mafia communication.
Information has four conceptual levels:
1.  Private 
2.  Team 
3.  Public 
4.  God 
Group Mafia see current Group Mafia names and roles.
Assassin and Joker Hunter see Group Mafia names but not roles/contact information.
Corruptor knows their current corrupted target.
A corrupted target does not know the Corruptor's identity.
A converted player becomes Normal Mafia, joins Group Mafia, and receives Group Mafia information, but does not learn the Converter's identity through the conversion itself.
Brainwashed target receives the exact brainwashing message.
Drunk target receives:
You are drunk
Active Thief target receives:
Your power was stolen
Passive Thief target receives no notification because passive powers cannot be stolen.
Framer target receives:
Taken
Bus Driver operates silently.
If Speaker is alive, in-game, and not brainwashed, the morning announcement may include aggregate categories such as:
5 people died. 3 were Villagers and 2 Mafia.
If Speaker is dead or brainwashed, future announcements omit Mafia/Villager/Neutral categories and provide only counts/events.
Historical announcements are never rewritten.
Speaker may use their active request power twice per game during the night to ask God for the roles of all dead players to be revealed the following day.
The request:
-  lists roles 
-  does not reveal who had each role 
-  does not reveal when/how each player died 
-  lists the role as it existed before death if the player transformed before dying 
If a previously dead player is resurrected, a later Speaker request can reflect that role as alive according to the current state.
Normally only these roles may intentionally reveal/bluff their roles:
-  Joker 
-  Doctor 
-  Cop / Inspector 
Special mechanics override this restriction where explicitly specified, including:
-  Lamb 
-  Hypnotist 
-  Crusader 
-  King 
-  Speaker 
-  other explicitly authorized mechanics 
Swearing as proof is not valid.
Backchanneling is prohibited.
God may remove rule-breaking players from the game according to game moderation rules.
The engine must keep these concepts separate:
-  player identity 
-  original role 
-  current role 
-  original alignment 
-  current alignment 
-  team 
-  statuses 
-  power state/history 
-  seat 
-  alive 
-  in-game 
-  connection state 
-  role history 
Example:
Original Role: Jester
 Current Role: Normal Mafia
 Current Alignment: Mafia
 Team: Group Mafia
 Statuses: corrupted
Original role must never be overwritten.
When copying a role, use the source's current role and relevant current power state/statuses as specified by the copying mechanic.
checked_mafia belongs to the player identity and persists through role transformation unless an explicitly defined rule clears it.
No power. Multiple copies allowed.
See the King rules above.
Nightly checks whether a target is Mafia / Not Mafia.
Cop has only the check power.
Cop does not have a kill power.
A Mafia result marks the player identity with checked_mafia.
Nightly protects one player from applicable nighttime killing.
Repeatable.
Three independent one-time powers:
-  Kill 
-  Check 
-  Save 
Check follows Cop's Mafia/Not Mafia investigation behavior.
Jack's kill can kill King.
Stolen/borrowed consumable power state must be preserved correctly.
Nightly kill.
After two successful innocent Villager kills, Sergeant loses the kill power.
A saved Villager does not count.
Mafia and Neutral deaths do not count.
A BOOM-caused qualifying Villager death can count.
Nightly protects one other player.
If a solo killer attacks a protected target:
-  target survives 
-  Bodyguard bleeds 
-  killer dies 
Multiple solo killers attacking the protected target all die.
Group Mafia kill causes no Bodyguard attacker-kill consequence.
Bodyguard bleed continues through the following day.
If not saved, Bodyguard dies during the subsequent daytime.
Bodyguard may be directly killed while bleeding.
Two active dead-role requests per game.
Passive morning announcement behavior remains active while alive and not brainwashed.
Brainwasher may target Speaker but disables only the active power.
Once per game resurrects one dead non-Mafia player.
Prior state is subject to Doppelgänger/Thorne resurrection exceptions.
Resurrected player receives the newest available seat.
If Undertaker's early resurrection allowance is consumed by Witch, Undertaker's normal later resurrection allowance is unavailable.
Once per game copies a dead Villager role.
Cannot copy Mafia or Neutral.
Copies current power state and relevant statuses.
Does not copy daytime powers.
Once per day may sacrifice themselves to reveal another player's role.
Does not end the round.
Target remains otherwise unchanged.
Specified Mafia powers used directly on Shogun cause the attacker to die.
Current specified powers:
-  Brainwasher 
-  Corruptor 
-  Framer 
Successful nighttime solo kill against Granny:
-  Granny dies 
-  applicable solo killer(s) die 
Group Mafia kill:
-  Mafia internally sacrifices one Group Mafia member 
No actual kill means no Granny retaliation.
King elimination and Suicide Bomber daytime kill do not trigger Granny's retaliation.
Nightly blocks a target's night action.
Target is told:
You are drunk
Alcoholic cannot target:
-  Joker 
-  King 
because their relevant powers are passive.
Nightly protects one other player from nighttime killing.
Repeatable.
Three total uses.
Each use grants self-immunity to nighttime kills for that night.
Consecutive use is allowed.
Has the Top Group self-replacement ability described above.
On death, returns after three rounds once per game.
Witch resurrection before that event consumes the Undertaker allowance.
Once per game.
Target must reveal their role within the first 20 words.
God enforces this requirement.
Nighttime-kill immune except to Joker Hunter.
King can eliminate Joker.
Suicide Bomber cannot target Joker.
Ordinary nighttime killers cannot kill Joker.
Brainwasher cannot target Joker.
Only Joker Hunter can kill Joker at night.
If Mafia group attacks Rogue:
-  first attack fails to kill Rogue 
-  Corruptor link transfers to Rogue 
Second Mafia group attack:
-  Rogue dies 
-  Corruptor dies 
A solo killer kills Rogue and Corruptor.
Rogue cannot be brainwashed.
Nightly swaps two living destinations.
Seating does not change.
The swap applies to target-dependent actions.
Bus Driver is silent.
Nightly steals an active night power for that night.
Active target is notified.
Passive powers cannot be stolen.
Consumable borrowed power is consumed on the original owner's power state.
Stolen power cannot be used on the visited target unless normal self-targeting rules permit it.
Bus Driver redirection occurs before stealing.
If the target is brainwashed or drunk, there is no usable power to steal.
Nightly controls another player's active night power.
Target is not notified.
Passive powers cannot be controlled.
If the controlled target dies that night or is voted out the next day, Parasite dies.
Parasite can control Thief.
Thief can steal Parasite's active power.
Borrowed consumables are consumed on the original owner's power state.
Nightly gives one gun.
Recipient knows they received the gun.
Recipient can use it once during the same night.
Gun expires if unused.
The gun's eventual kill counts as a killing power for applicable mechanics such as Granny, Bodyguard, LuckyGuard, and Converter.
Giving a gun itself is not a kill and is not itself a Converter-qualifying kill.
Nightly protects one player.
Solo killer attacking protected target:
-  target survives 
-  LuckyGuard dies 
-  killer(s) die 
Group Mafia kill:
-  target survives 
-  LuckyGuard dies 
-  Group Mafia does not die 
No actual kill means LuckyGuard survives.
Nightly saves one player.
Each player may be saved by Armorer only once across the game.
Exact consumption behavior for a night with no attack remains subject to the final power-resolution implementation and must not be invented.
See Pollster rules above.
Nightly visits a dead player and learns their role.
See Lawyer rules above.
Once per game night kill.
Success requires:
-  target is unchecked Mafia 
-  kill succeeds 
Next morning:
-  public reveal 
-  Crusader is confirmed Villager 
At the end of that day's vote, Crusader sacrifices regardless of how the day ends, including King elimination.
Crusader cannot be saved.
If Crusader targets an invalid/failed target under the role's rules, the target dies the next day.
A successful Crusader kill is a Villager-side killing power for Converter qualification.
Nightly sees the true current role of a target.
Diva sees Imposter's true role.
Appears Not Mafia to Cop/Jack investigations.
Diva sees the true role.
Nightly mutes one player for the next day.
God handles Discord enforcement.
See Suicide Bomber rules above.
Once per game permanently nullifies the powers of one player.
Cannot target:
-  Group Mafia 
-  Cop 
-  King 
-  Rogue 
-  Granny 
-  Joker 
Can target Speaker, but disables only Speaker's active power.
Target is notified.
Once per game corrupts a living target.
Corruption is a status and does not itself make the target Mafia-aligned or add them to Group Mafia.
If Corruptor dies, the current corrupted target dies.
If the corrupted target dies first, Corruptor may corrupt another target.
Rogue may replace the Corruptor link according to Rogue rules.
Nightly frames a target to appear Mafia to applicable investigations.
Framing an already-Mafia target has no effect.
Target receives:
Taken
Framing does not affect Joker Hunter's Joker/Not Joker investigation behavior.
Once per game prevents everyone from speaking during the next day.
God can still communicate.
Copies a dead Group Mafia role.
Inherits the copied role's current power state.
Joins Group Mafia.
If Dark Templar survives the required condition through Rounds 0–5, then at the beginning of the 6th Day:
-  Dark Templar dies automatically 
-  transforms into Suicide Bomber 
-  may use Suicide Bomber that same day 
Dark Templar cannot save themselves from this automatic transformation/death.
No active power.
Counts as two effective Mafia for victory calculations.
Each night chooses a role included in the setup to appear as that role when revealed.
Gains no powers from the chosen appearance.
Diva sees the true Imposter role.
Converter has no active power of its own.
When successfully killed by a qualifying Villager-side killing power:
1.  Converter dies. 
2.  Converter chooses one eligible living Villager. 
3.  That player becomes Normal Mafia. 
4.  They join Group Mafia. 
5.  Their old powers are lost. 
6.  Their original role/alignment history remains preserved. 
Converter cannot convert:
-  King 
-  Cop 
-  Joker 
-  Speaker 
King killing Converter does not trigger conversion.
Suicide Bomber killing Converter does not trigger conversion.
Mafia killing Converter does not trigger conversion.
Multiple qualifying killers still produce only one conversion.
The Converter itself chooses the eligible target.
The engine must never automatically choose an eligible target such as the lowest seat.
Converter choice must be supplied as an explicit server-approved resolution choice.
Current qualifying Converter kill powers are exactly:
- jack_kill 
- sergeant_kill 
- crusader_kill 
give_gun is not itself a qualifying kill.
Mafia-aligned outsider.
Does not know Group Mafia roles.
Sees Group Mafia names only.
Current killing power is specifically:
kill_joker
This power can target Joker.
Outsider status does not grant immunity to Group Mafia or otherwise change target legality beyond its defined power.
Mafia-aligned outsider.
Is not part of Group Mafia's group-kill voting.
Its exact configured powers must come from the role/power configuration and must not be invented by the engine.
Neutrals do not have independent personal win conditions unless a specific role rule says otherwise.
Their current alignment/team determines their behavior for applicable mechanics.
Once per game night kill.
If successful, Thorne becomes the target's current role, including relevant current power state and statuses.
Thorne can therefore become any side.
If the copied target is Group Mafia, Thorne joins Group Mafia.
If the copied target is later resurrected by Witch under the applicable exception, the original target returns as Normal Villager.
Jester transformation depends on the successful cause:
Mafia Group kill:
-  Jester transforms into Normal Villager 
-  Jester survives 
Villager-side nighttime solo killer:
-  Jester transforms into Normal Mafia 
-  Jester survives 
Daytime voteout:
-  Jester transforms into Normal Mafia 
-  Jester survives 
King elimination:
-  Jester transforms into Normal Mafia 
-  Jester survives 
If Mafia group kill and Villager-side nighttime solo killer both successfully target Jester in the same night:
-  Jester dies 
Saved Mafia attack:
-  Jester remains unchanged 
Suicide Bomber daytime kill:
-  Jester dies 
BOOM may have multiple copies.
When BOOM dies, it may take one adjacent living player to the grave.
If both BOOM and the adjacent player choose:
-  the selected player dies 
If only one chooses:
-  that player dies 
If neither chooses:
-  nobody additional dies 
Adjacency uses current living seating.
Seats close after deaths/leaves.
BOOM is a death-trigger mechanism, not a conventional solo kill.
BOOM killing Granny does not trigger Granny's nighttime retaliation.
BOOM chain deaths continue through the death queue until all dependent effects are resolved.
Deaths must resolve through a queue.
A single victim may have multiple contributing causes while still producing one final death state.
Death processing must support:
-  protection 
-  prevented kills 
-  multiple killers 
-  death triggers 
-  transformations 
-  chain deaths 
-  resurrection interactions 
-  Converter selection 
-  role-specific consequences 
A death record must retain:
-  victim 
-  cause type 
-  primary source 
-  contributing sources 
-  successful kill state 
-  prevented state 
-  triggered effects 
-  round 
-  phase 
-  timestamp 
Action kinds:
- NIGHT_POWER 
- GROUP_MAFIA_KILL 
- DAY_VOTE 
- KING_ELIMINATION 
- SUICIDE_BOMBER 
Action states:
- NOT_SUBMITTED 
- SUBMITTED 
- LOCKED 
- INVALID 
- RESOLVED 
- NO_EFFECT 
Missing night action means no effect and does not consume the power.
Missing vote is resolved as missing when the voting phase closes.
Submitted actions may be modified until the applicable closure unless the specific mechanic locks them earlier.
Important runtime entities:
-  Game 
-  GamePlayer 
-  PlayerSession 
-  Action 
-  Vote 
-  MafiaVote 
-  Event 
-  Death Queue state 
-  Victory state 
Account support is planned for the future.
Account identity must remain separate from in-game PlayerSession identity.
Future conceptual relationship:
Account → PlayerSession → GamePlayer
Lifetime statistics must remain separate from mutable game state and can later be derived from immutable event history.
Game history should be represented through an immutable event log.
Important event types include:
- PLAYER_JOINED 
- PLAYER_LEFT 
- ROLE_ASSIGNED 
- ACTION_SUBMITTED 
- ACTION_BLOCKED 
- ACTION_REDIRECTED 
- PROTECTION_TRIGGERED 
- PLAYER_KILLED 
- PLAYER_ELIMINATED 
- PLAYER_TRANSFORMED 
- PLAYER_RESURRECTED 
- KING_ACTIVATED 
- SB_ACTIVATED 
- VOTE_STARTED 
- VOTE_RESOLVED 
- ROUND_STARTED 
- ROUND_ENDED 
- VICTORY_DECLARED 
- GOD_OVERRIDE 
Historical records must not be rewritten to reflect later transformations.
Game rules, role definitions, powers, statuses, and modes should remain configuration-driven where practical.
Configuration concepts:
-  Ruleset 
-  Modes 
-  Role Definitions 
-  Power Definitions 
-  Status Definitions 
-  Victory Rules 
Runtime should not hardcode role pools when configuration can represent them.
Store:
- ruleset_version 
- role_config_version 
- mode_version 
Role definitions describe capabilities.
Resolution logic handles interactions.
Event history records actual effects.
Three modes exist:
Simpler roles suitable for new players.
Current intended role pool:
Villager:
-  Normal Villager 
-  King 
-  Cop 
-  Doctor 
-  Sergeant 
-  Bodyguard 
-  Secret Service 
-  Commuter 
-  Survivor 
-  Granny 
-  Joker 
-  Arms Dealer 
Mafia:
-  Diva 
-  Godfather 
-  Cat 
-  Assassin 
-  Framer 
-  Don 
Neutral:
-  Jester 
-  BOOM 
All currently defined roles are available.
Turbo prioritizes fast game progression and is not necessarily equivalent to low bookkeeping.
Current intended role pool:
Villager:
-  Normal Villager 
-  King 
-  Cop 
-  Jack 
-  Sergeant 
-  Bodyguard 
-  LuckyGuard 
-  Granny 
-  Crusader 
-  Arms Dealer 
-  Survivor 
Mafia:
-  Godfather 
-  Cat 
-  Suicide Bomber 
-  Corruptor 
-  Assassin 
-  Joker Hunter 
-  Converter 
-  Don 
-  Framer 
Neutral:
-  BOOM 
-  Jester 
-  Thorne 
Turbo explicitly excludes:
-  Speaker 
-  Librarian 
-  Hypnotist 
-  Pollster 
-  Lawyer 
-  Undertaker 
-  Shapeshifter 
-  Doppelgänger 
-  Parasite 
-  Thief 
-  Bus Driver 
-  Brainwasher 
-  Dark Templar 
Recommended stack:
-  Frontend: React + Vite + TypeScript 
-  Backend: Python + FastAPI 
-  Real-time communication: WebSockets 
-  Database: PostgreSQL 
-  ORM: SQLAlchemy 
-  Reverse proxy: Nginx 
-  Authentication: simple game/session identity initially; registered accounts later 
-  Deployment: GCP VM initially 
-  Oracle resources: backup/staging/future secondary use 
-  Git/GitHub 
-  Docker Compose later 
-  HTTPS through Nginx + Let's Encrypt 
Do not introduce Firebase, Kubernetes, Redis, or other infrastructure unless a later architecture decision explicitly requires it.
Start as a modular monolith.
Future scaling may use multiple servers, load balancing, Redis/pub-sub, or similar infrastructure when actual player volume requires it.
The client must never be trusted with hidden state.
Server is the source of truth.
Hidden information must be filtered server-side before being sent to clients.
Reconnect tokens must be securely generated/stored.
IP/device information must not be used as the authoritative identity mechanism.
Secrets such as database credentials must never be committed to Git.
The project currently has:
-  SQLAlchemy models 
-  PostgreSQL database 
-  Alembic configuration 
-  JSON/Pydantic configuration 
-  role assignment 
-  role initialization 
-  power state management 
-  action validation 
-  generic action resolution/dispatch 
-  Mafia vote resolution 
-  day vote resolution 
-  Survivor replacement 
-  death queue 
-  death resolution 
-  death triggers 
The engine is currently separated from SQLAlchemy and HTTP layers.
The backend API is still mostly a scaffold.
The frontend is still mostly a React/Vite scaffold.
The engine has not yet been orchestrated into the complete persisted game lifecycle.
Existing code must be preserved and extended rather than replaced unnecessarily.
Never make these mistakes:
-  Cop does not have a kill power. 
-  King cannot target themselves. 
-  Suicide Bomber cannot target King or Joker. 
-  Joker cannot be killed by ordinary nighttime killers. 
-  Joker Hunter's current killing power is specifically kill_joker. 
-  Joker Hunter does not know Group Mafia roles. 
-  Converter does not automatically choose the lowest-seat or first eligible player. 
-  Converter selection must be explicit. 
- give_gun is not itself a kill. 
-  Arms Dealer's eventual gun kill must have its own explicit killing-power identity. 
-  Leaving the game is not the same as dying. 
-  Disconnecting is not the same as leaving. 
-  Original role must never be overwritten by transformation. 
-  Historical events must never be rewritten. 
-  Neutral roles do not automatically become part of victory-ratio calculations. 
-  Lawyer protection applies to normal daytime voting, not King elimination. 
-  Pollster selection occurs during the previous night. 
-  Survivor replacement occurs only when Survivor is actually in the Top Group. 
-  Round 0 disables powers. 
Planned future features include:
-  How-to-Play PDF downloadable from the game 
-  player-facing profiles 
-  MVP dashboard 
-  registered accounts 
-  lifetime statistics 
-  public room creation 
-  multiple simultaneous games 
-  global availability 
-  cosmetic/support/donation systems separate from game logic 
Future monetization must not create pay-to-win mechanics.
A future player-facing How-to-Play PDF must describe approved game rules.
It must not silently introduce new rules.
If the PDF and this engineering specification ever conflict, the conflict must be surfaced for human review.
Do not infer missing rules from the PDF.
Any change to a locked game rule requires an explicit human decision.
Codex must not make rule changes merely because another implementation seems simpler, more conventional, or technically convenient.
Implementation may be refactored while preserving behavior.
When behavior must change because of an explicitly approved rule change, the affected tests and documentation must also be updated.
End of canonical specification.
