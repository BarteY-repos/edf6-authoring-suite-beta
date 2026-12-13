from __future__ import annotations
import struct

STORAGE_MASK=0xF0; STORAGE_ZERO=0x10; STORAGE_CONSTANT=0x30; STORAGE_PERROW=0x50
TYPE_MASK=0x0F; TYPE_U8=0x00; TYPE_S8=0x01; TYPE_U16=0x02; TYPE_S16=0x03
TYPE_U32=0x04; TYPE_S32=0x05; TYPE_U64=0x06; TYPE_S64=0x07; TYPE_FLOAT=0x08
TYPE_STRING=0x0A; TYPE_DATA=0x0B

def _u16(b,o): return int.from_bytes(b[o:o+2],'big')
def _u32(b,o): return int.from_bytes(b[o:o+4],'big')
def _u64(b,o): return int.from_bytes(b[o:o+8],'big')
def _signed(v,bits):
    return v-(1<<bits) if v & (1<<(bits-1)) else v

def _decrypt(packet:bytes)->bytes:
    out=bytearray(packet); c=0x5F; m=0x15
    for i in range(len(out)):
        out[i]^=c; c=(c*m)&0xFF
    return bytes(out)

def _cstring(content:bytes, strings_offset:int, rel:int)->str:
    p=strings_offset+rel
    if p<0 or p>=len(content): return ''
    e=content.find(b'\0',p)
    if e<0: e=len(content)
    raw=content[p:e]
    try: return raw.decode('utf-8','strict')
    except UnicodeDecodeError:
        return ''.join(chr(x) if 0x20<=x<=0x7e else f'\\x{x:02X}' for x in raw)

def _value(content,pos,type_id,strings_offset):
    sizes={TYPE_U8:1,TYPE_S8:1,TYPE_U16:2,TYPE_S16:2,TYPE_U32:4,TYPE_S32:4,TYPE_U64:8,TYPE_S64:8,TYPE_FLOAT:4,TYPE_STRING:4,TYPE_DATA:8}
    n=sizes.get(type_id)
    if n is None or pos<0 or pos+n>len(content): raise ValueError(f'bad @UTF value type/offset type=0x{type_id:02X} pos={pos}')
    if type_id==TYPE_U8: v=content[pos]
    elif type_id==TYPE_S8: v=_signed(content[pos],8)
    elif type_id==TYPE_U16: v=_u16(content,pos)
    elif type_id==TYPE_S16: v=_signed(_u16(content,pos),16)
    elif type_id==TYPE_U32: v=_u32(content,pos)
    elif type_id==TYPE_S32: v=_signed(_u32(content,pos),32)
    elif type_id==TYPE_U64: v=_u64(content,pos)
    elif type_id==TYPE_S64: v=_signed(_u64(content,pos),64)
    elif type_id==TYPE_FLOAT: v=struct.unpack('>f',content[pos:pos+4])[0]
    elif type_id==TYPE_STRING: v=_cstring(content,strings_offset,_u32(content,pos))
    else: v={'offset':_u32(content,pos),'size':_u32(content,pos+4)}
    return v,pos+n

def parse(packet:bytes)->dict:
    if len(packet)<8: raise ValueError('@UTF packet shorter than 8 bytes')
    encrypted=False; data=packet
    if data[:4]!=b'@UTF': data=_decrypt(packet); encrypted=True
    if data[:4]!=b'@UTF': raise ValueError('not plain or CRI-encrypted @UTF')
    table_size=_u32(data,4)
    if table_size<=0 or 8+table_size>len(data): raise ValueError('invalid @UTF table size')
    c=data[8:8+table_size]
    if len(c)<24: raise ValueError('@UTF content shorter than 24-byte header')
    rows_off=_u32(c,0); strings_off=_u32(c,4); data_off=_u32(c,8); table_name_rel=_u32(c,12)
    column_count=_u16(c,16); row_width=_u16(c,18); row_count=_u32(c,20)
    if not (24<=rows_off<=strings_off<=data_off<=len(c)): raise ValueError('invalid @UTF section offsets')
    if row_count>10_000_000 or column_count>4096: raise ValueError('unreasonable @UTF dimensions')
    cols=[]; cur=24
    for _ in range(column_count):
        if cur+5>len(c): raise ValueError('@UTF schema truncated')
        flags=c[cur]; name_rel=_u32(c,cur+1); cur+=5
        storage=flags&STORAGE_MASK; typ=flags&TYPE_MASK
        col={'flags':flags,'storage':storage,'type':typ,'name':_cstring(c,strings_off,name_rel)}
        if storage==STORAGE_CONSTANT:
            col['constant'],cur=_value(c,cur,typ,strings_off)
        elif storage not in (STORAGE_ZERO,STORAGE_PERROW):
            raise ValueError(f'unsupported @UTF storage 0x{storage:02X}')
        cols.append(col)
    if cur!=rows_off: raise ValueError(f'@UTF schema ends {cur}, rows start {rows_off}')
    rows=[]
    for ri in range(row_count):
        rp=rows_off+ri*row_width
        if rp+row_width>len(c): raise ValueError('@UTF row outside packet')
        rc=rp; row={}
        for col in cols:
            if col['storage']==STORAGE_CONSTANT: row[col['name']]=col['constant']
            elif col['storage']==STORAGE_ZERO: row[col['name']]=None
            else: row[col['name']],rc=_value(c,rc,col['type'],strings_off)
        if rc-rp!=row_width: raise ValueError('@UTF row width mismatch')
        rows.append(row)
    return {'encrypted':encrypted,'name':_cstring(c,strings_off,table_name_rel),'rows':rows,'columns':cols,
            'rows_offset':rows_off,'strings_offset':strings_off,'data_offset':data_off,'row_width':row_width,'row_count':row_count}
