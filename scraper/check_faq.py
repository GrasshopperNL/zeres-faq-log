#!/usr/bin/env python3
"""Haalt de Zeres FAQ op, vergelijkt met de vorige momentopname en logt wijzigingen.

Uitvoer (in docs/data, zodat GitHub Pages het kan tonen):
  faq.json      huidige FAQ (groepen met vragen en antwoorden)
  faq.md        dezelfde FAQ als leesbare tekst (handig voor git diffs)
  changes.json  logboek van alle gedetecteerde wijzigingen, nieuwste eerst
"""
import difflib
import json
import os
import re
import sys
from datetime import datetime, timezone
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

URL = "https://www.zeres.nl/faq/"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "docs", "data")
FAQ_JSON = os.path.join(DATA, "faq.json")
FAQ_MD = os.path.join(DATA, "faq.md")
CHANGES_JSON = os.path.join(DATA, "changes.json")

BLOCKS = {"p", "div", "ul", "ol", "li", "h2", "h3", "h4", "h5", "table", "tr", "blockquote"}


def norm(s: str) -> str:
    s = s.replace("\xa0", " ").replace("\r", "")
    s = re.sub(r"[ \t\f\v]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def to_text(node) -> str:
    """Zet een antwoord om naar platte tekst met behoud van alinea's, regels en links."""
    out = []

    def walk(n):
        if isinstance(n, NavigableString):
            out.append(re.sub(r"[\r\n]+", " ", str(n)))
            return
        if not isinstance(n, Tag):
            return
        if n.name == "br":
            out.append("\n")
            return
        if n.name in ("script", "style"):
            return
        if n.name == "li":
            out.append("\n• ")
        elif n.name in BLOCKS:
            out.append("\n\n")
        for c in n.children:
            walk(c)
        if n.name == "a" and n.get("href"):
            href = urljoin(URL, n["href"].strip())
            label = n.get_text(" ", strip=True)
            if href and not href.startswith("#") and href not in label:
                out.append(f" ({href})")
        if n.name in BLOCKS:
            out.append("\n\n")

    walk(node)
    return norm("".join(out))


def scrape() -> dict:
    r = requests.get(
        URL,
        timeout=30,
        headers={
            # Standaard bot opmaak; zonder "Mozilla/5.0 (compatible; ...)" geeft de site HTTP 406.
            "User-Agent": "Mozilla/5.0 (compatible; zeres-faq-log/1.0; "
                          "+https://github.com/GrasshopperNL/zeres-faq-log)",
            "Accept": "text/html",
        },
    )
    r.raise_for_status()
    r.encoding = "utf-8"
    return parse(r.text)


def parse(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")

    groups = []
    for title in soup.select("h2.faq-group-title"):
        lst = title.find_next_sibling(class_="faq-list")
        items = []
        if lst:
            for d in lst.select("details.faq-item"):
                s = d.find("summary")
                a = d.select_one(".faq-answer")
                if not s:
                    continue
                items.append({"q": norm(s.get_text(" ")), "a": to_text(a) if a else ""})
        groups.append({"title": norm(title.get_text(" ")), "items": items})

    total = sum(len(g["items"]) for g in groups)
    if not groups or total < 5:
        # Beveiliging: als de site verbouwd is of een foutpagina geeft, niets overschrijven.
        sys.exit(f"Onverwachte paginastructuur ({len(groups)} groepen, {total} vragen); gestopt.")
    return {"source": URL, "groups": groups}


TOKEN = re.compile(r"\s+|\w+|[^\w\s]", re.UNICODE)


def word_diff(old: str, new: str):
    """Woordniveau diff als lijst van [type, tekst] met type eq/del/ins."""
    a, b = TOKEN.findall(old), TOKEN.findall(new)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    ops = []

    def add(kind, text):
        if not text:
            return
        if ops and ops[-1][0] == kind:
            ops[-1][1] += text
        else:
            ops.append([kind, text])

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            add("eq", "".join(a[i1:i2]))
        else:
            add("del", "".join(a[i1:i2]))
            add("ins", "".join(b[j1:j2]))
    return ops


def flatten(faq):
    out = {}
    for gi, g in enumerate(faq["groups"]):
        for it in g["items"]:
            out.setdefault(it["q"], {"group": g["title"], "gi": gi, "a": it["a"]})
    return out


def similarity(x, y):
    return difflib.SequenceMatcher(None, x, y, autojunk=False).ratio()


def compare(old, new):
    changes = []

    # Groepen (secties)
    ot = [g["title"] for g in old["groups"]]
    nt = [g["title"] for g in new["groups"]]
    sm = difflib.SequenceMatcher(None, ot, nt, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        olds, news = ot[i1:i2], nt[j1:j2]
        if tag == "replace" and len(olds) == len(news):
            for o, n in zip(olds, news):
                changes.append({"type": "group_renamed", "old": o, "new": n, "diff": word_diff(o, n)})
            continue
        for o in olds:
            changes.append({"type": "group_removed", "title": o})
        for n in news:
            changes.append({"type": "group_added", "title": n})

    renamed = {c["old"]: c["new"] for c in changes if c["type"] == "group_renamed"}

    # Vragen
    of, nf = flatten(old), flatten(new)
    removed = [q for q in of if q not in nf]
    added = [q for q in nf if q not in of]

    # Hernoemde vraag herkennen: verdwenen + nieuwe vraag met (vrijwel) hetzelfde antwoord
    for q_old in list(removed):
        best, score = None, 0.0
        for q_new in added:
            s = similarity(of[q_old]["a"], nf[q_new]["a"]) * 0.7 + similarity(q_old, q_new) * 0.3
            if s > score:
                best, score = q_new, s
        if best and score >= 0.75:
            removed.remove(q_old)
            added.remove(best)
            ch = {
                "type": "question_renamed",
                "group": nf[best]["group"],
                "old": q_old,
                "new": best,
                "q_diff": word_diff(q_old, best),
            }
            if of[q_old]["a"] != nf[best]["a"]:
                ch["diff"] = word_diff(of[q_old]["a"], nf[best]["a"])
            changes.append(ch)

    for q in added:
        changes.append({"type": "added", "group": nf[q]["group"], "q": q, "a": nf[q]["a"]})
    for q in removed:
        changes.append({"type": "removed", "group": of[q]["group"], "q": q, "a": of[q]["a"]})

    for q in nf:
        if q in of:
            o, n = of[q], nf[q]
            if o["a"] != n["a"]:
                changes.append({"type": "changed", "group": n["group"], "q": q, "diff": word_diff(o["a"], n["a"])})
            if renamed.get(o["group"], o["group"]) != n["group"]:
                changes.append({"type": "moved", "q": q, "old": o["group"], "new": n["group"]})
    return changes


def to_md(faq, stamp):
    lines = [f"# Zeres FAQ", "", f"Bron: {faq['source']}  ", f"Opgehaald: {stamp}", ""]
    for g in faq["groups"]:
        lines += [f"## {g['title']}", ""]
        for it in g["items"]:
            lines += [f"### {it['q']}", "", it["a"], ""]
    return "\n".join(lines)


def load(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def dump(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main():
    os.makedirs(DATA, exist_ok=True)
    now = datetime.now(timezone.utc)
    local = now.astimezone(ZoneInfo("Europe/Amsterdam"))
    stamp = local.strftime("%Y-%m-%d %H:%M")

    # Optioneel: python check_faq.py --file pagina.html  (testen met een opgeslagen pagina)
    if len(sys.argv) == 3 and sys.argv[1] == "--file":
        with open(sys.argv[2], encoding="utf-8") as f:
            new = parse(f.read())
    else:
        new = scrape()
    old = load(FAQ_JSON, None)
    log = load(CHANGES_JSON, {"entries": []})
    n_q = sum(len(g["items"]) for g in new["groups"])

    if old is None:
        log["entries"].insert(0, {
            "date": local.strftime("%Y-%m-%d"), "time": stamp, "baseline": True,
            "summary": f"Eerste momentopname: {len(new['groups'])} secties, {n_q} vragen.",
            "changes": [],
        })
        print("Eerste momentopname opgeslagen.")
    else:
        changes = compare({"groups": old["groups"]}, new)
        if not changes:
            print("Geen wijzigingen.")
            log["last_checked"] = stamp
            dump(CHANGES_JSON, log)
            return
        log["entries"].insert(0, {"date": local.strftime("%Y-%m-%d"), "time": stamp, "changes": changes})
        print(f"{len(changes)} wijziging(en) gevonden.")

    log["last_checked"] = stamp
    new_out = {"source": URL, "fetched": stamp, "groups": new["groups"]}
    dump(FAQ_JSON, new_out)
    dump(CHANGES_JSON, log)
    with open(FAQ_MD, "w", encoding="utf-8") as f:
        f.write(to_md(new_out, stamp))


if __name__ == "__main__":
    main()
