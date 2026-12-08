"""
QUIRE-R1 Core — Command-Line Interface & Interactive Hardware Shell
===================================================================
Subcommands:
  quire-r1 run <file.qasm>      Execute a .qasm assembly workload
  quire-r1 exec "<instr>"       Execute one or more inline instructions
  quire-r1 benchmark            Compare IEEE Float32/Float64 vs 512-bit Quire
  quire-r1 repl                 Interactive co-processor hardware shell
"""

from __future__ import annotations

import argparse
import json
import math
import os
import struct
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from runtime.quire_r1_engine import (
    HIST_DEPTH,
    POSIT_MAXPOS,
    POSIT_MINPOS,
    POSIT_ONE,
    QUIRE_ZERO,
    QuireCoProcessor,
    decode_posit32,
    extract_quire,
    format_posit,
    posit_to_float,
    quire_fma,
)

CLI_VERSION = "1.0.0"


def _f32(x: float) -> float:
    """Round a Python float strictly to IEEE 754 binary32 (Float32)."""
    return struct.unpack("!f", struct.pack("!f", x))[0]


def _f32_sum(terms: List[float]) -> float:
    acc = _f32(0.0)
    for t in terms:
        acc = _f32(acc + _f32(t))
    return acc


def _use_color(no_color: bool) -> bool:
    if no_color or os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty()


def _c(text: str, code: str, enabled: bool) -> str:
    if not enabled:
        return text
    return f"\033[{code}m{text}\033[0m"


def _status_line(core: QuireCoProcessor) -> str:
    return (
        f"Cycle={core.cycle_count} | PC=0x{core.pc:04X} | Mode={core.last_direction} | "
        f"Hist={core.hist_count}/{HIST_DEPTH} | dXOR=0x{core.last_delta_xor:08X} | "
        f"Flags[HALT={int(core.halted)} NaR={int(core.nar_flag)} Z={int(core.zero_flag)} Q={int(core.quire_dirty)}]"
    )


def _core_to_dict(core: QuireCoProcessor) -> Dict[str, Any]:
    ext_p = core.extract_quire_raw()
    return {
        "cycle_count": core.cycle_count,
        "pc": core.pc,
        "halted": core.halted,
        "nar_flag": core.nar_flag,
        "zero_flag": core.zero_flag,
        "quire_dirty": core.quire_dirty,
        "hist_count": core.hist_count,
        "quire_hex": f"0x{core.quire:0128X}",
        "quire_extracted_hex": f"0x{ext_p:08X}",
        "quire_extracted_float": posit_to_float(ext_p),
        "registers": {
            f"R{i}": {
                "hex": f"0x{core.regs[i]:08X}",
                "value": posit_to_float(core.regs[i]),
                "formatted": format_posit(core.regs[i]),
            }
            for i in range(16)
        },
    }


def _verify_rewind(core: QuireCoProcessor, snapshots: List[tuple], max_steps: int) -> Dict[str, Any]:
    """Execute REV_STEP up to min(max_steps, HIST_DEPTH) and verify bit-for-bit equality."""
    rewindable = min(max_steps, len(snapshots) - 1, HIST_DEPTH)
    total_snaps = len(snapshots) - 1
    mismatches = 0
    for k in range(1, rewindable + 1):
        ok = core.step(rev_mode=True)
        if not ok:
            mismatches += 1
            break
        expected = snapshots[total_snaps - k]
        actual = core.snapshot()
        # Note: if >64 forward cycles ran, hist_count counts down from 64 while earlier snapshot was capped at 64.
        if total_snaps <= HIST_DEPTH:
            if actual != expected:
                mismatches += 1
        else:
            if actual[:-1] != expected[:-1] or actual[-1] != (HIST_DEPTH - k):
                mismatches += 1
    return {"rewound_cycles": rewindable, "mismatches": mismatches}


def cmd_run(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if not path.is_file():
        print(f"Error: assembly file not found: {path}", file=sys.stderr)
        return 1

    color = _use_color(args.no_color)
    core = QuireCoProcessor()
    try:
        core.load_file(path)
    except Exception as exc:
        print(f"Assembly error in {path}: {exc}", file=sys.stderr)
        return 1

    snapshots = [core.snapshot()] if args.rewind else []
    steps = 0
    while not core.halted and steps < args.max_cycles and core.pc < len(core.program):
        pc_before = core.pc
        dis = core.program[pc_before].disasm
        if not core.step(rev_mode=False):
            break
        steps += 1
        if args.rewind:
            snapshots.append(core.snapshot())
        if args.trace and not args.json:
            chg = (
                f" -> R{core.last_changed_reg}=0x{core.regs[core.last_changed_reg]:08X} "
                f"({format_posit(core.regs[core.last_changed_reg])})"
                if core.last_changed_reg >= 0
                else ""
            )
            print(f"[{core.cycle_count:03d}] PC=0x{pc_before:04X}  {dis:<34s}{chg}")

    rewind_info = None
    if args.rewind:
        # Preserve forward state for display before rewinding
        fwd_dict = _core_to_dict(core)
        fwd_regs_text = core.format_registers(non_zero_only=not args.all_regs)
        fwd_quire_text = core.format_quire()
        fwd_status = _status_line(core)
        rewind_info = _verify_rewind(core, snapshots, steps)
    else:
        fwd_dict = _core_to_dict(core)
        fwd_regs_text = core.format_registers(non_zero_only=not args.all_regs)
        fwd_quire_text = core.format_quire()
        fwd_status = _status_line(core)

    if args.json:
        payload: Dict[str, Any] = {"file": str(path), "forward_state": fwd_dict}
        if rewind_info is not None:
            payload["rewind_verification"] = rewind_info
        print(json.dumps(payload, indent=2))
        return 0 if (rewind_info is None or rewind_info["mismatches"] == 0) else 2

    print(_c(f"=== QUIRE-R1 Run: {path.name} ({len(core.program)} instructions) ===", "1;36", color))
    print(fwd_status)
    print()
    print(fwd_regs_text)
    print()
    print(fwd_quire_text)
    if rewind_info is not None:
        print()
        ok = rewind_info["mismatches"] == 0
        msg = (
            f"[PASS] REV_STEP bit-exact rewind verified across {rewind_info['rewound_cycles']} cycles (0 mismatches)."
            if ok
            else f"[FAIL] REV_STEP rewind found {rewind_info['mismatches']} mismatches!"
        )
        print(_c(msg, "1;32" if ok else "1;31", color))
        if not ok:
            return 2
    return 0


def cmd_exec(args: argparse.Namespace) -> int:
    color = _use_color(args.no_color)
    core = QuireCoProcessor()

    if args.init:
        for item in args.init.split(","):
            item = item.strip()
            if not item:
                continue
            if "=" not in item:
                print(f"Invalid --init entry (expected Rk=val): {item}", file=sys.stderr)
                return 1
            r_str, v_str = item.split("=", 1)
            r_str = r_str.strip().upper()
            if not r_str.startswith("R") or not r_str[1:].isdigit():
                print(f"Invalid register in --init: {r_str}", file=sys.stderr)
                return 1
            core.set_reg(int(r_str[1:]), v_str.strip())

    snapshots = [core.snapshot()] if args.rewind else []
    try:
        from runtime.quire_r1_engine import assemble

        insts = assemble(args.instruction.replace("&&", "\n"))
    except Exception as exc:
        print(f"Assembly error: {exc}", file=sys.stderr)
        return 1

    core.program = insts
    for _ in insts:
        if core.halted:
            break
        core.step(rev_mode=False)
        if args.rewind:
            snapshots.append(core.snapshot())

    fwd_dict = _core_to_dict(core)
    fwd_regs_text = core.format_registers(non_zero_only=not args.all_regs)
    fwd_quire_text = core.format_quire()
    fwd_status = _status_line(core)
    rewind_info = _verify_rewind(core, snapshots, len(snapshots) - 1) if args.rewind else None

    if args.json:
        out: Dict[str, Any] = {"executed": [i.disasm for i in insts], "state": fwd_dict}
        if rewind_info is not None:
            out["rewind_verification"] = rewind_info
        print(json.dumps(out, indent=2))
        return 0 if (rewind_info is None or rewind_info["mismatches"] == 0) else 2

    print(_c("=== QUIRE-R1 Exec ===", "1;36", color))
    print(fwd_status)
    print()
    print(fwd_regs_text)
    print()
    print(fwd_quire_text)
    if rewind_info is not None:
        ok = rewind_info["mismatches"] == 0
        print()
        print(_c(f"REV_STEP rewind: {rewind_info['rewound_cycles']} cycles, {rewind_info['mismatches']} mismatches", "1;32" if ok else "1;31", color))
        if not ok:
            return 2
    return 0


def cmd_benchmark(args: argparse.Namespace) -> int:
    color = _use_color(args.no_color)

    # Benchmark 1: 1e20 + 1 + 1e-20 - 1e20 - 1 (exact = 1e-20)
    f32_b1 = _f32_sum([1e20, 1.0, 1e-20, -1e20, -1.0])
    f64_b1 = (((1e20 + 1.0) + 1e-20) - 1e20) - 1.0
    c1 = QuireCoProcessor(
        "\n".join(
            [
                "LOAD_P R10, 1.0",
                "LOAD_P R1, 1e20",
                "LOAD_P R2, 1.0",
                "LOAD_P R3, 1e-20",
                "LOAD_P R4, -1e20",
                "LOAD_P R5, -1.0",
                "ADD_P R6, R1, R2",
                "ADD_P R6, R6, R4",
                "CLR_QUIRE",
                "FMA_QUIRE R1, R10",
                "FMA_QUIRE R2, R10",
                "FMA_QUIRE R3, R10",
                "FMA_QUIRE R4, R10",
                "FMA_QUIRE R5, R10",
                "EXTRACT_QUIRE R8",
                "HALT",
            ]
        )
    )
    c1.run()
    q_b1_hex = f"0x{c1.regs[8]:08X}"
    q_b1_val = c1.get_reg_float(8)

    # Benchmark 2: Kulisch / Float64 failure [1e16 + 1.0 - 1e16] (exact = 1.0)
    f32_b2 = _f32_sum([1e16, 1.0, -1e16])
    f64_b2 = (1e16 + 1.0) - 1e16
    c2 = QuireCoProcessor(
        "\n".join(
            [
                "LOAD_P R10, 1.0",
                "LOAD_P R1, 1e16",
                "LOAD_P R2, -1e16",
                "CLR_QUIRE",
                "FMA_QUIRE R1, R10",
                "FMA_QUIRE R10, R10",
                "FMA_QUIRE R2, R10",
                "EXTRACT_QUIRE R3",
                "HALT",
            ]
        )
    )
    c2.run()
    q_b2_hex = f"0x{c2.regs[3]:08X}"
    q_b2_val = c2.get_reg_float(3)

    # Benchmark 3: Full 240-bit dynamic range (2^120 + 2^-120 - 2^120 = 2^-120)
    max_f = 2.0 ** 120
    min_f = 2.0 ** -120
    f32_b3 = _f32_sum([max_f, min_f, -max_f])
    f64_b3 = (max_f + min_f) - max_f
    q3 = QUIRE_ZERO
    q3 = quire_fma(q3, POSIT_MAXPOS, POSIT_ONE)
    q3 = quire_fma(q3, POSIT_MINPOS, POSIT_ONE)
    q3 = quire_fma(q3, (-POSIT_MAXPOS) & 0xFFFFFFFF, POSIT_ONE)
    ext_b3 = extract_quire(q3)
    q_b3_hex = f"0x{ext_b3:08X}"
    q_b3_val = posit_to_float(ext_b3)

    # Benchmark 4: RK4 + Reversible Clock Verification (64-cycle loop + rewind)
    c4 = QuireCoProcessor(
        "\n".join(
            [
                "LOAD_P R0, 1.0",
                "LOAD_P R11, 0.25",
                "LOAD_P R12, 0.125",
                "NEG_P R1, R0",
                "MUL_P R13, R12, R1",
                "ADD_P R13, R0, R13",
                "NEG_P R2, R13",
                "MUL_P R13, R12, R2",
                "ADD_P R13, R0, R13",
                "NEG_P R3, R13",
                "MUL_P R13, R11, R3",
                "ADD_P R13, R0, R13",
                "NEG_P R4, R13",
                "RK4_STEP R0, R1, R11",
                "HALT",
            ]
        )
    )
    t0 = time.perf_counter()
    snaps = [c4.snapshot()]
    while not c4.halted:
        c4.step(False)
        snaps.append(c4.snapshot())
    rk4_val = c4.get_reg_float(0)
    rk4_hex = f"0x{c4.regs[0]:08X}"
    rew = _verify_rewind(c4, snaps, len(snaps) - 1)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    results = {
        "extreme_cancellation_1e20": {
            "expected": 1e-20,
            "float32": f32_b1,
            "float64": f64_b1,
            "quire_r1_hex": q_b1_hex,
            "quire_r1": q_b1_val,
        },
        "kulisch_1e16_plus_1": {
            "expected": 1.0,
            "float32": f32_b2,
            "float64": f64_b2,
            "quire_r1_hex": q_b2_hex,
            "quire_r1": q_b2_val,
        },
        "dynamic_range_240bit": {
            "expected": min_f,
            "float32": f32_b3,
            "float64": f64_b3,
            "quire_r1_hex": q_b3_hex,
            "quire_r1": q_b3_val,
        },
        "rk4_and_rev_step": {
            "analytical_exp_neg_025": math.exp(-0.25),
            "rk4_posit_hex": rk4_hex,
            "rk4_posit": rk4_val,
            "rewound_cycles": rew["rewound_cycles"],
            "mismatches": rew["mismatches"],
            "elapsed_ms": round(elapsed_ms, 3),
        },
    }

    if args.json:
        print(json.dumps(results, indent=2))
        return 0 if rew["mismatches"] == 0 else 2

    print(_c("=== QUIRE-R1 Core Benchmark: IEEE 754 vs Posit(32,2) + 512-bit Quire ===", "1;36", color))
    print(f"{'Workload':<34s} {'Exact':<13s} {'Float32':<13s} {'Float64':<13s} {'QUIRE-R1':<18s}")
    print("-" * 92)
    print(f"{'1e20 + 1 + 1e-20 - 1e20 - 1':<34s} {'1.000e-20':<13s} {f32_b1:<13.4g} {f64_b1:<13.4g} {q_b1_val:.6e} ({q_b1_hex})")
    print(f"{'1e16 + 1.0 - 1e16':<34s} {'1.0':<13s} {f32_b2:<13.4g} {f64_b2:<13.4g} {q_b2_val:<.6g} ({q_b2_hex})")
    print(f"{'2^120 + 2^-120 - 2^120':<34s} {min_f:<13.4e} {f32_b3:<13.4g} {f64_b3:<13.4g} {q_b3_val:.6e} ({q_b3_hex})")
    print()
    print(
        f"RK4 Step (y'=-y, y0=1, h=0.25): {rk4_val:.10f} ({rk4_hex}) | "
        f"Exact exp(-0.25) = {math.exp(-0.25):.10f}"
    )
    ok = rew["mismatches"] == 0
    print(
        _c(
            f"REV_STEP Verification: {rew['rewound_cycles']} forward+reverse cycles, "
            f"{rew['mismatches']} mismatches ({elapsed_ms:.2f} ms)",
            "1;32" if ok else "1;31",
            color,
        )
    )
    return 0 if ok else 2


def cmd_repl(args: argparse.Namespace) -> int:
    try:
        import readline  # noqa: F401
    except ImportError:
        pass

    color = _use_color(args.no_color)
    core = QuireCoProcessor()

    print(_c("QUIRE-R1 Interactive Co-Processor Shell (Posit(32,2) + 512-bit Quire + REV_STEP)", "1;36", color))
    print("Type any QUIRE-R1 assembly instruction (e.g. 'LOAD_P R1, 1e20', 'FMA_QUIRE R1, R2')")
    print("Commands: regs [all] | quire | rev [N] | hist | status | load <file> | step | run | reset | help | quit")

    while True:
        try:
            prompt = f"quire-r1[PC=0x{core.pc:04X} cyc={core.cycle_count}]> "
            line = input(prompt)
        except EOFError:
            print()
            break
        except KeyboardInterrupt:
            print()
            continue

        raw = line.strip()
        if not raw:
            continue
        low = raw.lower()
        parts = raw.split()
        cmd = parts[0].lower()

        if cmd in ("quit", "exit", "q!"):
            break
        if cmd in ("help", "?"):
            print(
                "Shell Commands:\n"
                "  regs [all]     Show non-zero (or all 16) Posit(32,2) registers\n"
                "  quire | q      Show 512-bit Quire words & extracted Posit preview\n"
                "  rev [N]        Reverse clock by N cycles via REV_STEP (default 1)\n"
                "  hist           Show XOR-delta reversible history stack\n"
                "  status         Show cycle, PC, flags, and stack depth\n"
                "  load <file>    Load a .qasm file into instruction memory\n"
                "  step [N]       Step loaded program forward N cycles\n"
                "  run            Run loaded program until HALT or end of memory\n"
                "  reset          Reset all registers, Quire, PC, and history\n"
                "  quit           Exit shell\n"
                "Assembly Instructions:\n"
                "  LOAD_P Rd, val | LUI_P | ORI_P | ADD_P | SUB_P | MUL_P | NEG_P\n"
                "  FMA_QUIRE Rs1, Rs2 | CLR_QUIRE | EXTRACT_QUIRE Rd | RK4_STEP | EXT_OP | REV_STEP | HALT"
            )
            continue
        if cmd in ("regs", "r"):
            show_all = len(parts) > 1 and parts[1].lower() == "all"
            print(core.format_registers(non_zero_only=not show_all))
            continue
        if cmd in ("quire", "q"):
            print(core.format_quire())
            continue
        if cmd == "hist":
            print(core.format_history())
            continue
        if cmd == "status":
            print(_status_line(core))
            continue
        if cmd == "reset":
            core.reset()
            print("Co-processor reset to cycle 0.")
            continue
        if cmd == "rev":
            n = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
            done = core.rev_step(n)
            print(f"Reversed {done} cycle(s). {_status_line(core)}")
            continue
        if cmd == "load":
            if len(parts) < 2:
                print("Usage: load <file.qasm>")
                continue
            try:
                insts = core.load_file(" ".join(parts[1:]))
                print(f"Loaded {len(insts)} instructions.")
            except Exception as exc:
                print(f"Load error: {exc}")
            continue
        if cmd == "step":
            n = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
            for _ in range(n):
                if not core.step(rev_mode=False):
                    print("Stopped (halted or end of instruction memory).")
                    break
            print(_status_line(core))
            continue
        if cmd == "run":
            n = core.run(trace=True)
            print(f"Executed {n} cycle(s). {_status_line(core)}")
            continue

        # Otherwise treat input as QUIRE-R1 assembly instruction(s)
        try:
            insts = core.exec_instruction(raw)
            if core.last_changed_reg >= 0:
                val = core.regs[core.last_changed_reg]
                print(f"R{core.last_changed_reg} = 0x{val:08X} ({format_posit(val)}) | {_status_line(core)}")
            else:
                print(f"Executed {len(insts)} instruction(s). {_status_line(core)}")
        except Exception as exc:
            print(f"Error: {exc}")

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="quire-r1",
        description="QUIRE-R1 Core: Posit(32,2) + 512-bit Quire + Reversible Co-Processor CLI",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {CLI_VERSION}")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="Assemble and run a .qasm program")
    p_run.add_argument("file", help="Path to .qasm assembly file")
    p_run.add_argument("--trace", action="store_true", help="Print per-cycle execution trace")
    p_run.add_argument("--rewind", action="store_true", help="Rewind via REV_STEP and verify bit-exact restoration")
    p_run.add_argument("--all-regs", action="store_true", help="Display all 16 registers including zero registers")
    p_run.add_argument("--max-cycles", type=int, default=10000, help="Maximum forward cycles (default: 10000)")
    p_run.add_argument("--json", action="store_true", help="Output JSON telemetry")
    p_run.add_argument("--no-color", action="store_true", help="Disable ANSI color output")
    p_run.set_defaults(func=cmd_run)

    p_exec = sub.add_parser("exec", help="Execute inline assembly instruction(s)")
    p_exec.add_argument("instruction", help='Instruction(s), e.g. "LOAD_P R1, 4.0 && LOAD_P R2, 3.0 && EXT_OP R9, R1, R2, EXT_KINETIC_E"')
    p_exec.add_argument("--init", default="", help='Initial register values, e.g. "R1=4.0,R2=3.0"')
    p_exec.add_argument("--rewind", action="store_true", help="Verify REV_STEP rewind after execution")
    p_exec.add_argument("--all-regs", action="store_true", help="Display all 16 registers")
    p_exec.add_argument("--json", action="store_true", help="Output JSON telemetry")
    p_exec.add_argument("--no-color", action="store_true", help="Disable ANSI color output")
    p_exec.set_defaults(func=cmd_exec)

    p_bench = sub.add_parser("benchmark", help="Compare Float32 / Float64 vs QUIRE-R1 512-bit Quire")
    p_bench.add_argument("--json", action="store_true", help="Output JSON benchmark report")
    p_bench.add_argument("--no-color", action="store_true", help="Disable ANSI color output")
    p_bench.set_defaults(func=cmd_benchmark)

    p_repl = sub.add_parser("repl", help="Start interactive QUIRE-R1 hardware shell")
    p_repl.add_argument("--no-color", action="store_true", help="Disable ANSI color output")
    p_repl.set_defaults(func=cmd_repl)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
