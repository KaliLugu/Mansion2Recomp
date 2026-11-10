# SwitchRecomp - Copyright 2026 MZ Labs
# Licensed under the GNU Affero General Public License v3.0, see LICENSE.txt and NOTICE.txt.
# Forks and derived works have to keep the credit to SwitchRecomp by MZ Labs and the startup screen.
"""a32: AArch32 (ARM state, ARMv8 A32 as run by the A57) -> C, for 32-bit Switch games.

Same contract as a64.emit_static(w, pc): returns plain C (str), a control-flow tuple, or None (undefined).
Static only: every field is a constant at translation time.

Registers: r0-r15 live in c->x[0..15] as zero-extended 32-bit values. Reading r15 gives pc+8.
Control-flow tuples (all optional 'pre' C runs before the transfer and may set u32 t_):
  ('b', target)                 ('bc', cond_c, target)
  ('bl', target)                ('cbl', cond_c, target)
  ('blr', expr, pre)            ('cblr', cond_c, expr, pre)
  ('br', expr, pre)             ('cbr', cond_c, expr, pre)       indirect jump
  ('ret', expr, pre)            ('cret', cond_c, expr, pre)      return (bx lr, pop {..pc}, ldr pc,[sp],#4)
  ('jt', cond_c, expr, pre)     add pc, pc, rM, lsl #2 jump table (followed by a run of B instructions)
  ('svc', imm)                  ('brk', imm)
"""
from a64 import lit

LR = 14
INSN = 4

COND_AL = 14


def sx(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >> (bits - 1) else v


def h(v):
    """u32 literal"""
    v &= 0xFFFFFFFF
    return '%uu' % v if v < 0x80000000 else '0x%Xu' % v


class Ctx:
    __slots__ = ('pc', 'pcused')

    def __init__(self, pc):
        self.pc = pc; self.pcused = False

    def R(self, n, extra=0):
        """value of register n as u32 C expression (pc reads as pc+8)"""
        if n == 15:
            self.pcused = True
            return h(self.pc + 8 + extra)
        return '((u32)c->x[%d])' % n

    def SET(self, n, e):
        return 'c->x[%d]=(u32)(%s);' % (n, e)


def cond_c(cond):
    return '1' if cond == COND_AL else 'cond_ok(c,%d)' % cond


def wrap(cond, body):
    if cond == COND_AL or not body: return body
    return 'if(cond_ok(c,%d)){ %s }' % (cond, body)


def flags_nz(r='r_'):
    return 'c->n=%s>>31; c->z=%s==0;' % (r, r)


# ------------------------------------------------------------------ shifter operands
def imm_shift(g, rm, typ, amt, want_carry):
    """immediate-shifted register -> (value expr, carry expr or None meaning unchanged)"""
    v = g.R(rm)
    if typ == 0:
        if amt == 0: return v, None
        return '(%s<<%d)' % (v, amt), ('((%s>>%d)&1)' % (v, 32 - amt) if want_carry else None)
    if typ == 1:
        if amt == 0: return '0u', ('(%s>>31)' % v if want_carry else None)
        return '(%s>>%d)' % (v, amt), ('((%s>>%d)&1)' % (v, amt - 1) if want_carry else None)
    if typ == 2:
        if amt == 0: amt = 32
        e = '(u32)((i32)%s>>%d)' % (v, min(amt, 31))
        return e, ('((%s>>%d)&1)' % (v, min(amt - 1, 31)) if want_carry else None)
    if amt == 0:   # RRX
        return '((%s>>1)|(c->cf<<31))' % v, ('(%s&1)' % v if want_carry else None)
    return 'ror32(%s,%d)' % (v, amt), ('((%s>>%d)&1)' % (v, amt - 1) if want_carry else None)


def operand2(g, w, want_carry):
    """data-processing operand 2 -> (pre C, value expr, carry expr or None)"""
    if (w >> 25) & 1:
        rot = ((w >> 8) & 15) * 2; imm = w & 0xFF
        v = ((imm >> rot) | (imm << (32 - rot))) & 0xFFFFFFFF if rot else imm
        car = None
        if want_carry and rot: car = str(v >> 31)
        return '', h(v), car
    rm = w & 15; typ = (w >> 5) & 3
    if not (w >> 4) & 1:
        v, car = imm_shift(g, rm, typ, (w >> 7) & 31, want_carry)
        return '', v, car
    rs = (w >> 8) & 15
    # register-specified shift: pc reads as pc+12
    vm = g.R(rm, 4 if rm == 15 else 0)
    pre = 'u32 sc_; u32 sv_=a32_shreg(%s,%d,%s&0xFF,c->cf,&sc_);' % (vm, typ, g.R(rs))
    return pre, 'sv_', ('sc_' if want_carry else None)


# ------------------------------------------------------------------ data processing
DP = ['AND', 'EOR', 'SUB', 'RSB', 'ADD', 'ADC', 'SBC', 'RSC', 'TST', 'TEQ', 'CMP', 'CMN', 'ORR', 'MOV', 'BIC', 'MVN']


def data_proc(g, w):
    cond = w >> 28; op = (w >> 21) & 15; S = (w >> 20) & 1
    rn = (w >> 16) & 15; rd = (w >> 12) & 15
    logical = op in (0, 1, 8, 9, 12, 13, 14, 15)
    pre, b, car = operand2(g, w, S and logical)
    a = g.R(rn) if op not in (13, 15) else None
    if rd == 15 and S and op not in (8, 9, 10, 11):
        return None   # SUBS pc, lr / MOVS pc: exception return, not user code
    body = pre
    if op in (0, 1, 12, 13, 14, 15, 8, 9):
        e = {0: '%s&%s' % (a, b), 1: '%s^%s' % (a, b), 12: '%s|%s' % (a, b), 13: b, 14: '%s&~%s' % (a, b),
             15: '~%s' % b, 8: '%s&%s' % (a, b), 9: '%s^%s' % (a, b)}[op]
        body += ' u32 r_=(u32)(%s);' % e
        if S:
            body += ' ' + flags_nz()
            if car is not None: body += ' c->cf=%s;' % car
    else:
        if op == 2:   body += ' u32 a_=%s, b_=~(u32)(%s), ci_=1;' % (a, b)
        elif op == 3: body += ' u32 a_=(u32)(%s), b_=~%s, ci_=1;' % (b, a)
        elif op == 4: body += ' u32 a_=%s, b_=(u32)(%s), ci_=0;' % (a, b)
        elif op == 5: body += ' u32 a_=%s, b_=(u32)(%s), ci_=c->cf;' % (a, b)
        elif op == 6: body += ' u32 a_=%s, b_=~(u32)(%s), ci_=c->cf;' % (a, b)
        elif op == 7: body += ' u32 a_=(u32)(%s), b_=~%s, ci_=c->cf;' % (b, a)
        elif op == 10: body += ' u32 a_=%s, b_=~(u32)(%s), ci_=1;' % (a, b)
        elif op == 11: body += ' u32 a_=%s, b_=(u32)(%s), ci_=0;' % (a, b)
        if S:
            body += ' u32 r_=adds32(c,a_,b_,ci_);'
        else:
            body += ' u32 r_=a_+b_+ci_;'
    if op in (8, 9, 10, 11):
        if not S: return None      # misc space, handled before
        return wrap(cond, body.strip())
    if rd == 15:
        # writes to pc: mov pc, lr = return, anything else is an indirect jump
        if op == 13 and not (w >> 25) & 1 and (w & 0xFF0) == 0 and (w & 15) == LR:
            k = 'ret'
        else:
            k = 'br'
        if op == 4 and rn == 15 and not (w >> 25) & 1 and (w & 0xFF0) == 0x100:
            # add pc, pc, rM, lsl #2
            return ('jt', cond_c(cond), 't_', body.strip() + ' u32 t_=r_;')
        pre_t = body.strip() + ' u32 t_=r_&~1u;'
        # arithmetic on pc (not a plain mov): a computed jump inside the function, e.g. into an unrolled ladder.
        # 'calc' tells the analysis to make every instruction of the function an entry point
        calc = op != 13 or rn == 15
        if cond == COND_AL: return (k, 't_', pre_t, 'calc') if calc and k == 'br' else (k, 't_', pre_t)
        return ('c' + k, cond_c(cond), 't_', pre_t)
    return wrap(cond, body.strip() + ' ' + g.SET(rd, 'r_'))


# ------------------------------------------------------------------ multiplies
def multiply(g, w):
    cond = w >> 28; op = (w >> 21) & 7; S = (w >> 20) & 1
    rd = (w >> 16) & 15; ra = (w >> 12) & 15; rm = (w >> 8) & 15; rn = w & 15
    a, b = g.R(rn), g.R(rm)
    if op == 0: body = 'u32 r_=%s*%s;' % (a, b)
    elif op == 1: body = 'u32 r_=%s*%s+%s;' % (a, b, g.R(ra))
    elif op == 3:
        if S: return None
        body = 'u32 r_=%s-%s*%s;' % (g.R(ra), a, b)
    elif op == 2:
        if S: return None   # UMAAL
        body = 'u64 p_=(u64)%s*%s+%s+%s; %s %s' % (a, b, g.R(ra), g.R(rd), g.SET(ra, 'p_'), g.SET(rd, 'p_>>32'))
        return wrap(cond, body)
    else:
        lo, hi = ra, rd
        if op == 4: body = 'u64 p_=(u64)%s*%s;' % (a, b)
        elif op == 5: body = 'u64 p_=(u64)%s*%s+(((u64)%s<<32)|%s);' % (a, b, g.R(hi), g.R(lo))
        elif op == 6: body = 'u64 p_=(u64)((i64)(i32)%s*(i32)%s);' % (a, b)
        else: body = 'u64 p_=(u64)((i64)(i32)%s*(i32)%s)+(((u64)%s<<32)|%s);' % (a, b, g.R(hi), g.R(lo))
        if S: body += ' c->n=(u32)(p_>>63); c->z=p_==0;'
        return wrap(cond, body + ' ' + g.SET(lo, 'p_') + ' ' + g.SET(hi, 'p_>>32'))
    if S: body += ' ' + flags_nz()
    return wrap(cond, body + ' ' + g.SET(rd, 'r_'))


def half(e, top):
    return '(i32)(i16)(%s>>16)' % e if top else '(i32)(i16)%s' % e


def mul_halfword(g, w):
    cond = w >> 28; op = (w >> 21) & 3
    rd = (w >> 16) & 15; ra = (w >> 12) & 15; rm = (w >> 8) & 15; rn = w & 15
    x = (w >> 5) & 1; y = (w >> 6) & 1
    a, b = g.R(rn), g.R(rm)
    if op == 0:   # SMLAxy (Q flag ignored)
        return wrap(cond, g.SET(rd, '(u32)(%s*%s)+%s' % (half(a, x), half(b, y), g.R(ra))))
    if op == 1:
        p = '(u32)(((i64)(i32)%s*%s)>>16)' % (a, half(b, y))
        if x: return wrap(cond, g.SET(rd, p))                       # SMULWy
        return wrap(cond, g.SET(rd, '%s+%s' % (p, g.R(ra))))         # SMLAWy
    if op == 2:   # SMLALxy
        return wrap(cond, 'u64 p_=(u64)(i64)(%s*%s)+(((u64)%s<<32)|%s); %s %s' % (
            half(a, x), half(b, y), g.R(rd), g.R(ra), g.SET(ra, 'p_'), g.SET(rd, 'p_>>32')))
    return wrap(cond, g.SET(rd, '(u32)(%s*%s)' % (half(a, x), half(b, y))))   # SMULxy


# ------------------------------------------------------------------ loads and stores
def addr_mode(g, rn, off, P, U, W):
    """-> (address expr, writeback C)"""
    base = g.R(rn)
    o = off if U else '(0u-(u32)(%s))' % off
    full = '(u32)(%s+%s)' % (base, o) if off != '0u' else base
    if P:
        a = full
        wb = g.SET(rn, 'ea_') if W else ''
    else:
        a = base
        wb = g.SET(rn, full)
    return a, wb


def load_store_word(g, w):
    cond = w >> 28; I = (w >> 25) & 1; P = (w >> 24) & 1; U = (w >> 23) & 1; B = (w >> 22) & 1
    W = (w >> 21) & 1; L = (w >> 20) & 1; rn = (w >> 16) & 15; rt = (w >> 12) & 15
    if I:
        if (w >> 4) & 1: return None
        off, _ = imm_shift(g, w & 15, (w >> 5) & 3, (w >> 7) & 31, False)
    else:
        off = h(w & 0xFFF) if w & 0xFFF else '0u'
    a, wb = addr_mode(g, rn, off, P, U, W)   # P=0 W=1 (LDRT/STRT) acts like the plain post-indexed form
    if L:
        ld = 'RD8(ea_)' if B else 'RD32(ea_)'
        if rt == 15:
            if B: return None
            k = 'ret' if (rn == 13 and not P and U and not I and (w & 0xFFF) == 4) else 'br'
            pre = 'u32 ea_=%s; u32 t_=%s; %s' % (a, ld, wb)
            if cond == COND_AL: return (k, 't_&~1u', pre)
            return ('c' + k, cond_c(cond), 't_&~1u', pre)
        return wrap(cond, 'u32 ea_=%s; u32 v_=%s; %s %s' % (a, ld, wb, g.SET(rt, 'v_')))
    v = g.R(rt, 0)
    st = 'WR8(ea_,%s);' % v if B else 'WR32(ea_,%s);' % v
    return wrap(cond, 'u32 ea_=%s; %s %s' % (a, st, wb))


def load_store_extra(g, w):
    cond = w >> 28; P = (w >> 24) & 1; U = (w >> 23) & 1; I = (w >> 22) & 1
    W = (w >> 21) & 1; L = (w >> 20) & 1; rn = (w >> 16) & 15; rt = (w >> 12) & 15
    op2 = (w >> 5) & 3
    if I:
        imm = ((w >> 4) & 0xF0) | (w & 15)
        off = h(imm) if imm else '0u'
    else:
        off = g.R(w & 15)
    a, wb = addr_mode(g, rn, off, P, U, W)
    if op2 == 1:
        if L: return wrap(cond, 'u32 ea_=%s; u32 v_=RD16(ea_); %s %s' % (a, wb, g.SET(rt, 'v_')))
        return wrap(cond, 'u32 ea_=%s; WR16(ea_,%s); %s' % (a, g.R(rt), wb))
    if op2 == 2 and L:
        return wrap(cond, 'u32 ea_=%s; u32 v_=(u32)(i32)RDS8(ea_); %s %s' % (a, wb, g.SET(rt, 'v_')))
    if op2 == 3 and L:
        return wrap(cond, 'u32 ea_=%s; u32 v_=(u32)(i32)RDS16(ea_); %s %s' % (a, wb, g.SET(rt, 'v_')))
    if rt & 1 or rt == 14: return None
    if op2 == 2:   # LDRD
        return wrap(cond, 'u32 ea_=%s; u32 v0_=RD32(ea_), v1_=RD32(ea_+4); %s %s %s' % (
            a, wb, g.SET(rt, 'v0_'), g.SET(rt + 1, 'v1_')))
    return wrap(cond, 'u32 ea_=%s; WR32(ea_,%s); WR32(ea_+4,%s); %s' % (a, g.R(rt), g.R(rt + 1), wb))


def exclusive(g, w):
    cond = w >> 28; op = (w >> 20) & 7; L = (w >> 20) & 1; rn = (w >> 16) & 15
    rd = (w >> 12) & 15; rt = w & 15; kind = (w >> 8) & 3
    sz = {0: 2, 2: 3, 4: 0, 6: 1}[op & 6]   # word, doubleword(pair), byte, halfword
    a = g.R(rn)
    if kind == 0:   # LDA / STL (acquire/release, not exclusive)
        if sz == 3: return None
        T = {0: 'u8', 1: 'u16', 2: 'u32'}[sz]
        if L: return wrap(cond, g.SET(rd, 'LDAR_(%s,%s)' % (T, a)))
        return wrap(cond, 'STLR_(%s,%s,%s);' % (T, a, g.R(rt)))
    if kind == 1: return None
    fence = ' SWR_FENCE();' if kind == 2 else ''
    if L:
        if sz == 3:
            return wrap(cond, 'u64 v0_,v1_; ldxp(c,M,%s,2,&v0_,&v1_); %s %s%s' % (a, g.SET(rd, 'v0_'), g.SET(rd + 1, 'v1_'), fence))
        return wrap(cond, g.SET(rd, 'ldx(c,M,%s,%d)' % (a, sz)) + fence)
    if sz == 3:
        return wrap(cond, fence + ' ' + g.SET(rd, 'stxp(c,M,%s,2,%s,%s)' % (a, g.R(rt), g.R(rt + 1))))
    return wrap(cond, fence + ' ' + g.SET(rd, 'stx(c,M,%s,%d,%s)' % (a, sz, g.R(rt))))


def load_store_multiple(g, w):
    cond = w >> 28; P = (w >> 24) & 1; U = (w >> 23) & 1; S = (w >> 22) & 1
    W = (w >> 21) & 1; L = (w >> 20) & 1; rn = (w >> 16) & 15; regs = w & 0xFFFF
    if S or rn == 15: return None
    n = bin(regs).count('1')
    if n == 0: return None
    base = g.R(rn)
    if U: start = '%s+%d' % (base, 4 if P else 0)
    else: start = '%s-%d' % (base, 4 * n if P else 4 * n - 4)
    nb = '%s%s%d' % (base, '+' if U else '-', 4 * n)
    body = ['u32 ea_=(u32)(%s);' % start]
    wb = g.SET(rn, nb) if W else ''
    if L:
        loads = []
        k = 0
        for r in range(16):
            if regs >> r & 1:
                if r == 15: loads.append('u32 t_=RD32(ea_+%d);' % (4 * k))
                else: loads.append(g.SET(r, 'RD32(ea_+%d)' % (4 * k)))
                k += 1
        body.append(wb)
        body += loads
        pre = ' '.join(x for x in body if x)
        if regs >> 15 & 1:
            kd = 'ret' if rn == 13 and W and U and not P else 'br'
            if cond == COND_AL: return (kd, 't_&~1u', pre)
            return ('c' + kd, cond_c(cond), 't_&~1u', pre)
        return wrap(cond, pre)
    k = 0
    for r in range(16):
        if regs >> r & 1:
            body.append('WR32(ea_+%d,%s);' % (4 * k, g.R(r)))
            k += 1
    body.append(wb)
    return wrap(cond, ' '.join(x for x in body if x))


# ------------------------------------------------------------------ media
def media(g, w):
    cond = w >> 28
    op1 = (w >> 20) & 0x1F; op2 = (w >> 5) & 7
    rd = (w >> 12) & 15; rn = (w >> 16) & 15; rm = w & 15; ra = rd
    if (w & 0x0F8003F0) == 0x06800070:     # extend (+ add)
        op = (w >> 20) & 7; rot = ((w >> 10) & 3) * 8
        v = 'ror32(%s,%d)' % (g.R(rm), rot) if rot else g.R(rm)
        acc = rn != 15
        if op == 2: e = '(u32)(i32)(i8)%s' % v
        elif op == 3: e = '(u32)(i32)(i16)%s' % v
        elif op == 6: e = '(u32)(u8)%s' % v
        elif op == 7: e = '(u32)(u16)%s' % v
        elif op == 0:
            e = '(((u32)(u16)(i16)(i8)%s)|((u32)(u16)(i16)(i8)(%s>>16)<<16))' % (v, v)
            if acc: e = '((((%s&0xFFFFu)+(%s&0xFFFFu))&0xFFFFu)|(((%s>>16)+(%s>>16))<<16))' % (g.R(rn), e, g.R(rn), e)
            return wrap(cond, g.SET(rd, e))
        elif op == 4:
            e = '(%s&0x00FF00FFu)' % v
            if acc: e = '((((%s&0xFFFFu)+(%s&0xFFFFu))&0xFFFFu)|(((%s>>16)+(%s>>16))<<16))' % (g.R(rn), e, g.R(rn), e)
            return wrap(cond, g.SET(rd, e))
        else: return None
        if acc: e = '%s+%s' % (g.R(rn), e)
        return wrap(cond, g.SET(rd, e))
    if (w & 0x0FF00030) == 0x06800010:     # PKHBT / PKHTB (bit 6 = tb)
        imm = (w >> 7) & 31; tb = (w >> 6) & 1
        if not tb:
            return wrap(cond, g.SET(rd, '(%s&0xFFFFu)|((%s<<%d)&0xFFFF0000u)' % (g.R(rn), g.R(rm), imm)))
        sh = imm or 31
        return wrap(cond, g.SET(rd, '(%s&0xFFFF0000u)|((u32)((i32)%s>>%d)&0xFFFFu)' % (g.R(rn), g.R(rm), sh)))
    if (w & 0x0FBF0FF0) == 0x06BF0F30:     # REV / RBIT
        return wrap(cond, g.SET(rd, ('rbit32(%s)' if (w >> 22) & 1 else 'bswap32(%s)') % g.R(rm)))
    if (w & 0x0FFF0FF0) == 0x06BF0FB0:     # REV16
        return wrap(cond, g.SET(rd, '((%s>>8)&0x00FF00FFu)|((%s&0x00FF00FFu)<<8)' % (g.R(rm), g.R(rm))))
    if (w & 0x0FFF0FF0) == 0x06FF0FB0:     # REVSH
        return wrap(cond, g.SET(rd, '(u32)(i32)(i16)(((%s>>8)&0xFF)|((%s&0xFF)<<8))' % (g.R(rm), g.R(rm))))
    if (w & 0x0FA00030) == 0x06A00010:     # SSAT / USAT
        U = (w >> 22) & 1; sat = (w >> 16) & 31; sh = (w >> 6) & 1; imm = (w >> 7) & 31
        v, _ = imm_shift(g, rm, 2 if sh else 0, imm, False)
        if U:
            mx = (1 << sat) - 1
            return wrap(cond, 'i32 s_=(i32)%s; %s' % (v, g.SET(rd, 's_<0?0u:s_>%d?%du:(u32)s_' % (mx, mx))))
        n = sat + 1; mx = (1 << (n - 1)) - 1; mn = -(1 << (n - 1))
        return wrap(cond, 'i32 s_=(i32)%s; %s' % (v, g.SET(rd, '(u32)(s_<(%d)?(%d):s_>%d?%d:s_)' % (mn, mn, mx, mx))))
    if (w & 0x0FB00FF0) == 0x06A00F30:     # SSAT16 / USAT16
        return None
    if (w & 0x0FF00FF0) == 0x06800FB0:     # SEL
        return wrap(cond, g.SET(rd, 'a32_sel(c,%s,%s)' % (g.R(rn), g.R(rm))))
    if (w & 0x0F800010) == 0x06000010:
        # parallel add/subtract
        return wrap(cond, g.SET(rd, 'a32_parallel(c,%s,%s,%d,%d)' % (g.R(rn), g.R(rm), (w >> 20) & 7, (w >> 5) & 7)))
    if (w & 0x0FF0F0F0) == 0x0710F010 or (w & 0x0FF0F0F0) == 0x0730F010:   # SDIV / UDIV
        rd2 = (w >> 16) & 15; rm2 = (w >> 8) & 15; rn2 = w & 15
        if (w >> 21) & 1: return wrap(cond, g.SET(rd2, 'udiv32(%s,%s)' % (g.R(rn2), g.R(rm2))))
        return wrap(cond, g.SET(rd2, '(u32)sdiv32((i32)%s,(i32)%s)' % (g.R(rn2), g.R(rm2))))
    if (w & 0x0F800010) == 0x07000010:     # signed multiplies (dual, most significant word)
        o1 = (w >> 20) & 7; o2 = (w >> 5) & 7
        rd2 = (w >> 16) & 15; ra2 = (w >> 12) & 15; rm2 = (w >> 8) & 15; rn2 = w & 15
        a, b = g.R(rn2), g.R(rm2)
        bx_ = 'ror32(%s,16)' % b if o2 & 1 else b
        if o1 == 5:
            rnd = ' +0x80000000ll' if o2 & 1 else ''
            if o2 in (0, 1):
                p = '(i64)(i32)%s*(i32)%s' % (a, b)
                acc = '((i64)%s<<32)+' % g.R(ra2) if ra2 != 15 else ''
                return wrap(cond, g.SET(rd2, '(u32)((u64)(%s%s%s)>>32)' % (acc, p, rnd)))
            if o2 in (6, 7):
                p = '(i64)(i32)%s*(i32)%s' % (a, b)
                return wrap(cond, g.SET(rd2, '(u32)((u64)(((i64)%s<<32)-%s%s)>>32)' % (g.R(ra2), p, rnd)))
            return None
        if o1 == 0 and o2 < 4:
            p1 = '(i32)(i16)%s*(i32)(i16)%s' % (a, bx_)
            p2 = '(i32)(i16)(%s>>16)*(i32)(i16)(%s>>16)' % (a, bx_)
            s = '(%s)%s(%s)' % (p1, '-' if o2 & 2 else '+', p2)
            if ra2 != 15: s = '%s+(%s)' % (g.R(ra2), s)
            return wrap(cond, g.SET(rd2, '(u32)(%s)' % s))
        if o1 == 4 and o2 < 4:
            p1 = '(i64)((i32)(i16)%s*(i32)(i16)%s)' % (a, bx_)
            p2 = '(i64)((i32)(i16)(%s>>16)*(i32)(i16)(%s>>16))' % (a, bx_)
            return wrap(cond, 'u64 p_=(u64)(%s%s%s)+(((u64)%s<<32)|%s); %s %s' % (
                p1, '-' if o2 & 2 else '+', p2, g.R(rd2), g.R(ra2), g.SET(ra2, 'p_'), g.SET(rd2, 'p_>>32')))
        return None
    if (w & 0x0FF000F0) == 0x07800010:     # USAD8 / USADA8
        rd2 = (w >> 16) & 15; ra2 = (w >> 12) & 15; rm2 = (w >> 8) & 15; rn2 = w & 15
        e = 'a32_usad8(%s,%s)' % (g.R(rn2), g.R(rm2))
        if ra2 != 15: e = '%s+%s' % (g.R(ra2), e)
        return wrap(cond, g.SET(rd2, e))
    if (w & 0x0FA00070) == 0x07A00050:     # SBFX / UBFX
        U = (w >> 22) & 1; wm1 = (w >> 16) & 31; lsb = (w >> 7) & 31
        width = wm1 + 1
        if lsb + width > 32: return None
        v = g.R(rm)
        if U:
            e = '(%s>>%d)&%s' % (v, lsb, h((1 << width) - 1)) if width < 32 else v
        else:
            e = '(u32)((i32)(%s<<%d)>>%d)' % (v, 32 - lsb - width, 32 - width)
        return wrap(cond, g.SET(rd, e))
    if (w & 0x0FE00070) == 0x07C00010:     # BFC / BFI
        msb = (w >> 16) & 31; lsb = (w >> 7) & 31
        if msb < lsb: return None
        m = ((1 << (msb - lsb + 1)) - 1) << lsb
        if rm == 15:
            return wrap(cond, g.SET(rd, '%s&%s' % (g.R(rd), h(~m))))
        return wrap(cond, g.SET(rd, '(%s&%s)|((%s<<%d)&%s)' % (g.R(rd), h(~m), g.R(rm), lsb, h(m))))
    if (w & 0x0FF000F0) == 0x07F000F0:     # UDF
        return ('brk', h(w & 0xFFFFF))
    return None


# ------------------------------------------------------------------ misc (opcode 10xx, S=0)
def misc(g, w):
    cond = w >> 28
    if (w & 0x0FFFFFF0) == 0x012FFF10:     # BX
        rm = w & 15
        k = 'ret' if rm == LR else 'br'
        pre = 'u32 t_=%s&~1u;' % g.R(rm)
        if cond == COND_AL: return (k, 't_', pre)
        return ('c' + k, cond_c(cond), 't_', pre)
    if (w & 0x0FFFFFF0) == 0x012FFF30:     # BLX reg
        pre = 'u32 t_=%s&~1u;' % g.R(w & 15)
        if cond == COND_AL: return ('blr', 't_', pre)
        return ('cblr', cond_c(cond), 't_', pre)
    if (w & 0x0FFF0FF0) == 0x016F0F10:     # CLZ
        return wrap(cond, g.SET((w >> 12) & 15, 'clz32(%s)' % g.R(w & 15)))
    if (w & 0x0FBF0FFF) == 0x010F0000:     # MRS
        if (w >> 22) & 1: return None
        return wrap(cond, g.SET((w >> 12) & 15, 'get_nzcv(c)|0x10u|(c->a32_q<<27)|(c->a32_ge<<16)'))
    if (w & 0x0FB0FFF0) == 0x0120F000:     # MSR reg
        if (w >> 22) & 1: return None
        msk = (w >> 16) & 15
        v = g.R(w & 15)
        body = ''
        if msk & 8: body += 'set_nzcv(c,%s>>28); c->a32_q=(%s>>27)&1;' % (v, v)
        if msk & 4: body += ' c->a32_ge=(%s>>16)&15;' % v
        return wrap(cond, body.strip())
    if (w & 0x0FF000F0) == 0x01200070:     # BKPT
        return ('brk', h(((w >> 4) & 0xFFF0) | (w & 15)))
    if (w & 0x0F900DF0) == 0x01000040:     # CRC32{C}{B,H,W} (ARMv8)
        sz = (w >> 21) & 3; C = (w >> 9) & 1; rn = (w >> 16) & 15; rd = (w >> 12) & 15; rm = w & 15
        if sz == 3: return None
        return wrap(cond, g.SET(rd, 'a32_crc32(%s,%s,%d,%d)' % (g.R(rn), g.R(rm), 1 << sz, C)))
    if (w & 0x0F9000F0) == 0x01000050:     # QADD/QSUB/QDADD/QDSUB
        op = (w >> 21) & 3; rn = (w >> 16) & 15; rd = (w >> 12) & 15; rm = w & 15
        return wrap(cond, g.SET(rd, 'a32_qaddsub(c,%s,%s,%d)' % (g.R(rm), g.R(rn), op)))
    if (w & 0x0F900090) == 0x01000080:
        return mul_halfword(g, w)
    return None


def hints(w):
    op = w & 0xFF
    if op == 1: return 'YIELD();'
    if op == 2: return 'c->rt->wfe(c);'
    if op == 4: return 'c->rt->sev();'
    return ''


# ------------------------------------------------------------------ coprocessor (non-VFP)
def coproc(g, w):
    cond = w >> 28
    cp = (w >> 8) & 15
    if cp != 15: return None
    if (w & 0x0F100010) == 0x0E100010:     # MRC
        opc1 = (w >> 21) & 7; crn = (w >> 16) & 15; rt = (w >> 12) & 15; opc2 = (w >> 5) & 7; crm = w & 15
        if crn == 13 and crm == 0 and opc1 == 0:
            if opc2 == 3: return wrap(cond, g.SET(rt, 'c->tpidrro'))
            if opc2 == 2: return wrap(cond, g.SET(rt, 'c->tpidr'))
        if crn == 14 and crm == 0 and opc1 == 0 and opc2 == 0:
            return wrap(cond, g.SET(rt, '19200000u'))
        return None
    if (w & 0x0F100010) == 0x0E000010:     # MCR
        opc1 = (w >> 21) & 7; crn = (w >> 16) & 15; rt = (w >> 12) & 15; opc2 = (w >> 5) & 7; crm = w & 15
        if crn == 13 and crm == 0 and opc1 == 0 and opc2 == 2:
            return wrap(cond, 'c->tpidr=%s;' % g.R(rt))
        if crn == 7: return wrap(cond, 'SWR_FENCE();')   # legacy cp15 barriers / cache ops
        return None
    if (w & 0x0FF00000) == 0x0C500000:     # MRRC
        opc1 = (w >> 4) & 15; crm = w & 15; rt = (w >> 12) & 15; rt2 = (w >> 16) & 15
        if crm == 14 and opc1 in (0, 1):   # CNTPCT / CNTVCT
            return wrap(cond, 'u64 t_=c->rt->ticks(); %s %s' % (g.SET(rt, 't_'), g.SET(rt2, 't_>>32')))
        return None
    return None


# ------------------------------------------------------------------ VFP
# S[n] = v[n>>2].s[n&3], D[n] = v[n>>1].d[n&1], Q[n] = v[n] (the architectural aliasing)
def SF(n): return 'c->v[%d].f[%d]' % (n >> 2, n & 3)
def SU(n): return 'c->v[%d].s[%d]' % (n >> 2, n & 3)
def DF(n): return 'c->v[%d].df[%d]' % (n >> 1, n & 1)
def DU(n): return 'c->v[%d].d[%d]' % (n >> 1, n & 1)


def vregs(w, sz):
    """-> (d, n, m) register numbers for a VFP data-processing op"""
    D = (w >> 22) & 1; N = (w >> 7) & 1; M = (w >> 5) & 1
    vd = (w >> 12) & 15; vn = (w >> 16) & 15; vm = w & 15
    if sz: return (D << 4) | vd, (N << 4) | vn, (M << 4) | vm
    return (vd << 1) | D, (vn << 1) | N, (vm << 1) | M


def vfp_ldst(g, w):
    cond = w >> 28; P = (w >> 24) & 1; U = (w >> 23) & 1; D = (w >> 22) & 1; W = (w >> 21) & 1
    L = (w >> 20) & 1; rn = (w >> 16) & 15; vd = (w >> 12) & 15; sz = (w >> 8) & 1; imm8 = w & 0xFF
    if not P and not U and not W:
        return vfp_xfer64(g, w)
    if P and not W:     # VLDR / VSTR
        if rn == 15:
            g.pcused = True
            base = h(((g.pc + 8) & ~3) + (imm8 * 4 if U else -imm8 * 4))
        else:
            base = '(u32)(%s%s%d)' % (g.R(rn), '+' if U else '-', imm8 * 4) if imm8 else g.R(rn)
        if sz:
            d = (D << 4) | vd
            return wrap(cond, ('{ u32 ea_=%s; %s=RD64(ea_); }' if L else '{ u32 ea_=%s; WR64(ea_,%s); }') % ((base, DU(d)) if L else (base, DU(d))))
        s = (vd << 1) | D
        return wrap(cond, ('{ u32 ea_=%s; %s=RD32(ea_); }' if L else '{ u32 ea_=%s; WR32(ea_,%s); }') % (base, SU(s)))
    # VLDM / VSTM (IA, or DB with writeback)
    if P == U: return None
    if rn == 15: return None
    if sz:
        n = imm8 // 2; first = (D << 4) | vd
        if n == 0 or first + n > 32: return None
        step = 8; regs = [DU(first + i) for i in range(n)]
        nbytes = imm8 * 4       # FLDMX/FSTMX (odd imm8) also step the base by imm8 words
    else:
        n = imm8; first = (vd << 1) | D
        if n == 0 or first + n > 32: return None
        step = 4; regs = [SU(first + i) for i in range(n)]
        nbytes = n * 4
    base = g.R(rn)
    start = base if U else '%s-%d' % (base, nbytes)
    body = ['u32 ea_=(u32)(%s);' % start]
    for i, r in enumerate(regs):
        if L: body.append('%s=%s(ea_+%d);' % (r, 'RD64' if sz else 'RD32', i * step))
        else: body.append('%s(ea_+%d,%s);' % ('WR64' if sz else 'WR32', i * step, r))
    if W: body.append(g.SET(rn, '%s%s%d' % (base, '+' if U else '-', nbytes)))
    return wrap(cond, '{ %s }' % ' '.join(body))


def vfp_xfer64(g, w):
    """VMOV between two core registers and two S registers or one D register"""
    cond = w >> 28
    if not (w >> 22) & 1 or (w & 0xD0) != 0x10: return None
    op = (w >> 20) & 1; rt2 = (w >> 16) & 15; rt = (w >> 12) & 15; M = (w >> 5) & 1; vm = w & 15
    if (w >> 8) & 1:
        d = (M << 4) | vm
        if op: return wrap(cond, '{ u64 t_=%s; %s %s }' % (DU(d), g.SET(rt, 't_'), g.SET(rt2, 't_>>32')))
        return wrap(cond, '%s=((u64)%s<<32)|%s;' % (DU(d), g.R(rt2), g.R(rt)))
    s = (vm << 1) | M
    if s == 31: return None
    if op: return wrap(cond, '{ u32 a_=%s, b_=%s; %s %s }' % (SU(s), SU(s + 1), g.SET(rt, 'a_'), g.SET(rt2, 'b_')))
    return wrap(cond, '%s=%s; %s=%s;' % (SU(s), g.R(rt), SU(s + 1), g.R(rt2)))


def scalar_index(opc1, opc2):
    """VMOV core<->scalar: -> (element size in bytes, index) or None"""
    if opc1 & 2: return 1, ((opc1 & 1) << 2) | opc2
    if opc2 & 1: return 2, ((opc1 & 1) << 1) | (opc2 >> 1)
    if opc2 & 2: return None
    return 4, opc1 & 1


def vfp_xfer(g, w):
    """32-bit transfers: VMOV core<->S, core<->scalar, VDUP core, VMRS / VMSR"""
    cond = w >> 28
    rt = (w >> 12) & 15
    if (w & 0x0FE00F7F) == 0x0E000A10:          # VMOV core <-> single
        s = (((w >> 16) & 15) << 1) | ((w >> 7) & 1)
        if (w >> 20) & 1: return wrap(cond, g.SET(rt, SU(s)))
        return wrap(cond, '%s=%s;' % (SU(s), g.R(rt)))
    if (w & 0x0FFF0FFF) == 0x0EF10A10:          # VMRS rt, FPSCR
        if rt == 15: return wrap(cond, 'set_nzcv(c,c->fpsr>>28);')
        return wrap(cond, g.SET(rt, '(c->fpsr&0xF800009Fu)|(c->fpcr&~0xF800009Fu)'))
    if (w & 0x0FF00FFF) == 0x0EF00A10:          # VMRS other system registers (FPSID, MVFR0/1)
        reg = (w >> 16) & 15
        val = {0: 0x41034000, 6: 0x10110222, 7: 0x12111111}.get(reg)
        if val is None or rt == 15: return None
        return wrap(cond, g.SET(rt, h(val)))
    if (w & 0x0FFF0FFF) == 0x0EE10A10:          # VMSR FPSCR, rt
        return wrap(cond, '{ u32 v_=%s; c->fpsr=v_&0xF800009Fu; c->fpcr=v_&~0xF800009Fu; if(c->rt->fpcr_changed) c->rt->fpcr_changed(c); }' % g.R(rt))
    if (w & 0x0F900F5F) == 0x0E800B10:          # VDUP from core
        B = (w >> 22) & 1; Q = (w >> 21) & 1; E = (w >> 5) & 1
        d = (((w >> 7) & 1) << 4) | ((w >> 16) & 15)
        if Q and d & 1: return None
        ty, n = ('u8', 16) if B else ('u16', 8) if E else ('u32', 4)
        if not Q: n //= 2
        arr = {'u8': 'b', 'u16': 'h', 'u32': 's'}[ty]
        base = 'c->v[%d].%s' % (d >> 1, arr)
        off = 0 if Q else (d & 1) * n
        return wrap(cond, '{ %s v_=(%s)%s; for(int i_=0;i_<%d;i_++) %s[%d+i_]=v_; }' % (ty, ty, g.R(rt), n, base, off))
    if (w & 0x0F100F1F) == 0x0E000B10 or (w & 0x0F100F1F) == 0x0E100B10:   # VMOV core <-> scalar
        L = (w >> 20) & 1
        opc1 = (w >> 21) & 3; opc2 = (w >> 5) & 3
        r = scalar_index(opc1, opc2)
        if r is None: return None
        sz, idx = r
        d = (((w >> 7) & 1) << 4) | ((w >> 16) & 15)
        U = (w >> 23) & 1
        q, sub = d >> 1, d & 1
        if sz == 1: el, k = 'b', sub * 8 + idx
        elif sz == 2: el, k = 'h', sub * 4 + idx
        else: el, k = 's', sub * 2 + idx
        ref = 'c->v[%d].%s[%d]' % (q, el, k)
        if L:
            if sz == 4: return wrap(cond, g.SET(rt, ref))
            if U: return wrap(cond, g.SET(rt, '(u32)%s' % ref))
            return wrap(cond, g.SET(rt, '(u32)(i32)(%s)%s' % ('i8' if sz == 1 else 'i16', ref)))
        if (w >> 23) & 1: return None
        return wrap(cond, '%s=(%s)%s;' % (ref, {1: 'u8', 2: 'u16', 4: 'u32'}[sz], g.R(rt)))
    return None


def vfp_dp(g, w):
    cond = w >> 28; sz = (w >> 8) & 1; op6 = (w >> 6) & 1
    o1 = (w >> 20) & 0xB
    d, n, m = vregs(w, sz)
    R = DF if sz else SF
    T = 'f64' if sz else 'f32'
    Dd, Dn, Dm = R(d), R(n), R(m)
    fma = 'FMLA64' if sz else 'FMLA32'
    if o1 == 0:   # VMLA / VMLS (two roundings)
        return wrap(cond, '%s=(%s)(%s%s(%s)(%s*%s));' % (Dd, T, Dd, '-' if op6 else '+', T, Dn, Dm))
    if o1 == 1:   # VNMLS / VNMLA
        if op6: return wrap(cond, '%s=(%s)(-%s-(%s)(%s*%s));' % (Dd, T, Dd, T, Dn, Dm))
        return wrap(cond, '%s=(%s)(-%s+(%s)(%s*%s));' % (Dd, T, Dd, T, Dn, Dm))
    if o1 == 2:
        if op6: return wrap(cond, '%s=-(%s)(%s*%s);' % (Dd, T, Dn, Dm))
        return wrap(cond, '%s=%s*%s;' % (Dd, Dn, Dm))
    if o1 == 3: return wrap(cond, '%s=%s%s%s;' % (Dd, Dn, '-' if op6 else '+', Dm))
    if o1 == 8:
        if op6: return None
        return wrap(cond, '%s=%s/%s;' % (Dd, Dn, Dm))
    if o1 == 9:   # VFNMS (d = -d + n*m) / VFNMA (d = -d - n*m)
        if op6: return wrap(cond, '%s=%s(-%s,-%s,%s);' % (Dd, fma, Dd, Dn, Dm))
        return wrap(cond, '%s=%s(-%s,%s,%s);' % (Dd, fma, Dd, Dn, Dm))
    if o1 == 10:  # VFMA / VFMS
        return wrap(cond, '%s=%s(%s,%s%s,%s);' % (Dd, fma, Dd, '-' if op6 else '', Dn, Dm))
    if o1 != 11: return None
    if not op6:   # VMOV immediate
        imm = (((w >> 16) & 15) << 4) | (w & 15)
        if sz: return wrap(cond, '%s=vfp_imm64(%d);' % (DU(d), imm))
        return wrap(cond, '%s=vfp_imm32(%d);' % (SU(d), imm))
    opc2 = (w >> 16) & 15; b7 = (w >> 7) & 1
    if opc2 == 0:
        if b7: return wrap(cond, '%s=%s;' % ((DU(d), '%s&0x7FFFFFFFFFFFFFFFull' % DU(m)) if sz else (SU(d), '%s&0x7FFFFFFFu' % SU(m))))
        return wrap(cond, '%s=%s;' % ((DU(d), DU(m)) if sz else (SU(d), SU(m))))
    if opc2 == 1:
        if b7: return wrap(cond, '%s=%s(%s);' % (Dd, 'fp_sqrt64' if sz else 'fp_sqrt32', Dm))
        return wrap(cond, '%s=%s;' % ((DU(d), '%s^0x8000000000000000ull' % DU(m)) if sz else (SU(d), '%s^0x80000000u' % SU(m))))
    if opc2 in (4, 5):   # VCMP / VCMPE
        rhs = ('0.0' if sz else '0.0f') if opc2 == 5 else Dm
        return wrap(cond, 'c->fpsr=(c->fpsr&0x0FFFFFFFu)|(a32_fcmp(%s,%s)<<28);' % (Dd, rhs))
    if opc2 == 6:        # VRINTR (FPSCR mode) / VRINTZ
        rm = '3' if b7 else 'FPRM'
        return wrap(cond, '%s=%s(%s,%s);' % (Dd, 'fp_round' if sz else 'fp_round32', Dm, rm))
    if opc2 == 7:
        if not b7: return wrap(cond, '%s=%s(%s);' % (Dd, 'fp_frintx64' if sz else 'fp_frintx32', Dm))
        # VCVT between double and single: sz is the source size
        if sz:
            dd = (((w >> 12) & 15) << 1) | ((w >> 22) & 1)
            return wrap(cond, '%s=(f32)%s;' % (SF(dd), DF(m)))
        dd = (((w >> 22) & 1) << 4) | ((w >> 12) & 15)
        mm = ((w & 15) << 1) | ((w >> 5) & 1)
        return wrap(cond, '%s=(f64)%s;' % (DF(dd), SF(mm)))
    if opc2 == 8:        # VCVT integer -> float, source is always a single register
        mm = ((w & 15) << 1) | ((w >> 5) & 1)
        src = '(i32)%s' % SU(mm) if b7 else SU(mm)
        return wrap(cond, '%s=(%s)%s;' % (Dd, T, src))
    if opc2 in (12, 13): # VCVT(R) float -> integer, destination is always a single register
        dd = (((w >> 12) & 15) << 1) | ((w >> 22) & 1)
        rm = '3' if b7 else 'FPRM'
        f = 'fcvt_s32' if opc2 == 13 else 'fcvt_u32'
        return wrap(cond, '%s=(u32)%s((f64)%s,%s);' % (SU(dd), f, Dm, rm))
    return None   # half precision and fixed-point converts (not used by the surveyed game)


def vfp_v8(g, w):
    """ARMv8 VFP with cond=1111: VSEL, VMAXNM/VMINNM, VRINTA/N/P/M, VCVTA/N/P/M"""
    sz = (w >> 8) & 1
    d, n, m = vregs(w, sz)
    R = DF if sz else SF
    if (w & 0xFF800E50) == 0xFE000A00:      # VSEL
        cc = (w >> 20) & 3
        test = {0: 'c->z', 1: 'c->vf', 2: '(c->n==c->vf)', 3: '(!c->z && c->n==c->vf)'}[cc]
        U = DU if sz else SU
        return '%s=%s? %s : %s;' % (U(d), test, U(n), U(m))
    if (w & 0xFFB00E10) == 0xFE800A00:      # VMAXNM / VMINNM
        op = (w >> 6) & 1
        f = ('fp_minnm' if op else 'fp_maxnm') + ('64' if sz else '32')
        return '%s=%s(%s,%s);' % (R(d), f, R(n), R(m))
    RM = {0: 4, 1: 0, 2: 1, 3: 2}            # A (ties away), N (even), P (+inf), M (-inf)
    if (w & 0xFFBC0E50) == 0xFEB80A40:      # VRINTA/N/P/M
        return '%s=%s(%s,%d);' % (R(d), 'fp_round' if sz else 'fp_round32', R(m), RM[(w >> 16) & 3])
    if (w & 0xFFBC0E50) == 0xFEBC0A40:      # VCVTA/N/P/M to integer (destination single)
        dd = (((w >> 12) & 15) << 1) | ((w >> 22) & 1)
        f = 'fcvt_s32' if (w >> 7) & 1 else 'fcvt_u32'
        return '%s=(u32)%s((f64)%s,%d);' % (SU(dd), f, R(m), RM[(w >> 16) & 3])
    return None


def neon(g, w):
    """Advanced SIMD: executed by swr_neon32() in the runtime (cpu_helpers.c)"""
    return 'if(UNLIKELY(!swr_neon32(c,M,%s))) UNDEF();' % h(w)


# ------------------------------------------------------------------ top level
def emit(g, w):
    cond = w >> 28
    if cond == 15:
        if (w & 0xFE000000) == 0xFA000000: return None          # BLX imm -> Thumb, unsupported
        if (w & 0xFC30F000) == 0xF410F000: return ''            # PLD / PLDW / PLI
        if (w & 0xFFFFFFF0) in (0xF57FF040, 0xF57FF050): return 'SWR_FENCE();'   # DSB / DMB
        if (w & 0xFFFFFFF0) == 0xF57FF060: return 'CBAR();'      # ISB
        if w == 0xF57FF01F: return 'c->excl_on=0;'              # CLREX
        if (w & 0xFE000000) == 0xF2000000: return neon(g, w)    # Advanced SIMD data processing
        if (w & 0xFF100000) == 0xF4000000: return neon(g, w)    # Advanced SIMD element/structure load/store
        if (w & 0xFF000E00) == 0xFE000A00: return vfp_v8(g, w)
        return None                                             # SETEND, RFE, SRS, CPS: not user code
    op1 = (w >> 25) & 7
    if op1 in (0, 1):
        I = op1 == 1
        op = (w >> 20) & 0x1F
        if not I and (w & 0x90) == 0x90:
            if (w >> 5) & 3:
                return load_store_extra(g, w)
            if (w >> 24) & 1:
                if (w >> 23) & 1: return exclusive(g, w)
                return None                                     # SWP
            return multiply(g, w)
        if (op & 0x19) == 0x10:                                 # opcode 10xx with S=0
            if I:
                if op == 0x10: return wrap(cond, 'c->x[%d]=%s;' % ((w >> 12) & 15, h(((w >> 4) & 0xF000) | (w & 0xFFF))))   # MOVW
                if op == 0x14:                                  # MOVT
                    rd = (w >> 12) & 15
                    return wrap(cond, g.SET(rd, '(%s&0xFFFFu)|%s' % (g.R(rd), h((((w >> 4) & 0xF000) | (w & 0xFFF)) << 16))))
                if (w & 0x0FBF0000) == 0x03200000:
                    return wrap(cond, hints(w))
                if (w & 0x0FB0F000) == 0x0320F000:               # MSR imm
                    if (w >> 22) & 1: return None
                    msk = (w >> 16) & 15
                    rot = ((w >> 8) & 15) * 2; imm = w & 0xFF
                    v = ((imm >> rot) | (imm << (32 - rot))) & 0xFFFFFFFF if rot else imm
                    body = ''
                    if msk & 8: body += 'set_nzcv(c,%d); c->a32_q=%d;' % (v >> 28, (v >> 27) & 1)
                    if msk & 4: body += ' c->a32_ge=%d;' % ((v >> 16) & 15)
                    return wrap(cond, body.strip())
                return None
            return misc(g, w)
        return data_proc(g, w)
    if op1 == 2:
        return load_store_word(g, w)
    if op1 == 3:
        if (w >> 4) & 1: return media(g, w)
        return load_store_word(g, w)
    if op1 == 4:
        return load_store_multiple(g, w)
    if op1 == 5:
        g.pcused = True
        t = (g.pc + 8 + (sx(w & 0xFFFFFF, 24) << 2)) & 0xFFFFFFFF
        if (w >> 24) & 1:
            return ('bl', t) if cond == COND_AL else ('cbl', cond_c(cond), t)
        return ('b', t) if cond == COND_AL else ('bc', cond_c(cond), t)
    if op1 == 6:
        if (w >> 9) & 7 == 5: return vfp_ldst(g, w)
        return coproc(g, w)
    if (w >> 24) & 1 == 1:           # SVC
        if cond != COND_AL: return None
        return ('svc', h(w & 0xFFFFFF))
    if (w >> 9) & 7 == 5:
        if (w >> 4) & 1: return vfp_xfer(g, w)
        return vfp_dp(g, w)
    return coproc(g, w)              # MRC/MCR p15


_EC = {}


def emit_static(w, pc):
    r = _EC.get(w, _EC)
    if r is not _EC: return r
    g = Ctx(pc)
    r = emit(g, w)
    if isinstance(r, str) and r and not r.startswith('if(') and '_' in r:
        r = '{ %s }' % r          # temporaries (r_, ea_, ...) are local to the instruction
    if not g.pcused: _EC[w] = r
    return r


def _rot_imm(w):
    rot = ((w >> 8) & 15) * 2; imm = w & 0xFF
    return ((imm >> rot) | (imm << (32 - rot))) & 0xFFFFFFFF if rot else imm


def computed_addresses(words, t0):
    """code addresses built at run time from pc-relative constants (position-independent code):
         bl next ; .word K ; ldr rX, [lr]        -> (bl + 4) + K      (rtld, lazy binding helpers)
         ldr rT, [pc, #imm] ; ... ; add rD, pc, rT  -> (add + 8) + literal
       yields addresses; the caller keeps those that land in code"""
    n = len(words)
    for i in range(n - 2):
        w = words[i]
        if w == 0xEB000000:                                   # bl +0 (to i+2)
            w2 = words[i + 2]
            if (w2 & 0x0FFF0FFF) == 0x059E0000:               # ldr rX, [lr]
                yield (t0 + 4 * (i + 1) + words[i + 1]) & 0xFFFFFFFF
        elif (w & 0x0F7F0000) == 0x051F0000:                  # ldr rT, [pc, #+-imm]
            rt = (w >> 12) & 15; imm = w & 0xFFF
            li = i + 2 + (imm >> 2 if (w >> 23) & 1 else -(imm >> 2))
            if imm & 3 or not (0 <= li < n): continue
            val = words[li]
            for k in range(1, 6):
                if i + k >= n: break
                w2 = words[i + k]
                if (w2 & 0x0FEF0FF0) == 0x008F0000 and (w2 & 15) == rt:   # add rD, pc, rT
                    yield (t0 + 4 * (i + k) + 8 + val) & 0xFFFFFFFF
                    break
                if (w2 >> 12) & 15 == rt: break               # rT overwritten


def jump_table(word, x):
    """targets of a PC-relative offset table ending in 'add pc, rA, rB' at x, or None.
         cmp rX, #N ; bhi default ; add rA, pc, #k ; ldr rB, [rA, rX, lsl #2] ; add pc, rA, rB
       entry i jumps to (table base) + (s32)table[i]"""
    w0 = word(x)
    if w0 is None or (w0 & 0x0FF0FFF0) != 0x0080F000: return None
    ra = (w0 >> 16) & 15; rb = w0 & 15
    li = None
    for j in range(1, 24):                                  # ldr rB, [rA, rX, lsl #2] (other instructions may sit between)
        w1 = word(x - 4 * j)
        if w1 is None: return None
        if (w1 & 0x0FF00FF0) == 0x07900100 and (w1 >> 16) & 15 == ra and (w1 >> 12) & 15 == rb: li = j; break
    if li is None: return None
    rx = w1 & 15
    base = None
    for k in range(li + 1, li + 24):                        # adr rA, table
        w2 = word(x - 4 * k)
        if w2 is None: return None
        if (w2 & 0x0FFF0000) == 0x028F0000 and (w2 >> 12) & 15 == ra:
            base = (x - 4 * k + 8 + _rot_imm(w2)) & 0xFFFFFFFF; break
    if base is None: return None
    if base == x + 4:                                       # inline table: its end is exact, unlike a bound found by
        t = inline_table(word, base)                        # scanning back (which can pick another block's cmp)
        if t: return t
    n = None; shifted = None
    same = {rx}                                             # mov rX, rY: the bound may be checked on rY instead
    for k in range(li + 1, li + 32):
        w = word(x - 4 * k)
        if w is None: break
        if (w >> 12) & 15 == rx and (w & 0x0C000000) == 0 and (w & 0x01900000) != 0x01100000:   # a data op writing rX
            if (w & 0x0FEF0FF0) == 0x01A00000: same.add(w & 15)
            break
    for k in range(li + 1, li + 32):                        # bound: cmp rX, #N (then bhi) or and rX, rY, #2^k-1
        w = word(x - 4 * k)                                 # or lsr rT, rX, #s ; cmp rT, #N (rX <= (N+1) << s, minus one)
        if w is None: break
        if (w & 0x0FF0F000) == 0x03500000 and (w >> 16) & 15 in same:
            n = _rot_imm(w) + 1; break
        if (w & 0x0FF0F000) == 0x03500000 and shifted is None:
            shifted = ((w >> 16) & 15, _rot_imm(w)); continue
        if shifted and (w & 0x0FEF0070) == 0x01A00020 and (w >> 12) & 15 == shifted[0] and (w & 15) in same and (w >> 7) & 31:
            n = (shifted[1] + 1) << ((w >> 7) & 31); break
        if (w & 0x0FF00000) == 0x02000000 and (w >> 12) & 15 == rx:
            m = _rot_imm(w)
            if m and not (m & (m + 1)): n = m + 1
            break
    if n is None or n > 4096: return None
    out = []
    for i in range(n):
        e = word(base + 4 * i)
        if e is None: return None
        out.append((base + sx(e, 32)) & 0xFFFFFFFF)
    return out


def inline_table(word, base):
    """a table right behind its 'add pc' whose bound is checked far away (another block): the case code starts right
       after the table, so read entries until reaching the lowest forward target. A case may also jump back into the
       code before the table (a loop); every target has to be word aligned and within 1 MB, and the forward ones past
       the entries read so far, or the table isn't trusted at all."""
    out = []; low = None
    for i in range(4096):
        a = base + 4 * i
        if low is not None and a >= low: break
        e = word(a)
        if e is None: return None
        t = (base + sx(e, 32)) & 0xFFFFFFFF
        if t & 3 or abs(t - base) > 0x100000 or word(t) is None: return None
        if base <= t < a + 4: return None                   # into the table itself: not a table (or past its end)
        out.append(t)
        if t >= base: low = t if low is None else min(low, t)
    return out if out and low == base + 4 * len(out) else None


# control-flow kinds as seen by the analysis
TERMINATORS = ('b', 'br', 'ret', 'brk')
CALLS = ('bl', 'cbl', 'blr', 'cblr')
