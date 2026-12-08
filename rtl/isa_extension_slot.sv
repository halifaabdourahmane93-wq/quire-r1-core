// =============================================================================
// QUIRE-R1 Core - Plug-and-Play Modular ISA Extension Slot
//
// How to add your own instruction WITHOUT modifying the core:
//   1. Pick an unused 6-bit sub-opcode (6'h03..6'h3F) on instr[5:0].
//   2. Add a case arm below using `op_a` (R[rs1]), `op_b` (R[rs2]), `quire_in`.
//   3. Drive `ext_result` + `ext_reg_we = 1'b1` (and optionally `ext_quire_we`
//      + `ext_quire_next` if your instruction modifies the 512-bit Quire).
//   4. Reversible execution (REV_STEP) works automatically on your instruction!
// =============================================================================

module isa_extension_slot
    import posit32_pkg::*;
(
    input  logic        clk,            // Reserved for stateful extensions
    input  logic        rst_n,          // Active-low async reset
    input  logic        ext_en,         // 1 when decoded opcode == OP_EXT_OP
    input  logic [5:0]  ext_subop,      // Sub-opcode from instr[5:0]
    input  posit32_t    op_a,           // R[rs1]
    input  posit32_t    op_b,           // R[rs2]
    input  quire512_t   quire_in,       // Live 512-bit Quire (read-only view)
    output posit32_t    ext_result,     // Result written to R[rd]
    output logic        ext_reg_we,     // 1 to write ext_result into R[rd]
    output logic        ext_quire_we,   // 1 to update Quire with ext_quire_next
    output quire512_t   ext_quire_next, // New 512-bit Quire value if ext_quire_we=1
    output logic        ext_illegal     // 1 if ext_subop is unimplemented
);

    posit32_t v_sq, m_v2, one_plus_r, xor_ab;

    always_comb begin
        v_sq           = POSIT_ZERO;
        m_v2           = POSIT_ZERO;
        one_plus_r     = POSIT_ZERO;
        xor_ab         = POSIT_ZERO;
        ext_result     = POSIT_ZERO;
        ext_reg_we     = 1'b0;
        ext_quire_we   = 1'b0;
        ext_quire_next = quire_in;
        ext_illegal    = 1'b0;

        if (ext_en) begin
            case (ext_subop)
                // -------------------------------------------------------------
                // 6'h00 : Physics - Kinetic Energy Ek = 0.5 * m * v^2
                // Inputs: op_a = mass m, op_b = velocity v
                // -------------------------------------------------------------
                EXT_KINETIC_E: begin
                    v_sq       = posit_mul(op_b, op_b);
                    m_v2       = posit_mul(op_a, v_sq);
                    ext_result = posit_mul(POSIT_HALF, m_v2);
                    ext_reg_we = 1'b1;
                end

                // -------------------------------------------------------------
                // 6'h01 : Finance - Compound Interest Step P' = P * (1 + r)
                // Inputs: op_a = principal P, op_b = period rate r
                // -------------------------------------------------------------
                EXT_COMPOUND_STEP: begin
                    one_plus_r = posit_add(POSIT_ONE, op_b);
                    ext_result = posit_mul(op_a, one_plus_r);
                    ext_reg_we = 1'b1;
                end

                // -------------------------------------------------------------
                // 6'h02 : Cryptography - Bijective ARX Mix ROTL32(a ^ b, 7)
                // Inputs: op_a = state word A, op_b = round key/tweak B
                // -------------------------------------------------------------
                EXT_CRYPTO_MIX: begin
                    xor_ab     = op_a ^ op_b;
                    ext_result = {xor_ab[24:0], xor_ab[31:25]};
                    ext_reg_we = 1'b1;
                end

                // -------------------------------------------------------------
                // TEMPLATE FOR CUSTOM DEVELOPER INSTRUCTION (e.g. 6'h03):
                // 6'h03: begin
                //     ext_result = posit_add(posit_mul(op_a, op_a), posit_mul(op_b, op_b));
                //     ext_reg_we = 1'b1;
                //     // Optional: set ext_quire_we = 1'b1 and drive ext_quire_next
                // end
                // -------------------------------------------------------------

                default: begin
                    ext_result  = POSIT_NAR;
                    ext_reg_we  = 1'b0;
                    ext_illegal = 1'b1;
                end
            endcase
        end
    end

endmodule
