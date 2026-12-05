# -*- coding: utf-8 -*-
"""《开放空间》私有服务端网络层（骨架，验证过的核心 codec）
wire 格式: [u16 BE = PacketHead proto 长度][PacketHead proto][body]
  head.flag & 1 -> body = [varint 解压后长度][snappy RAW block]
对 3196 个真实压缩帧的交叉验证（cramjam）为 0 差异；解压器与 decode_capture.py 相同实现。
依赖: google.protobuf（工作区 python 自带）。运行前把本目录设为 cwd 或加 sys.path。
"""
import os as _os
def _find_root(_p=__file__):
    _d = _os.path.dirname(_os.path.abspath(_p))
    while True:
        if _os.path.isdir(_os.path.join(_d, 'out')) and _os.path.isdir(_os.path.join(_d, 'scripts')):
            return _d
        _n = _os.path.dirname(_d)
        if _n == _d:
            raise RuntimeError('portable root not found')
        _d = _n
_R = _find_root()
_G = _os.path.join(_os.path.dirname(_R), 'Game')
_LAU = _os.path.dirname(_os.environ.get('LOCALAPPDATA') or _os.path.join(_os.path.expanduser('~'), 'AppData', 'Local'))
_PY = _os.path.join(_R, 'python')
_PYEXE = _os.path.join(_PY, 'python.exe')
import io, os, struct, json

BASE = (_R + r'')
AN = os.path.join(BASE, 'out/analysis')

# ---------------- snappy raw（纯 python，双向） ----------------
def snappy_raw_decompress(comp):
    out = bytearray(); i = 0; n = len(comp)
    while i < n:
        tag = comp[i]; i += 1
        t = tag & 3
        if t == 0:
            ln = tag >> 2
            if ln < 60:
                ln += 1
            else:
                nb = ln - 59
                ln = 0
                for j in range(nb):
                    ln |= comp[i + j] << (8 * j)
                i += nb
                ln += 1
            out.extend(comp[i:i+ln]); i += ln
        else:
            if t == 1:
                ln = 4 + ((tag >> 2) & 7)
                off = ((tag & 0xE0) << 3) | comp[i]; i += 1
            elif t == 2:
                ln = 1 + (tag >> 2)
                off = comp[i] | (comp[i+1] << 8); i += 2
            else:
                ln = 1 + (tag >> 2)
                off = comp[i] | (comp[i+1] << 8) | (comp[i+2] << 16) | (comp[i+3] << 24); i += 4
            pos = len(out)
            if off <= 0 or off > pos:
                raise ValueError('snappy bad offset %d at pos %d' % (off, pos))
            pat = bytes(out[pos-off:pos])
            if ln >= off:
                full, rem = divmod(ln, off)
                out.extend(pat * full)
                if rem: out.extend(pat[:rem])
            else:
                out.extend(pat[:ln])
    return bytes(out)

def _emit_literal(buf, lit):
    n = len(lit)
    while n > 0:
        if n < 60:
            buf.append((n - 1) << 2); buf.extend(lit); n = 0
        else:
            L = min(n, 1 << 32)
            k = L - 1
            nb = 1
            while k >= (1 << (8 * nb)):
                nb += 1
            buf.append((59 + nb) << 2)
            for j in range(nb):
                buf.append((k >> (8 * j)) & 0xFF)
            buf.extend(lit[:L]); lit = lit[L:]; n -= L

def snappy_raw_compress(data):
    """朴素散列匹配器，输出合法 snappy RAW block（每元素 copy 长度<=64, offset<=65535）。"""
    data = bytes(data); n = len(data)
    out = bytearray(); lit = bytearray(); i = 0
    table = {}  # 4 字节 -> 最近位置
    while i < n:
        key = None; matched = False
        if i + 4 <= n:
            key = data[i] | (data[i+1] << 8) | (data[i+2] << 16) | (data[i+3] << 24)
            cand = table.get(key)
            if cand is not None and 0 < i - cand <= 65535:
                off = i - cand
                mlen = 4
                while mlen < 64 and i + mlen < n and data[i + mlen] == data[cand + mlen]:
                    mlen += 1
                _emit_literal(out, lit); lit.clear()
                if off <= 2047:
                    L = min(mlen, 11)
                    # copy-1: 长度 bits2-4、offset 高 3 位在 bits5-7（offset>>8<<5），低位在下一字节
                    out.append(1 | (((L - 4) & 7) << 2) | ((off >> 8) << 5)); out.append(off & 0xFF)
                else:
                    L = min(mlen, 64)
                    out.append(2 | ((L - 1) << 2)); out.append(off & 0xFF); out.append((off >> 8) & 0xFF)
                i += L
                matched = True
        if not matched:
            lit.append(data[i]); i += 1
            if len(lit) >= 128:
                _emit_literal(out, lit); lit.clear()
        if key is not None:
            if len(table) > 8192: table.clear()
            table[key] = (i - L) if matched else (i - 1)
    _emit_literal(out, lit)
    return bytes(out)

def decompress_body(body):
    """body = [varint uncompressed_len][snappy RAW block]（已对 3196 帧与 cramjam 交叉验证 0 差异）"""
    i = 0; v = 0; sh = 0
    while True:
        x = body[i]; i += 1
        v |= (x & 0x7F) << sh; sh += 7
        if not (x & 0x80): break
    out = snappy_raw_decompress(body[i:])
    assert len(out) == v, 'snappy len mismatch got=%d want=%d' % (len(out), v)
    return out

def compress_body(plain):
    """与 cramjam.snappy.compress_raw 同构：varint 长度 + raw block。"""
    block = snappy_raw_compress(plain)
    v = len(plain); head = bytearray()
    while True:
        x = v & 0x7F; v >>= 7
        head.append(x | (0x80 if v else 0))
        if not v: break
    return bytes(head) + block

# ---------------- protobuf 动态类型 ----------------
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

_pool = descriptor_pool.DescriptorPool()
_fdp0 = descriptor_pb2.FileDescriptorProto()
_fdp0.ParseFromString(descriptor_pb2.DESCRIPTOR.serialized_pb)
_pool.Add(_fdp0)
for _label in ['enum', 'common', 'player']:
    _fdp = descriptor_pb2.FileDescriptorProto()
    with open(os.path.join(AN, 'fdp_%s_SerializedData.bin' % _label), 'rb') as _f:
        _fdp.ParseFromString(_f.read())
    _pool.Add(_fdp)

_msg_meta = {}
_MISSING = []
with io.open(os.path.join(BASE, 'out/msgid_table_full.csv'), 'r', encoding='utf-8-sig') as _f:
    import csv
    for _r in csv.DictReader(_f):
        if not _r['msg_id']: continue
        _name = _r.get('message_name') or _r.get('name') or ''
        if not _name: continue
        try:
            _d = _pool.FindMessageTypeByName('pb.' + _name)
            _msg_meta[int(_r['msg_id'])] = (_name, message_factory.GetMessageClass(_d))
        except KeyError:
            _MISSING.append(_name)  # 7 个 Lua 旧 MPTeam 消息，C# 描述符里没有

PacketHead = message_factory.GetMessageClass(_pool.FindMessageTypeByName('pb.PacketHead'))
StatusCode = _pool.FindEnumTypeByName('pb.StatusCode')
STATUS_OK = StatusCode.values_by_number[1].number if 1 in StatusCode.values_by_number else 1
STATUS_FAIL = StatusCode.values_by_number[2].number if 2 in StatusCode.values_by_number else 2

def msg_class(mid):
    return _msg_meta[mid]

def parse_packet_head(buf):
    h = PacketHead(); h.ParseFromString(buf); return h

def build_head(msg_id, packet_id, seq_id, body_len, flag=0):
    h = PacketHead()
    h.packet_id = packet_id & 0xFFFFFFFF
    h.msg_id = msg_id & 0xFFFFFFFF
    h.flag = flag
    h.body_len = body_len
    h.seq_id = seq_id & 0xFFFFFFFF
    return h

def encode_frame(msg_id, packet_id, seq_id, body, compress=False, compress_min=512):
    """返回整帧字节。body 为已序列化 bytes 或 message（自动序列化）。"""
    if hasattr(body, 'SerializeToString'):
        body = body.SerializeToString()
    if compress and len(body) >= compress_min:
        body = compress_body(body)
        flag = 1
    else:
        flag = 0
    h = build_head(msg_id, packet_id, seq_id, len(body), flag)
    hb = h.SerializeToString()
    return struct.pack('>H', len(hb)) + hb + body

class FrameReader:
    """增量帧解析：feed() 喂字节，extract() 返回 (head, body) 或 None。
    head.flag&1 时 extract 自动解压 body。"""
    def __init__(self):
        self.buf = bytearray()
    def feed(self, data):
        self.buf.extend(data)
    def extract(self):
        if len(self.buf) < 2:
            return None
        hlen = struct.unpack('>H', bytes(self.buf[:2]))[0]
        if len(self.buf) < 2 + hlen:
            return None
        head = parse_packet_head(bytes(self.buf[2:2+hlen]))
        need = 2 + hlen + head.body_len
        if len(self.buf) < need:
            return None
        body = bytes(self.buf[2+hlen:need])
        del self.buf[:need]
        if head.flag & 1:
            body = decompress_body(body)
        return head, body

def decode_message(mid, body):
    name, cls = _msg_meta[mid]
    m = cls(); m.ParseFromString(body); return m

def status_name(code):
    try:
        return StatusCode.values_by_number[int(code)].name
    except Exception:
        return 'StatusCode(%d)' % int(code)

if __name__ == '__main__':
    print('gwnet loaded: %d msg types, PacketHead fields %s' % (len(_msg_meta), [f.name for f in PacketHead.DESCRIPTOR.fields]))

_name_cls = {}
def new_message(name):
    """按消息名构造实例（非协议号类，如 ItemDetail/BaseItem）。"""
    cls = _name_cls.get(name)
    if cls is None:
        cls = message_factory.GetMessageClass(_pool.FindMessageTypeByName('pb.' + name))
        _name_cls[name] = cls
    return cls()
