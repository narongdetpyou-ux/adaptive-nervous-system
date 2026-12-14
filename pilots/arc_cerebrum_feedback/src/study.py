"""ANS-ARC-ABC-07. C, L, M share 101 units. Only syn.fast can differ."""
import extension
import mix
import solver
import synthesis
from paint05 import paint_packet
from solver import digest, valid, score, choose, unseal

ARMS = "CLM"
ROUNDS = ["full", "t1", "t2", "t3"]
FAMILIES = "PTOR"
PREFIX = extension.ALL[:12] + ["syn.fast"] + extension.ALL[12:]
PILOT = ["syn.0"+f for f in FAMILIES]
FIXED = ["syn.1"+f for f in FAMILIES]
LEARNERS = set(PREFIX[:12])
# One worker per attempt. Only non-image progress, for a stop inside unit 13.
# The solver does not use this telemetry to choose a program or rank it.
TRACE13 = None


def schedule(i, regime):
    shift = (i + ROUNDS.index(regime)) % len(ARMS)
    order = ARMS[shift:] + ARMS[:shift]
    return order[::-1] if regime in ("t1", "t3") else order


def allocation(arm, signals):
    assert arm in ARMS
    return FIXED


def specs(demos, family):
    if family == "T":
        yield ["crop"]
    groups = {"T": ("raw", "old"), "O": ("component",), "R": ("colour", "slice", "fixed")}
    for spec in synthesis.selectors(demos):
        if spec[0] in groups[family]:
            yield spec
        elif family == "T" and spec[0] == "component":
            break
        elif family == "O" and spec[0] == "colour":
            break


def program(key, demos, guard):
    if key == "syn.fast":
        return synthesis.infer(demos, "fast", guard)
    index, family = int(key[4]), key[5]
    if family == "P":
        stream = paint_packet(demos, guard, index)
    else:
        choices = list(specs(demos, family))[index::4]
        stream = synthesis.pipelines(demos, choices, guard)
    for candidate in stream:
        if all(synthesis.execute(candidate,x) == y for x,y in demos):
            return candidate
    return None


def learn(key, demos, guard):
    if key.startswith("syn."):
        return program(key, demos, guard)
    if key in LEARNERS:
        return solver.fit(key, demos)
    return extension.fit(key, demos)


def predict(key, fitted, grid):
    if fitted is None:
        return None
    if key.startswith("syn."):
        if key == "syn.fast" and fitted["op"] == "line13":
            return mix.render(fitted, grid)[0]
        return synthesis.execute(fitted, grid)
    if key in LEARNERS:
        return solver.render(key, fitted, grid)
    return extension.render(key, fitted, grid)


def blind(key, observed, x, guard):
    model = learn(key, observed, guard)
    return predict(key, model, x)


def agreement(grid, target):
    if not valid(grid) or synthesis.size(grid) != synthesis.size(target):
        return 0.0
    same = sum(a == b for row, ref in zip(grid,target) for a,b in zip(row,ref))
    return same / (len(target) * len(target[0]))


def test_folds(key, demos, lock, guard):
    predictions = []
    for i, (x, _) in enumerate(demos):
        guard()
        predictions.append(blind(key, demos[:i]+demos[i+1:], x, guard))
    # One receiver acknowledgement commits all folds before scoring any of them.
    seal = lock(dict(unit=key, predictions=[digest(grid) for grid in predictions]))
    hits = [score(g,y) for g,(_,y) in zip(predictions,demos)]
    partial = 0.0
    if key in PILOT:
        partial = sum(agreement(g,y) for g,(_,y) in zip(predictions,demos))
    return seal, hits, partial


def learn13(arm, demos, guard, trace=None):
    """Run the same frozen fast generator anew for every training subset."""
    assert arm in ARMS and demos
    meta = dict(kind="unknown", color=None, trials=["old"],
                comparisons=0, reason="in_progress", crossings=0)
    if trace is not None:
        if trace["phase"] == "fold_fit":
            trace["folds"].append(meta)
        else:
            trace["full"] = meta
    model = learn("syn.fast", demos, guard)
    if model is not None:
        meta.update(kind="old", reason="matched")
        return model, meta
    if arm == "C":
        meta.update(kind="none", reason="old_empty")
        return None, meta
    model, meta = mix.fallback(arm, demos, guard, meta)
    if model is None:
        meta["kind"] = "none"
    return model, meta


def predict13(program, grid):
    if program is None:
        return None, dict(crossings=0, used=0, reason="no_program")
    if program["op"] == "line13":
        return mix.render(program, grid)
    image = synthesis.execute(program, grid)
    return image, dict(crossings=0, used=0, reason="ok" if valid(image) else "old_invalid")


def folds13(arm, demos, lock, guard, trace):
    predictions = []
    for i, (x, _) in enumerate(demos):
        trace.update(phase="fold_fit", index=i)
        guard()
        model, meta = learn13(arm, demos[:i]+demos[i+1:], guard, trace)
        trace.update(phase="fold_query")
        image, meta["query"] = predict13(model, x)
        predictions.append(image)
    trace.update(phase="fold_lock", index=None)
    seal = lock(dict(unit="syn.fast", predictions=[digest(g) for g in predictions]))
    hits = [score(g,y) for g,(_,y) in zip(predictions,demos)]
    return seal, hits


def attempt(raw, arm, control, lock, checkpoint, guard, cpu):
    global TRACE13
    TRACE13 = None
    assert arm in ARMS
    demos, questions = unseal(raw)
    n = len(demos)
    validate = n >= 2
    options, signals = [], []
    previous = "0"*64
    units = PREFIX + PILOT
    for i in range(1, 102):
        guard()
        if i == 98:
            units += allocation(arm, signals)
        key = units[i-1]
        seal, votes, partial = None, [], 0.0
        if i == 13:
            assert key == "syn.fast"
            start13 = cpu()
            TRACE13 = dict(full=None, folds=[], queries=[], cpu_ns=None,
                           phase="full_fit", index=None)
            if validate:
                seal, votes = folds13(arm, demos, lock, guard, TRACE13)
            TRACE13.update(phase="full_fit", index=None)
            fitted, _ = learn13(arm, demos, guard, TRACE13)
            TRACE13.update(phase="full_check")
        elif validate:
            seal, votes, partial = test_folds(key, demos, lock, guard)
        if key in PILOT:
            signals.append((sum(votes), partial))
        if i != 13:
            fitted = learn(key, demos, guard)
        hits = sum(score(predict(key,fitted,x),y) for x,y in demos) if fitted is not None else 0
        synthetic = key.startswith("syn.")
        if synthetic and fitted is not None:
            assert hits == n
        if i == 13:
            outputs = []
            for j, x in enumerate(questions):
                TRACE13.update(phase="query", index=j)
                image, info = predict13(fitted, x)
                TRACE13["queries"].append(info)
                if fitted is not None:
                    outputs.append(image)
            TRACE13.update(phase="rank", index=None)
        else:
            outputs = [predict(key,fitted,x) for x in questions] if fitted is not None else []
        eligible = bool(outputs) and all(valid(g) for g in outputs)
        length = 4 if synthetic else extension.LENGTH.get(key,1)
        rank = [n-hits, -sum(votes), length, key]
        if eligible:
            options.append((rank,key,outputs))
        out, ids = choose(options,len(questions))
        event = dict(i=i, ids=ids, out=out)
        if control:
            event["audit"] = [key, hits, eligible, digest(outputs), digest(fitted)]
        if arm != "A":
            entry = dict(unit=key, full=hits, length=length, allowed=eligible,
                         answer=digest(outputs), model=digest(fitted), previous_event_digest=previous,
                         fold=seal, votes=votes, partial=partial)
            if eligible and hits == n:
                entry.update(grids=outputs, program=fitted)
            if i == 13:
                TRACE13.update(phase="checkpoint", cpu_ns=cpu()-start13)
                entry["u13"] = {k:TRACE13[k] for k in ("full","folds","queries","cpu_ns")}
            previous = digest(entry)
            event.update(log=entry, event_hash=previous)
        checkpoint(event)
        if i == 13:
            TRACE13 = None
