# İDRAK BSD — 3 Hatlı Blueprint ve Mikro-Merdiven Yol Haritası

- **Son Güncelleme:** `2026-12-03 09:31:15`
- **DAG:** `{'total': 43, 'open': 19, 'reduced': 18, 'closed': 6, 'open_dynamic_leaves': 17}` | **Beklemedeki Klasik Düğüm:** `10` | **Aktif Rank ≥ 2 / Çekirdek Düğüm:** `8`

## Hat 1 — Hazır Lean 4 Altyapı Denetimi
- **[READY_IMPORT] Mathlib.NumberTheory.Height (local Lean 4.33.1) (150 bildirim):** Directly importable in bsd_v1_lean (Basic: 85, NumberField: 30, MvPolynomial: 25, Projectivization: 9, EllipticCurve: 1).
- **[PORT_CANDIDATE] MichaelStollBayreuth/EllipticCurves (Lean 4.37.0-rc1):** Complete sorry-free Mordell–Weil theorem, explicit 2-descent, 2-Selmer group, and local formal group; requires porting from v4.37.0-rc1 to v4.33.1.
- **[PORT_CANDIDATE] Local lean-grh corpus (RH.GRH + RH.Compact, Lean 4.35.0) (31244 bildirim):** Indexed locally (RH.GRH: 22131, RH.Compact: 9113) with Kisin, SelmerData, SiegelWeil.RallisInner, Weil.Seesaw, QuadraticTwist, Minkowski.

## Hat 1C — Aşağıdan-Yukarıya (Bottom-Up) Kapanabilir Mikro-Merdiven
- `OPEN` `ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP` (deneme=8): Finite meromorphic order has a punctured analytic Taylor normal form
- `OPEN` `SEED_WEAK_BSD_GIVEN_CONT_HIGHERRANKLEOR_STEP3` (deneme=8): Finite-kernel lattice rank estimate
- `OPEN` `ROOT_WEAK_BSD_DIRECT_STEP2_STEP3_STEP3` (deneme=11): Lattice extraction from a finrank lower bound
- `OPEN` `SEED_MORDELL_WEIL_FINITE_STEP2_STEP2` (deneme=11): Tate dyadic canonicalization
- `CLOSED` `SEED_MORDELL_WEIL_FINITE_STEP1_STEP2` (deneme=1): Finite two-quotient gives doubling representatives
- `CLOSED` `SEED_WEAK_BSD_GIVEN_CONT_ORDERONE_STEP1_STEP2` (deneme=1): Positive quadratic height forces infinite order
- `CLOSED` `SEED_WEAK_BSD_GIVEN_CONT_ORDERONE_STEP3` (deneme=1): Rank-one algebra for finitely generated abelian groups
- `CLOSED` `SEED_WEAK_BSD_GIVEN_CONT_ORDERZERO_KOLYVAGINTORSI_STEP1_STEP1_STEP1_STEP1_STEP3` (deneme=1): Abstract height descent from modulo-two finiteness
- `CLOSED` `SEED_WEAK_BSD_GIVEN_CONT_ORDERZERO_KOLYVAGINTORSI_STEP2` (deneme=1): Finite additive groups are pointwise torsion

## Hat 2 — Kilitli 3 Keşif & Çürütme Hattı (Rank ≥ 2)
### Track A — Kudla–Rallis Iterated Theta/Seesaw × Higher Gross–Zagier
- **Hedef:** Bridge central Taylor jet order q >= 2 to Néron–Tate Gram regulator and independent points.
- **Sayaç:** `37` aktif aday · `6` PROMISING · `6` PROVED · `53` mezarlık (REFUTED)
  - `[IDEA_3D3C497D]` **Torsion-Quotient Lattice Extraction via Finitely Generated PID Modules** (skor=85, skeptic=NEEDS_REFINEMENT, python=PASS, alan=4)
  - `[IDEA_45231775]` **Order-Cases Normal Form and Higher-Order Central Jet Vanishing for Meromorphic L-Series** (skor=85, skeptic=NEEDS_REFINEMENT, python=PASS, alan=3)
  - `[IDEA_E303E08D]` **TateDyadicHeightGeometricSeriesCanonicalization** (skor=75, skeptic=PROMISING, python=PASS, alan=3)
  - `[IDEA_03C03407]` **WithTop ℤ Order Trichotomy via Untop and Integer Dichotomy** (skor=75, skeptic=UNREVIEWED, python=PASS, alan=3)
  - `[IDEA_ARCH_01]` **Iterated Kudla-Rallis Theta Chains x Higher Gross-Zagier x Nekovar Selmer x ValueFamilies x HeightLe Cancellation** (skor=75, skeptic=PROMISING, python=PASS, alan=5)

### Track B — Dokchitser Parity × Quadratic Twist (ZeroFreeTwist) Rank-Drop Induction
- **Hedef:** Induct analytic/algebraic rank comparisons via effective Chebotarev twist families and explicit formulas.
- **Sayaç:** `14` aktif aday · `3` PROMISING · `2` PROVED · `17` mezarlık (REFUTED)
  - `[IDEA_C55BB598]` **Kolyvagin–Chebotarev–Selmer Parity Bridge for Analytic Rank One** (skor=75, skeptic=UNREVIEWED, python=PASS, alan=5)
  - `[IDEA_ARCH_04]` **GRH Mestre-Weil Explicit Formula x Punctured Meromorphic Jet x Spectral Trace x MinkowskiSecond** (skor=75, skeptic=PROMISING, python=PASS, alan=4)
  - `[IDEA_7BBFC3B1]` **Chebotarev-selected local Kummer conditions with Rallis–Seesaw rank propagation** (skor=45, skeptic=PROMISING, python=PASS, alan=5)
  - `[IDEA_E0082889]` **Meromorphic Regularization and Analytic Continuation Match for Weak BSD at s = 1** (skor=45, skeptic=NEEDS_REFINEMENT, python=PASS, alan=3)
  - `[IDEA_7B7A7368]` **Chebotarev–Selmer Jet Obstruction** (skor=45, skeptic=NEEDS_REFINEMENT, python=PASS, alan=4)

### Track C — Garrett Triple-Product p-adic L × Nekovář Selmer Complexes
- **Hedef:** Bound p-Selmer corank and extract Mordell–Weil lattice embeddings via derived Euler classes.
- **Sayaç:** `18` aktif aday · `4` PROMISING · `3` PROVED · `19` mezarlık (REFUTED)
  - `[IDEA_226BA3DF]` **Kato-Kolyvagin Kummer Devissage and Derived Bockstein Regulator Isomorphism for q >= 2** (skor=85, skeptic=NEEDS_REFINEMENT, python=PASS, alan=4)
  - `[IDEA_32CFF1AE]` **Kato-Kolyvagin Kummer Lattice Bound with Nekovar Selmer Complexes** (skor=85, skeptic=NEEDS_REFINEMENT, python=PASS, alan=4)
  - `[IDEA_ARCH_03]` **Garrett Triple-Product p-adic L-Functions x Elliptic Stark x Nekovar p-adic Heights x ReciprocityLaw** (skor=75, skeptic=PROMISING, python=PASS, alan=4)
  - `[IDEA_ARCH_05]` **Chabauty-Kim Non-Abelian Selmer x p-adic Hodge Kisin Charts x Finite-Kernel Integral Kummer Detector** (skor=75, skeptic=PROMISING, python=PASS, alan=3)
  - `[IDEA_ARCH_06]` **Bhargava-Shankar-Alpoge Average Selmer x Kudla-Millson SO(2,n) x Borcherds Lift x Stickelberger x Mordell-Weil** (skor=75, skeptic=PROMISING, python=PASS, alan=5)

## Sayısal Doğrulama Eğri Havuzu (Rank 0–4)
- `11a1` (N=11, rank=0), `37a1` (N=37, rank=1), `43a1` (N=43, rank=1), `389a1` (N=389, rank=2), `433a1` (N=433, rank=2), `5077a1` (N=5077, rank=3), `234446a1` (N=234446, rank=4)