# QUIRE-R1 Core — Co-Processeur Posit(32,2), Quire 512-bit & Exécution Réversible

**QUIRE-R1 Core** est un prototype modulaire de co-processeur virtuel 32 bits conçu pour le calcul scientifique de haute précision sans perte par annulation catastrophique et doté d'une horloge bijectivement réversible (`REV_STEP`).

> Conception assistée par Google Antigravity de la part de **#halifaabdourahmane93**.

---

## 1. Vue d'ensemble de l'architecture

```text
                      ┌─────────────────────────────────────────┐
  instr[31:0] ───────▶│             quire_r1_top                │
  step_en / rev_mode ─┤  • Banc R0..R15 (Posit(32,2))           │
                      │  • PC, cycle_count, flags (HALT/NaR/Z)  │
                      └──────┬────────────────────┬─────────────┘
                             │                    │
             ┌───────────────▼───────┐   ┌────────▼──────────────────┐
             │    reversible_alu     │   │    isa_extension_slot     │
             │ • ADD_P/SUB_P/MUL_P   │◀──┤ • 6'h00: EXT_KINETIC_E    │
             │ • NEG_P / RK4_STEP    │   │ • 6'h01: EXT_COMPOUND_STEP│
             │ • Pile XOR-Delta (64) │   │ • 6'h02: EXT_CRYPTO_MIX   │
             └───────────┬───────────┘   │ • 6'h03..3F: Slot libre   │
                         │               └────────┬──────────────────┘
                         │   rev_quire_pop        │ ext_quire_next
                         ▼                        ▼
             ┌───────────────────────────────────────────────────────┐
             │                  quire_accumulator                    │
             │ • Registre exact 512 bits en complément à 2           │
             │   [511]=S | [510:481]=Carry | [480:240]=Int | [239:0] │
             │ • FMA_QUIRE / CLR_QUIRE / EXTRACT_QUIRE (1 arrondi)   │
             │ • Pile XOR-Delta 512-bit (64 niveaux) pour REV_STEP   │
             └───────────────────────────────────────────────────────┘
```

### Arithmétique Posit(32,2) et Quire 512 bits
- **Posit(32,2)** (`N = 32`, `es = 2`, `useed = 16`) : plage dynamique de $2^{-120}$ (`0x0000_0001`) à $2^{120}$ (`0x7FFF_FFFF`), avec précision maximale près de $1.0$ (27 bits de fraction explicite + bit caché = 28 bits) et sans valeurs dénormalisées ni multiples représentations de `0` (`0x0000_0000`) ou `NaR` (`0x8000_0000`).
- **Accumulateur Quire 512 bits** : registre fixe en complément à 2 de 512 bits :
  - Bit `[511]` : bit de signe (`QUIRE_NAR = {1'b1, 511'd0}`).
  - Bits `[510:481]` : 30 bits de garde de retenue (carry guard).
  - Bits `[480:240]` : 241 bits entiers ($2^{240} \dots 2^0$, bit `240` = $2^0$).
  - Bits `[239:0]` : 240 bits fractionnaires ($2^{-1} \dots 2^{-240}$, bit `0` = $\text{minpos}^2$).
  - Aucun arrondi intermédiaire lors des `FMA_QUIRE` : un seul arrondi *Round-to-Nearest-Even* (RNE) est appliqué lors de `EXTRACT_QUIRE`.

### Mécanisme d'exécution réversible (`REV_STEP`)
Au lieu de stocker des copies complètes de tous les registres à chaque cycle, **QUIRE-R1** implémente une pile bijective à **deltas XOR** de profondeur `64` :
- Lors d'un pas avant (`fwd_active`), `reversible_alu` enregistre uniquement `hist_rd_delta = R[rd]_ancien ^ résultat` (32 bits), l'index `rd`, l'ancien `PC`, les flags, et si le Quire a été modifié (`hist_quire_mod`). Si oui, `quire_accumulator` empile `q_hist = Q_ancien ^ Q_nouveau` (512 bits).
- Lors d'un pas arrière (`REV_STEP` ou `rev_mode = 1`), la porte de contrôle ignore `halted` pour permettre de sortir d'un `HALT`, puis applique `R[rd] <= R[rd] ^ hist_rd_delta` et `Q <= Q ^ q_hist`, restaurant bit pour bit l'état précédent (même après `CLR_QUIRE` ou `ORI_P`).

---

## 2. Structure du projet

```text
quire-r1-core/
├── rtl/
│   ├── posit32_pkg.sv         # Types Posit(32,2), opcodes, encodage/décodage RNE, RK4
│   ├── quire_accumulator.sv   # Accumulateur exact 512-bit + pile XOR-delta 64 niveaux
│   ├── reversible_alu.sv      # ALU Posit(32,2) + historique réversible REV_STEP
│   ├── isa_extension_slot.sv  # Interface modulaire plug-and-play (3 démos fournies)
│   └── quire_r1_top.sv        # Assemblage complet du co-processeur
├── tb/
│   └── tb_quire_r1_core.sv    # Banc d'essai (1e20+1+1e-20-1e20-1, RK4, EXT_OP, REV_STEP)
├── web/
│   └── index.html             # Émulateur visuel autonome HTML/CSS/JS (0 dépendance)
└── README.md
```

---

## 3. Jeu d'instructions (ISA 32 bits)

Encodage R-Type : `[31:26] opcode | [25:22] rd | [21:18] rs1 | [17:14] rs2 | [13:0] funct`  
Encodage I-Type : `[31:26] opcode | [25:22] rd | [21:16] 0   | [15:0] imm16`

| Opcode | Mnémonique | Syntaxe | Sémantique |
| :--- | :--- | :--- | :--- |
| `6'h00` | `NOP` | `NOP` | Aucune opération (`PC <= PC + 1`) |
| `6'h01` | `LUI_P` | `LUI_P Rd, imm16` | `R[Rd] <= {imm16, 16'h0000}` |
| `6'h02` | `ORI_P` | `ORI_P Rd, imm16` | `R[Rd] <= R[Rd] \| {16'h0000, imm16}` |
| `6'h03` | `ADD_P` | `ADD_P Rd, Rs1, Rs2` | `R[Rd] <= posit_add(R[Rs1], R[Rs2])` |
| `6'h04` | `SUB_P` | `SUB_P Rd, Rs1, Rs2` | `R[Rd] <= posit_sub(R[Rs1], R[Rs2])` |
| `6'h05` | `MUL_P` | `MUL_P Rd, Rs1, Rs2` | `R[Rd] <= posit_mul(R[Rs1], R[Rs2])` |
| `6'h06` | `NEG_P` | `NEG_P Rd, Rs1` | `R[Rd] <= -R[Rs1]` |
| `6'h07` | `FMA_QUIRE` | `FMA_QUIRE Rs1, Rs2` | `Q <= Q + (R[Rs1] * R[Rs2])` exact 512 bits |
| `6'h08` | `CLR_QUIRE` | `CLR_QUIRE` | `Q <= 0` (réversible via `REV_STEP`) |
| `6'h09` | `EXTRACT_QUIRE` | `EXTRACT_QUIRE Rd` | `R[Rd] <= Posit(Q)` (arrondi RNE unique) |
| `6'h0A` | `RK4_STEP` | `RK4_STEP Rd, Rs1, Rs2` | `R[Rd] <= R[Rd] + (h/6)*(k1+2k2+2k3+k4)` (`h=R[Rs2]`, `k1..k4=R[Rs1..Rs1+3]`) |
| `6'h0B` | `EXT_OP` | `EXT_OP Rd, Rs1, Rs2, sub` | Appel vers `isa_extension_slot` (`sub = instr[5:0]`) |
| `6'h3E` | `REV_STEP` | `REV_STEP` | Recule l'horloge de 1 cycle |
| `6'h3F` | `HALT` | `HALT` | Met le cœur en pause (réversible via `REV_STEP`) |

*(L'assembleur web supporte également la pseudo-instruction `LOAD_P Rd, valeur` qui compile automatiquement tout littéral décimal, scientifique ou hexadécimal vers `LUI_P` + `ORI_P`.)*

---

## 4. Guide pas à pas : Ajouter une instruction dans `isa_extension_slot.sv`

Le module [rtl/isa_extension_slot.sv](rtl/isa_extension_slot.sv) permet à n'importe quel développeur d'ajouter ses propres opérateurs (physique, finance, cryptographie, traitement du signal) **sans toucher au cœur du processeur** (`quire_r1_top.sv`, `reversible_alu.sv`, `quire_accumulator.sv`).

### Étape 1 : Choisir un sous-opcode libre (`6'h03` à `6'h3F`)
Les sous-opcodes `6'h00` (`EXT_KINETIC_E`), `6'h01` (`EXT_COMPOUND_STEP`) et `6'h02` (`EXT_CRYPTO_MIX`) sont fournis comme exemples. Choisissez par exemple `6'h03` pour une norme euclidienne au carré $a^2 + b^2$.

### Étape 2 : Ajouter la branche `case` dans `rtl/isa_extension_slot.sv`
Ouvrez `rtl/isa_extension_slot.sv` et ajoutez votre logique combinatoire dans le bloc `case (ext_subop)` :

```systemverilog
// Exemple 6'h03 : Norme carrée ||(a, b)||^2 = a^2 + b^2
6'h03: begin
    ext_result = posit_add(posit_mul(op_a, op_a), posit_mul(op_b, op_b));
    ext_reg_we = 1'b1;
end
```

- **Entrées disponibles** : `op_a` (`R[rs1]`), `op_b` (`R[rs2]`), `quire_in` (vue lecture seule du Quire 512 bits).
- **Sorties** :
  - `ext_result` + `ext_reg_we = 1'b1` pour écrire le résultat dans `R[rd]`.
  - Optionnel : `ext_quire_next` + `ext_quire_we = 1'b1` si votre instruction met aussi à jour l'accumulateur Quire 512 bits.

### Étape 3 : Tester et inverser gratuitement
Appelez votre instruction avec `EXT_OP R3, R1, R2, 0x03` (ou via `enc_ext(4'd3, 4'd1, 4'd2, 6'h03)` en SystemVerilog).  
L'infrastructure `quire_r1_top` et `reversible_alu` enregistre automatiquement le delta XOR de votre instruction : **`REV_STEP` fonctionne immédiatement sans aucun code supplémentaire**.

*(Pour exposer le même sous-opcode dans l'émulateur web, ajoutez le `case` correspondant dans `evalExtension()` de `web/index.html`.)*

---

## 5. Simulation SystemVerilog (Icarus Verilog)

Pour lancer le banc d'essai léger sur un système équipé d'Icarus Verilog (`iverilog >= 11` avec support SystemVerilog `-g2012`) :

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

## 6. Simulateur Web Autonome & Déploiement GitHub Pages

Le fichier `web/index.html` reproduit le cœur cycle par cycle avec une précision bit-à-bit, sans dépendance externe ni étape de build :
- **Localement** : ouvrez directement `web/index.html` dans votre navigateur ou lancez `python3 -m http.server 8080 --directory web`.
- **Sur GitHub Pages** : poussez ce dépôt sur GitHub puis activez **Settings → Pages → Deploy from a branch** (ou publiez le contenu du dossier `web/` sur la branche `gh-pages`).
