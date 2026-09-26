"""Helpers for player-specific information that must never enter public state."""


def known_group_mafia_ids_for_assassin(
    *,
    player_id: str,
    current_role: str | None,
    players,
) -> tuple[str, ...]:
    """Return the current Group Mafia roster visible only to an Assassin.

    ``players`` may be any iterable of objects exposing ``player_id``,
    ``in_game`` and ``team`` attributes. The caller is responsible for placing
    the returned tuple only in the authenticated player's private payload.
    """
    if current_role != "assassin":
        return ()

    return tuple(
        player.player_id
        for player in players
        if player.player_id != player_id
        and player.in_game
        and player.team == "GROUP_MAFIA"
    )
