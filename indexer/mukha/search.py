"""Name search with AND / OR:  "Mom AND Dad",  "Mom, Dad",  "Anya or Ravi",  "Mom & Dad or Priya"."""
import re
from dataclasses import dataclass, field

_OR = re.compile(r"\s+or\s+|\|", re.I)
_AND = re.compile(r"\s+and\s+|[&,+]", re.I)


@dataclass
class Result:
    photos: list = field(default_factory=list)       # (photo_id, path, taken_at)
    groups: list = field(default_factory=list)       # resolved: list of OR-branches, each a list of person ids
    unknown: list = field(default_factory=list)      # names that match nobody
    ambiguous: dict = field(default_factory=dict)    # name -> candidate names


def parse(q: str) -> list[list[str]]:
    """'A and B or C' -> [['A','B'],['C']]  (OR of ANDs)."""
    return [[t.strip() for t in _AND.split(b) if t.strip()] for b in _OR.split(q) if b.strip()]


def resolve(con, term: str):
    """(person_id | None, candidates). Exact name wins, then a unique prefix, then a unique substring."""
    rows = con.execute("SELECT id, name FROM people WHERE name IS NOT NULL").fetchall()
    t = term.lower()
    for pred in (lambda n: n.lower() == t, lambda n: n.lower().startswith(t), lambda n: t in n.lower()):
        hit = [r for r in rows if pred(r[1])]
        if len(hit) == 1:
            return hit[0][0], []
        if hit:
            return None, [r[1] for r in hit]
    return None, []


def search(con, q: str, limit: int = 5000) -> Result:
    res = Result()
    for branch in parse(q):
        ids = []
        for term in branch:
            pid, cands = resolve(con, term)
            if pid is not None:
                ids.append(pid)
            elif cands:
                res.ambiguous[term] = cands
            else:
                res.unknown.append(term)
        if ids and len(ids) == len(branch):
            res.groups.append(sorted(set(ids)))
    if not res.groups:
        return res
    parts, args = [], []
    for g in res.groups:           # photos where EVERY person of the branch has a face
        parts.append(f"SELECT photo_id FROM faces WHERE person_id IN ({','.join('?' * len(g))}) "
                     f"GROUP BY photo_id HAVING COUNT(DISTINCT person_id)=?")
        args += [*g, len(g)]
    res.photos = con.execute(
        f"SELECT p.id, p.path, p.taken_at FROM photos p WHERE p.id IN ({' UNION '.join(parts)}) "
        f"ORDER BY p.taken_at, p.path LIMIT ?", (*args, limit)).fetchall()
    return res
