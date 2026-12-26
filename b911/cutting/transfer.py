"""Transfer a solved mix to a new one, optionally repeating the whole cell.

A proposal is NOT a layout until Native.search(..., style=11, levels=5,
initial=...) and an independent solution check have both succeeded.
"""
from __future__ import annotations
from collections import defaultdict


def substitute(order, source_mix, source_poses, target_items, rng, copies=1, alternating=False):
    """Return target poses or None. No file I/O, hard-coded IDs or new dependencies.

    Both mixes must be for the same order. The donor uses order.items(source_mix)
    ordering. Assign complete sets by unit area, allowing a different target
    grade within each set. Match physical instances by (piece id, copy).
    """
    if not target_items or copies<1 or any(it.lock for it in target_items):
        return None
    original=order.items(source_mix)
    if not original or len(original)!=len(source_poses): return None
    if alternating and order.rotation=="fixed": return None
    shapes=order.shapes
    units=dict(zip(("S","M","L","XL"),order.areas))
    width=order.width
    source=defaultdict(dict)
    sizes={}
    span=0.
    for it,p in zip(original,source_poses):
        shape=shapes[it.shape]
        source[it.set_id][shape.pid,it.copy]=(shape,p)
        sizes[it.set_id]=shape.size
        span=max(span,p[0]+shape.width)
    needed=defaultdict(list)
    for j,it in enumerate(target_items):
        needed[it.set_id].append(j)
    if len(needed)!=len(source)*copies: return None

    slots=[(units[sizes[sid]],rng.random(),sid,k) for sid in source for k in range(copies)]
    slots.sort()
    groups=sorted(needed.values(), key=lambda ids:units[shapes[target_items[ids[0]].shape].size])
    proposal=[None]*len(target_items)
    for ids,(_,_,sid,k) in zip(groups,slots):
        available=source[sid]
        if len(available)!=len(ids): return None
        turn=alternating and k%2
        set_angle=None
        for j in ids:
            it=target_items[j]
            target=shapes[it.shape]
            match=available.get((target.pid,it.copy))
            if match is None or target.height>width: return None
            old,(x,y,a)=match
            if turn:
                x=span-x-old.width
                y=width-y-old.height
                a=180-a
            if it.angle>=0 and it.angle!=a: return None
            if order.rotation=="set":
                if set_angle is not None and set_angle!=a: return None
                set_angle=a
            x=max(0.,x+k*span+.5*(old.width-target.width))
            y=max(0.,min(width-target.height,y+.5*(old.height-target.height)))
            proposal[j]=(x,y,a)
    return proposal


def nearest_donor(order, mix, lengths):
    """Rank columns by density after allowing for the number of substitutions."""
    n=sum(mix)
    best=None
    value=-1.
    for m,L in lengths.items():
        k=sum(m)
        if not k or n%k or n//k>4 or m==mix or L<=0: continue
        r=n//k
        distance=sum(abs(a-r*b) for a,b in zip(mix,m))/(2*n)
        if distance>.5: continue
        quality=order.ideal(m)/L
        potential=quality-.035*distance
        if potential>value:
            value=potential
            best=(m,r)
    return best
