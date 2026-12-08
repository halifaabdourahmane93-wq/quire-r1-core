"""
QUIRE-R1 Core — Bit-Exact Python Runtime Engine
===============================================
Pure-Python zero-dependency implementation mirroring:
  - rtl/posit32_pkg.sv
  - rtl/quire_accumulator.sv
  - rtl/isa_extension_slot.sv
  - rtl/reversible_alu.sv
  - rtl/quire_r1_top.sv

Designed to run identically on Linux, Chromebook Crostini, Android (Termux /
Pydroid 3), and iPhone/iOS (a-Shell / iSH / Pythonista) with 100% bit-for-bit
parity against the SystemVerilog RTL and web/index.html emulator.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

# -----------------------------------------------------------------------------
# Architectural Constants & Masks
# -----------------------------------------------------------------------------
POSIT_N = 32
POSIT_ES = 2
QUIRE_W = 512
QUIRE_FRAC_BITS = 240
NUM_REGS = 16
HIST_DEPTH = 64

MASK32 = 0xFFFFFFFF
MASK60 = (1 << 60) - 1
MASK64 = (1 << 64) - 1
MASK512 = (1 << 512) - 1

POSIT_ZERO = 0x00000000
POSIT_NAR = 0x80000000
POSIT_ONE = 0x40000000
POSIT_NEG_ONE = 0xC0000000
POSIT_TWO = 0x48000000
POSIT_HALF = 0x38000000
POSIT_INV6 = 0x2AAAAAAB
POSIT_MAXPOS = 0x7FFFFFFF
POSIT_MINPOS = 0x00000001

QUIRE_ZERO = 0
QUIRE_NAR = 1 << 511

OPCODES: Dict[str, int] = {
    "OP_NOP": 0x00,
    "OP_LUI_P": 0x01,
    "OP_ORI_P": 0x02,
    "OP_ADD_P": 0x03,
    "OP_SUB_P": 0x04,
    "OP_MUL_P": 0x05,
    "OP_NEG_P": 0x06,
    "OP_FMA_QUIRE": 0x07,
    "OP_CLR_QUIRE": 0x08,
    "OP_EXTRACT_QUIRE": 0x09,
    "OP_RK4_STEP": 0x0A,
    "OP_EXT_OP": 0x0B,
    "OP_REV_STEP": 0x3E,
    "OP_HALT": 0x3F,
}

OPCODE_NAMES: Dict[int, str] = {v: k[3:] for k, v in OPCODES.items()}

EXT_SUBOPS: Dict[str, int] = {
    "EXT_KINETIC_E": 0x00,
    "EXT_COMPOUND_STEP": 0x01,
    "EXT_CRYPTO_MIX": 0x02,
}

EXT_SUBOP_NAMES: Dict[int, str] = {v: k for k, v in EXT_SUBOPS.items()}

EXT_ALIASES: Dict[str, int] = {
    "EXT_KINETIC_E": 0x00,
    "KINETIC_E": 0x00,
    "EXT_COMPOUND_STEP": 0x01,
    "COMPOUND_STEP": 0x01,
    "EXT_CRYPTO_MIX": 0x02,
    "CRYPTO_MIX": 0x02,
    "Q_INIT": 0x10,
    "Q_H": 0x11,
    "Q_X": 0x12,
    "Q_Y": 0x13,
    "Q_Z": 0x14,
    "Q_PHASE": 0x15,
    "Q_S": 0x16,
    "Q_T": 0x17,
    "Q_RZ": 0x18,
    "Q_CNOT": 0x19,
    "Q_MEASURE": 0x1A,
    "Q_MEASURE_ALL": 0x1B,
    "Q_PROB": 0x1C,
    "Q_NORM_QUIRE": 0x1D,
    "Q_RX": 0x1E,
    "Q_RY": 0x1F,
}


def register_extension_alias(name: str, subop: int) -> None:
    """Register a symbolic assembly alias for an OP_EXT_OP sub-opcode (0x00..0x3F)."""
    if not (0 <= subop <= 0x3F):
        raise ValueError(f"Extension sub-opcode out of range (0..63): {subop}")
    upper = name.strip().upper()
    EXT_ALIASES[upper] = subop
    EXT_SUBOP_NAMES.setdefault(subop, upper)

ExtensionHandler = Callable[[int, int, int], Union[int, Tuple[int, Optional[int]]]]


@dataclass(frozen=True)
class DecodedPosit:
    is_zero: bool
    is_nar: bool
    sign: int
    scale: int
    mant: int
    regime_k: int
    exp: int
    regime_bits: int


@dataclass(frozen=True)
class AssembledInstr:
    word: int
    disasm: str
    src_line: int


@dataclass(frozen=True)
class HistoryFrame:
    reg_we: bool
    rd: int
    rd_delta: int
    quire_mod: bool
    prev_pc: int
    prev_flags: int


# -----------------------------------------------------------------------------
# Bit-Exact Posit(32,2) Arithmetic (Mirrors rtl/posit32_pkg.sv)
# -----------------------------------------------------------------------------
def clz31(x: int) -> int:
    u = x & 0x7FFFFFFF
    if u == 0:
        return 31
    return 31 - u.bit_length()


def posit_neg(p: int) -> int:
    return (-p) & MASK32


def decode_posit32(p: int) -> DecodedPosit:
    p &= MASK32
    if p == POSIT_ZERO:
        return DecodedPosit(True, False, 0, 0, 0, 0, 0, 0)
    if p == POSIT_NAR:
        return DecodedPosit(False, True, 1, 0, 0, 0, 0, 0)

    sign = (p >> 31) & 1
    u = ((-p) & MASK32) if sign else p
    u31 = u & 0x7FFFFFFF
    rc = (u31 >> 30) & 1
    x = ((~u31) & 0x7FFFFFFF) if rc else u31
    lz = clz31(x)
    k = (lz - 1) if rc else (-lz)
    rem = ((u31 << (lz + 1)) & 0x7FFFFFFF) if lz < 30 else 0
    exp = (rem >> 29) & 3
    frac27 = (rem >> 2) & 0x7FFFFFF
    mant = (1 << 27) | frac27
    scale = (k * 4) + exp
    return DecodedPosit(
        is_zero=False,
        is_nar=False,
        sign=sign,
        scale=scale,
        mant=mant,
        regime_k=k,
        exp=exp,
        regime_bits=min(31, lz + 1),
    )


def encode_posit32(sign: int, scale: int, frac28: int, in_sticky: int) -> int:
    if scale >= 120:
        u = POSIT_MAXPOS
    elif scale <= -120:
        u = POSIT_MINPOS
    else:
        k = scale >> 2
        e = scale & 3
        f28 = frac28 & 0xFFFFFFF
        if k >= 0:
            init64_u = (6 << 61) | (e << 59) | (f28 << 31)
            init64_s = init64_u - (1 << 64)
            shifted64 = (init64_s >> k) & MASK64
        else:
            shift_neg = (-k) - 1
            init64_u = (1 << 61) | (e << 59) | (f28 << 31)
            shifted64 = init64_u >> shift_neg

        u_mag = (shifted64 >> 32) & 0x7FFFFFFF
        guard = (shifted64 >> 31) & 1
        sticky = (1 if (shifted64 & 0x7FFFFFFF) != 0 else 0) | (1 if in_sticky else 0)
        round_up = guard & (sticky | (u_mag & 1))
        u = (u_mag + round_up) & MASK32

    return ((-u) & MASK32) if sign else u


def posit_mul(a: int, b: int) -> int:
    da = decode_posit32(a)
    db = decode_posit32(b)
    if da.is_nar or db.is_nar:
        return POSIT_NAR
    if da.is_zero or db.is_zero:
        return POSIT_ZERO

    p_mant = da.mant * db.mant
    if (p_mant >> 55) & 1:
        p_scale = da.scale + db.scale + 1
        frac28 = (p_mant >> 27) & 0xFFFFFFF
        sticky = 1 if (p_mant & ((1 << 27) - 1)) != 0 else 0
    else:
        p_scale = da.scale + db.scale
        frac28 = (p_mant >> 26) & 0xFFFFFFF
        sticky = 1 if (p_mant & ((1 << 26) - 1)) != 0 else 0

    return encode_posit32(da.sign ^ db.sign, p_scale, frac28, sticky)


def posit_add(a: int, b: int) -> int:
    da = decode_posit32(a)
    db = decode_posit32(b)
    if da.is_nar or db.is_nar:
        return POSIT_NAR
    if da.is_zero:
        return b & MASK32
    if db.is_zero:
        return a & MASK32

    if da.scale > db.scale or (da.scale == db.scale and da.mant >= db.mant):
        big, sm = da, db
    else:
        big, sm = db, da

    if big.scale == sm.scale and big.mant == sm.mant and big.sign != sm.sign:
        return POSIT_ZERO

    diff = big.scale - sm.scale
    big_ext = big.mant << 31
    full_sm = sm.mant << 31

    if diff == 0:
        sm_ext = full_sm
        align_st = 0
    elif diff >= 60:
        sm_ext = 0
        align_st = 1
    else:
        sm_ext = full_sm >> diff
        low_mask = (1 << diff) - 1
        align_st = 1 if (full_sm & low_mask) != 0 else 0

    if big.sign == sm.sign:
        res = (big_ext + sm_ext) & MASK60
        st_in = align_st
    else:
        if align_st:
            res = (big_ext - sm_ext - 1) & MASK60
            st_in = 1
        else:
            res = (big_ext - sm_ext) & MASK60
            st_in = 0

    msb = res.bit_length() - 1
    res_scale = big.scale + msb - 58
    norm60 = (res << (59 - msb)) & MASK60
    frac28 = (norm60 >> 31) & 0xFFFFFFF
    st = st_in | (1 if (norm60 & 0x7FFFFFFF) != 0 else 0)
    return encode_posit32(big.sign, res_scale, frac28, st)


def posit_sub(a: int, b: int) -> int:
    return posit_add(a, posit_neg(b))


def posit_rk4_step(y_n: int, h: int, k1: int, k2: int, k3: int, k4: int) -> int:
    s1 = posit_add(k1, posit_mul(k2, POSIT_TWO))
    s2 = posit_add(posit_mul(k3, POSIT_TWO), k4)
    sum_k = posit_add(s1, s2)
    h_div6 = posit_mul(h, POSIT_INV6)
    delta_y = posit_mul(h_div6, sum_k)
    return posit_add(y_n, delta_y)


# -----------------------------------------------------------------------------
# Bit-Exact 512-bit Quire Accumulator (Mirrors rtl/quire_accumulator.sv)
# -----------------------------------------------------------------------------
def quire_fma(q_val: int, a: int, b: int) -> int:
    q_val &= MASK512
    da = decode_posit32(a)
    db = decode_posit32(b)
    if q_val == QUIRE_NAR or da.is_nar or db.is_nar:
        return QUIRE_NAR
    if da.is_zero or db.is_zero:
        return q_val

    p_sign = da.sign ^ db.sign
    p_mant = da.mant * db.mant
    shift_amt = da.scale + db.scale + 186
    if shift_amt >= 0:
        mag_q = (p_mant << shift_amt) & MASK512
    else:
        mag_q = p_mant >> (-shift_amt)

    signed_term = (((~mag_q) + 1) & MASK512) if p_sign else mag_q
    sum_q = (q_val + signed_term) & MASK512

    q_s = (q_val >> 511) & 1
    t_s = (signed_term >> 511) & 1
    s_s = (sum_q >> 511) & 1
    ovf = (q_s == t_s) and (s_s != q_s)

    if ovf or sum_q == QUIRE_NAR:
        return QUIRE_NAR
    return sum_q


def extract_quire(q_val: int) -> int:
    q_val &= MASK512
    if q_val == QUIRE_ZERO:
        return POSIT_ZERO
    if q_val == QUIRE_NAR:
        return POSIT_NAR

    q_sign = (q_val >> 511) & 1
    q_abs = (((~q_val) + 1) & MASK512) if q_sign else q_val
    msb_pos = q_abs.bit_length() - 1
    q_scale = msb_pos - 240
    q_norm = (q_abs << (510 - msb_pos)) & MASK512
    frac28 = (q_norm >> 482) & 0xFFFFFFF
    in_sticky = 1 if (q_norm & ((1 << 482) - 1)) != 0 else 0
    return encode_posit32(q_sign, q_scale, frac28, in_sticky)


def quire_to_fraction(q_val: int) -> Optional[Fraction]:
    q_val &= MASK512
    if q_val == QUIRE_ZERO:
        return Fraction(0)
    if q_val == QUIRE_NAR:
        return None
    q_sign = (q_val >> 511) & 1
    q_abs = (((~q_val) + 1) & MASK512) if q_sign else q_val
    val = Fraction(q_abs, 1 << QUIRE_FRAC_BITS)
    return -val if q_sign else val


# -----------------------------------------------------------------------------
# Conversions & Formatting Helpers
# -----------------------------------------------------------------------------
def posit_to_fraction(p: int) -> Optional[Fraction]:
    d = decode_posit32(p)
    if d.is_zero:
        return Fraction(0)
    if d.is_nar:
        return None
    scale_factor = Fraction(1 << d.scale) if d.scale >= 0 else Fraction(1, 1 << (-d.scale))
    val = Fraction(d.mant, 1 << 27) * scale_factor
    return -val if d.sign else val


def posit_to_float(p: int) -> float:
    d = decode_posit32(p)
    if d.is_zero:
        return 0.0
    if d.is_nar:
        return float("nan")
    mag = math.ldexp(d.mant / 134217728.0, d.scale)
    return -mag if d.sign else mag


def format_posit(p: int) -> str:
    d = decode_posit32(p)
    if d.is_zero:
        return "0"
    if d.is_nar:
        return "NaR"
    val = posit_to_float(p)
    av = abs(val)
    if av >= 1e7 or (av > 0.0 and av < 1e-4):
        return f"{val:.6e}"
    return f"{val:.8g}"


def format_posit_fields(p: int) -> str:
    d = decode_posit32(p)
    if d.is_zero:
        return "0 [Exact Zero]"
    if d.is_nar:
        return "1 [NaR]"
    bits = f"{p & MASK32:032b}"
    s_bit = bits[0]
    r_end = min(32, 1 + d.regime_bits)
    r_bits = bits[1:r_end]
    e_end = min(32, r_end + 2)
    e_bits = bits[r_end:e_end]
    f_bits = bits[e_end:]
    parts = [s_bit, r_bits]
    if e_bits:
        parts.append(e_bits)
    if f_bits:
        parts.append(f_bits[:12] + ("..." if len(f_bits) > 12 else ""))
    return "|".join(parts)


def fraction_to_posit32(f: Optional[Fraction]) -> int:
    if f is None:
        return POSIT_NAR
    if f == 0:
        return POSIT_ZERO
    sign = 1 if f < 0 else 0
    af = -f if sign else f
    scale = af.numerator.bit_length() - af.denominator.bit_length()
    p2 = Fraction(1 << scale) if scale >= 0 else Fraction(1, 1 << (-scale))
    if af < p2:
        scale -= 1
        p2 = Fraction(1 << scale) if scale >= 0 else Fraction(1, 1 << (-scale))
    if scale >= 120:
        return encode_posit32(sign, 120, 0, 0)
    if scale <= -120:
        return encode_posit32(sign, -120, 0, 0)
    rem = (af / p2) - 1
    q, r = divmod(rem.numerator << 28, rem.denominator)
    return encode_posit32(sign, scale, q, 1 if r != 0 else 0)


_DEC_RE = re.compile(r"^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$")


def decimal_to_posit32(val: Union[str, int, float, Fraction]) -> int:
    if isinstance(val, Fraction):
        return fraction_to_posit32(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return POSIT_NAR
        return fraction_to_posit32(Fraction(val))
    if isinstance(val, int):
        return fraction_to_posit32(Fraction(val))
    if not isinstance(val, str):
        raise TypeError(f"Unsupported Posit literal type: {type(val).__name__}")

    s = val.strip()
    if re.fullmatch(r"(?i)nan|nar", s):
        return POSIT_NAR
    if re.fullmatch(r"(?i)0x[0-9a-f_]+", s):
        return int(s.replace("_", ""), 16) & MASK32
    if re.fullmatch(r"(?i)32'h[0-9a-f_]+", s):
        return int(s[4:].replace("_", ""), 16) & MASK32

    m = _DEC_RE.match(s)
    if not m:
        raise ValueError(f"Invalid Posit literal: {val}")

    sign = 1 if m.group(1) == "-" else 0
    int_part = m.group(2) or "0"
    frac_part = m.group(3) or m.group(4) or ""
    exp10 = int(m.group(5), 10) if m.group(5) else 0
    digits_str = int_part + frac_part
    if set(digits_str) == {"0"}:
        return POSIT_ZERO

    num = int(digits_str, 10)
    den = 1
    net_exp10 = exp10 - len(frac_part)
    if net_exp10 >= 0:
        num *= 10 ** net_exp10
    else:
        den *= 10 ** (-net_exp10)

    frac = Fraction(num, den)
    if sign:
        frac = -frac
    return fraction_to_posit32(frac)


def coerce_posit32(val: Union[int, float, str, Fraction], raw_posit: bool = False) -> int:
    """Convert Python numeric literal or raw 32-bit Posit word to Posit(32,2)."""
    if isinstance(val, int) and raw_posit:
        return val & MASK32
    return decimal_to_posit32(val)


# -----------------------------------------------------------------------------
# ISA Extension Slot (Mirrors rtl/isa_extension_slot.sv)
# -----------------------------------------------------------------------------
def eval_extension(
    ext_subop: int,
    op_a: int,
    op_b: int,
    quire_in: int,
    custom_handlers: Optional[Dict[int, ExtensionHandler]] = None,
) -> Tuple[int, bool, bool, int, bool]:
    subop = ext_subop & 0x3F
    if custom_handlers and subop in custom_handlers:
        out = custom_handlers[subop](op_a, op_b, quire_in)
        if isinstance(out, tuple):
            reg_res, q_next = out
            if q_next is None:
                return reg_res & MASK32, True, False, quire_in, False
            return reg_res & MASK32, True, True, q_next & MASK512, False
        return int(out) & MASK32, True, False, quire_in, False

    if subop == EXT_SUBOPS["EXT_KINETIC_E"]:
        v_sq = posit_mul(op_b, op_b)
        m_v2 = posit_mul(op_a, v_sq)
        return posit_mul(POSIT_HALF, m_v2), True, False, quire_in, False

    if subop == EXT_SUBOPS["EXT_COMPOUND_STEP"]:
        one_plus_r = posit_add(POSIT_ONE, op_b)
        return posit_mul(op_a, one_plus_r), True, False, quire_in, False

    if subop == EXT_SUBOPS["EXT_CRYPTO_MIX"]:
        xor_ab = (op_a ^ op_b) & MASK32
        rot = ((xor_ab << 7) | (xor_ab >> 25)) & MASK32
        return rot, True, False, quire_in, False

    return POSIT_NAR, False, False, quire_in, True


# -----------------------------------------------------------------------------
# 32-bit Instruction Encoding, Assembler & Disassembler
# -----------------------------------------------------------------------------
def encode_instr_r(op: int, rd: int, rs1: int, rs2: int, funct: int = 0) -> int:
    return (
        ((op & 0x3F) << 26)
        | ((rd & 0xF) << 22)
        | ((rs1 & 0xF) << 18)
        | ((rs2 & 0xF) << 14)
        | (funct & 0x3FFF)
    ) & MASK32


def encode_instr_i(op: int, rd: int, imm16: int) -> int:
    return (((op & 0x3F) << 26) | ((rd & 0xF) << 22) | (imm16 & 0xFFFF)) & MASK32


def _parse_reg(tok: str) -> int:
    m = re.fullmatch(r"(?i)R(\d+)", tok.strip())
    if not m:
        raise ValueError(f"Invalid register: {tok}")
    idx = int(m.group(1), 10)
    if idx < 0 or idx > 15:
        raise ValueError(f"Register out of range (R0..R15): {tok}")
    return idx


def _parse_imm16(tok: str) -> int:
    s = tok.strip().replace("_", "")
    val = int(s, 16) if s.lower().startswith("0x") else int(s, 10)
    if val < 0 or val > 0xFFFF:
        raise ValueError(f"Invalid 16-bit immediate: {tok}")
    return val & 0xFFFF


def _parse_ext_subop(tok: str) -> int:
    t = tok.strip().upper()
    if t in EXT_ALIASES:
        return EXT_ALIASES[t]
    val = int(t, 16) if t.startswith("0X") else int(t, 10)
    if val < 0 or val > 63:
        raise ValueError(f"Invalid extension sub-opcode: {tok}")
    return val


def assemble(source: str) -> List[AssembledInstr]:
    lines = source.splitlines()
    program: List[AssembledInstr] = []

    for line_idx, raw_line in enumerate(lines):
        no_comment = re.split(r"//|;|#", raw_line, maxsplit=1)[0].strip()
        if not no_comment:
            continue

        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\s+(.*))?$", no_comment)
        if not m:
            raise ValueError(f'Line {line_idx + 1}: invalid syntax "{no_comment}"')

        mnem = m.group(1).upper()
        args = [a.strip() for a in m.group(2).split(",") if a.strip()] if m.group(2) else []

        def emit(word: int, disasm: str) -> None:
            program.append(AssembledInstr(word=word & MASK32, disasm=disasm, src_line=line_idx + 1))

        try:
            if mnem == "NOP":
                emit(encode_instr_r(OPCODES["OP_NOP"], 0, 0, 0, 0), "NOP")
            elif mnem == "HALT":
                emit(encode_instr_r(OPCODES["OP_HALT"], 0, 0, 0, 0), "HALT")
            elif mnem == "REV_STEP":
                emit(encode_instr_r(OPCODES["OP_REV_STEP"], 0, 0, 0, 0), "REV_STEP")
            elif mnem == "CLR_QUIRE":
                emit(encode_instr_r(OPCODES["OP_CLR_QUIRE"], 0, 0, 0, 0), "CLR_QUIRE")
            elif mnem == "LUI_P":
                if len(args) != 2:
                    raise ValueError("LUI_P expects 2 arguments (Rd, imm16)")
                rd, imm = _parse_reg(args[0]), _parse_imm16(args[1])
                emit(encode_instr_i(OPCODES["OP_LUI_P"], rd, imm), f"LUI_P R{rd}, 0x{imm:04X}")
            elif mnem == "ORI_P":
                if len(args) != 2:
                    raise ValueError("ORI_P expects 2 arguments (Rd, imm16)")
                rd, imm = _parse_reg(args[0]), _parse_imm16(args[1])
                emit(encode_instr_i(OPCODES["OP_ORI_P"], rd, imm), f"ORI_P R{rd}, 0x{imm:04X}")
            elif mnem == "LOAD_P":
                if len(args) != 2:
                    raise ValueError("LOAD_P expects 2 arguments (Rd, value)")
                rd = _parse_reg(args[0])
                p32 = decimal_to_posit32(args[1])
                hi = (p32 >> 16) & 0xFFFF
                lo = p32 & 0xFFFF
                emit(encode_instr_i(OPCODES["OP_LUI_P"], rd, hi), f"LUI_P R{rd}, 0x{hi:04X}  // {args[1]}")
                if lo != 0:
                    emit(encode_instr_i(OPCODES["OP_ORI_P"], rd, lo), f"ORI_P R{rd}, 0x{lo:04X}")
            elif mnem in ("ADD_P", "SUB_P", "MUL_P", "RK4_STEP"):
                if len(args) != 3:
                    raise ValueError(f"{mnem} expects 3 arguments (Rd, Rs1, Rs2)")
                rd, rs1, rs2 = _parse_reg(args[0]), _parse_reg(args[1]), _parse_reg(args[2])
                emit(encode_instr_r(OPCODES["OP_" + mnem], rd, rs1, rs2, 0), f"{mnem} R{rd}, R{rs1}, R{rs2}")
            elif mnem == "NEG_P":
                if len(args) != 2:
                    raise ValueError("NEG_P expects 2 arguments (Rd, Rs1)")
                rd, rs1 = _parse_reg(args[0]), _parse_reg(args[1])
                emit(encode_instr_r(OPCODES["OP_NEG_P"], rd, rs1, 0, 0), f"NEG_P R{rd}, R{rs1}")
            elif mnem == "FMA_QUIRE":
                if len(args) != 2:
                    raise ValueError("FMA_QUIRE expects 2 arguments (Rs1, Rs2)")
                rs1, rs2 = _parse_reg(args[0]), _parse_reg(args[1])
                emit(encode_instr_r(OPCODES["OP_FMA_QUIRE"], 0, rs1, rs2, 0), f"FMA_QUIRE R{rs1}, R{rs2}")
            elif mnem == "EXTRACT_QUIRE":
                if len(args) != 1:
                    raise ValueError("EXTRACT_QUIRE expects 1 argument (Rd)")
                rd = _parse_reg(args[0])
                emit(encode_instr_r(OPCODES["OP_EXTRACT_QUIRE"], rd, 0, 0, 0), f"EXTRACT_QUIRE R{rd}")
            elif mnem == "EXT_OP":
                if len(args) != 4:
                    raise ValueError("EXT_OP expects 4 arguments (Rd, Rs1, Rs2, subop)")
                rd, rs1, rs2 = _parse_reg(args[0]), _parse_reg(args[1]), _parse_reg(args[2])
                sub = _parse_ext_subop(args[3])
                emit(encode_instr_r(OPCODES["OP_EXT_OP"], rd, rs1, rs2, sub), f"EXT_OP R{rd}, R{rs1}, R{rs2}, {args[3]}")
            else:
                raise ValueError(f"Unknown instruction: {mnem}")
        except Exception as exc:
            raise ValueError(f"Line {line_idx + 1}: {exc}") from exc

    return program


def disassemble(word: int) -> str:
    word &= MASK32
    op = (word >> 26) & 0x3F
    rd = (word >> 22) & 0xF
    rs1 = (word >> 18) & 0xF
    rs2 = (word >> 14) & 0xF
    sub = word & 0x3F
    imm16 = word & 0xFFFF

    if op == OPCODES["OP_NOP"]:
        return "NOP"
    if op == OPCODES["OP_HALT"]:
        return "HALT"
    if op == OPCODES["OP_REV_STEP"]:
        return "REV_STEP"
    if op == OPCODES["OP_CLR_QUIRE"]:
        return "CLR_QUIRE"
    if op == OPCODES["OP_LUI_P"]:
        return f"LUI_P R{rd}, 0x{imm16:04X}"
    if op == OPCODES["OP_ORI_P"]:
        return f"ORI_P R{rd}, 0x{imm16:04X}"
    if op in (OPCODES["OP_ADD_P"], OPCODES["OP_SUB_P"], OPCODES["OP_MUL_P"], OPCODES["OP_RK4_STEP"]):
        return f"{OPCODE_NAMES[op]} R{rd}, R{rs1}, R{rs2}"
    if op == OPCODES["OP_NEG_P"]:
        return f"NEG_P R{rd}, R{rs1}"
    if op == OPCODES["OP_FMA_QUIRE"]:
        return f"FMA_QUIRE R{rs1}, R{rs2}"
    if op == OPCODES["OP_EXTRACT_QUIRE"]:
        return f"EXTRACT_QUIRE R{rd}"
    if op == OPCODES["OP_EXT_OP"]:
        sub_lbl = EXT_SUBOP_NAMES.get(sub, f"0x{sub:02X}")
        return f"EXT_OP R{rd}, R{rs1}, R{rs2}, {sub_lbl}"
    return f"WORD 0x{word:08X}"


# -----------------------------------------------------------------------------
# QUIRE-R1 Virtual Co-Processor Core (Mirrors rtl/quire_r1_top.sv)
# -----------------------------------------------------------------------------
class QuireCoProcessor:
    """
    Bit-exact virtual model of the QUIRE-R1 Core:
      - 16 x 32-bit Posit(32,2) registers (R0..R15)
      - 512-bit exact Quire accumulator (zero intermediate rounding)
      - 64-entry rolling XOR-delta reversible execution stack (REV_STEP)
      - Modular ISA extension dispatch slot (OP_EXT_OP)
    """

    def __init__(self, program: Optional[Union[str, Sequence[Union[int, AssembledInstr]]]] = None) -> None:
        self.program: List[AssembledInstr] = []
        self._custom_extensions: Dict[int, ExtensionHandler] = {}
        self.reset()
        if program is not None:
            self.load_program(program)

    def reset(self) -> None:
        self.regs: List[int] = [POSIT_ZERO] * NUM_REGS
        self.quire: int = QUIRE_ZERO
        self.pc: int = 0
        self.cycle_count: int = 0
        self.halted: bool = False
        self.nar_flag: bool = False
        self.zero_flag: bool = False
        self.ext_illegal: bool = False
        self.last_delta_xor: int = 0
        self.last_changed_reg: int = -1
        self.last_direction: str = "IDLE"
        self.hist_stack: List[HistoryFrame] = []
        self.q_hist_stack: List[int] = []

    @property
    def quire_dirty(self) -> bool:
        return self.quire != QUIRE_ZERO

    @property
    def can_reverse(self) -> bool:
        return len(self.hist_stack) > 0

    @property
    def hist_count(self) -> int:
        return len(self.hist_stack)

    @property
    def quire_posit_preview(self) -> int:
        return extract_quire(self.quire)

    def register_extension(self, subop: int, handler: ExtensionHandler) -> None:
        """Attach a custom Python handler for OP_EXT_OP sub-opcode (0x00..0x3F)."""
        if not (0 <= subop <= 0x3F):
            raise ValueError(f"Extension sub-opcode out of range (0..63): {subop}")
        self._custom_extensions[subop] = handler

    def load_program(self, program: Union[str, Sequence[Union[int, AssembledInstr]]]) -> List[AssembledInstr]:
        if isinstance(program, str):
            self.program = assemble(program)
        else:
            loaded: List[AssembledInstr] = []
            for idx, item in enumerate(program):
                if isinstance(item, AssembledInstr):
                    loaded.append(item)
                else:
                    w = int(item) & MASK32
                    loaded.append(AssembledInstr(word=w, disasm=disassemble(w), src_line=idx + 1))
            self.program = loaded
        self.reset()
        return self.program

    def load_file(self, path: Union[str, Path]) -> List[AssembledInstr]:
        text = Path(path).read_text(encoding="utf-8")
        return self.load_program(text)

    def current_instr(self) -> int:
        if 0 <= self.pc < len(self.program):
            return self.program[self.pc].word & MASK32
        return 0

    def _step_word(self, instr: int, rev_mode: bool = False) -> bool:
        instr &= MASK32
        opcode = (instr >> 26) & 0x3F
        rd = (instr >> 22) & 0xF
        rs1 = (instr >> 18) & 0xF
        rs2 = (instr >> 14) & 0xF
        ext_subop = instr & 0x3F
        imm16 = instr & 0xFFFF

        do_rev = bool(rev_mode) or (opcode == OPCODES["OP_REV_STEP"])

        if do_rev:
            if not self.can_reverse:
                return False
            frame = self.hist_stack.pop()
            restored_reg = -1
            if frame.reg_we:
                self.regs[frame.rd] = (self.regs[frame.rd] ^ frame.rd_delta) & MASK32
                restored_reg = frame.rd
            if frame.quire_mod and self.q_hist_stack:
                q_delta = self.q_hist_stack.pop()
                self.quire = (self.quire ^ q_delta) & MASK512
            self.pc = frame.prev_pc
            self.cycle_count -= 1
            self.halted = bool((frame.prev_flags >> 3) & 1)
            self.nar_flag = bool((frame.prev_flags >> 2) & 1)
            self.zero_flag = bool((frame.prev_flags >> 1) & 1)
            self.ext_illegal = False
            self.last_delta_xor = frame.rd_delta if frame.reg_we else 0
            self.last_changed_reg = restored_reg
            self.last_direction = "REV"
            return True

        if self.halted:
            return False

        op_a = self.regs[rs1] & MASK32
        op_b = self.regs[rs2] & MASK32
        rd_old = self.regs[rd] & MASK32

        if opcode == OPCODES["OP_EXT_OP"]:
            ext_res, ext_reg_we, ext_q_we, ext_q_next, ext_ill = eval_extension(
                ext_subop, op_a, op_b, self.quire, self._custom_extensions
            )
        else:
            ext_res, ext_reg_we, ext_q_we, ext_q_next, ext_ill = 0, False, False, self.quire, False

        self.ext_illegal = ext_ill

        fwd_reg_we = False
        fwd_result = 0

        if opcode == OPCODES["OP_LUI_P"]:
            fwd_result = (imm16 << 16) & MASK32
            fwd_reg_we = True
        elif opcode == OPCODES["OP_ORI_P"]:
            fwd_result = (rd_old | imm16) & MASK32
            fwd_reg_we = True
        elif opcode == OPCODES["OP_ADD_P"]:
            fwd_result = posit_add(op_a, op_b)
            fwd_reg_we = True
        elif opcode == OPCODES["OP_SUB_P"]:
            fwd_result = posit_sub(op_a, op_b)
            fwd_reg_we = True
        elif opcode == OPCODES["OP_MUL_P"]:
            fwd_result = posit_mul(op_a, op_b)
            fwd_reg_we = True
        elif opcode == OPCODES["OP_NEG_P"]:
            fwd_result = posit_neg(op_a)
            fwd_reg_we = True
        elif opcode == OPCODES["OP_EXTRACT_QUIRE"]:
            fwd_result = extract_quire(self.quire)
            fwd_reg_we = True
        elif opcode == OPCODES["OP_RK4_STEP"]:
            k1 = self.regs[rs1] & MASK32
            k2 = self.regs[(rs1 + 1) & 0xF] & MASK32
            k3 = self.regs[(rs1 + 2) & 0xF] & MASK32
            k4 = self.regs[(rs1 + 3) & 0xF] & MASK32
            fwd_result = posit_rk4_step(rd_old, op_b, k1, k2, k3, k4)
            fwd_reg_we = True
        elif opcode == OPCODES["OP_EXT_OP"]:
            fwd_result = ext_res & MASK32
            fwd_reg_we = ext_reg_we

        q_op = 0
        q_next = self.quire
        if opcode == OPCODES["OP_FMA_QUIRE"]:
            q_op = 1
            q_next = quire_fma(self.quire, op_a, op_b)
        elif opcode == OPCODES["OP_CLR_QUIRE"]:
            q_op = 2
            q_next = QUIRE_ZERO
        elif opcode == OPCODES["OP_EXT_OP"] and ext_q_we:
            q_op = 3
            q_next = ext_q_next & MASK512

        quire_mod = q_op != 0
        flags_curr = (
            ((1 if self.halted else 0) << 3)
            | ((1 if self.nar_flag else 0) << 2)
            | ((1 if self.zero_flag else 0) << 1)
            | (1 if self.quire_dirty else 0)
        )
        fwd_delta = ((rd_old ^ fwd_result) & MASK32) if fwd_reg_we else 0

        if len(self.hist_stack) >= HIST_DEPTH:
            evicted = self.hist_stack.pop(0)
            if evicted.quire_mod and self.q_hist_stack:
                self.q_hist_stack.pop(0)

        self.hist_stack.append(
            HistoryFrame(
                reg_we=fwd_reg_we,
                rd=rd,
                rd_delta=fwd_delta,
                quire_mod=quire_mod,
                prev_pc=self.pc,
                prev_flags=flags_curr,
            )
        )

        if quire_mod:
            self.q_hist_stack.append((self.quire ^ q_next) & MASK512)
            self.quire = q_next

        self.cycle_count += 1
        if fwd_reg_we:
            self.regs[rd] = fwd_result & MASK32
            self.nar_flag = fwd_result == POSIT_NAR
            self.zero_flag = fwd_result == POSIT_ZERO
            self.last_changed_reg = rd
        else:
            self.last_changed_reg = -1
            if opcode == OPCODES["OP_FMA_QUIRE"]:
                self.nar_flag = (self.quire == QUIRE_NAR) or (op_a == POSIT_NAR) or (op_b == POSIT_NAR)
            elif opcode == OPCODES["OP_CLR_QUIRE"]:
                self.nar_flag = False

        if opcode == OPCODES["OP_HALT"]:
            self.halted = True
        else:
            self.pc = (self.pc + 1) & 0xFFFF

        self.last_delta_xor = fwd_delta
        self.last_direction = "HALT" if self.halted else "FWD"
        return True

    def step(self, rev_mode: bool = False) -> bool:
        return self._step_word(self.current_instr(), rev_mode=rev_mode)

    def rev_step(self, steps: int = 1) -> int:
        completed = 0
        for _ in range(steps):
            if not self.step(rev_mode=True):
                break
            completed += 1
        return completed

    def run(self, max_cycles: int = 10000, trace: bool = False) -> int:
        steps = 0
        while not self.halted and steps < max_cycles:
            if not self.program and self.pc == 0:
                break
            if self.pc >= len(self.program):
                break
            if trace:
                idx = self.pc
                dis = self.program[idx].disasm if idx < len(self.program) else disassemble(self.current_instr())
                ok = self.step(rev_mode=False)
                if not ok:
                    break
                chg = f" -> R{self.last_changed_reg}=0x{self.regs[self.last_changed_reg]:08X} ({format_posit(self.regs[self.last_changed_reg])})" if self.last_changed_reg >= 0 else ""
                print(f"[{self.cycle_count:03d}] PC=0x{idx:04X}  {dis:<32s}{chg}")
            else:
                if not self.step(rev_mode=False):
                    break
            steps += 1
        return steps

    def exec_instruction(self, asm_text: str) -> List[AssembledInstr]:
        """Assemble and execute one or more instructions interactively on live state."""
        normalized = asm_text.replace("&&", "\n")
        insts = assemble(normalized)
        for inst in insts:
            if self.halted:
                raise RuntimeError("Co-processor is halted. Run REV_STEP or reset() first.")
            if self.pc == len(self.program):
                self.program.append(inst)
                self.step(rev_mode=False)
            else:
                self._step_word(inst.word, rev_mode=False)
        return insts

    # -------------------------------------------------------------------------
    # Direct Python API Helpers (Seamless Scripting Access)
    # -------------------------------------------------------------------------
    def set_reg(self, reg_idx: int, value: Union[int, float, str, Fraction], raw_posit: bool = False) -> int:
        if not (0 <= reg_idx < NUM_REGS):
            raise IndexError(f"Register index out of range: {reg_idx}")
        p32 = coerce_posit32(value, raw_posit=raw_posit)
        self.regs[reg_idx] = p32
        return p32

    def get_reg(self, reg_idx: int) -> int:
        if not (0 <= reg_idx < NUM_REGS):
            raise IndexError(f"Register index out of range: {reg_idx}")
        return self.regs[reg_idx]

    def get_reg_float(self, reg_idx: int) -> float:
        return posit_to_float(self.get_reg(reg_idx))

    def fma(self, a: Union[int, float, str, Fraction], b: Union[int, float, str, Fraction] = 1.0, raw_posit: bool = False) -> int:
        """Exact FMA_QUIRE in Python API (also records reversible history via registers R14/R15 or direct Q op)."""
        pa = coerce_posit32(a, raw_posit=raw_posit)
        pb = coerce_posit32(b, raw_posit=raw_posit)
        q_next = quire_fma(self.quire, pa, pb)
        flags_curr = (
            ((1 if self.halted else 0) << 3)
            | ((1 if self.nar_flag else 0) << 2)
            | ((1 if self.zero_flag else 0) << 1)
            | (1 if self.quire_dirty else 0)
        )
        if len(self.hist_stack) >= HIST_DEPTH:
            ev = self.hist_stack.pop(0)
            if ev.quire_mod and self.q_hist_stack:
                self.q_hist_stack.pop(0)
        self.hist_stack.append(HistoryFrame(False, 0, 0, True, self.pc, flags_curr))
        self.q_hist_stack.append((self.quire ^ q_next) & MASK512)
        self.quire = q_next
        self.cycle_count += 1
        self.nar_flag = self.quire == QUIRE_NAR
        self.last_direction = "FWD"
        return self.quire

    def clear_quire(self) -> None:
        self._step_word(encode_instr_r(OPCODES["OP_CLR_QUIRE"], 0, 0, 0, 0), rev_mode=False)

    def extract_quire_raw(self) -> int:
        return extract_quire(self.quire)

    def extract_quire(self) -> float:
        return posit_to_float(extract_quire(self.quire))

    def quire_words(self) -> List[Tuple[int, int, int, int]]:
        """Return 16 x 32-bit words from MSB (W15 [511:480]) to LSB (W0 [31:0])."""
        words = []
        for w in range(15, -1, -1):
            val = (self.quire >> (w * 32)) & MASK32
            words.append((w, w * 32 + 31, w * 32, val))
        return words

    def snapshot(self) -> Tuple:
        return (
            self.pc,
            self.cycle_count,
            self.halted,
            self.nar_flag,
            self.zero_flag,
            self.quire,
            tuple(self.regs),
            self.hist_count,
        )

    def format_registers(self, non_zero_only: bool = False) -> str:
        lines = ["Reg   Hex         Fields [S|Reg|es|Frac]            Posit(32,2) Value"]
        lines.append("-" * 74)
        for i in range(NUM_REGS):
            val = self.regs[i]
            if non_zero_only and val == 0 and i != self.last_changed_reg:
                continue
            mark = "*" if i == self.last_changed_reg else " "
            lines.append(
                f"{mark}R{i:<2d}  0x{val:08X}  {format_posit_fields(val):<31s}  {format_posit(val)}"
            )
        return "\n".join(lines)

    def format_quire(self) -> str:
        ext_p = self.quire_posit_preview
        lines = [
            f"Quire 512-bit | dirty={self.quire_dirty} | EXTRACT_QUIRE=0x{ext_p:08X} ({format_posit(ext_p)})",
            "Word     Range       Hex         Non-Zero?",
        ]
        for w, msb, lsb, val in self.quire_words():
            if val != 0 or w in (15, 7, 0):
                tag = "NZ" if val != 0 else "--"
                lines.append(f"W{w:02d}      [{msb:3d}:{lsb:3d}]   0x{val:08X}  {tag}")
        return "\n".join(lines)

    def format_history(self, limit: int = 12) -> str:
        if not self.hist_stack:
            return "History stack empty (0/64)."
        lines = [f"Reversible XOR-Delta History Stack ({self.hist_count}/{HIST_DEPTH} frames):"]
        lines.append("  #   PC      Rd   XOR Delta   Quire  Flags")
        start = max(0, len(self.hist_stack) - limit)
        for idx in range(len(self.hist_stack) - 1, start - 1, -1):
            f = self.hist_stack[idx]
            rd_str = f"R{f.rd:<2d}" if f.reg_we else "-- "
            q_str = "dQ" if f.quire_mod else "--"
            lines.append(
                f"  {idx + 1:02d}  0x{f.prev_pc:04X}  {rd_str}  0x{f.rd_delta:08X}  {q_str}     0b{f.prev_flags:04b}"
            )
        return "\n".join(lines)


# Backwards-compatible alias matching the Web JS class name
QuireR1Core = QuireCoProcessor
