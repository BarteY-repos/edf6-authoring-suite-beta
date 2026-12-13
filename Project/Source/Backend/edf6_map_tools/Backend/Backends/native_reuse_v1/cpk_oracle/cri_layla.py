from __future__ import annotations
MAGIC=b'CRILAYLA'; MAX_OUTPUT_BYTES=1<<30
class ReverseBitReader:
    def __init__(self,b:bytes): self.b=b; self.i=len(b)-1; self.mask=0x80
    def read_bits(self,count:int)->int:
        v=0
        for _ in range(count):
            if self.i<0: raise EOFError('CRILAYLA bitstream ended')
            v=(v<<1)|(1 if self.b[self.i]&self.mask else 0)
            self.mask>>=1
            if not self.mask: self.mask=0x80; self.i-=1
        return v

def is_crilayla(data:bytes)->bool: return len(data)>=16 and data[:8]==MAGIC

def decompress(data:bytes,expected_extract_size:int=-1)->bytes:
    if not is_crilayla(data): raise ValueError('not CRILAYLA')
    body=int.from_bytes(data[8:12],'little'); comp_size=int.from_bytes(data[12:16],'little')
    total=body+0x100
    if total>MAX_OUTPUT_BYTES: raise ValueError('CRILAYLA output >1GiB safety limit')
    if expected_extract_size>=0 and expected_extract_size!=total: raise ValueError(f'CRILAYLA output {total} != ExtractSize {expected_extract_size}')
    header_off=0x10+comp_size
    if header_off<0x10 or header_off+0x100>len(data): raise ValueError('CRILAYLA ranges outside payload')
    result=bytearray(total); result[:0x100]=data[header_off:header_off+0x100]
    src_bytes=data[0x10:header_off]; pos=len(src_bytes)-1
    buf=0; bits=0; out_pos=total-1; stop=total-1-body
    while out_pos>stop:
        if not bits:
            if pos<0: raise EOFError('CRILAYLA bitstream ended')
            buf=src_bytes[pos]; pos-=1; bits=8
        bits-=1
        if not ((buf>>bits)&1):
            while bits<8:
                if pos<0: raise EOFError('CRILAYLA bitstream ended')
                buf=(buf<<8)|src_bytes[pos]; pos-=1; bits+=8
            bits-=8
            result[out_pos]=(buf>>bits)&0xff
            buf&=(1<<bits)-1 if bits else 0
            out_pos-=1
        else:
            while bits<13:
                if pos<0: raise EOFError('CRILAYLA bitstream ended')
                buf=(buf<<8)|src_bytes[pos]; pos-=1; bits+=8
            bits-=13
            offs=(buf>>bits)&0x1fff
            buf&=(1<<bits)-1 if bits else 0
            src=out_pos+offs+3; length=3; all_levels=True
            for width,mask in ((2,3),(3,7),(5,31),(8,255)):
                while bits<width:
                    if pos<0: raise EOFError('CRILAYLA bitstream ended')
                    buf=(buf<<8)|src_bytes[pos]; pos-=1; bits+=8
                bits-=width
                x=(buf>>bits)&mask
                buf&=(1<<bits)-1 if bits else 0
                length+=x
                if x!=mask: all_levels=False; break
            if all_levels:
                while True:
                    while bits<8:
                        if pos<0: raise EOFError('CRILAYLA bitstream ended')
                        buf=(buf<<8)|src_bytes[pos]; pos-=1; bits+=8
                    bits-=8
                    x=(buf>>bits)&0xff
                    buf&=(1<<bits)-1 if bits else 0
                    length+=x
                    if x!=255: break
            rem=out_pos-stop
            if length>rem: raise ValueError('CRILAYLA backreference overruns output')
            if src>=total: raise ValueError('CRILAYLA backreference source outside output')
            d_lo=out_pos-length+1; s_lo=src-length+1
            if s_lo<0: raise ValueError('CRILAYLA backreference source outside output')
            if offs+3>=length:
                result[d_lo:out_pos+1]=result[s_lo:src+1]
                out_pos-=length
            else:
                for _ in range(length):
                    result[out_pos]=result[src]; src-=1; out_pos-=1
    return bytes(result)
