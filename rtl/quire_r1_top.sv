// =============================================================================
// QUIRE-R1 Core - Top-Level Co-Processor Assembly
// Integrates 16x32-bit Posit(32,2) Register File, 512-bit Quire Accumulator,
// Bijective Reversible ALU, and Plug-and-Play ISA Extension Slot.
// =============================================================================

module quire_r1_top
    import posit32_pkg::*;
(
    input  logic                   clk,
    input  logic                   rst_n,
    input  logic                   step_en,             // Clock enable for 1 execution step
    input  logic                   rev_mode,            // 1 = execute clock backwards (REV_STEP)
    input  instr32_t               instr,               // 32-bit instruction at current PC
    input  reg_idx_t               dbg_reg_idx,         // Debug register select (0..15)
    output logic [15:0]            pc,                  // Program counter
    output logic [31:0]            cycle_count,         // Forward/reverse cycle counter
    output logic                   halted,              // Set by OP_HALT (cleared on REV_STEP)
    output logic                   nar_flag,            // NaR sticky status flag
    output logic                   zero_flag,           // Zero status flag
    output logic                   quire_dirty,         // 1 when 512-bit Quire != 0
    output logic                   ext_illegal,         // 1 if OP_EXT_OP subop unknown
    output logic                   can_reverse,         // 1 if REV_STEP history available
    output logic [HIST_ADDR_W:0]   hist_count,          // Reversible history depth (0..64)
    output posit32_t               last_delta_xor,      // Last recorded or popped XOR delta
    output posit32_t               dbg_reg_data,        // Read data from regfile[dbg_reg_idx]
    output quire512_t              quire_out,           // Full 512-bit Quire register
    output posit32_t               quire_posit_preview  // Combinational EXTRACT_QUIRE preview
);

    // -------------------------------------------------------------------------
    // 16 x 32-bit Posit(32,2) General-Purpose Register File
    // -------------------------------------------------------------------------
    posit32_t regfile [0:NUM_REGS-1];

    // -------------------------------------------------------------------------
    // Instruction Decode
    // -------------------------------------------------------------------------
    opcode_t     opcode;
    reg_idx_t    rd, rs1, rs2;
    logic [5:0]  ext_subop;
    logic [15:0] imm16;

    assign opcode    = opcode_t'(instr[31:26]);
    assign rd        = instr[25:22];
    assign rs1       = instr[21:18];
    assign rs2       = instr[17:14];
    assign ext_subop = instr[5:0];
    assign imm16     = instr[15:0];

    // -------------------------------------------------------------------------
    // Register File Read Ports (combinational)
    // -------------------------------------------------------------------------
    posit32_t op_a, op_b, rd_old;
    posit32_t rk4_k1, rk4_k2, rk4_k3, rk4_k4;

    wire [3:0] rs1_p1 = rs1 + 4'd1;
    wire [3:0] rs1_p2 = rs1 + 4'd2;
    wire [3:0] rs1_p3 = rs1 + 4'd3;

    assign op_a         = regfile[rs1];
    assign op_b         = regfile[rs2];
    assign rd_old       = regfile[rd];
    assign rk4_k1       = regfile[rs1];
    assign rk4_k2       = regfile[rs1_p1];
    assign rk4_k3       = regfile[rs1_p2];
    assign rk4_k4       = regfile[rs1_p3];
    assign dbg_reg_data = regfile[dbg_reg_idx];

    // -------------------------------------------------------------------------
    // Execution Direction & Gating Control
    // Note: Reverse mode ignores `halted` so REV_STEP cleanly un-halts the core.
    // -------------------------------------------------------------------------
    wire do_rev     = rev_mode || (opcode == OP_REV_STEP);
    wire fwd_active = step_en && !do_rev && !halted;
    wire rev_active = step_en &&  do_rev && can_reverse;

    // -------------------------------------------------------------------------
    // Plug-and-Play ISA Extension Slot
    // -------------------------------------------------------------------------
    posit32_t  ext_result;
    logic      ext_reg_we;
    logic      ext_quire_we;
    quire512_t ext_quire_next;

    isa_extension_slot u_ext (
        .clk            (clk),
        .rst_n          (rst_n),
        .ext_en         (opcode == OP_EXT_OP),
        .ext_subop      (ext_subop),
        .op_a           (op_a),
        .op_b           (op_b),
        .quire_in       (quire_out),
        .ext_result     (ext_result),
        .ext_reg_we     (ext_reg_we),
        .ext_quire_we   (ext_quire_we),
        .ext_quire_next (ext_quire_next),
        .ext_illegal    (ext_illegal)
    );

    // -------------------------------------------------------------------------
    // Quire Operation Decode
    // -------------------------------------------------------------------------
    quire_op_t q_op;

    always_comb begin
        q_op = QOP_NOP;
        case (opcode)
            OP_FMA_QUIRE: q_op = QOP_FMA;
            OP_CLR_QUIRE: q_op = QOP_CLR;
            OP_EXT_OP:    q_op = ext_quire_we ? QOP_EXT : QOP_NOP;
            default:      q_op = QOP_NOP;
        endcase
    end

    wire quire_mod_fwd = (q_op != QOP_NOP);

    // -------------------------------------------------------------------------
    // 512-bit Exact Quire Accumulator
    // -------------------------------------------------------------------------
    logic      rev_quire_pop;
    logic      quire_nar;

    quire_accumulator u_quire (
        .clk             (clk),
        .rst_n           (rst_n),
        .step_en         (fwd_active),
        .rev_en          (rev_active),
        .rev_quire_pop   (rev_quire_pop),
        .q_op            (q_op),
        .op_a            (op_a),
        .op_b            (op_b),
        .ext_quire_next  (ext_quire_next),
        .quire_val       (quire_out),
        .extracted_posit (quire_posit_preview),
        .quire_dirty     (quire_dirty),
        .quire_nar       (quire_nar)
    );

    // -------------------------------------------------------------------------
    // Bijective Reversible Posit(32,2) ALU
    // -------------------------------------------------------------------------
    logic        fwd_reg_we;
    posit32_t    fwd_result;
    logic        rev_reg_we;
    reg_idx_t    rev_rd_idx;
    posit32_t    rev_rd_restored;
    logic [15:0] rev_pc_restored;
    logic [3:0]  rev_flags_restored;

    logic [3:0] flags_curr;
    posit32_t   rev_rd_curr;
    assign flags_curr  = {halted, nar_flag, zero_flag, quire_dirty};
    assign rev_rd_curr = regfile[rev_rd_idx];

    reversible_alu u_ralu (
        .clk                (clk),
        .rst_n              (rst_n),
        .step_en            (fwd_active),
        .rev_en             (rev_active),
        .opcode             (opcode),
        .rd                 (rd),
        .imm16              (imm16),
        .op_a               (op_a),
        .op_b               (op_b),
        .rd_old             (rd_old),
        .rk4_k1             (rk4_k1),
        .rk4_k2             (rk4_k2),
        .rk4_k3             (rk4_k3),
        .rk4_k4             (rk4_k4),
        .quire_extracted    (quire_posit_preview),
        .quire_mod_fwd      (quire_mod_fwd),
        .ext_result         (ext_result),
        .ext_reg_we         (ext_reg_we),
        .pc_curr            (pc),
        .flags_curr         (flags_curr),
        .rev_rd_curr        (rev_rd_curr),
        .fwd_reg_we         (fwd_reg_we),
        .fwd_result         (fwd_result),
        .can_reverse        (can_reverse),
        .hist_count         (hist_count),
        .last_delta_xor     (last_delta_xor),
        .rev_reg_we         (rev_reg_we),
        .rev_rd_idx         (rev_rd_idx),
        .rev_rd_restored    (rev_rd_restored),
        .rev_quire_pop      (rev_quire_pop),
        .rev_pc_restored    (rev_pc_restored),
        .rev_flags_restored (rev_flags_restored)
    );

    // -------------------------------------------------------------------------
    // Architectural State Registers (Register File, PC, Cycle Counter, Flags)
    // -------------------------------------------------------------------------
    integer r_i;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            pc          <= 16'd0;
            cycle_count <= 32'd0;
            halted      <= 1'b0;
            nar_flag    <= 1'b0;
            zero_flag   <= 1'b0;
            for (r_i = 0; r_i < NUM_REGS; r_i = r_i + 1) begin
                regfile[r_i] <= POSIT_ZERO;
            end
        end else if (rev_active) begin
            if (rev_reg_we) begin
                regfile[rev_rd_idx] <= rev_rd_restored;
            end
            pc          <= rev_pc_restored;
            cycle_count <= cycle_count - 32'd1;
            halted      <= rev_flags_restored[3];
            nar_flag    <= rev_flags_restored[2];
            zero_flag   <= rev_flags_restored[1];
        end else if (fwd_active) begin
            cycle_count <= cycle_count + 32'd1;

            if (fwd_reg_we) begin
                regfile[rd] <= fwd_result;
                nar_flag    <= (fwd_result == POSIT_NAR);
                zero_flag   <= (fwd_result == POSIT_ZERO);
            end else if (opcode == OP_FMA_QUIRE) begin
                nar_flag    <= quire_nar || (op_a == POSIT_NAR) || (op_b == POSIT_NAR);
            end else if (opcode == OP_CLR_QUIRE) begin
                nar_flag    <= 1'b0;
            end

            if (opcode == OP_HALT) begin
                halted <= 1'b1;
                pc     <= pc;
            end else begin
                pc     <= pc + 16'd1;
            end
        end
    end

endmodule
