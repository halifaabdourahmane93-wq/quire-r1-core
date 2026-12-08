// =============================================================================
// QUIRE-R1 Core - Posit(32,2) Types, Opcodes, Quire Parameters & Arithmetic
// Architecture 32-bit Posit(32,2) + Accumulateur Quire 512-bit + ISA Réversible
// Compatible IEEE 1800-2012 & Icarus Verilog (-g2012)
// =============================================================================

package posit32_pkg;

    // -------------------------------------------------------------------------
    // Core Architectural Parameters
    // -------------------------------------------------------------------------
    parameter int POSIT_N          = 32;
    parameter int POSIT_ES         = 2;
    parameter int QUIRE_W          = 512;
    parameter int QUIRE_FRAC_BITS  = 240; // Bit 240 = 2^0, Bits [239:0] = 2^-1..2^-240
    parameter int QUIRE_INT_BITS   = 241; // Bits [480:240] = 2^240..2^0
    parameter int QUIRE_CARRY_BITS = 30;  // Bits [510:481] = guard bits, [511] = sign
    parameter int NUM_REGS         = 16;
    parameter int HIST_DEPTH       = 64;
    parameter int HIST_ADDR_W      = 6;

    typedef logic [31:0]  posit32_t;
    typedef logic [511:0] quire512_t;
    typedef logic [31:0]  instr32_t;
    typedef logic [3:0]   reg_idx_t;

    // -------------------------------------------------------------------------
    // Canonical Posit(32,2) & Quire-512 Constants
    // -------------------------------------------------------------------------
    localparam posit32_t POSIT_ZERO    = 32'h0000_0000;
    localparam posit32_t POSIT_NAR     = 32'h8000_0000;
    localparam posit32_t POSIT_ONE     = 32'h4000_0000;
    localparam posit32_t POSIT_NEG_ONE = 32'hC000_0000;
    localparam posit32_t POSIT_TWO     = 32'h4800_0000;
    localparam posit32_t POSIT_HALF    = 32'h3800_0000;
    localparam posit32_t POSIT_INV6    = 32'h2AAA_AAAB; // nearest Posit(32,2) to 1/6
    localparam posit32_t POSIT_MAXPOS  = 32'h7FFF_FFFF; // +2^120
    localparam posit32_t POSIT_MINPOS  = 32'h0000_0001; // +2^-120

    localparam quire512_t QUIRE_ZERO   = 512'd0;
    localparam quire512_t QUIRE_NAR    = {1'b1, 511'd0};

    // -------------------------------------------------------------------------
    // Instruction Set Opcodes (bits [31:26])
    // -------------------------------------------------------------------------
    typedef enum logic [5:0] {
        OP_NOP           = 6'h00, // No operation
        OP_LUI_P         = 6'h01, // R[rd] <= {imm16, 16'h0000}
        OP_ORI_P         = 6'h02, // R[rd] <= R[rd] | {16'h0000, imm16}
        OP_ADD_P         = 6'h03, // R[rd] <= R[rs1] + R[rs2]
        OP_SUB_P         = 6'h04, // R[rd] <= R[rs1] - R[rs2]
        OP_MUL_P         = 6'h05, // R[rd] <= R[rs1] * R[rs2]
        OP_NEG_P         = 6'h06, // R[rd] <= -R[rs1]
        OP_FMA_QUIRE     = 6'h07, // Q <= Q + (R[rs1] * R[rs2]) (exact)
        OP_CLR_QUIRE     = 6'h08, // Q <= 0
        OP_EXTRACT_QUIRE = 6'h09, // R[rd] <= Posit(Q) (single rounding)
        OP_RK4_STEP      = 6'h0A, // R[rd] <= RK4(y=R[rd], h=R[rs2], k1..k4=R[rs1..rs1+3])
        OP_EXT_OP        = 6'h0B, // Plug-and-play ISA extension slot (subop = instr[5:0])
        OP_REV_STEP      = 6'h3E, // Reverse clock by 1 cycle using XOR-delta stack
        OP_HALT          = 6'h3F  // Halt processor (reversible via REV_STEP)
    } opcode_t;

    // -------------------------------------------------------------------------
    // Quire Accumulator Operation Codes
    // -------------------------------------------------------------------------
    typedef enum logic [1:0] {
        QOP_NOP = 2'd0,
        QOP_FMA = 2'd1,
        QOP_CLR = 2'd2,
        QOP_EXT = 2'd3
    } quire_op_t;

    // -------------------------------------------------------------------------
    // ISA Extension Slot Sub-Opcodes (bits [5:0] when opcode == OP_EXT_OP)
    // -------------------------------------------------------------------------
    typedef enum logic [5:0] {
        EXT_KINETIC_E     = 6'h00, // Physics: Ek = 0.5 * m * v^2 (op_a=m, op_b=v)
        EXT_COMPOUND_STEP = 6'h01, // Finance: P*(1 + r)          (op_a=P, op_b=r)
        EXT_CRYPTO_MIX    = 6'h02  // Crypto:  ROTL32(a ^ b, 7)
    } ext_subop_t;

    // -------------------------------------------------------------------------
    // Instruction Encoding Helpers (Testbench & Assembler Utilities)
    // Format: [31:26]=opcode, [25:22]=rd, [21:18]=rs1, [17:14]=rs2, [13:0]=funct
    // I-Type: [31:26]=opcode, [25:22]=rd, [21:16]=reserved, [15:0]=imm16
    // -------------------------------------------------------------------------
    function automatic instr32_t enc_rtype(
        input opcode_t op,
        input reg_idx_t rd,
        input reg_idx_t rs1,
        input reg_idx_t rs2,
        input logic [13:0] funct
    );
        enc_rtype = {op, rd, rs1, rs2, funct};
    endfunction

    function automatic instr32_t enc_itype(
        input opcode_t op,
        input reg_idx_t rd,
        input logic [15:0] imm16
    );
        enc_itype = {op, rd, 6'd0, imm16};
    endfunction

    function automatic instr32_t enc_ext(
        input reg_idx_t rd,
        input reg_idx_t rs1,
        input reg_idx_t rs2,
        input logic [5:0] subop
    );
        enc_ext = {OP_EXT_OP, rd, rs1, rs2, 8'd0, subop};
    endfunction

    // -------------------------------------------------------------------------
    // Count Leading Zeros in 31-bit Vector
    // -------------------------------------------------------------------------
    function automatic logic [5:0] clz31(input logic [30:0] x);
        integer i;
        reg found;
        begin
            clz31 = 6'd31;
            found = 1'b0;
            for (i = 30; i >= 0; i = i - 1) begin
                if (!found && x[i]) begin
                    clz31 = 6'd30 - i[5:0];
                    found = 1'b1;
                end
            end
        end
    endfunction

    // -------------------------------------------------------------------------
    // Posit(32,2) Negation (2's complement; preserves 0 and NaR)
    // -------------------------------------------------------------------------
    function automatic posit32_t posit_neg(input posit32_t p);
        posit_neg = (~p) + 32'd1;
    endfunction

    // -------------------------------------------------------------------------
    // Posit(32,2) Packed Decode
    // Returns 40-bit vector: {is_zero[39], is_nar[38], sign[37], scale[36:28], mant[27:0]}
    //   scale is 9-bit signed (-120..+120)
    //   mant  is 28-bit unsigned fixed-point 1.frac27 (hidden 1 at bit 27)
    // -------------------------------------------------------------------------
    function automatic logic [39:0] posit_decode_packed(input posit32_t p);
        logic        is_zero;
        logic        is_nar;
        logic        sign;
        logic [31:0] u;
        logic        rc;
        logic [30:0] x;
        logic [5:0]  lz;
        logic signed [9:0] k_s;
        logic [30:0] rem;
        logic [1:0]  exp;
        logic [26:0] frac27;
        logic [27:0] mant;
        logic signed [9:0] scale_s;
        begin
            is_zero = (p == POSIT_ZERO);
            is_nar  = (p == POSIT_NAR);
            if (is_zero || is_nar) begin
                posit_decode_packed = {is_zero, is_nar, is_nar, 9'd0, 28'd0};
            end else begin
                sign = p[31];
                u    = sign ? ((~p) + 32'd1) : p;
                rc   = u[30];
                x    = rc ? (~u[30:0]) : u[30:0];
                lz   = clz31(x);
                if (rc)
                    k_s = $signed({4'b0, lz}) - 10'sd1;
                else
                    k_s = -$signed({4'b0, lz});

                if (lz < 6'd30)
                    rem = u[30:0] << (lz + 6'd1);
                else
                    rem = 31'd0;

                exp     = rem[30:29];
                frac27  = rem[28:2];
                mant    = {1'b1, frac27};
                scale_s = (k_s <<< 2) + $signed({8'b0, exp});

                posit_decode_packed = {1'b0, 1'b0, sign, scale_s[8:0], mant};
            end
        end
    endfunction

    // -------------------------------------------------------------------------
    // Posit(32,2) Exact Round-to-Nearest-Even Encoder
    // Inputs:
    //   sign      - result sign
    //   scale_in  - 10-bit signed total scale (k*4 + es)
    //   frac28    - 28 fractional bits right after the leading hidden 1
    //   in_sticky - sticky bit from truncated lower bits
    // -------------------------------------------------------------------------
    function automatic posit32_t posit_encode(
        input logic              sign,
        input logic signed [9:0] scale_in,
        input logic [27:0]       frac28,
        input logic              in_sticky
    );
        logic [31:0]        u;
        logic signed [9:0]  k_s;
        logic [1:0]         e;
        logic signed [63:0] init64_s;
        logic [63:0]        init64_u;
        logic [63:0]        shifted64;
        logic [9:0]         shift_neg;
        logic [31:0]        u_mag;
        logic               guard;
        logic               sticky;
        logic               round_up;
        begin
            if (scale_in >= 10'sd120) begin
                u = POSIT_MAXPOS;
            end else if (scale_in <= -10'sd120) begin
                u = POSIT_MINPOS;
            end else begin
                k_s = scale_in >>> 2; // arithmetic floor division by 4
                e   = scale_in[1:0];
                if (k_s >= 10'sd0) begin
                    init64_s  = $signed({1'b1, 1'b1, 1'b0, e, frac28, 31'd0});
                    shifted64 = $unsigned(init64_s >>> k_s[5:0]);
                end else begin
                    shift_neg = $unsigned(-k_s) - 10'd1;
                    init64_u  = {1'b0, 1'b0, 1'b1, e, frac28, 31'd0};
                    shifted64 = init64_u >> shift_neg[5:0];
                end
                u_mag    = {1'b0, shifted64[62:32]};
                guard    = shifted64[31];
                sticky   = (|shifted64[30:0]) | in_sticky;
                round_up = guard & (sticky | u_mag[0]);
                u        = u_mag + {31'd0, round_up};
            end
            posit_encode = sign ? ((~u) + 32'd1) : u;
        end
    endfunction

    // -------------------------------------------------------------------------
    // Posit(32,2) Multiplication
    // -------------------------------------------------------------------------
    function automatic posit32_t posit_mul(input posit32_t a, input posit32_t b);
        logic [39:0]       da, db;
        logic              az, an, asg, bz, bn, bsg;
        logic signed [9:0] asc, bsc, p_sc;
        logic [27:0]       am, bm;
        logic [55:0]       p_mant;
        logic [27:0]       frac28;
        logic              st;
        begin
            da  = posit_decode_packed(a);
            db  = posit_decode_packed(b);
            az  = da[39]; an  = da[38]; asg = da[37];
            asc = $signed({da[36], da[36:28]});
            am  = da[27:0];

            bz  = db[39]; bn  = db[38]; bsg = db[37];
            bsc = $signed({db[36], db[36:28]});
            bm  = db[27:0];

            if (an || bn) begin
                posit_mul = POSIT_NAR;
            end else if (az || bz) begin
                posit_mul = POSIT_ZERO;
            end else begin
                p_mant = {28'd0, am} * {28'd0, bm};
                if (p_mant[55]) begin
                    p_sc   = asc + bsc + 10'sd1;
                    frac28 = p_mant[54:27];
                    st     = |p_mant[26:0];
                end else begin
                    p_sc   = asc + bsc;
                    frac28 = p_mant[53:26];
                    st     = |p_mant[25:0];
                end
                posit_mul = posit_encode(asg ^ bsg, p_sc, frac28, st);
            end
        end
    endfunction

    // -------------------------------------------------------------------------
    // Posit(32,2) Addition
    // -------------------------------------------------------------------------
    function automatic posit32_t posit_add(input posit32_t a, input posit32_t b);
        logic [39:0]       da, db;
        logic              az, an, asg, bz, bn, bsg;
        logic signed [9:0] asc, bsc;
        logic [27:0]       am, bm;
        logic              big_s, sm_s;
        logic signed [9:0] big_sc, sm_sc, diff, res_sc;
        logic [27:0]       big_m, sm_m;
        logic [59:0]       big_ext, full_sm, sm_ext, shifted_out, res, norm60;
        logic              align_st, st_in, st;
        logic [5:0]        msb;
        logic [27:0]       frac28;
        integer            i;
        reg                found;
        begin
            da  = posit_decode_packed(a);
            db  = posit_decode_packed(b);
            az  = da[39]; an  = da[38]; asg = da[37];
            asc = $signed({da[36], da[36:28]});
            am  = da[27:0];

            bz  = db[39]; bn  = db[38]; bsg = db[37];
            bsc = $signed({db[36], db[36:28]});
            bm  = db[27:0];

            if (an || bn) begin
                posit_add = POSIT_NAR;
            end else if (az) begin
                posit_add = b;
            end else if (bz) begin
                posit_add = a;
            end else begin
                if ((asc > bsc) || ((asc == bsc) && (am >= bm))) begin
                    big_s = asg; big_sc = asc; big_m = am;
                    sm_s  = bsg; sm_sc  = bsc; sm_m  = bm;
                end else begin
                    big_s = bsg; big_sc = bsc; big_m = bm;
                    sm_s  = asg; sm_sc  = asc; sm_m  = am;
                end

                if ((big_sc == sm_sc) && (big_m == sm_m) && (big_s != sm_s)) begin
                    posit_add = POSIT_ZERO;
                end else begin
                    diff    = big_sc - sm_sc;
                    big_ext = {1'b0, big_m, 31'd0};
                    full_sm = {1'b0, sm_m, 31'd0};

                    if (diff == 10'sd0) begin
                        sm_ext   = full_sm;
                        align_st = 1'b0;
                    end else if (diff >= 10'sd60) begin
                        sm_ext   = 60'd0;
                        align_st = 1'b1;
                    end else begin
                        sm_ext      = full_sm >> diff[5:0];
                        shifted_out = full_sm << (6'd60 - diff[5:0]);
                        align_st    = |shifted_out;
                    end

                    if (big_s == sm_s) begin
                        res   = big_ext + sm_ext;
                        st_in = align_st;
                    end else begin
                        if (align_st) begin
                            res   = big_ext - sm_ext - 60'd1;
                            st_in = 1'b1;
                        end else begin
                            res   = big_ext - sm_ext;
                            st_in = 1'b0;
                        end
                    end

                    msb   = 6'd0;
                    found = 1'b0;
                    for (i = 59; i >= 0; i = i - 1) begin
                        if (!found && res[i]) begin
                            msb   = i[5:0];
                            found = 1'b1;
                        end
                    end

                    res_sc = big_sc + $signed({4'b0, msb}) - 10'sd58;
                    norm60 = res << (6'd59 - msb);
                    frac28 = norm60[58:31];
                    st     = st_in | (|norm60[30:0]);
                    posit_add = posit_encode(big_s, res_sc, frac28, st);
                end
            end
        end
    endfunction

    // -------------------------------------------------------------------------
    // Posit(32,2) Subtraction
    // -------------------------------------------------------------------------
    function automatic posit32_t posit_sub(input posit32_t a, input posit32_t b);
        posit_sub = posit_add(a, posit_neg(b));
    endfunction

    // -------------------------------------------------------------------------
    // Runge-Kutta 4th-Order Integration Step:
    //   y_{n+1} = y_n + (h / 6) * (k1 + 2*k2 + 2*k3 + k4)
    // -------------------------------------------------------------------------
    function automatic posit32_t posit_rk4_step(
        input posit32_t y_n,
        input posit32_t h,
        input posit32_t k1,
        input posit32_t k2,
        input posit32_t k3,
        input posit32_t k4
    );
        posit32_t s1, s2, sum_k, h_div6, delta_y;
        begin
            s1      = posit_add(k1, posit_mul(k2, POSIT_TWO));
            s2      = posit_add(posit_mul(k3, POSIT_TWO), k4);
            sum_k   = posit_add(s1, s2);
            h_div6  = posit_mul(h, POSIT_INV6);
            delta_y = posit_mul(h_div6, sum_k);
            posit_rk4_step = posit_add(y_n, delta_y);
        end
    endfunction

endpackage
