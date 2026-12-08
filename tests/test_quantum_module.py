"""Unit tests for the QUIRE-R1 pure-Python quantum simulation module."""

from __future__ import annotations

import cmath
import math
import pathlib
import sys
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from quire_r1 import (
    POSIT_ONE,
    POSIT_ZERO,
    QUANTUM_SUBOPS,
    QuantumRegister,
    QuireCoProcessor,
    attach_quantum_extension,
)


class TestQuantumRegister(unittest.TestCase):
    def assertVectorClose(self, actual, expected, places: int = 12) -> None:
        self.assertEqual(len(actual), len(expected))
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a.real, b.real, places=places)
            self.assertAlmostEqual(a.imag, b.imag, places=places)

    def test_init_and_bounds(self) -> None:
        q = QuantumRegister(3)
        self.assertEqual(q.dim, 8)
        self.assertAlmostEqual(q.norm_squared(), 1.0, places=12)
        self.assertEqual(q.statevector()[0], 1.0 + 0j)
        with self.assertRaises(ValueError):
            QuantumRegister(0)
        with self.assertRaises(ValueError):
            QuantumRegister(17)
        with self.assertRaises(IndexError):
            q.h(3)
        with self.assertRaises(ValueError):
            q.cnot(1, 1)

    def test_hadamard_and_pauli_identities(self) -> None:
        inv_sqrt2 = 1.0 / math.sqrt(2.0)

        # H|0> = |+>, H^2 = I
        q = QuantumRegister(1)
        q.h(0)
        self.assertVectorClose(q.statevector(), [inv_sqrt2, inv_sqrt2])
        self.assertAlmostEqual(q.norm_squared(), 1.0, places=12)
        q.h(0)
        self.assertVectorClose(q.statevector(), [1.0, 0.0])

        # Pauli X, Y, Z actions and involutions
        q.x(0)
        self.assertVectorClose(q.statevector(), [0.0, 1.0])
        q.x(0)
        self.assertVectorClose(q.statevector(), [1.0, 0.0])

        q.y(0)
        self.assertVectorClose(q.statevector(), [0.0, 1.0j])
        q.y(0)
        self.assertVectorClose(q.statevector(), [1.0, 0.0])

        # H X H = Z and H Z H = X
        q.h(0)
        q.z(0)
        q.h(0)
        self.assertVectorClose(q.statevector(), [0.0, 1.0])
        q.h(0)
        q.x(0)
        q.h(0)
        self.assertVectorClose(q.statevector(), [0.0, -1.0])

    def test_phase_and_rotation_gates(self) -> None:
        q = QuantumRegister(1)
        q.h(0)
        q.s(0)
        q.s(0)  # S^2 == Z
        q.h(0)
        self.assertVectorClose(q.statevector(), [0.0, 1.0])

        # T^2 == S on |1>
        q.reset()
        q.x(0)
        q.t(0)
        q.t(0)
        self.assertVectorClose(q.statevector(), [0.0, 1.0j])

        # Arbitrary phase(phi) and Rz(theta)
        q.reset()
        q.h(0)
        q.phase(0, math.pi / 3.0)
        self.assertAlmostEqual(q.norm_squared(), 1.0, places=12)
        inv_sqrt2 = 1.0 / math.sqrt(2.0)
        self.assertVectorClose(
            q.statevector(),
            [inv_sqrt2, inv_sqrt2 * cmath.exp(1.0j * math.pi / 3.0)],
        )

        q.reset()
        q.rz(0, math.pi / 2.0)
        self.assertVectorClose(q.statevector(), [cmath.exp(-0.25j * math.pi), 0.0])

        # Rx(pi)|0> = -i|1>, Ry(pi)|0> = |1>
        q.reset()
        q.rx(0, math.pi)
        self.assertVectorClose(q.statevector(), [0.0, -1.0j])
        q.reset()
        q.ry(0, math.pi)
        self.assertVectorClose(q.statevector(), [0.0, 1.0])

    def test_bell_and_ghz_entanglement_normalization(self) -> None:
        inv_sqrt2 = 1.0 / math.sqrt(2.0)
        q = QuantumRegister(2)

        # |Phi+> = (|00> + |11>) / sqrt(2)
        q.h(0)
        q.cnot(0, 1)
        self.assertVectorClose(q.statevector(), [inv_sqrt2, 0.0, 0.0, inv_sqrt2])
        self.assertAlmostEqual(q.norm_squared(), 1.0, places=12)

        # |Psi-> = (|01> - |10>) / sqrt(2)
        q.reset()
        q.x(0)
        q.h(0)
        q.x(1)
        q.cnot(0, 1)
        self.assertVectorClose(q.statevector(), [0.0, inv_sqrt2, -inv_sqrt2, 0.0])
        self.assertAlmostEqual(q.norm_squared(), 1.0, places=12)

        # 3-qubit GHZ state + multi-gate normalization
        ghz = QuantumRegister(3)
        ghz.h(0)
        ghz.cnot(0, 1)
        ghz.cnot(1, 2)
        self.assertAlmostEqual(ghz.probability(0), 0.5, places=12)
        self.assertAlmostEqual(ghz.probability(7), 0.5, places=12)
        self.assertAlmostEqual(ghz.norm_squared(), 1.0, places=12)

    def test_probabilistic_measurement_and_collapse(self) -> None:
        # Deterministic collapse on computational basis state |10>
        q = QuantumRegister(2, seed=42)
        q.x(0)
        self.assertEqual(q.measure_qubit(0), 1)
        self.assertEqual(q.measure_qubit(1), 0)
        idx, ket = q.measure_all()
        self.assertEqual((idx, ket), (2, "10"))

        # Bell-state entanglement correlation across 50 seeds
        for s in range(50):
            bell = QuantumRegister(2, seed=s)
            bell.h(0)
            bell.cnot(0, 1)
            m0 = bell.measure_qubit(0)
            m1 = bell.measure_qubit(1)
            self.assertEqual(m0, m1)
            self.assertAlmostEqual(bell.norm_squared(), 1.0, places=12)

        # Statistical multi-shot sampling on |Phi+>
        bell_stat = QuantumRegister(2, seed=12345)
        bell_stat.h(0)
        bell_stat.cnot(0, 1)
        hist = bell_stat.sample(shots=4000)
        self.assertEqual(hist["01"], 0)
        self.assertEqual(hist["10"], 0)
        self.assertEqual(hist["00"] + hist["11"], 4000)
        self.assertGreater(hist["00"], 1800)
        self.assertGreater(hist["11"], 1800)

    def test_quire_coprocessor_register_extension_integration(self) -> None:
        core = QuireCoProcessor()
        qext = attach_quantum_extension(core, num_qubits=2, seed=7)
        for subop in QUANTUM_SUBOPS.values():
            self.assertIn(subop, core._custom_extensions)

        prog = """
            LOAD_P R0, 0
            LOAD_P R1, 1
            LOAD_P R3, 3
            EXT_OP R4, R0, R0, Q_INIT
            EXT_OP R4, R0, R0, Q_H
            EXT_OP R4, R0, R1, Q_CNOT
            EXT_OP R10, R0, R0, Q_PROB
            EXT_OP R11, R1, R0, Q_PROB
            EXT_OP R12, R3, R0, Q_PROB
            EXT_OP R13, R0, R0, Q_NORM_QUIRE
            EXT_OP R14, R0, R0, Q_MEASURE
            HALT
        """
        core.load_program(prog)
        snaps = [core.snapshot()]
        while not core.halted:
            self.assertTrue(core.step())
            snaps.append(core.snapshot())

        self.assertEqual(core.regs[10], 0x38000000)  # 0.5
        self.assertEqual(core.regs[11], POSIT_ZERO)  # 0.0
        self.assertEqual(core.regs[12], 0x38000000)  # 0.5
        self.assertEqual(core.regs[13], POSIT_ONE)   # 1.0 from 512-bit Quire
        self.assertEqual(core.extract_quire_raw(), POSIT_ONE)
        self.assertIn(core.regs[14], (POSIT_ZERO, POSIT_ONE))
        self.assertAlmostEqual(qext.register.norm_squared(), 1.0, places=12)

        # Classical registers and 512-bit Quire state rewind bit-for-bit via REV_STEP
        for expected in reversed(snaps[:-1]):
            self.assertTrue(core.step(rev_mode=True))
            self.assertEqual(core.snapshot(), expected)
        self.assertFalse(core.can_reverse)


if __name__ == "__main__":
    unittest.main()
