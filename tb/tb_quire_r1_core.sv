// =============================================================================
// QUIRE-R1 Core - Lightweight Self-Checking SystemVerilog Testbench
//
// Demonstrates:
//   1. Exact 512-bit Quire accumulation vs Posit(32,2)/Float32 cancellation:
//        1e20 + 1.0 + 1e-20 - 1e20 - 1.0 => exact 1e-20 (32'h0000_2BCE)
//   2. Scientific RK4_STEP integration for y' = -y, y0 = 1.0, h = 0.25
//   3. Plug-and-play ISA Extension Slot (Physics, Finance, Cryptography)
//   4. Full bit-exact clock reversal (REV_STEP) restoring all 16 registers,
//      512-bit Quire, PC, cycle counter, and flags back to cycle 0.
// =============================================================================

`timescale 1ns/1ps

module tb_quire_r1_core;
    import posit32_pkg::*;

    localparam int PROG_LEN = 46;

    logic                 clk;
    logic                 rst_n;
    logic                 step_en;
    logic                 rev_mode;
    instr32_t             instr;
    reg_idx_t             dbg_reg_idx;
    logic [15:0]          pc;
    logic [31:0]          cycle_count;
    logic                 halted;
    logic                 nar_flag;
    logic                 zero_flag;
    logic                 quire_dirty;
    logic                 ext_illegal;
    logic                 can_reverse;
    logic [HIST_ADDR_W:0] hist_count;
    posit32_t             last_delta_xor;
    posit32_t             dbg_reg_data;
    quire512_t            quire_out;
    posit32_t             quire_posit_preview;

    // Instruction ROM
    instr32_t rom [0:63];
    assign instr = rom[pc[5:0]];

    // DUT Instantiation
    quire_r1_top dut (
        .clk                 (clk),
        .rst_n               (rst_n),
        .step_en             (step_en),
        .rev_mode            (rev_mode),
        .instr               (instr),
        .dbg_reg_idx         (dbg_reg_idx),
        .pc                  (pc),
        .cycle_count         (cycle_count),
        .halted              (halted),
        .nar_flag            (nar_flag),
        .zero_flag           (zero_flag),
        .quire_dirty         (quire_dirty),
        .ext_illegal         (ext_illegal),
        .can_reverse         (can_reverse),
        .hist_count          (hist_count),
        .last_delta_xor      (last_delta_xor),
        .dbg_reg_data        (dbg_reg_data),
        .quire_out           (quire_out),
        .quire_posit_preview (quire_posit_preview)
    );

    // 100 MHz virtual clock
    initial clk = 1'b0;
    always #5 clk = ~clk;

    // Cycle-by-cycle state snapshots for bit-exact REV_STEP verification
    logic [15:0]  snap_pc     [0:63];
    logic [31:0]  snap_cycle  [0:63];
    logic         snap_halted [0:63];
    logic         snap_nar    [0:63];
    logic         snap_zero   [0:63];
    quire512_t    snap_quire  [0:63];
    logic [511:0] snap_regs   [0:63]; // Packed {R15..R0}

    integer errors;
    integer cyc;
    integer idx;

    task automatic snapshot_state(input integer slot);
        begin
            snap_pc[slot]     = pc;
            snap_cycle[slot]  = cycle_count;
            snap_halted[slot] = halted;
            snap_nar[slot]    = nar_flag;
            snap_zero[slot]   = zero_flag;
            snap_quire[slot]  = quire_out;
            snap_regs[slot]   = {
                dut.regfile[15], dut.regfile[14], dut.regfile[13], dut.regfile[12],
                dut.regfile[11], dut.regfile[10], dut.regfile[9],  dut.regfile[8],
                dut.regfile[7],  dut.regfile[6],  dut.regfile[5],  dut.regfile[4],
                dut.regfile[3],  dut.regfile[2],  dut.regfile[1],  dut.regfile[0]
            };
        end
    endtask

    task automatic check_reg(
        input reg_idx_t ridx,
        input posit32_t expected,
        input string    label
    );
        begin
            dbg_reg_idx = ridx;
            #1;
            if (dbg_reg_data !== expected) begin
                $display("[FAIL] %s : R%0d = 0x%08X (expected 0x%08X)",
                         label, ridx, dbg_reg_data, expected);
                errors = errors + 1;
            end else begin
                $display("[PASS] %s : R%0d = 0x%08X", label, ridx, dbg_reg_data);
            end
        end
    endtask

    initial begin
        errors      = 0;
        rst_n       = 1'b0;
        step_en     = 1'b0;
        rev_mode    = 1'b0;
        dbg_reg_idx = 4'd0;

        for (idx = 0; idx < 64; idx = idx + 1) begin
            rom[idx] = {OP_NOP, 26'd0};
        end

        // ---------------------------------------------------------------------
        // Program 1: Extreme Cancellation (1e20 + 1.0 + 1e-20 - 1e20 - 1.0)
        // ---------------------------------------------------------------------
        rom[0]  = enc_itype(OP_LUI_P, 4'd10, 16'h4000); // R10 = 1.0
        rom[1]  = enc_itype(OP_LUI_P, 4'd1,  16'h7FFF);
        rom[2]  = enc_itype(OP_ORI_P, 4'd1,  16'hD2D8); // R1  = +1e20
        rom[3]  = enc_itype(OP_LUI_P, 4'd2,  16'h4000); // R2  = 1.0
        rom[4]  = enc_itype(OP_LUI_P, 4'd3,  16'h0000);
        rom[5]  = enc_itype(OP_ORI_P, 4'd3,  16'h2BCE); // R3  = 1e-20
        rom[6]  = enc_itype(OP_LUI_P, 4'd4,  16'h8000);
        rom[7]  = enc_itype(OP_ORI_P, 4'd4,  16'h2D28); // R4  = -1e20
        rom[8]  = enc_itype(OP_LUI_P, 4'd5,  16'hC000); // R5  = -1.0

        // Rounded 32-bit accumulation loses 1.0 immediately: (1e20 + 1.0) - 1e20 == 0
        rom[9]  = enc_rtype(OP_ADD_P, 4'd6, 4'd1, 4'd2, 14'd0);
        rom[10] = enc_rtype(OP_ADD_P, 4'd6, 4'd6, 4'd4, 14'd0);

        // Exact 512-bit Quire accumulation across 40 orders of magnitude:
        rom[11] = enc_rtype(OP_CLR_QUIRE,     4'd0, 4'd0,  4'd0,  14'd0);
        rom[12] = enc_rtype(OP_FMA_QUIRE,     4'd0, 4'd1,  4'd10, 14'd0); // +1e20 * 1
        rom[13] = enc_rtype(OP_FMA_QUIRE,     4'd0, 4'd2,  4'd10, 14'd0); // +1.0  * 1
        rom[14] = enc_rtype(OP_FMA_QUIRE,     4'd0, 4'd3,  4'd10, 14'd0); // +1e-20* 1
        rom[15] = enc_rtype(OP_FMA_QUIRE,     4'd0, 4'd4,  4'd10, 14'd0); // -1e20 * 1
        rom[16] = enc_rtype(OP_EXTRACT_QUIRE, 4'd7, 4'd0,  4'd0,  14'd0); // R7 = 1.0
        rom[17] = enc_rtype(OP_FMA_QUIRE,     4'd0, 4'd5,  4'd10, 14'd0); // -1.0  * 1
        rom[18] = enc_rtype(OP_EXTRACT_QUIRE, 4'd8, 4'd0,  4'd0,  14'd0); // R8 = 1e-20

        // ---------------------------------------------------------------------
        // Program 2: Scientific RK4_STEP for y' = -y, y0 = 1.0, h = 0.25
        // ---------------------------------------------------------------------
        rom[19] = enc_itype(OP_LUI_P, 4'd0,  16'h4000); // R0  = y0 = 1.0
        rom[20] = enc_itype(OP_LUI_P, 4'd11, 16'h3000); // R11 = h  = 0.25
        rom[21] = enc_itype(OP_LUI_P, 4'd12, 16'h2800); // R12 = h/2= 0.125
        rom[22] = enc_rtype(OP_NEG_P, 4'd1,  4'd0,  4'd0,  14'd0); // R1  = k1 = -1.0
        rom[23] = enc_rtype(OP_MUL_P, 4'd13, 4'd12, 4'd1,  14'd0);
        rom[24] = enc_rtype(OP_ADD_P, 4'd13, 4'd0,  4'd13, 14'd0);
        rom[25] = enc_rtype(OP_NEG_P, 4'd2,  4'd13, 4'd0,  14'd0); // R2  = k2 = -0.875
        rom[26] = enc_rtype(OP_MUL_P, 4'd13, 4'd12, 4'd2,  14'd0);
        rom[27] = enc_rtype(OP_ADD_P, 4'd13, 4'd0,  4'd13, 14'd0);
        rom[28] = enc_rtype(OP_NEG_P, 4'd3,  4'd13, 4'd0,  14'd0); // R3  = k3 = -0.890625
        rom[29] = enc_rtype(OP_MUL_P, 4'd13, 4'd11, 4'd3,  14'd0);
        rom[30] = enc_rtype(OP_ADD_P, 4'd13, 4'd0,  4'd13, 14'd0);
        rom[31] = enc_rtype(OP_NEG_P, 4'd4,  4'd13, 4'd0,  14'd0); // R4  = k4 = -0.77734375
        rom[32] = enc_rtype(OP_RK4_STEP, 4'd0, 4'd1, 4'd11, 14'd0); // R0 <= 0x3C76_0000

        // ---------------------------------------------------------------------
        // Program 3: Modular ISA Extension Slot Verification
        // ---------------------------------------------------------------------
        rom[33] = enc_itype(OP_LUI_P, 4'd1, 16'h5000); // m = 4.0
        rom[34] = enc_itype(OP_LUI_P, 4'd2, 16'h4C00); // v = 3.0
        rom[35] = enc_ext(4'd9, 4'd1, 4'd2, EXT_KINETIC_E);     // R9  = 18.0 (0x6080_0000)

        rom[36] = enc_itype(OP_LUI_P, 4'd1, 16'h73E8); // P = 1000.0
        rom[37] = enc_itype(OP_LUI_P, 4'd2, 16'h1E66);
        rom[38] = enc_itype(OP_ORI_P, 4'd2, 16'h6666); // r = 0.05
        rom[39] = enc_ext(4'd10, 4'd1, 4'd2, EXT_COMPOUND_STEP);// R10 = 1050.0 (0x740D_0000)

        rom[40] = enc_itype(OP_LUI_P, 4'd1, 16'h1234);
        rom[41] = enc_itype(OP_ORI_P, 4'd1, 16'h5678);
        rom[42] = enc_itype(OP_LUI_P, 4'd2, 16'hA5A5);
        rom[43] = enc_itype(OP_ORI_P, 4'd2, 16'h5A5A);
        rom[44] = enc_ext(4'd14, 4'd1, 4'd2, EXT_CRYPTO_MIX);   // R14 = 0xC886_115B

        rom[45] = enc_rtype(OP_HALT, 4'd0, 4'd0, 4'd0, 14'd0);

        // Reset release
        repeat (2) @(posedge clk);
        @(negedge clk);
        rst_n = 1'b1;
        #1;

        $display("=== QUIRE-R1 Core Verification Start ===");
        snapshot_state(0);

        // Forward execution of all PROG_LEN cycles
        for (cyc = 0; cyc < PROG_LEN; cyc = cyc + 1) begin
            @(negedge clk);
            step_en  = 1'b1;
            rev_mode = 1'b0;
            @(posedge clk);
            #1;
            snapshot_state(cyc + 1);
        end

        @(negedge clk);
        step_en = 1'b0;
        #1;

        // Verify Scientific & ISA Results
        check_reg(4'd6,  32'h0000_0000, "Naive Posit/Float32 Sum Cancellation");
        check_reg(4'd7,  32'h4000_0000, "Quire Exact After 1e20+1+1e-20-1e20");
        check_reg(4'd8,  32'h0000_2BCE, "Quire Exact Residual 1e-20 Preserved");
        check_reg(4'd0,  32'h3C76_0000, "RK4_STEP (y'=-y, y0=1, h=0.25)");
        check_reg(4'd9,  32'h6080_0000, "EXT_KINETIC_E (0.5 * 4 * 3^2 = 18)");
        check_reg(4'd10, 32'h740D_0000, "EXT_COMPOUND_STEP (1000 * 1.05 = 1050)");
        check_reg(4'd14, 32'hC886_115B, "EXT_CRYPTO_MIX (ROTL32(a^b, 7))");

        if (halted !== 1'b1) begin
            $display("[FAIL] Core failed to halt on OP_HALT");
            errors = errors + 1;
        end else begin
            $display("[PASS] Core halted cleanly at cycle %0d, hist_count=%0d", cycle_count, hist_count);
        end

        // Full Reverse Clock Rewind via REV_STEP back to Cycle 0
        $display("=== Starting Bit-Exact REV_STEP Rewind (%0d cycles) ===", PROG_LEN);
        for (cyc = PROG_LEN - 1; cyc >= 0; cyc = cyc - 1) begin
            @(negedge clk);
            step_en  = 1'b1;
            rev_mode = 1'b1;
            @(posedge clk);
            #1;

            if (pc !== snap_pc[cyc] ||
                cycle_count !== snap_cycle[cyc] ||
                halted !== snap_halted[cyc] ||
                nar_flag !== snap_nar[cyc] ||
                zero_flag !== snap_zero[cyc] ||
                quire_out !== snap_quire[cyc] ||
                {dut.regfile[15], dut.regfile[14], dut.regfile[13], dut.regfile[12],
                 dut.regfile[11], dut.regfile[10], dut.regfile[9],  dut.regfile[8],
                 dut.regfile[7],  dut.regfile[6],  dut.regfile[5],  dut.regfile[4],
                 dut.regfile[3],  dut.regfile[2],  dut.regfile[1],  dut.regfile[0]} !== snap_regs[cyc]) begin
                $display("[FAIL] REV_STEP mismatch restoring cycle %0d (pc=%0d vs %0d, cyc=%0d vs %0d)",
                         cyc, pc, snap_pc[cyc], cycle_count, snap_cycle[cyc]);
                errors = errors + 1;
            end
        end

        @(negedge clk);
        step_en  = 1'b0;
        rev_mode = 1'b0;
        #1;

        if (hist_count !== 7'd0 || can_reverse !== 1'b0) begin
            $display("[FAIL] History stack not empty after full rewind (hist_count=%0d)", hist_count);
            errors = errors + 1;
        end else begin
            $display("[PASS] Full REV_STEP rewind verified bit-for-bit across all %0d cycles!", PROG_LEN);
        end

        if (errors == 0) begin
            $display("ALL QUIRE-R1 CORE TESTS PASSED (0 errors).");
        end else begin
            $display("QUIRE-R1 CORE TESTS FAILED (%0d errors).", errors);
            $fatal(1);
        end

        $finish;
    end

endmodule
