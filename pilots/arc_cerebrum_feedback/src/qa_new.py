"""Synthetic-only QA for the three Cerebrum units."""
import json
import cerebrum as C


def _g(*rows):
    return [list(map(int,row)) for row in rows]


def _fit(unit,d):
    original = json.dumps(d)
    ps,stats = C.fit(unit,d,lambda: None)
    assert stats['accepted']==len(ps)<=6
    assert stats['attempts']==len(ps)+sum(stats['reasons'].values())
    assert stats['repairs']==(stats['attempts'] if unit=='b.repair' else 0)
    assert len(set(json.dumps(p,sort_keys=True) for p in ps))==len(ps)
    assert json.loads(json.dumps([ps,stats]))==[ps,stats]
    for p in ps:
        for x,y in d:
            z = C.predict(p,x)
            assert z==y and z is not x
    assert json.dumps(d)==original
    return ps,stats


def suite():
    g = _g
    checks = []
    x = g('11111','12221','12321','12221','11111')
    y = g('33333','32223','32123','32223','33333')
    p,s = _fit('b.rel',[(x,y)])
    assert p[0]['op']=='rings' and C.predict(p[0],g('444','454','444'))==g('555','545','555')
    assert C.predict(p[0],g('011','101','111')) is None
    checks.append('reverse_layers')
    a = (g('121','040'),g('7'))
    b = (g('123','040'),g('2'))
    p,s = _fit('b.rel',[a,b])
    assert p[0]['op']=='classify' and C.predict(p[0],g('303','202'))==g('7')
    assert not any(t['op']=='classify' for t in _fit('b.rel',[a])[0])
    checks.append('symmetry_and_fold_isolation')
    p,s = _fit('b.rel',[(g('11001','00001','00000'),g('22003','00003','00000'))])
    assert any(t.get('role')=='part:axis' for t in p)
    checks.append('component_roles')
    p,s = _fit('b.delta',[(g('11122211'),g('121'))])
    assert p[0]['op']=='compress'
    checks.append('compress')
    p,s = _fit('b.delta',[(g('1009200'),g('0019002'))])
    assert any(t.get('wall')==9 and t.get('direction')=='right' for t in p)
    checks.append('gravity_with_obstacle')
    p,s = _fit('b.delta',[(g('01000'),g('00100'))])
    assert any(t['op']=='shift' for t in p)
    checks.append('translation')
    x = g('00000','01110','01010','01110','00000')
    y = g('00000','01110','01810','01110','00000')
    p,s = _fit('b.repair',[(x,y)])
    assert s['seeds'] and s['repairs']>0
    hole = next(t for t in p if t['base']=='identity' and t['role']=='hole')
    assert C.predict(hole,g('222','202','222'))==g('222','282','222')
    assert C.predict(hole,g('222','200','222'))==g('222','200','222')
    assert _fit('b.repair',[(x,y)])==(p,s)
    checks.append('repair_and_preserve_correct_pixels')
    ps,st = _fit('b.repair',[(g('1'),g('1'))])
    assert not ps and not st['repairs']
    checks.append('no_partial_seed_no_repair')
    return dict(ok=True,total=len(checks),checks=checks)


if __name__=='__main__':
    print(json.dumps(suite(),sort_keys=True))
