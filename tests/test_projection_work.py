"""Count repeated projection work instead of relying on machine-specific timings."""

from backend.application.matches.quick import QuickTable
from backend.domains.werewolf.decision_adapter import WerewolfDecisionAdapter
from backend.engine.models import GameEvent
from backend.engine.visibility import Visibility


def test_moderator_does_not_build_and_discard_the_public_log(monkeypatch):
    game = QuickTable(32, 12, "watch", None, [])
    game.play_turn()
    state = game.state
    expected = state.snapshot(show_private=True)

    def unexpected(event):
        raise AssertionError("duplicate public projection")

    monkeypatch.setattr(state, "_public_event_dict", unexpected)
    assert state.snapshot(show_private=True) == expected


def test_local_history_is_serialized_once_and_never_crosses_recipients(monkeypatch):
    game = QuickTable(32, 12, "watch", None, [])
    game._select = lambda kind, options: (options[0], "")
    encoded = []
    compacted = []
    convert = GameEvent.to_dict
    compact = WerewolfDecisionAdapter._compact_event

    def count_event(event):
        encoded.append(event.id)
        return convert(event)

    def count_compact(event):
        if event["visibility"] == "public":
            compacted.append(event["id"])
        return compact(event)

    with monkeypatch.context() as patch:
        patch.setattr(GameEvent, "to_dict", count_event)
        patch.setattr(WerewolfDecisionAdapter, "_compact_event", staticmethod(count_compact))
        game.play_turn()
    assert len(encoded) <= 2 * len(game.state.events)  # decision history plus final timeline
    assert compacted and len(set(compacted)) == len(compacted)
    for p in game.state.players:
        assert game.visibility.for_player(game.state, p.id) == Visibility().for_player(game.state, p.id)


def test_incremental_views_match_reference_for_all_sizes_and_hidden_roles():
    for n in (8, 9, 10, 12):
        for seed in range(4):
            opts = {"seed": seed, "count": n, "mode": "watch", "role": None, "moves": []}
            fast, reference = QuickTable(**opts), QuickTable(**opts)
            reference.visibility = Visibility()
            reference.decision_adapter = WerewolfDecisionAdapter()
            for game in (fast, reference):
                game._select = lambda kind, options: (options[0], "")
            assert fast.play_turn() == reference.play_turn()
