# QUIRE-R1 Core — 32-bit Posit(32,2), 512-bit Quire & Reversible Co-Processor

**QUIRE-R1 Core** is a modular 32-bit virtual co-processor prototype designed for high-precision scientific computing without catastrophic cancellation, featuring a bijectively reversible clock (`REV_STEP`).

> Design assisted by Google Antigravity on behalf of **#halifaabdourahmane93**.

---

## 1. Architecture Overview

```text
                      ┌─────────────────────────────────────────┐
  instr[31:0] ───────▶│             quire_r1_top                │
  step_en / rev_mode ─┤  • Register File R0..R15 (Posit(32,2))  │
                      │  • PC, cycle_count, flags (HALT/NaR/Z)  │
                      └──────┬────────────────────┬─────────────┘
                             │                    │
             ┌───────────────▼───────┐   ┌────────▼──────────────────┐
             │    reversible_alu     │   │    isa_extension_slot     │
             │ • ADD_P/SUB_P/MUL_P   │◀──┤ • 6'h00: EXT_KINETIC_E    │
             │ • NEG_P / RK4_STEP    │   │ • 6'h01: EXT_COMPOUND_STEP│
             │ • XOR-Delta Stack (64)│   │ • 6'h02: EXT_CRYPTO_MIX   │
             └───────────┬───────────┘   │ • 6'h03..3F: Open Slot    │
                         │               └────────┬──────────────────┘
                         │   rev_quire_pop        │ ext_quire_next
                         ▼                        ▼
             ┌───────────────────────────────────────────────────────┐
             │                  quire_accumulator                    │
             │ • Exact 512-bit 2's Complement Fixed-Point Register   │
             │   [511]=S | [510:481]=Carry | [480:240]=Int | [239:0] │
             │ • FMA_QUIRE / CLR_QUIRE / EXTRACT_QUIRE (1 rounding)  │
             │ • 512-bit XOR-Delta Stack (64 entries) for REV_STEP   │
             └───────────────────────────────────────────────────────┘
```

### Posit(32,2) Arithmetic & 512-bit Quire
- **Posit(32,2)** (`N = 32`, `es = 2`, `useed = 16`): dynamic range from $2^{-120}$ (`0x0000_0001`) to $2^{120}$ (`0x7FFF_FFFF`), delivering up to 28 bits of precision (27 explicit fraction bits + 1 hidden bit) near $1.0$, with no subnormal numbers and unique canonical encodings for zero (`0x0000_0000`) and NaR (`0x8000_0000`).
- **512-bit Quire Accumulator**: two's complement fixed-point super-accumulator:
  - Bit `[511]`: sign bit (`QUIRE_NAR = {1'b1, 511'd0}`).
  - Bits `[510:481]`: 30 carry guard bits.
  - Bits `[480:240]`: 241 integer bits ($2^{240} \dots 2^0$, bit `240` = $2^0$).
  - Bits `[239:0]`: 240 fractional bits ($2^{-1} \dots 2^{-240}$, bit `0` = $\text{minpos}^2$).
  - **Zero intermediate rounding** during `FMA_QUIRE`: a single Round-to-Nearest-Even (RNE) rounding step is applied only on `EXTRACT_QUIRE`.

### Bijective Reversible Execution (`REV_STEP`)
Instead of snapshotting the entire architectural register file on every clock cycle, **QUIRE-R1** maintains a 64-entry rolling **XOR-delta** history stack:
- On an active forward cycle (`fwd_active`), `reversible_alu` records `hist_rd_delta = R[rd]_old ^ fwd_result` (32 bits), destination index `rd`, previous `PC`, previous flags, and a `hist_quire_mod` flag. When the Quire is modified, `quire_accumulator` pushes `q_hist = Q_old ^ Q_new` (512 bits).
- On a reverse clock step (`REV_STEP` or `rev_mode = 1`), the gating logic ignores `halted` (so reversing cleanly exits `HALT`), then restores `R[rd] <= R[rd] ^ hist_rd_delta` and `Q <= Q ^ q_hist`, recovering the exact prior bit-level state even across destructive operations such as `CLR_QUIRE` or `ORI_P`.

---

## 2. Repository Structure

```text
quire-r1-core/
├── index.html                 # Root GitHub Pages copy of the standalone web emulator
├── install.sh                 # Local Linux / Chromebook / Termux / iSH installer
├── Makefile                   # Targets: install, uninstall, test, demo, benchmark, repl
├── pyproject.toml             # Python package metadata (`quire-r1`)
├── README.md                  # Technical documentation & installation guide
├── quire_r1/                  # Public Python import wrapper (`from quire_r1 import QuireCoProcessor`)
│   ├── __init__.py
│   └── __main__.py
├── runtime/                   # Native pure-Python co-processor runtime & CLI (0 external deps)
│   ├── __init__.py
│   ├── quire_r1_engine.py     # Bit-exact Posit(32,2), 512-bit Quire, RK4, EXT_OP, REV_STEP
│   ├── quire_r1_cli.py        # CLI (`run`, `exec`, `benchmark`, `repl`)
│   └── install_mobile.py      # Pure-Python installer for Android & iPhone shells
├── examples/                  # Sample .qasm workloads
│   ├── catastrophic_cancellation.qasm
│   └── rk4_harmonic.qasm
├── rtl/
│   ├── posit32_pkg.sv         # Posit(32,2) types, opcodes, RNE encode/decode, RK4
│   ├── quire_accumulator.sv   # Exact 512-bit Quire + 64-deep XOR-delta stack
│   ├── reversible_alu.sv      # Posit(32,2) ALU + bijective REV_STEP history buffer
│   ├── isa_extension_slot.sv  # Plug-and-play custom ISA slot (3 sample ops included)
│   └── quire_r1_top.sv        # Top-level co-processor integration
├── tb/
│   └── tb_quire_r1_core.sv    # Self-checking testbench (1e20+1+1e-20-1e20-1, RK4, EXT, REV_STEP)
└── web/
    └── index.html             # Zero-dependency pure HTML/CSS/JS cycle-accurate emulator
```

---

## 3. 32-bit Instruction Set Architecture (ISA)

R-Type encoding: `[31:26] opcode | [25:22] rd | [21:18] rs1 | [17:14] rs2 | [13:0] funct`  
I-Type encoding: `[31:26] opcode | [25:22] rd | [21:16] 0   | [15:0] imm16`

| Opcode | Mnemonic | Syntax | Semantics |
| :--- | :--- | :--- | :--- |
| `6'h00` | `NOP` | `NOP` | No operation (`PC <= PC + 1`) |
| `6'h01` | `LUI_P` | `LUI_P Rd, imm16` | `R[Rd] <= {imm16, 16'h0000}` |
| `6'h02` | `ORI_P` | `ORI_P Rd, imm16` | `R[Rd] <= R[Rd] \| {16'h0000, imm16}` |
| `6'h03` | `ADD_P` | `ADD_P Rd, Rs1, Rs2` | `R[Rd] <= posit_add(R[Rs1], R[Rs2])` |
| `6'h04` | `SUB_P` | `SUB_P Rd, Rs1, Rs2` | `R[Rd] <= posit_sub(R[Rs1], R[Rs2])` |
| `6'h05` | `MUL_P` | `MUL_P Rd, Rs1, Rs2` | `R[Rd] <= posit_mul(R[Rs1], R[Rs2])` |
| `6'h06` | `NEG_P` | `NEG_P Rd, Rs1` | `R[Rd] <= -R[Rs1]` |
| `6'h07` | `FMA_QUIRE` | `FMA_QUIRE Rs1, Rs2` | `Q <= Q + (R[Rs1] * R[Rs2])` exact 512-bit |
| `6'h08` | `CLR_QUIRE` | `CLR_QUIRE` | `Q <= 0` (reversible via `REV_STEP`) |
| `6'h09` | `EXTRACT_QUIRE` | `EXTRACT_QUIRE Rd` | `R[Rd] <= Posit(Q)` (single RNE rounding) |
| `6'h0A` | `RK4_STEP` | `RK4_STEP Rd, Rs1, Rs2` | `R[Rd] <= R[Rd] + (h/6)*(k1+2k2+2k3+k4)` (`h=R[Rs2]`, `k1..k4=R[Rs1..Rs1+3]`) |
| `6'h0B` | `EXT_OP` | `EXT_OP Rd, Rs1, Rs2, sub` | Dispatches to `isa_extension_slot` (`sub = instr[5:0]`) |
| `6'h3E` | `REV_STEP` | `REV_STEP` | Rewinds clock by 1 cycle |
| `6'h3F` | `HALT` | `HALT` | Halts execution (reversible via `REV_STEP`) |

*(The web assembler also supports the `LOAD_P Rd, value` pseudo-instruction, expanding decimal, scientific, or hexadecimal literals into `LUI_P` + `ORI_P`.)*

---

## 4. Step-by-Step Guide: Adding Custom Instructions in `isa_extension_slot.sv`

The [rtl/isa_extension_slot.sv](rtl/isa_extension_slot.sv) module allows any developer to plug in domain-specific instructions (physics, finance, cryptography, DSP) **without modifying the processor core** (`quire_r1_top.sv`, `reversible_alu.sv`, `quire_accumulator.sv`).

### Step 1: Select an Unused Sub-Opcode (`6'h03` to `6'h3F`)
Sub-opcodes `6'h00` (`EXT_KINETIC_E`), `6'h01` (`EXT_COMPOUND_STEP`), and `6'h02` (`EXT_CRYPTO_MIX`) are provided out of the box. Choose an unused 6-bit value, such as `6'h03`, for a squared Euclidean norm $a^2 + b^2$.

### Step 2: Add a `case` Arm in `rtl/isa_extension_slot.sv`
Open `rtl/isa_extension_slot.sv` and insert your combinational logic inside `case (ext_subop)`:

```systemverilog
// Example 6'h03: Squared Norm ||(a, b)||^2 = a^2 + b^2
6'h03: begin
    ext_result = posit_add(posit_mul(op_a, op_a), posit_mul(op_b, op_b));
    ext_reg_we = 1'b1;
end
```

- **Available Inputs**: `op_a` (`R[rs1]`), `op_b` (`R[rs2]`), `quire_in` (read-only view of the live 512-bit Quire).
- **Outputs**:
  - Assert `ext_reg_we = 1'b1` and drive `ext_result` to write to `R[rd]`.
  - Optionally assert `ext_quire_we = 1'b1` and drive `ext_quire_next` to update the 512-bit Quire register.

### Step 3: Execute and Reverse Automatically
Invoke the instruction using `EXT_OP R3, R1, R2, 0x03` (or `enc_ext(4'd3, 4'd1, 4'd2, 6'h03)` in SystemVerilog).  
`quire_r1_top` and `reversible_alu` automatically capture the XOR delta of your custom instruction, so **`REV_STEP` works out of the box with zero extra logic**.

*(To mirror the custom sub-opcode in the interactive web emulator, add the matching `case` arm inside `evalExtension()` in `web/index.html` and `index.html`.)*

---

## 5. SystemVerilog Simulation (Icarus Verilog)

Run the lightweight self-checking testbench on any machine with Icarus Verilog (`iverilog >= 11`, `-g2012`):

```bash
cd quire-r1-core
iverilog -g2012 -Wall -o sim.vvp \
  rtl/posit32_pkg.sv \
  rtl/quire_accumulator.sv \
  rtl/isa_extension_slot.sv \
  rtl/reversible_alu.sv \
  rtl/quire_r1_top.sv \
  tb/tb_quire_r1_core.sv
vvp sim.vvp
```

---

## 6. Standalone Web Emulator & GitHub Pages Deployment

Both `index.html` (at the repository root) and `web/index.html` contain the identical, zero-dependency, build-free cycle-accurate simulator:
- **Local preview**: open `index.html` (or `web/index.html`) directly in any modern browser, or run `python3 -m http.server 8080`.
- **GitHub Pages**: push this repository to GitHub and enable **Settings → Pages → Deploy from a branch** targeting the root (`/`), which serves `index.html` immediately with no build step.

---

## 7. Local Linux Installation & CLI Usage

The `runtime/` and `quire_r1/` packages provide a pure-Python, zero-dependency native runtime with **bit-for-bit parity** against `rtl/quire_r1_top.sv` and `web/index.html`. Because it requires no C compiler or external pip dependencies, it runs identically on **Linux / Chromebook Crostini**, **Android**, and **iPhone**.

### Linux / Chromebook Installation
```bash
cd quire-r1-core
make install        # or: chmod +x install.sh && ./install.sh
```
This:
1. Installs the executable `quire-r1` CLI into `~/.local/bin/quire-r1` (ready to invoke from any directory).
2. Registers the `quire_r1` Python package into user site-packages (`quire_r1.pth`, PEP 668 compatible on Debian/Ubuntu/Chromebook) or via `pip install -e .` when inside an active virtualenv.

*(If `~/.local/bin` is not already in your `$PATH`, add `export PATH="$HOME/.local/bin:$PATH"` to `~/.bashrc`.)*

### CLI Commands
```bash
# Run an assembly workload with full bit-exact REV_STEP rewind verification
quire-r1 run examples/catastrophic_cancellation.qasm --rewind
quire-r1 run examples/rk4_harmonic.qasm --trace --rewind

# Execute inline instructions directly from any working directory
quire-r1 exec "LOAD_P R1, 4.0 && LOAD_P R2, 3.0 && EXT_OP R9, R1, R2, EXT_KINETIC_E"

# Benchmark IEEE 754 Float32 / Float64 vs QUIRE-R1 Posit(32,2) + 512-bit Quire
quire-r1 benchmark

# Launch the interactive hardware shell (supports live instructions + regs/quire/rev/hist)
quire-r1 repl
```

### Python Library Usage
From any directory on the system:
```python
from quire_r1 import QuireCoProcessor, posit_add

core = QuireCoProcessor()
core.fma(1e20, 1.0)
core.fma(1.0, 1.0)
core.fma(1e-20, 1.0)
core.fma(-1e20, 1.0)
core.fma(-1.0, 1.0)

print(f"Exact Quire extract: 0x{core.extract_quire_raw():08X} ({core.extract_quire():.6e})")

# Reverse the last Quire update bit-for-bit
core.rev_step()
print(f"After REV_STEP:      0x{core.extract_quire_raw():08X} ({core.extract_quire()})")

# Attach a custom runtime extension on EXT_OP sub-opcode 0x03
core.register_extension(0x03, lambda a, b, q: posit_add(a, b))
```

### Smartphone Installation (Android & iPhone)
- **Android (Termux)**:
  ```bash
  pkg install python git
  git clone https://github.com/halifaabdourahmane93-wq/quire-r1-core.git
  cd quire-r1-core && ./install.sh
  quire-r1 benchmark
  ```
- **Android (Pydroid 3)** & **iPhone / iPad (a-Shell / Pythonista)**:
  Run the pure-Python mobile installer (no `bash` required):
  ```bash
  python3 runtime/install_mobile.py
  quire-r1 benchmark      # (on a-Shell, installed into ~/Documents/bin/quire-r1)
  ```
- **iPhone (iSH Alpine Linux)**:
  ```bash
  apk add python3 bash git && cd quire-r1-core && ./install.sh
  ```
- **iPhone Safari / Android Chrome (Zero-Install GUI)**:
  Open the GitHub Pages deployment of `index.html` directly in your mobile browser for the full interactive register and 512-LED Quire visualizer.
