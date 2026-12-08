// =============================================================================
// QUIRE-R1 Core Workload: Catastrophic Cancellation Benchmark
// Computes: 1e20 + 1.0 + 1e-20 - 1e20 - 1.0
//   - Standard 32-bit Posit/Float addition (R6) loses 1.0 and 1e-20 immediately.
//   - 512-bit exact Quire accumulator recovers 1.0 (R7) and 1e-20 (R8) cleanly.
// =============================================================================

LOAD_P R10, 1.0
LOAD_P R1, 1e20
LOAD_P R2, 1.0
LOAD_P R3, 1e-20
LOAD_P R4, -1e20
LOAD_P R5, -1.0

// Standard rounded 32-bit accumulation (catastrophic loss => 0.0)
ADD_P R6, R1, R2
ADD_P R6, R6, R4

// Exact 512-bit Quire accumulation across 40 orders of magnitude
CLR_QUIRE
FMA_QUIRE R1, R10
FMA_QUIRE R2, R10
FMA_QUIRE R3, R10
FMA_QUIRE R4, R10
EXTRACT_QUIRE R7       // Expect 1.0 (0x40000000)

FMA_QUIRE R5, R10
EXTRACT_QUIRE R8       // Expect 1e-20 (0x00002BCE)
HALT
