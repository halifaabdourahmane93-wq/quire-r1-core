// =============================================================================
// QUIRE-R1 Core Workload: Simple Harmonic Oscillator via RK4_STEP + Quire
// System:  dx/dt = v,  dv/dt = -x,  x(0) = 1.0,  v(0) = 0.0,  h = 0.25
// Exact:   x(0.25) = cos(0.25) ~ 0.96891242,  v(0.25) = -sin(0.25) ~ -0.24740396
// Conserved invariant: x^2 + v^2 = 1.0 (computed exactly in 512-bit Quire -> R10)
// =============================================================================

LOAD_P R0, 1.0         // R0  = x0 = 1.0
LOAD_P R1, 0.0         // R1  = v0 = 0.0
LOAD_P R11, 0.25       // R11 = h  = 0.25
LOAD_P R12, 0.125      // R12 = h/2 = 0.125 (R15 remains 0.0)

// Stage 1: kx1 = v0, kv1 = -x0
ADD_P R2, R1, R15
NEG_P R6, R0

// Stage 2: midpoint slopes kx2, kv2
MUL_P R13, R12, R2
ADD_P R13, R0, R13
MUL_P R14, R12, R6
ADD_P R14, R1, R14
ADD_P R3, R14, R15
NEG_P R7, R13

// Stage 3: midpoint slopes kx3, kv3
MUL_P R13, R12, R3
ADD_P R13, R0, R13
MUL_P R14, R12, R7
ADD_P R14, R1, R14
ADD_P R4, R14, R15
NEG_P R8, R13

// Stage 4: endpoint slopes kx4, kv4
MUL_P R13, R11, R4
ADD_P R13, R0, R13
MUL_P R14, R11, R8
ADD_P R14, R1, R14
ADD_P R5, R14, R15
NEG_P R9, R13

// Coupled 4th-order Runge-Kutta hardware step
RK4_STEP R0, R2, R11   // R0 = x1 (k1..k4 = R2..R5, h = R11)
RK4_STEP R1, R6, R11   // R1 = v1 (k1..k4 = R6..R9, h = R11)

// Exact Quire invariant: x1^2 + v1^2 -> R10
CLR_QUIRE
FMA_QUIRE R0, R0
FMA_QUIRE R1, R1
EXTRACT_QUIRE R10
HALT
