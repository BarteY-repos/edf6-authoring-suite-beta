#!/usr/bin/env python3
from pathlib import Path
import sys,struct,math
HERE=Path(__file__).resolve().parent;sys.path.insert(0,str(HERE))
from map_binding_builder import extend_source_mapb
ROOT=HERE.parent.parent
SRC=ROOT/'Template/map.mapb'
def i32(b,o):return struct.unpack_from('<i',b,o)[0]
def u32(b,o):return struct.unpack_from('<I',b,o)[0]
def main():
    b=SRC.read_bytes();t1o,t1c,t2o,t2c=struct.unpack_from('<4I',b,0x18)
    assert (t1c,t2c)==(40,1143)
    # Native/source corpus evidence for transform lanes.
    rx=[];ry=[];rz=[];tail_nonzero=[0]*6
    for i in range(t2c):
        o=t2o+i*68
        r=struct.unpack_from('<3f',b,o+16)
        for arr,x in zip((rx,ry,rz),r):
            if x!=0.0: arr.append(x)
        for j in range(6):
            if struct.unpack_from('<I',b,o+28+j*4)[0]!=0:tail_nonzero[j]+=1
    assert (len(rx),len(ry),len(rz))==(13,497,13)
    assert min(ry)==-180.0 and max(ry)==178.0
    assert tail_nonzero==[0]*6
    sp={'stem':'sk_objstairs0001','model':'sk_objstairs0001.mdx','pos':(514.0,100.0,-134.0),'rot':(0.0,90.0,0.0)}
    out=extend_source_mapb(b,[sp])
    nt1o,nt1c,nt2o,nt2c=struct.unpack_from('<4I',out,0x18)
    assert nt1c==41 and nt2c==1144
    o=nt2o+(nt2c-1)*68
    assert struct.unpack_from('<3f',out,o+4)==sp['pos']
    assert struct.unpack_from('<3f',out,o+16)==sp['rot']
    print('PASS: MAPB T2 position + Euler rotation lanes and authored +90Y placement')
if __name__=='__main__':main()
