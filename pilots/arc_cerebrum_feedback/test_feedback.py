"""Run with python3 -B test_feedback.py. No task files needed."""
import sys
sys.path.insert(0,'src')
import feedback as F

def qa():
    g=lambda:None
    # A shape error, a colour error, a change of width
    y=[[1,0,1,1]]
    assert F.profile([y],[[[3,0,2,1]]])['B']==2
    assert F.profile([y],[[[0,0,1,1]]])['A']==1
    assert 'W' in F.profile([y],[[[1]]])
    assert len(set(F.PAIRS))==14
    assert F.parcel(y,1,4,1,2)==[[0,1,1,1]]
    d=[(y,[[2,0,2,2]]),([[1,1,0]],[[2,2,0]])]
    fixed=F.Search(d,False,g)
    adaptive=F.Search(d,True,g)
    assert fixed.round()[0]=='AB'
    assert adaptive.round()[0]=='B'
    assert F.execute(adaptive.hits[0],[[0,1]])==[[0,2]]
    # Test repeated choice and actual material change in discrepancy.
    d=[([[1,0,0,2]],[[3,2,4]]),([[1,1,0,2]],[[3,1,2]])]
    s=F.Search(d,True,g)
    steps=[s.round() for i in range(len(F.MENU))]
    assert len(s.used)==len(F.MENU) and s.turns==len(F.MENU)
    assert s.replans and s.changed
    assert s.round() and s.level==1
    assert F.execute([['panel',1,2,0,[1,0],'stack']],[[1,2]])==[[2,1]]
    # Check that withholding a different target leaves fold 0's output unchanged.
    images=[]
    for hidden in ([[5]],[[3,1,1,2]]):
        d0=[(y,hidden),d[1]]
        fold=F.Search(d0[1:],True,g)
        images.append([fold.round() for _ in range(4)])
    assert images[0]==images[1]
    return dict(menu=len(F.MENU),fold_invariant=True,synthetic_hit=True,repeat=True)
if __name__=='__main__':
    print(qa())
