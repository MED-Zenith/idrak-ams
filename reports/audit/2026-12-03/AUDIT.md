# BSD Korpus Denetimi — Salt-Okunur

- Tarih: 2026-12-03T19:28:38.768765
- Lean toolchain: `leanprover/lean4:v4.33.1`
- Mathlib rev: `v4.33.1`
- Denetim süresi: 946.7 sn
- Kaynak: `reports/bsd_dag/goal_dag.json` (43 düğüm)

> Bu denetim **salt-okunur**dur: hiçbir düğüm statüsü değiştirilmemiş,
> `BSD/Verified/` ve `goal_dag.json` dosyalarına dokunulmamıştır.

## A) Korpus modülleri (BSD/Verified/*.lean)

**34 PASS / 0 FAIL** (toplam 34)

## B) CLOSED düğümler (kernel tip kilidi)

**6 / 6 CLOSED düğüm kernel ile doğrulandı.**

| Düğüm | Modül | Teorem | Durum |
| --- | --- | --- | --- |
| `SEED_WEAK_BSD_GIVEN_CONT_ORDERZERO_TORSIONFINRANK` | `BSD.Verified.V_BSD_W0007_A00007_T1_507667` | `BSD.Verified.Attempt_BSD_W0007_A00007.torsion_finrank_zero` | PASS |
| `SEED_WEAK_BSD_GIVEN_CONT_ORDERZERO_KOLYVAGINTORSI_STEP2` | `BSD.Verified.V_BSD_W0032_A00032_T1_963543` | `BSD.Verified.Attempt_BSD_W0032_A00032.finite_addCommGroup_pointwise_torsion` | PASS |
| `SEED_WEAK_BSD_GIVEN_CONT_ORDERZERO_KOLYVAGINTORSI_STEP1_STEP1_STEP1_STEP1_STEP3` | `BSD.Verified.V_BSD_W0015_A00015_T2_565331` | `BSD.Verified.Attempt_BSD_W0015_A00015.abstract_height_descent` | PASS |
| `SEED_WEAK_BSD_GIVEN_CONT_ORDERONE_STEP3` | `BSD.Verified.V_BSD_W0031_A00031_T4_761207` | `BSD.Verified.Attempt_BSD_W0031_A00031.finrank_eq_one_of_finrank_le_one_of_exists_infinite_order` | PASS |
| `SEED_MORDELL_WEIL_FINITE_STEP1_STEP2` | `BSD.Verified.V_BSD_W0052_A00052_T2_724652` | `BSD.Verified.Attempt_BSD_W0052_A00052.finite_two_quotient_gives_doubling_representatives` | PASS |
| `SEED_WEAK_BSD_GIVEN_CONT_ORDERONE_STEP1_STEP2` | `BSD.Verified.V_BSD_W0048_A00048_T1_855744` | `BSD.Verified.Attempt_BSD_W0048_A00048.positive_quadratic_height_forces_infinite_order` | PASS |

## C) REDUCED düğümler (kernel indirgeme denetimi)

**18 kernel-checked / 0 mismatch** (toplam 18)

| Düğüm | İndirgeme teoremi | Çocuk | Durum |
| --- | --- | --- | --- |
| `ROOT_WEAK_BSD` | `BSD.Core.weak_bsd_of_continuation_and_order` | 2 | KERNEL_CHECKED |
| `SEED_WEAK_BSD_GIVEN_CONT` | `BSD.Verified.Attempt_BSD_W0002_A00002.weak_bsd_given_continuation_of_rank_comparisons` | 4 | KERNEL_CHECKED |
| `ROOT_WEAK_BSD_DIRECT` | `BSD.Verified.Attempt_BSD_W0020_A00020.weakBSDAll_of_analyticContinuation_and_rank_comparisons` | 3 | KERNEL_CHECKED |
| `SEED_MORDELL_WEIL_RAT` | `BSD.Verified.Attempt_BSD_W0012_A00012.mordell_weil_of_weak_mordell_weil_and_height_descent` | 3 | KERNEL_CHECKED |
| `SEED_MORDELL_WEIL_FINITE` | `BSD.Verified.Attempt_BSD_W0021_A00021.mordell_weil_finite_of_two_descent_and_height` | 2 | KERNEL_CHECKED |
| `SEED_WEAK_BSD_GIVEN_CONT_ORDERZERO` | `BSD.Verified.Attempt_BSD_W0003_A00003.weak_bsd_order_zero_of_kolyvagin_torsion` | 2 | KERNEL_CHECKED |
| `SEED_WEAK_BSD_GIVEN_CONT_ORDERONE` | `BSD.Verified.Attempt_BSD_W0022_A00022.weak_bsd_order_one_of_heegner_kolyvagin` | 3 | KERNEL_CHECKED |
| `SEED_WEAK_BSD_GIVEN_CONT_HIGHERRANKLEOR` | `BSD.Verified.Attempt_BSD_W0033_A00033.higher_rank_le_order_of_mw_and_kummer_lattice` | 3 | KERNEL_CHECKED |
| `SEED_WEAK_BSD_GIVEN_CONT_ORDERZERO_KOLYVAGINTORSI` | `BSD.Verified.Attempt_BSD_W0008_A00008.kolyvagin_torsion_of_finiteness` | 2 | KERNEL_CHECKED |
| `ROOT_WEAK_BSD_DIRECT_STEP2` | `BSD.Verified.Attempt_BSD_W0042_A00042.analyticOrder_le_rank_of_central_jet_gram` | 4 | KERNEL_CHECKED |
| `ROOT_WEAK_BSD_DIRECT_STEP3` | `BSD.Verified.Attempt_BSD_W0043_A00043.rank_le_order_of_order_zero_one_higher` | 3 | KERNEL_CHECKED |
| `SEED_MORDELL_WEIL_FINITE_STEP1` | `BSD.Verified.Attempt_BSD_W0044_A00044.weak_mordell_weil_finite_step1_of_kummer_selmer_descent` | 2 | KERNEL_CHECKED |
| `SEED_MORDELL_WEIL_FINITE_STEP2` | `BSD.Verified.Attempt_BSD_W0045_A00045.height_descent_of_naive_estimates_and_tate_limit` | 2 | KERNEL_CHECKED |
| `SEED_WEAK_BSD_GIVEN_CONT_ORDERONE_STEP1` | `BSD.Verified.Attempt_BSD_W0047_A00047.heegner_nontorsion_of_order_one` | 2 | KERNEL_CHECKED |
| `SEED_WEAK_BSD_GIVEN_CONT_ORDERONE_STEP2` | `BSD.Verified.Attempt_BSD_W0053_A00053.order_one_finite_generation_and_rank_bound` | 2 | KERNEL_CHECKED |
| `SEED_WEAK_BSD_GIVEN_CONT_HIGHERRANKLEOR_STEP2` | `BSD.Verified.Attempt_BSD_W0134_A00134.kato_kolyvagin_kummer_lattice_bound_of_central_jet` | 2 | KERNEL_CHECKED |
| `ROOT_WEAK_BSD_DIRECT_STEP2_STEP2` | `BSD.Verified.Attempt_BSD_W0057_A00057.normalized_punctured_central_jet_normal_form_of_inputs` | 2 | KERNEL_CHECKED |
| `ROOT_WEAK_BSD_DIRECT_STEP2_STEP3` | `BSD.Verified.Attempt_BSD_W0058_A00058.independent_points_of_jet_rank_bound` | 3 | KERNEL_CHECKED |

## D) Kökten erişilebilirlik

- `ROOT_WEAK_BSD` yürüyüşünde erişilen düğüm: 25 / 43
- Kök yolunda olan korpus modülü: **14 / 34**
- Kök yolunda olan CLOSED düğüm: **5 / 6**
- Yetim (kök yolunda olmayan) modül: **20**

  - `BSD.Verified.V_BSD_W0009_A00009_T2_887118`
  - `BSD.Verified.V_BSD_W0010_A00010_T1_421246`
  - `BSD.Verified.V_BSD_W0011_A00011_T1_155203`
  - `BSD.Verified.V_BSD_W0016_A00016_T1_216426`
  - `BSD.Verified.V_BSD_W0018_A00018_T1_954969`
  - `BSD.Verified.V_BSD_W0020_A00020_T1_113767`
  - `BSD.Verified.V_BSD_W0021_A00021_T1_720911`
  - `BSD.Verified.V_BSD_W0036_A00036_T2_794030`
  - `BSD.Verified.V_BSD_W0037_A00037_T1_118027`
  - `BSD.Verified.V_BSD_W0042_A00042_T4_124202`
  - `BSD.Verified.V_BSD_W0043_A00043_T1_479271`
  - `BSD.Verified.V_BSD_W0044_A00044_T4_46917`
  - `BSD.Verified.V_BSD_W0045_A00045_T3_536510`
  - `BSD.Verified.V_BSD_W0052_A00052_T2_724652`
  - `BSD.Verified.V_BSD_W0055_A00055_T1_724966`
  - `BSD.Verified.V_BSD_W0056_A00056_T1_158252`
  - `BSD.Verified.V_BSD_W0057_A00057_T1_478352`
  - `BSD.Verified.V_BSD_W0058_A00058_T3_86225`
  - `BSD.Verified.V_BSD_W0127_A00127_T1_551118`
  - `BSD.Verified.V_BSD_W0128_A00128_T3_582957`

Yetim CLOSED düğümler:
  - `SEED_MORDELL_WEIL_FINITE_STEP1_STEP2`

## Doğrulanamayanlar / dürüst sınırlar

- V5 (lean4checker olean replay) bu makinede kurulu degil -> SKIPPED; lakefile.toml'a dokunulmadi.
- Lean eszamanliligi OneDrive I/O kisiti nedeniyle 2 is parcacigi ile sinirlandi; her denetim ayri bir Lean surumuyle tek tek calistirildi.
- Korpus modulleri gecici dizinde yeniden derlendi; .lake icindeki derleme onbellegi (olean) bir kanit sayilmadi.
- CLOSED/REDUCED hedef tipleri DAG'daki lean_type / reduction_premises metinleridir; eslesmezse 'reduction_premises eslesmiyor' olarak raporlandi (string karsilastirmasi yapilmadi).
- Kokten erisilebilirlik DAG grafiginden (child_ids) statik olarak hesaplandi; kernel uzerinden bagimlilik dogrulamasi yapilmadi.
- Lean anonim example bildirimini modul verisine yazmadigi icin tip-kilit dosyasindaki example, ayni terimi tasiyan adlandirilmis __audit_example_replica uzerinden denetlenir; aksiyom kumesi birebir aynidir.

## Değişmezlik kanıtı (SHA-256)

- Taban manifesti: `C:\Users\cagla\OneDrive\Belgeler\GitHub\idrak\bsd-proje\ams\reports\audit\2026-12-03\pinned_manifest_baseline.json`
- Karşılaştırma: **0 değişiklik — 39 dosya birebir aynı**

| Dosya | Önce (baseline) | Sonra (denetim sonrası) | Durum |
| --- | --- | --- | --- |
