"""Packetized copy of Synth 0.4.0 paint_programs. Only the feature slice changes."""
from itertools import product
from synthesis import feature, size

def paint_packet(d,guard,index):
    if not all(size(x)==size(y) for x,y in d):return
    kinds=['interior','near4.same','near8.same','near4','near8','border','cross','row','col','freq']
    kinds+=['part.'+str(n)+'.'+m+'.'+f for n,m,f in product((4,8),('mono','all'),('largest','size','frame','filled','square','gap','colors','width','height'))]
    for k in kinds[index::4]:
        guard()
        data=[(g,y,feature(g,k)) for g,y in d]
        for color in [False,True]:
            lut={};valid=True
            for g,y,a in data:
                for row,output,features in zip(g,y,a):
                    for v,t,f in zip(row,output,features):
                        key=(v if color else int(bool(v)),f)
                        if lut.setdefault(key,t)!=t:valid=False;break
                    if not valid:break
                if not valid:break
            # Bound dictionary complexity, independent of input dimensions.
            if valid and len(lut)<=20:
                yield dict(op='paint',feature=k,use_color=color,lut=[[v,f,z] for (v,f),z in sorted(lut.items())])

