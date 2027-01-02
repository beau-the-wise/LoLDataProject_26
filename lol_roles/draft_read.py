"""What a draft means: each team's type, and the few things worth changing because of it.

live_lobby calls this on every champ select change; the overlay and the live page show the result.

Team types are my_comps' comp classes (the ones your dashboard uses), read from the champions known so far.
Tips come in two kinds. "measured" ones are the team-mix points from the ladder crawl (what an AP, AD or frontline pick is
worth). "rule" ones are general League advice about playing with or against a type: judgement calls, not measured here.
"""
from __future__ import annotations

from .comp_traits import HARD_CC, HEALING, STEALTH
from .my_comps import classify

MIN_KNOWN = 3      # champions needed before a team gets a type
MIN_WORTH = 1.0    # win-rate points an AP / AD / frontline pick must be worth to be mentioned

# type -> (with it: how your team wins, against it: what to do)
PLAYBOOK = {
    "Engage": ("You start the fights: group for objectives and go in first",
               "They want one big 5v5: spread out, and fight after their engage misses"),
    "Skirmish": ("Strong in small fights: contest river and early objectives",
                 "Skip long early brawls: keep range and fight as five"),
    "Dive": ("Pick one target and jump together, from the side",
             "They jump your backline: stay close together and save your escape for it"),
    "Poke": ("Chip them down before objectives, and back off when they run at you",
             "Don't trade at range: force the fight early or come from the side"),
    "Protect the carry": ("Play front to back and keep your carry alive",
                          "Get to their carry, or outnumber them before the carry scales"),
    "Balanced": ("No single plan: play for whichever lane gets ahead", None),
}


def counts(names: list[str], info: dict) -> dict:
    g = lambda n, k: info.get(n, {}).get(k)
    return {"n": len(names), "ap": sum(g(n, "dmg") == "AP" for n in names), "ad": sum(g(n, "dmg") == "AD" for n in names),
            "front": sum(bool(g(n, "front")) for n in names), "tank": sum(bool(g(n, "tank")) for n in names)}


def team_type(names: list[str], info: dict, nid: dict, ddragon: dict | None, support: str | None = None) -> dict:
    """{type, final, n, ap, ad, front, tank}; type is None until MIN_KNOWN champions are known."""
    out = {"type": None, "final": len(names) == 5, **counts(names, info)}
    if len(names) >= MIN_KNOWN and ddragon:
        cls = classify([nid.get(n, 0) for n in names], ddragon, nid.get(support))[0]
        out["type"] = cls if cls in PLAYBOOK else "Balanced"     # the leftover classes aren't a plan
    return out


def and_list(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def enemy_tips(enemy: list[str], e: dict) -> list[dict]:
    """What their champions call for, most important first."""
    tips = []
    rule = lambda text: tips.append({"kind": "rule", "text": text})
    if e["n"] >= 4 and e["ad"] >= 4:
        rule(f"{e['ad']} of their {e['n']} deal AD: build armor early")
    elif e["n"] >= 3 and e["ap"] >= 3:
        rule(f"{e['ap']} of their {e['n']} deal AP: build magic resist")
    heal = [n for n in enemy if n in HEALING]
    if len(heal) >= 2:
        rule(f"Buy anti-heal: {and_list(heal)}")
    stealth = [n for n in enemy if n in STEALTH]
    if stealth:
        rule(f"Carry control wards: {and_list(stealth)} can go invisible")
    cc = [n for n in enemy if n in HARD_CC]
    if len(cc) >= 3:
        rule(f"{len(cc)} hard-CC champions: consider tenacity or a cleanse")
    if e["n"] == 5 and e["front"] == 0:
        rule("They have no frontline: you can go straight at their carries")
    return tips


def tips(ours: dict, theirs: dict, enemy: list[str], mix: dict | None, locked: bool, limit: int = 4) -> list[dict]:
    """The few things that matter now. Before you lock: what your pick should bring. Always: how to play it."""
    out = []
    if mix and not locked:
        ap, front = mix["worth_ap"], mix["worth_front"]
        if abs(ap) >= MIN_WORTH:
            out.append({"kind": "measured", "text": f"Pick {'AP' if ap > 0 else 'AD'}: worth +{abs(ap):.1f} over {'AD' if ap > 0 else 'AP'} here"})
        if front >= MIN_WORTH:
            out.append({"kind": "measured", "text": f"Pick a frontline: a tank or bruiser is worth +{front:.1f}"})
    if theirs["type"] and PLAYBOOK[theirs["type"]][1]:
        out.append({"kind": "rule", "text": PLAYBOOK[theirs["type"]][1]})
    if ours["type"] and locked:
        out.append({"kind": "rule", "text": PLAYBOOK[ours["type"]][0]})
    return (out + enemy_tips(enemy, theirs))[:limit]
