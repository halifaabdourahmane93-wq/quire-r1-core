"""
QUIRE-R1 Core Example: 2-Qubit Bell State Entanglement via Quantum Extension
=============================================================================
Prepares the maximally entangled Bell state:
    |Phi+> = (|00> + |11>) / sqrt(2)
using `QuireCoProcessor` + `attach_quantum_extension()` (`register_extension`),
verifies exact probability normalization in the 512-bit Quire, and validates
empirical measurement correlations across 10,000 shots.
"""

from __future__ import annotations

import pathlib
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from quire_r1 import QuireCoProcessor, attach_quantum_extension, format_posit


def main() -> int:
    core = QuireCoProcessor()
    qext = attach_quantum_extension(core, num_qubits=2, seed=2026)

    # Execute Bell circuit through QUIRE-R1's EXT_OP instruction pipeline
    bell_program = """
        LOAD_P R0, 0           // Qubit 0 index
        LOAD_P R1, 1           // Qubit 1 index
        LOAD_P R2, 2           // Basis |10>
        LOAD_P R3, 3           // Basis |11>
        EXT_OP R4, R0, R0, Q_INIT       // Reset 2-qubit register to |00>
        EXT_OP R4, R0, R0, Q_H          // H(q0) -> (|00> + |10>) / sqrt(2)
        EXT_OP R4, R0, R1, Q_CNOT       // CNOT(q0, q1) -> (|00> + |11>) / sqrt(2)
        EXT_OP R10, R0, R0, Q_PROB      // P(|00>) -> R10 (0.5)
        EXT_OP R11, R1, R0, Q_PROB      // P(|01>) -> R11 (0.0)
        EXT_OP R12, R3, R0, Q_PROB      // P(|11>) -> R12 (0.5)
        EXT_OP R13, R0, R0, Q_NORM_QUIRE // Exact sum(|alpha_i|^2) in 512-bit Quire
        HALT
    """
    core.load_program(bell_program)
    cycles = core.run()

    print("=== QUIRE-R1 Bell State |Phi+> Simulation ===")
    print(f"Executed {cycles} co-processor cycles | PC=0x{core.pc:04X}")
    print(qext.register.format_state())
    print()
    print(f"R10 P(|00>)       = 0x{core.regs[10]:08X} ({format_posit(core.regs[10])})")
    print(f"R11 P(|01>)       = 0x{core.regs[11]:08X} ({format_posit(core.regs[11])})")
    print(f"R12 P(|11>)       = 0x{core.regs[12]:08X} ({format_posit(core.regs[12])})")
    print(
        f"R13 Quire Norm^2  = 0x{core.regs[13]:08X} ({format_posit(core.regs[13])}) "
        f"| Quire dirty={core.quire_dirty}"
    )

    shots = 10_000
    counts = qext.register.sample(shots=shots)
    p00 = counts["00"] / shots
    p11 = counts["11"] / shots
    print(f"\nMeasurement histogram ({shots} shots): {counts}")
    print(f"Empirical P(00) = {p00:.4f}, P(11) = {p11:.4f}")

    assert counts["01"] == 0 and counts["10"] == 0, "Bell state must never produce |01> or |10>"
    assert abs(p00 - 0.5) < 0.03 and abs(p11 - 0.5) < 0.03, "Bell probabilities deviate from 0.5"
    assert core.regs[10] == 0x38000000 and core.regs[12] == 0x38000000
    assert core.regs[13] == 0x40000000 and core.extract_quire_raw() == 0x40000000

    # Demonstrate single-shot projective collapse correlation
    q0 = qext.register.measure_qubit(0)
    q1 = qext.register.measure_qubit(1)
    print(f"Single-shot collapse: measured q0={q0}, q1={q1} (entangled correlation verified)")
    assert q0 == q1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
