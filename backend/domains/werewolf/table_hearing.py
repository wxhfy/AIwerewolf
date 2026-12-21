"""Find one pre-vote question and citeable public lines from today's debate."""

from backend.domains.werewolf.table_bot import public_stance


def hearing_plan(events, day, human, voters, alive, version=7):
    if human not in alive:
        return None
    positions = {}
    for event in events:
        actor = event["actor"]
        if (
            actor not in voters
            or event["day"] != day
            or event["kind"] != "speech"
            or event["private"]
            or event["phase"] not in {"DAY_SPEECH", "DAY_SHERIFF_CLOSING"}
            or event.get("addressed")
        ):
            continue
        subject = event.get("retort") or event.get("pledge") or public_stance(event["text"], version)
        if subject and subject != actor:
            positions[actor] = (subject, event["seq"])
    recent = sorted(positions, key=lambda actor: positions[actor][1], reverse=True)
    for challenger in recent:
        if challenger == human or positions[challenger][0] != human:
            continue
        evidence = {}
        for actor in recent:
            subject, seq = positions[actor]
            if actor in {human, challenger} or subject in {human, challenger} or subject not in alive:
                continue
            if subject not in evidence:
                evidence[subject] = {"seq": seq, "subject": subject, "support": 0}
            evidence[subject]["support"] += 1
        if evidence:
            return challenger, list(evidence.values())[:2]
    return None
