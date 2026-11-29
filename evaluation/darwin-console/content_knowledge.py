"""Published handbook cards supplied to the three production stages."""
import re
from contextlib import nullcontext

from common import ROOT, filelock
from xhs_wiki import parse_card

STAGE_CARDS = {
    "tuxu-produce-content": (("topic", "reader-at-a-decision"), ("review", "audit-promises")),
    "tuxu-select-template": (("cover", "template-fit"), ("topic", "topic-material-budget")),
    "tuxu-render-note": (("copy", "lead-with-answer"), ("cover", "cover-and-title"), ("inner", "label-the-action"), ("review", "audit-promises")),
}


def published_cards(vault):
    # A new workspace can produce its first note before the knowledge service seeds the vault.
    live = vault.is_dir()
    home = vault if live else ROOT / "xhs-knowledge"
    with filelock(home / ".vault-meta/xhs-console.lock") if live else nullcontext():
        cards = []
        for path in sorted((home / "wiki/xhs").rglob("*.md")):
            card = parse_card(path)
            if card and card.get("status") == "active" and card.get("publish_to") == "xhs":
                cards.append({key: value for key, value in card.items() if key != "path"})
    return cards


def terms(text):
    words = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", str(text).lower())
    return {token for word in words for token in
            ([word] if word.isascii() or len(word) == 1 else [word[i:i+2] for i in range(len(word)-1)])}


def snapshot(data, customer, brief):
    cards = published_cards(data / "evaluation/vault")
    facts = customer.get("facts", {})
    query = terms(" ".join(str(s or "") for s in (
        brief, customer.get("category"), customer.get("sub"), facts.get("目标受众"), facts.get("产品描述"))))
    score = {c["id"]: 4 * len(query & terms(c["title"] + " " + " ".join(c["tags"])))
                        + len(query & terms(c["body"][:400])) for c in cards}
    result = {}
    for skill, stages in STAGE_CARDS.items():
        selected = []
        for stage, default in stages:
            choices = [c for c in cards if c["stage"] == stage]
            if choices:
                card = max(choices, key=lambda c: (score[c["id"]], c["id"] == default))
                selected.append({**{k: card[k] for k in ("id", "revision", "title", "stage")},
                                 "body": card["body"][:1600]})
        result[skill] = selected
    return result


def references(snapshot):
    return {skill: [{k: c[k] for k in ("id", "revision", "title")} for c in cards]
            for skill, cards in snapshot.items()}
