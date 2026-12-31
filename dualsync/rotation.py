"""Suggest address changes without treating a model name as identity."""
from collections import defaultdict


def rotations(local, win):
    groups = defaultdict(set)
    for (adapter, address) in local.keys() | win.keys():
        records = [side[adapter, address] for side in (local, win) if (adapter, address) in side]
        models = {r.model() for r in records if r.name}
        if len(models) != 1 or not all(models):
            continue
        if any(r.bad or 'LTK' not in r.fields or 'LinkKey' in r.fields
               or r.fields.get('AddressType') != 1 for r in records):
            continue
        groups[adapter, address[:-3], models.pop()].add(address)

    history, proposals = {}, {}
    for (adapter, _, _), addresses in groups.items():
        if len(addresses) < 2:
            continue
        # Canonical MAC strings have fixed width. Never infer a carry or wrap.
        newest = max(addresses)
        if int(newest[-2:], 16) - int(min(addresses)[-2:], 16) >= 128:
            continue
        current = (adapter, newest)
        latest = win.get(current)
        older = addresses - {newest}
        if any(win[adapter, old].last_used > latest.last_used
               for old in older if (adapter, old) in win and latest and latest.last_used):
            continue
        for old in older:
            history[adapter, old] = newest
        sources = [old for old in older if (adapter, old) in local]
        if latest and current not in local and sources and latest.model() and local[adapter, max(sources)].model():
            proposals[current] = max(sources)
    return history, proposals
