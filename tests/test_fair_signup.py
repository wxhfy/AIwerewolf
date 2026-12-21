from collections import Counter

from backend.engine.game import WerewolfGame


def test_auto_signup_and_badge_fallback_are_blind_to_roles():
    for seed in range(24):
        game = WerewolfGame(seed=seed, player_count=9)
        players = game.state.players

        def draw():
            return [p.seat for p in game._pick_badge_candidates(players)], game._pick_badge_successor(players).seat

        original = draw()
        # Same seats and living players, different hidden deal and input order.
        roles = [(p.role, p.alignment) for p in players]
        for p, (role, side) in zip(players, roles[1:] + roles[:1], strict=True):
            p.role, p.alignment = role, side
        players.reverse()
        assert draw() == original


def test_every_seat_can_run_and_ordinary_villagers_are_not_ineligible():
    seats = Counter()
    roles = Counter()
    for seed in range(360):
        game = WerewolfGame(seed=seed, player_count=9)
        choices = game._pick_badge_candidates(game.state.players)
        assert len({p.seat for p in choices}) == 3
        seats.update(p.seat for p in choices)
        roles.update(p.role.value for p in choices)
    assert all(75 <= seats[i] <= 165 for i in range(1, 10))
    assert 275 <= roles["Villager"] <= 445
