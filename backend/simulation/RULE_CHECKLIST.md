# Stage 1 Rule Verification Checklist

This checklist is based on `Mafiamadness_How_to_Play_v2.pdf` supplied with the project. The PDF remains the authoritative reference; this file is only a convenient checklist for log review.

## Lifecycle
- Lobby -> Role Assignment -> Round 0 Day -> first voteout -> Night -> Morning -> Victory Check -> Day -> Night -> ...
- Round 0 has no powers.
- Missing night action has no effect and does not consume a power.

## Setup
- Mafia:Villager starting ratios must be one of the documented configurations.
- Neutrals are excluded from the Mafia:Villager ratio unless transformed.
- Stage 1 may select only its configured 24-role pool.

## Victory
- Normal Mafia = 1 effective Mafia.
- Don = 2 effective Mafia (not currently in Stage 1 pool).
- Neutrals are excluded.
- Villager win: all effective Mafia are gone.
- Mafia win: living Villagers <= 3 x effective living Mafia.
- Victory is checked at the start of day after morning effects.

## Day voting
- Players vote in the Top Group stage.
- Highest-vote players form the Top Group; ties at the maximum all enter it.
- Final voting occurs among the Top Group.
- Persistent final ties proceed to tie-break according to the rules.

## Stage 1 roles
King, Cop, Doctor, Jack, Sergeant, Witch, Doppelganger, Lamb, Granny, Alcoholic, Secret Service, Undertaker, Hypnotist, Joker, Rogue, Diva, Brainwasher, Cat, Godfather, Suicide Bomber, Corruptor, Joker Hunter, Assassin, Jester.

For each simulation log, compare actual accepted effects and resulting state against the role descriptions and interaction rules in the supplied PDF. Do not infer a rule that is not documented there.
