// =============================================================================
// QUIRE-R1 Core - Exact 512-Bit Quire Accumulator (Zero Intermediate Rounding)
// Fixed-point 2's complement: [511]=Sign, [510:481]=Carry, [480:240]=Int, [239:0]=Frac
// Supports QOP_FMA, QOP_CLR, QOP_EXT, combinational EXTRACT_QUIRE, and REV_STEP
// =============================================================================

module quire_accumulator
    import posit32_pkg::*;
(
    input  logic        clk,
    input  logic        rst_n,
    input  logic        step_en,        // Forward execution enable
    input  logic        rev_en,         // Reverse execution enable (REV_STEP)
    input  logic        rev_quire_pop,  // 1 if popped cycle modified Quire
    input  quire_op_t   q_op,           // QOP_NOP / QOP_FMA / QOP_CLR / QOP_EXT
    input  posit32_t    op_a,           // R[rs1] for FMA_QUIRE
    input  posit32_t    op_b,           // R[rs2] for FMA_QUIRE
    input  quire512_t   ext_quire_next, // Next Quire value from isa_extension_slot
    output quire512_t   quire_val,      // Live 512-bit Quire register
    output posit32_t    extracted_posit,// Combinational EXTRACT_QUIRE (single RNE round)
    output logic        quire_dirty,    // 1 when quire_val != 0
    output logic        quire_nar       // 1 when quire_val == QUIRE_NAR
);

    // -------------------------------------------------------------------------
    // Combinational FMA_QUIRE Datapath (Exact Product Alignment + 512-bit Sum)
    // -------------------------------------------------------------------------
    quire512_t          q_fma_next;
    quire512_t          q_next;

    logic [39:0]        fma_da, fma_db;
    logic               fma_az, fma_an, fma_asg, fma_bz, fma_bn, fma_bsg;
    logic signed [9:0]  fma_asc, fma_bsc;
    logic [27:0]        fma_am, fma_bm;
    logic               fma_p_sign;
    logic [55:0]        fma_p_mant;
    logic signed [9:0]  fma_shift_amt;
    logic [9:0]         fma_sh_pos, fma_sh_neg;
    quire512_t          fma_mag_q, fma_signed_term, fma_sum_q;
    logic               fma_ovf;

    always_comb begin
        fma_da  = posit_decode_packed(op_a);
        fma_db  = posit_decode_packed(op_b);
        fma_az  = fma_da[39]; fma_an  = fma_da[38]; fma_asg = fma_da[37];
        fma_asc = $signed({fma_da[36], fma_da[36:28]});
        fma_am  = fma_da[27:0];

        fma_bz  = fma_db[39]; fma_bn  = fma_db[38]; fma_bsg = fma_db[37];
        fma_bsc = $signed({fma_db[36], fma_db[36:28]});
        fma_bm  = fma_db[27:0];

        fma_p_sign      = 1'b0;
        fma_p_mant      = 56'd0;
        fma_shift_amt   = 10'sd0;
        fma_sh_pos      = 10'd0;
        fma_sh_neg      = 10'd0;
        fma_mag_q       = QUIRE_ZERO;
        fma_signed_term = QUIRE_ZERO;
        fma_sum_q       = QUIRE_ZERO;
        fma_ovf         = 1'b0;

        if ((quire_val == QUIRE_NAR) || fma_an || fma_bn) begin
            q_fma_next = QUIRE_NAR;
        end else if (fma_az || fma_bz) begin
            q_fma_next = quire_val;
        end else begin
            fma_p_sign    = fma_asg ^ fma_bsg;
            fma_p_mant    = {28'd0, fma_am} * {28'd0, fma_bm};
            // Product leading bit (bit 54 if 1.x*1.y<2) sits at 2^(asc+bsc).
            // Quire binary point sits at bit 240, so offset = 240 - 54 = 186.
            fma_shift_amt = fma_asc + fma_bsc + 10'sd186;
            if (fma_shift_amt >= 10'sd0) begin
                fma_sh_pos = $unsigned(fma_shift_amt);
                fma_mag_q  = ({456'd0, fma_p_mant} << fma_sh_pos[8:0]);
            end else begin
                fma_sh_neg = $unsigned(-fma_shift_amt);
                fma_mag_q  = ({456'd0, fma_p_mant} >> fma_sh_neg[8:0]);
            end

            fma_signed_term = fma_p_sign ? ((~fma_mag_q) + 512'd1) : fma_mag_q;
            fma_sum_q       = quire_val + fma_signed_term;
            fma_ovf         = (quire_val[511] == fma_signed_term[511]) && (fma_sum_q[511] != quire_val[511]);

            if (fma_ovf || (fma_sum_q == QUIRE_NAR))
                q_fma_next = QUIRE_NAR;
            else
                q_fma_next = fma_sum_q;
        end
    end

    always_comb begin
        case (q_op)
            QOP_FMA: q_next = q_fma_next;
            QOP_CLR: q_next = QUIRE_ZERO;
            QOP_EXT: q_next = ext_quire_next;
            default: q_next = quire_val;
        endcase
    end

    // -------------------------------------------------------------------------
    // Combinational EXTRACT_QUIRE (Single Final Round-to-Nearest-Even)
    // -------------------------------------------------------------------------
    logic               ext_q_sign;
    quire512_t          ext_q_abs, ext_q_norm;
    logic [9:0]         ext_msb_pos;
    logic signed [9:0]  ext_q_scale;
    logic [27:0]        ext_frac28;
    logic               ext_in_sticky;
    integer             ext_i;
    reg                 ext_found;

    always_comb begin
        ext_q_sign    = 1'b0;
        ext_q_abs     = QUIRE_ZERO;
        ext_q_norm    = QUIRE_ZERO;
        ext_msb_pos   = 10'd0;
        ext_q_scale   = 10'sd0;
        ext_frac28    = 28'd0;
        ext_in_sticky = 1'b0;
        ext_found     = 1'b0;

        if (quire_val == QUIRE_ZERO) begin
            extracted_posit = POSIT_ZERO;
        end else if (quire_val == QUIRE_NAR) begin
            extracted_posit = POSIT_NAR;
        end else begin
            ext_q_sign = quire_val[511];
            ext_q_abs  = ext_q_sign ? ((~quire_val) + 512'd1) : quire_val;
            for (ext_i = 510; ext_i >= 0; ext_i = ext_i - 1) begin
                if (!ext_found && ext_q_abs[ext_i]) begin
                    ext_msb_pos = ext_i[9:0];
                    ext_found   = 1'b1;
                end
            end
            ext_q_scale     = $signed(ext_msb_pos) - 10'sd240;
            ext_q_norm      = ext_q_abs << (10'd510 - ext_msb_pos);
            ext_frac28      = ext_q_norm[509:482];
            ext_in_sticky   = |ext_q_norm[481:0];
            extracted_posit = posit_encode(ext_q_sign, ext_q_scale, ext_frac28, ext_in_sticky);
        end
    end

    assign quire_dirty = (quire_val != QUIRE_ZERO);
    assign quire_nar   = (quire_val == QUIRE_NAR);

    // -------------------------------------------------------------------------
    // Bijective Reversible XOR-Delta Stack for 512-bit Quire (64-deep ring)
    // Stores Delta = quire_old ^ quire_new so REV_STEP restores quire_old exact.
    // -------------------------------------------------------------------------
    quire512_t q_hist [0:HIST_DEPTH-1];
    logic [HIST_ADDR_W-1:0] q_wptr;

    wire [HIST_ADDR_W-1:0] q_prev_ptr = q_wptr - {{(HIST_ADDR_W-1){1'b0}}, 1'b1};

    integer r_idx;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            quire_val <= QUIRE_ZERO;
            q_wptr    <= {HIST_ADDR_W{1'b0}};
            for (r_idx = 0; r_idx < HIST_DEPTH; r_idx = r_idx + 1) begin
                q_hist[r_idx] <= QUIRE_ZERO;
            end
        end else if (rev_en) begin
            if (rev_quire_pop) begin
                quire_val <= quire_val ^ q_hist[q_prev_ptr];
                q_wptr    <= q_prev_ptr;
            end
        end else if (step_en) begin
            if (q_op != QOP_NOP) begin
                q_hist[q_wptr] <= quire_val ^ q_next;
                q_wptr         <= q_wptr + {{(HIST_ADDR_W-1){1'b0}}, 1'b1};
                quire_val      <= q_next;
            end
        end
    end

endmodule
