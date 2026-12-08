"""
QUIRE-R1 Core — Pure-Python N-Qubit Quantum Simulation Extension
==============================================================
Zero-dependency complex statevector simulator integrated into `QuireCoProcessor`
via `register_extension()`.

Conventions:
  - Big-endian qubit ordering: basis index `k` represents |q_0 q_1 ... q_{n-1}>
    where qubit `q` (0 <= q < n) maps to bit `(n - 1 - q)` of `k`.
  - Register-driven `EXT_OP Rd, Rs1, Rs2, subop` interface:
      * 0x10 Q_INIT        : Reset register (if Rs1 != 0, resize to int(Rs1) qubits)
      * 0x11 Q_H           : Hadamard H on qubit int(Rs1)
      * 0x12 Q_X           : Pauli X on qubit int(Rs1)
      * 0x13 Q_Y           : Pauli Y on qubit int(Rs1)
      * 0x14 Q_Z           : Pauli Z on qubit int(Rs1)
      * 0x15 Q_PHASE       : Phase shift P(phi) on qubit int(Rs1), phi = Rs2 (rad)
      * 0x16 Q_S           : S gate P(pi/2) on qubit int(Rs1)
      * 0x17 Q_T           : T gate P(pi/4) on qubit int(Rs1)
      * 0x18 Q_RZ          : Rz(theta) rotation on qubit int(Rs1), theta = Rs2 (rad)
      * 0x19 Q_CNOT        : CNOT(control=int(Rs1), target=int(Rs2))
      * 0x1A Q_MEASURE     : Measure qubit int(Rs1) -> R[Rd] in {0.0, 1.0}
      * 0x1B Q_MEASURE_ALL : Measure all qubits -> R[Rd] = basis index
      * 0x1C Q_PROB        : Query probability P(|basis=int(Rs1)>) -> R[Rd]
      * 0x1D Q_NORM_QUIRE  : Accumulate sum(|alpha_i|^2) in 512-bit Quire -> Q, R[Rd]
      * 0x1E Q_RX          : Rx(theta) rotation on qubit int(Rs1), theta = Rs2 (rad)
      * 0x1F Q_RY          : Ry(theta) rotation on qubit int(Rs1), theta = Rs2 (rad)
"""

from __future__ import annotations

import cmath
import math
import random
from typing import Dict, List, Optional, Sequence, Tuple

from runtime.quire_r1_engine import (
    POSIT_ONE,
    POSIT_ZERO,
    QUIRE_ZERO,
    QuireCoProcessor,
    decimal_to_posit32,
    extract_quire,
    posit_to_float,
    quire_fma,
    register_extension_alias,
)

MAX_QUBITS = 16
INV_SQRT2 = 1.0 / math.sqrt(2.0)

QUANTUM_SUBOPS: Dict[str, int] = {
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


class QuantumRegister:
    """N-qubit complex statevector register with fundamental gates and measurement."""

    def __init__(self, num_qubits: int = 2, seed: Optional[int] = None) -> None:
        if not (1 <= num_qubits <= MAX_QUBITS):
            raise ValueError(f"num_qubits must be in 1..{MAX_QUBITS}, got {num_qubits}")
        self.num_qubits = num_qubits
        self.dim = 1 << num_qubits
        self.rng = random.Random(seed)
        self.amplitudes: List[complex] = [0j] * self.dim
        self.reset()

    def reset(self, num_qubits: Optional[int] = None) -> None:
        if num_qubits is not None:
            if not (1 <= num_qubits <= MAX_QUBITS):
                raise ValueError(f"num_qubits must be in 1..{MAX_QUBITS}, got {num_qubits}")
            self.num_qubits = num_qubits
            self.dim = 1 << num_qubits
        self.amplitudes = [0j] * self.dim
        self.amplitudes[0] = 1.0 + 0.0j

    def _validate_qubit(self, q: int) -> int:
        if not (0 <= q < self.num_qubits):
            raise IndexError(f"Qubit index {q} out of range (0..{self.num_qubits - 1})")
        return q

    def statevector(self) -> List[complex]:
        return list(self.amplitudes)

    def probabilities(self) -> List[float]:
        return [(a.real * a.real) + (a.imag * a.imag) for a in self.amplitudes]

    def probability(self, basis_index: int) -> float:
        if not (0 <= basis_index < self.dim):
            raise IndexError(f"Basis index {basis_index} out of range (0..{self.dim - 1})")
        a = self.amplitudes[basis_index]
        return (a.real * a.real) + (a.imag * a.imag)

    def norm_squared(self) -> float:
        return sum((a.real * a.real) + (a.imag * a.imag) for a in self.amplitudes)

    def norm_squared_quire(self) -> Tuple[int, int]:
        """Sum |alpha_i|^2 in QUIRE-R1's exact 512-bit Quire; returns (posit32, quire512)."""
        q_acc = QUIRE_ZERO
        for p in self.probabilities():
            if p != 0.0:
                p_pos = decimal_to_posit32(p)
                q_acc = quire_fma(q_acc, p_pos, POSIT_ONE)
        return extract_quire(q_acc), q_acc

    def apply_single_qubit_gate(
        self,
        target: int,
        u00: complex,
        u01: complex,
        u10: complex,
        u11: complex,
    ) -> None:
        """Apply an arbitrary 2x2 unitary matrix in-place to `target` in O(2^n) time."""
        q = self._validate_qubit(target)
        bit = 1 << (self.num_qubits - 1 - q)
        step = bit << 1
        amps = self.amplitudes

        for block in range(0, self.dim, step):
            for i in range(block, block + bit):
                i0 = i
                i1 = i | bit
                a0 = amps[i0]
                a1 = amps[i1]
                amps[i0] = u00 * a0 + u01 * a1
                amps[i1] = u10 * a0 + u11 * a1

    # -------------------------------------------------------------------------
    # Fundamental Quantum Gates
    # -------------------------------------------------------------------------
    def h(self, target: int) -> None:
        """Hadamard gate H."""
        self.apply_single_qubit_gate(target, INV_SQRT2, INV_SQRT2, INV_SQRT2, -INV_SQRT2)

    def x(self, target: int) -> None:
        """Pauli-X (bit-flip) gate."""
        self.apply_single_qubit_gate(target, 0.0, 1.0, 1.0, 0.0)

    def y(self, target: int) -> None:
        """Pauli-Y gate."""
        self.apply_single_qubit_gate(target, 0.0, -1.0j, 1.0j, 0.0)

    def z(self, target: int) -> None:
        """Pauli-Z (phase-flip) gate."""
        self.apply_single_qubit_gate(target, 1.0, 0.0, 0.0, -1.0)

    def phase(self, target: int, phi: float) -> None:
        """Phase shift gate P(phi) = diag(1, e^{i*phi})."""
        self.apply_single_qubit_gate(target, 1.0, 0.0, 0.0, cmath.exp(1.0j * phi))

    def p(self, target: int, phi: float) -> None:
        """Alias for `phase(target, phi)`."""
        self.phase(target, phi)

    def s(self, target: int) -> None:
        """Quarter-turn phase gate S = P(pi/2)."""
        self.apply_single_qubit_gate(target, 1.0, 0.0, 0.0, 1.0j)

    def t(self, target: int) -> None:
        """Eighth-turn gate T = P(pi/4)."""
        self.phase(target, math.pi / 4.0)

    def rz(self, target: int, theta: float) -> None:
        """Z-axis rotation Rz(theta) = diag(e^{-i*theta/2}, e^{i*theta/2})."""
        half = 0.5 * theta
        self.apply_single_qubit_gate(target, cmath.exp(-1.0j * half), 0.0, 0.0, cmath.exp(1.0j * half))

    def rx(self, target: int, theta: float) -> None:
        """X-axis rotation Rx(theta)."""
        c = math.cos(0.5 * theta)
        s = -1.0j * math.sin(0.5 * theta)
        self.apply_single_qubit_gate(target, c, s, s, c)

    def ry(self, target: int, theta: float) -> None:
        """Y-axis rotation Ry(theta)."""
        c = math.cos(0.5 * theta)
        s = math.sin(0.5 * theta)
        self.apply_single_qubit_gate(target, c, -s, s, c)

    def cnot(self, control: int, target: int) -> None:
        """Controlled-NOT (entanglement) gate flipping `target` when `control` is |1>."""
        c = self._validate_qubit(control)
        t = self._validate_qubit(target)
        if c == t:
            raise ValueError(f"CNOT control and target must be distinct qubits (got {c})")

        c_bit = 1 << (self.num_qubits - 1 - c)
        t_bit = 1 << (self.num_qubits - 1 - t)
        amps = self.amplitudes

        for idx in range(self.dim):
            if (idx & c_bit) and not (idx & t_bit):
                partner = idx | t_bit
                amps[idx], amps[partner] = amps[partner], amps[idx]

    def cx(self, control: int, target: int) -> None:
        """Alias for `cnot(control, target)`."""
        self.cnot(control, target)

    # -------------------------------------------------------------------------
    # Measurement & Sampling
    # -------------------------------------------------------------------------
    def measure_qubit(self, target: int) -> int:
        """Projectively measure `target` in the Z-basis, collapsing and renormalizing."""
        q = self._validate_qubit(target)
        bit = 1 << (self.num_qubits - 1 - q)
        amps = self.amplitudes

        p0 = 0.0
        p1 = 0.0
        for idx, a in enumerate(amps):
            prob = (a.real * a.real) + (a.imag * a.imag)
            if idx & bit:
                p1 += prob
            else:
                p0 += prob

        total = p0 + p1
        if total <= 0.0:
            raise RuntimeError("Cannot measure zero-norm quantum state")

        r = self.rng.random() * total
        outcome = 1 if r < p1 else 0
        branch_prob = p1 if outcome == 1 else p0
        inv_norm = 1.0 / math.sqrt(branch_prob)

        for idx in range(self.dim):
            is_one = bool(idx & bit)
            if is_one == bool(outcome):
                amps[idx] *= inv_norm
            else:
                amps[idx] = 0.0j

        return outcome

    def measure_all(self) -> Tuple[int, str]:
        """Collapse all qubits onto a single computational basis state."""
        probs = self.probabilities()
        total = sum(probs)
        if total <= 0.0:
            raise RuntimeError("Cannot measure zero-norm quantum state")

        r = self.rng.random() * total
        cum = 0.0
        chosen = self.dim - 1
        for idx, p in enumerate(probs):
            cum += p
            if r < cum:
                chosen = idx
                break

        self.amplitudes = [0.0j] * self.dim
        self.amplitudes[chosen] = 1.0 + 0.0j
        return chosen, format(chosen, f"0{self.num_qubits}b")

    def sample(self, shots: int = 1024) -> Dict[str, int]:
        """Sample `shots` measurements from current probabilities without collapsing state."""
        if shots <= 0:
            raise ValueError(f"shots must be positive, got {shots}")
        probs = self.probabilities()
        labels = [format(i, f"0{self.num_qubits}b") for i in range(self.dim)]
        draws = self.rng.choices(labels, weights=probs, k=shots)
        counts: Dict[str, int] = {lbl: 0 for lbl in labels}
        for lbl in draws:
            counts[lbl] += 1
        return counts

    def format_state(self, threshold: float = 1e-9) -> str:
        lines = [f"QuantumRegister({self.num_qubits} qubits, norm^2={self.norm_squared():.12f}):"]
        for idx, a in enumerate(self.amplitudes):
            prob = (a.real * a.real) + (a.imag * a.imag)
            if prob >= threshold:
                ket = format(idx, f"0{self.num_qubits}b")
                lines.append(f"  |{ket}> : {a.real:+.6f}{a.imag:+.6f}j   P={prob:.6f}")
        return "\n".join(lines)


class QuantumExtension:
    """Binds a `QuantumRegister` into a `QuireCoProcessor` via `register_extension()`."""

    def __init__(self, core: QuireCoProcessor, num_qubits: int = 2, seed: Optional[int] = None) -> None:
        self.core = core
        self.register = QuantumRegister(num_qubits=num_qubits, seed=seed)
        self._bind()

    @staticmethod
    def _decode_int(posit_word: int) -> int:
        return int(round(posit_to_float(posit_word)))

    def _bind(self) -> None:
        for name, subop in QUANTUM_SUBOPS.items():
            register_extension_alias(name, subop)

        qreg = self.register

        def h_init(op_a: int, _op_b: int, _q: int) -> int:
            n = self._decode_int(op_a) if op_a != POSIT_ZERO else None
            qreg.reset(n)
            return POSIT_ONE

        def h_h(op_a: int, _op_b: int, _q: int) -> int:
            qreg.h(self._decode_int(op_a))
            return decimal_to_posit32(qreg.norm_squared())

        def h_x(op_a: int, _op_b: int, _q: int) -> int:
            qreg.x(self._decode_int(op_a))
            return decimal_to_posit32(qreg.norm_squared())

        def h_y(op_a: int, _op_b: int, _q: int) -> int:
            qreg.y(self._decode_int(op_a))
            return decimal_to_posit32(qreg.norm_squared())

        def h_z(op_a: int, _op_b: int, _q: int) -> int:
            qreg.z(self._decode_int(op_a))
            return decimal_to_posit32(qreg.norm_squared())

        def h_phase(op_a: int, op_b: int, _q: int) -> int:
            qreg.phase(self._decode_int(op_a), posit_to_float(op_b))
            return decimal_to_posit32(qreg.norm_squared())

        def h_s(op_a: int, _op_b: int, _q: int) -> int:
            qreg.s(self._decode_int(op_a))
            return decimal_to_posit32(qreg.norm_squared())

        def h_t(op_a: int, _op_b: int, _q: int) -> int:
            qreg.t(self._decode_int(op_a))
            return decimal_to_posit32(qreg.norm_squared())

        def h_rz(op_a: int, op_b: int, _q: int) -> int:
            qreg.rz(self._decode_int(op_a), posit_to_float(op_b))
            return decimal_to_posit32(qreg.norm_squared())

        def h_rx(op_a: int, op_b: int, _q: int) -> int:
            qreg.rx(self._decode_int(op_a), posit_to_float(op_b))
            return decimal_to_posit32(qreg.norm_squared())

        def h_ry(op_a: int, op_b: int, _q: int) -> int:
            qreg.ry(self._decode_int(op_a), posit_to_float(op_b))
            return decimal_to_posit32(qreg.norm_squared())

        def h_cnot(op_a: int, op_b: int, _q: int) -> int:
            qreg.cnot(self._decode_int(op_a), self._decode_int(op_b))
            return decimal_to_posit32(qreg.norm_squared())

        def h_measure(op_a: int, _op_b: int, _q: int) -> int:
            bit = qreg.measure_qubit(self._decode_int(op_a))
            return POSIT_ONE if bit == 1 else POSIT_ZERO

        def h_measure_all(_op_a: int, _op_b: int, _q: int) -> int:
            idx, _ = qreg.measure_all()
            return decimal_to_posit32(idx)

        def h_prob(op_a: int, _op_b: int, _q: int) -> int:
            return decimal_to_posit32(qreg.probability(self._decode_int(op_a)))

        def h_norm_quire(_op_a: int, _op_b: int, _q: int) -> Tuple[int, int]:
            return qreg.norm_squared_quire()

        bindings = {
            QUANTUM_SUBOPS["Q_INIT"]: h_init,
            QUANTUM_SUBOPS["Q_H"]: h_h,
            QUANTUM_SUBOPS["Q_X"]: h_x,
            QUANTUM_SUBOPS["Q_Y"]: h_y,
            QUANTUM_SUBOPS["Q_Z"]: h_z,
            QUANTUM_SUBOPS["Q_PHASE"]: h_phase,
            QUANTUM_SUBOPS["Q_S"]: h_s,
            QUANTUM_SUBOPS["Q_T"]: h_t,
            QUANTUM_SUBOPS["Q_RZ"]: h_rz,
            QUANTUM_SUBOPS["Q_CNOT"]: h_cnot,
            QUANTUM_SUBOPS["Q_MEASURE"]: h_measure,
            QUANTUM_SUBOPS["Q_MEASURE_ALL"]: h_measure_all,
            QUANTUM_SUBOPS["Q_PROB"]: h_prob,
            QUANTUM_SUBOPS["Q_NORM_QUIRE"]: h_norm_quire,
            QUANTUM_SUBOPS["Q_RX"]: h_rx,
            QUANTUM_SUBOPS["Q_RY"]: h_ry,
        }
        for subop, fn in bindings.items():
            self.core.register_extension(subop, fn)


def attach_quantum_extension(
    core: QuireCoProcessor,
    num_qubits: int = 2,
    seed: Optional[int] = None,
) -> QuantumExtension:
    """Attach an N-qubit quantum co-processor extension to `core`."""
    return QuantumExtension(core=core, num_qubits=num_qubits, seed=seed)
