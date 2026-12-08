// =============================================================================
// QUIRE-R1 Core - Bijective Reversible Posit(32,2) ALU
// Executes forward Posit(32,2) & RK4 operations while recording minimal XOR
// deltas in a 64-entry history buffer so REV_STEP restores prior state exact.
// =============================================================================

module reversible_alu
    import posit32_pkg::*;
(
    input  logic                   clk,
    input  logic                   rst_n,
    input  logic                   step_en,          // Active forward step (!halted)
    input  logic                   rev_en,           // Active reverse step (REV_STEP)
    input  opcode_t                opcode,           // Decoded instruction opcode
    input  reg_idx_t               rd,               // Destination register index
    input  logic [15:0]            imm16,            // 16-bit immediate for LUI_P / ORI_P
    input  posit32_t               op_a,             // R[rs1]
    input  posit32_t               op_b,             // R[rs2]
    input  posit32_t               rd_old,           // R[rd] before forward write
    input  posit32_t               rk4_k1,           // R[rs1]
    input  posit32_t               rk4_k2,           // R[(rs1 + 1) & 15]
    input  posit32_t               rk4_k3,           // R[(rs1 + 2) & 15]
    input  posit32_t               rk4_k4,           // R[(rs1 + 3) & 15]
    input  posit32_t               quire_extracted,  // Extracted Posit from 512-bit Quire
    input  logic                   quire_mod_fwd,    // 1 if forward instruction modifies Quire
    input  posit32_t               ext_result,       // Result from isa_extension_slot
    input  logic                   ext_reg_we,       // Write enable from isa_extension_slot
    input  logic [15:0]            pc_curr,          // Current PC before cycle
    input  logic [3:0]             flags_curr,       // {halted, nar_flag, zero_flag, quire_dirty}
    input  posit32_t               rev_rd_curr,      // Live R[rev_rd_idx] for XOR undo
    output logic                   fwd_reg_we,       // Forward register write enable
    output posit32_t               fwd_result,       // Forward ALU output
    output logic                   can_reverse,      // 1 if history buffer is non-empty
    output logic [HIST_ADDR_W:0]   hist_count,       // Number of stored frames (0..64)
    output posit32_t               last_delta_xor,   // Last pushed or popped XOR delta
    output logic                   rev_reg_we,       // Reverse register restore enable
    output reg_idx_t               rev_rd_idx,       // Register index to restore
    output posit32_t               rev_rd_restored,  // Exact restored R[rev_rd_idx] value
    output logic                   rev_quire_pop,    // 1 if Quire must pop & XOR-restore
    output logic [15:0]            rev_pc_restored,  // Exact restored PC
    output logic [3:0]             rev_flags_restored// Exact restored flags
);

    // -------------------------------------------------------------------------
    // Combinational Forward Posit(32,2) ALU
    // -------------------------------------------------------------------------
    always_comb begin
        fwd_reg_we = 1'b0;
        fwd_result = POSIT_ZERO;

        case (opcode)
            OP_LUI_P: begin
                fwd_result = {imm16, 16'h0000};
                fwd_reg_we = 1'b1;
            end
            OP_ORI_P: begin
                fwd_result = rd_old | {16'h0000, imm16};
                fwd_reg_we = 1'b1;
            end
            OP_ADD_P: begin
                fwd_result = posit_add(op_a, op_b);
                fwd_reg_we = 1'b1;
            end
            OP_SUB_P: begin
                fwd_result = posit_sub(op_a, op_b);
                fwd_reg_we = 1'b1;
            end
            OP_MUL_P: begin
                fwd_result = posit_mul(op_a, op_b);
                fwd_reg_we = 1'b1;
            end
            OP_NEG_P: begin
                fwd_result = posit_neg(op_a);
                fwd_reg_we = 1'b1;
            end
            OP_EXTRACT_QUIRE: begin
                fwd_result = quire_extracted;
                fwd_reg_we = 1'b1;
            end
            OP_RK4_STEP: begin
                fwd_result = posit_rk4_step(rd_old, op_b, rk4_k1, rk4_k2, rk4_k3, rk4_k4);
                fwd_reg_we = 1'b1;
            end
            OP_EXT_OP: begin
                fwd_result = ext_result;
                fwd_reg_we = ext_reg_we;
            end
            default: begin
                fwd_result = POSIT_ZERO;
                fwd_reg_we = 1'b0;
            end
        endcase
    end

    // -------------------------------------------------------------------------
    // Parallel History Stack Arrays (64-deep rolling XOR-delta buffer)
    // Separate 1D arrays preserve strict IEEE 1800-2012 & Icarus Verilog support.
    // -------------------------------------------------------------------------
    logic        hist_reg_we    [0:HIST_DEPTH-1];
    reg_idx_t    hist_rd        [0:HIST_DEPTH-1];
    posit32_t    hist_rd_delta  [0:HIST_DEPTH-1];
    logic        hist_quire_mod [0:HIST_DEPTH-1];
    logic [15:0] hist_prev_pc   [0:HIST_DEPTH-1];
    logic [3:0]  hist_prev_flg  [0:HIST_DEPTH-1];

    localparam logic [HIST_ADDR_W:0] HIST_DEPTH_U = 7'd64;

    logic [HIST_ADDR_W-1:0] hist_wptr;
    logic [HIST_ADDR_W-1:0] hist_prev_ptr;
    assign hist_prev_ptr = hist_wptr - {{(HIST_ADDR_W-1){1'b0}}, 1'b1};

    assign can_reverse        = (hist_count != {(HIST_ADDR_W+1){1'b0}});
    assign rev_reg_we         = can_reverse ? hist_reg_we[hist_prev_ptr]    : 1'b0;
    assign rev_rd_idx         = can_reverse ? hist_rd[hist_prev_ptr]        : 4'd0;
    assign rev_rd_restored    = rev_rd_curr ^ (can_reverse ? hist_rd_delta[hist_prev_ptr] : 32'd0);
    assign rev_quire_pop      = can_reverse ? hist_quire_mod[hist_prev_ptr] : 1'b0;
    assign rev_pc_restored    = can_reverse ? hist_prev_pc[hist_prev_ptr]   : 16'd0;
    assign rev_flags_restored = can_reverse ? hist_prev_flg[hist_prev_ptr]  : 4'd0;

    wire [31:0] fwd_delta = fwd_reg_we ? (rd_old ^ fwd_result) : 32'd0;

    integer h_idx;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            hist_wptr      <= {HIST_ADDR_W{1'b0}};
            hist_count     <= {(HIST_ADDR_W+1){1'b0}};
            last_delta_xor <= 32'd0;
            for (h_idx = 0; h_idx < HIST_DEPTH; h_idx = h_idx + 1) begin
                hist_reg_we[h_idx]    <= 1'b0;
                hist_rd[h_idx]        <= 4'd0;
                hist_rd_delta[h_idx]  <= 32'd0;
                hist_quire_mod[h_idx] <= 1'b0;
                hist_prev_pc[h_idx]   <= 16'd0;
                hist_prev_flg[h_idx]  <= 4'd0;
            end
        end else if (rev_en && can_reverse) begin
            last_delta_xor <= hist_reg_we[hist_prev_ptr] ? hist_rd_delta[hist_prev_ptr] : 32'd0;
            hist_wptr      <= hist_prev_ptr;
            hist_count     <= hist_count - {{HIST_ADDR_W{1'b0}}, 1'b1};
        end else if (step_en) begin
            hist_reg_we[hist_wptr]    <= fwd_reg_we;
            hist_rd[hist_wptr]        <= rd;
            hist_rd_delta[hist_wptr]  <= fwd_delta;
            hist_quire_mod[hist_wptr] <= quire_mod_fwd;
            hist_prev_pc[hist_wptr]   <= pc_curr;
            hist_prev_flg[hist_wptr]  <= flags_curr;
            last_delta_xor            <= fwd_delta;
            hist_wptr                 <= hist_wptr + {{(HIST_ADDR_W-1){1'b0}}, 1'b1};
            if (hist_count < HIST_DEPTH_U) begin
                hist_count <= hist_count + {{HIST_ADDR_W{1'b0}}, 1'b1};
            end
        end
    end

endmodule
