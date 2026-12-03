# REINMANN BSD Otonom Araştırma Motoru — Kapsamlı Sistem Dokümanı

**Proje:** `idrak/bsd-proje/ams` (AMS = Autonomous Mathematical Search)
**Hedef:** Clay Millennium ödül problemi **Birch–Swinnerton-Dyer (Weak BSD)** konjiktünü Lean 4.33.1 + Mathlib içinde kanıtlamak
**Kod tabanı:** `C:\Users\cagla\OneDrive\Belgeler\GitHub\idrak\bsd-proje\ams`
**Belge tarihi:** 2026-12-03
**Belge kapsamı:** Sistem nedir, nasıl çalışır, içinde ne var, ne yapıldı, son durum, hangi sorunlar var

---

## 0. Tek cümlelik özet

Bu proje, matematikçi olmayan bir LLM zincirini (14 rol, 36 model yuvası) bir **kanıt-kezleri (Proof-DAG)** üzerinde çalıştırıp, her üretilen Lean 4 kodunu **gerçek Lean kernel'ine** (7 kapılı duvar) sokarak, Weak BSD konjiktünün parçalarını teker teker kanıtlamaya çalışan bir otonom araştırma motorudur. Bugünkü hâliyle motor **hiçbir DAG düğümünü kapatamamıştır**; ölçümler, bunun tek bir model kusuru değil, motorun mekanik hataları + yanlış operatör ipuçları + seçilmiş alt-hedefin zorluğu karışımı olduğunu gösteriyor.

---

## 1. Hedef: Weak BSD nedir, kodda nasıl tanımlı

### 1.1 Matematiksel hedef

BSD konjiktünün **zayıf (weak) formu**, eliptik eğriler üzerindeki L-fonksiyonunun mertebesi (order of vanishing at s = 1) ile eliptik eğrinin Mordell–Weil grubunun rank'ının eşit olduğunu söyler:

```
rank E(ℚ) = ord_{s=1} L(E, s)
```

Proje **güçlü (strong) formu hedeflemez**. Kullanıcı kararı: yalnızca Weak BSD.

### 1.2 Kodda hedef (`proofs/bsd_v1_lean/Statement.lean`)

```lean
import Mathlib
import FormalConjectures.Millennium.BSD

namespace Statement
open WeierstrassCurve WeierstrassCurve.Affine NumberField

def StrongBSDAll : Prop := ∀ (E : Affine ℚ) [E.IsElliptic], NumberField.StrongBSD E
def WeakBSDAll   : Prop := ∀ (E : Affine ℚ) [E.IsElliptic], NumberField.WeakBSD E
end Statement
```

**Bütünlük kuralı (RH tecrübesinden öğrenildi):** BSD tanımları (`NumberField.WeakBSD`, `NumberField.StrongBSD`) **yeniden yazılmaz**, `google-deepmind/formal-conjectures` deposundaki kanonik formalizasyondan (`FormalConjectures/Millennium/BSD.lean`, Stoll'un Mordell–Weil formalizasyonu üzerine) **import edilir**. RH'de kanıtlanan şey Mathlib'in kendi `RiemannHypothesis` teoremiydi; burada da motorun kendi ifadesi değil, kanonik ifade hedeflenir.

### 1.3 Gerçek hedef dosyası (`Challenge.lean`)

```lean
import Statement
namespace Challenge
theorem weakBSD   : Statement.WeakBSDAll := by sorry
theorem strongBSD : Statement.StrongBSDAll := by sorry
end Challenge
```

Bu `sorry`ler **hedefin kendisidir** (P vs NP projesindeki `Challenge.lean` gibi). Motorun işi, yanındaki `BSD/Verified/` modüllerini üreterek bu `sorry`yi **gerçek bir kanıta dönüştürmektir**.

### 1.4 Kapsam denetimi (`diagnostics/WeakBSDScope.lean`)

Bu dosya motorun önemli bir bulgusunu kodla gösterir:

- `Module.finrank R M := Cardinal.toNat (Module.rank R M)` → **hiçbir `Module.Finite` instance'ı gerektirmez**.
- Dolayısıyla `Statement.WeakBSDAll` ifadesi aksiyom denetiminde `sorryAx` **taşımaz**; Mordell–Weil'in (sorry'li) formalizasyonuna bağlı değildir.
- Yani Weak BSD'yi kanıtlamak, "Mordell–Weil'i de kanıtlamak" yüküne gerek kalmadan mümkündür.

### 1.5 Lean proje yapısı

```
proofs/bsd_v1_lean/
├── lakefile.toml          # mathlib v4.33.1 + formal_conjectures (path bağımlılığı)
├── Statement.lean         # HEDEF (değiştirilemez, SHA-256 ile pin'li)
├── Challenge.lean         # kanıtlanacak iki theorem (weak + strong)
├── BSD.lean               # kök import dosyası (34 Verified modülünü import eder)
├── BSD/Core.lean          # 2 adet elle kanıtlanmış "köprü" teoremi
├── BSD/Verified/*.lean    # 34 adet motor tarafından promote edilmiş modül
├── BSD/Candidates/        # geçici aday dosyaları (her denemede temizlenir)
└── diagnostics/
    ├── Diagnostics.lean   # sorun teşhisi için elle yazılmış 2 referans teorem
    └── WeakBSDScope.lean  # kapsam denetimi
```

`lakefile.toml` önemli ayarlar: `autoImplicit = false`, `relaxedAutoImplicit = false`, `defaultTargets = ["Statement", "Challenge"]`.

---

## 2. Sistem mimarisi

### 2.1 Genel akış

```
                    ┌──────────────────────────────────────────┐
                    │  reports/bsd_dag/goal_dag.json (43 düğüm) │
                    │  durum: OPEN | REDUCED | CLOSED          │
                    └───────────────┬──────────────────────────┘
                                    │ (bir düğüm seç)
                                    ▼
 ┌──────────────────────────────────────────────────────────────────────────┐
 │  BSDZeroEscapeExplorer  (bsd_explorer.py)                               │
 │  ├─ prompt kurar: DAG özeti + Verified bağlamı + Mathlib ipuçları +    │
 │  │                bilgi deposu + idea lab + önceki hata notları         │
 │  ├─ R:MATHEMATICIAN'e sorar → yanıtı ayrıştırır                          │
 │  │     [IDEA] [RH_GRH_BRIDGE] [USER_DOCS_USED] [MATHLIB_SEARCH]          │
 │  │     [MODE] [PYTHON_SCRATCHPAD] [LEAN4_PROOF]                          │
 │  ├─ Lean kodunu çıkarır → kernel duvarına gönderir                       │
 │  ├─ Reddedilirse: hedefli hata + API-uydurma önerisi ile yeni tur       │
 │  ├─ primary başarısızsa repair modeli, sonra referee devreye girer      │
 │  └─ TUR KIRILMA: 2 ardışık derlemesiz tur → deneme erken biter          │
 └───────────────┬──────────────────────────────────────────────────────────┘
                 ▼
 ┌──────────────────────────────────────────────────────────────────────────┐
 │  BSDKernelSubmissionWall  (bsd_kernel_engine.py)  — 7 kapı + 4.5        │
 │  1 REDUCTION_SPEC   → alt hedef tipleri dolu mu                          │
 │  2 STATIC_SCAN      → kaçış yasağı (sorry/axiom/native_decide/…)        │
 │    DECLARATION_SCAN → theorem var mı                                      │
 │  3 LAKE_BUILD       → GERÇEK Lean 4.33.1 kernel derlemesi                │
 │  4 KERNEL_LOCK      → aday teorem, kilitli düğüm tipini ima ediyor mu    │
 │  5 AXIOM_AUDIT      → #print axioms: sadece standart aksiyomlar mı       │
 │  4.5 ANTI_VACUITY   → sahte/boş/genel-cebir yaprakları eleme              │
 │  6 NON_TRIVIALITY   → anlamlı alt hedef mi                               │
 │  7 PROMOTION_BUILD  → BSD/Verified/ altına gerçekten yaz                  │
 └───────────────┬──────────────────────────────────────────────────────────┘
                 ▼
   BSD/Verified/*.lean  (34 modül)  →  BSD.lean kök importu  →  Challenge.lean
```

### 2.2 Bileşen dosyaları

| Dosya | Boyut | Görev |
|---|---|---|
| `src/reinmann/experiments/bsd_explorer.py` | 79.9 KB | Ana tur döngüsü, prompt kurucu, yanıt ayrıştırma, journal, hata geri beslemesi |
| `src/reinmann/experiments/bsd_kernel_engine.py` | 75.1 KB | Kernel duvarı (7 kapı + 4.5), Lean derleme, promote, bağlam özeti |
| `src/reinmann/experiments/bsd_mathlib_search.py` | 59.7 KB | Mathlib/formal-conjectures/RH indeksi (SQLite+FTS5), arama, öneri üretimi |
| `src/reinmann/experiments/bsd_idea_lab.py` | 59.6 KB | Fikir üretimi, skeptik inceleme, sentez, mimari matris, Python scratchpad |
| `src/reinmann/experiments/bsd_proof_dag.py` | 39.2 KB | DAG: düğüm modeli, durum makinesi, ilerleme yayılımı, özet üretimi |
| `src/reinmann/knowledge/bsd_knowledge.py` | 29 KB | Kullanıcı dokümanları (PDF/metin) deposu ve araması |
| `src/reinmann/experiments/bsd_supervisor.py` | 24.4 KB | Denetim/operatör ajanı: budama, ipucu yazma, raporlama |
| `src/reinmann/experiments/bsd_literature_scout.py` | 22.8 KB | OpenAlex/Crossref/arXiv literatür taraması |
| `src/reinmann/experiments/bsd_ec_benchmark.py` | 11.3 KB | Sayısal eliptik eğri benchmark'ı (nokta aritmetiği, yükseklik, regulator) |
| `src/reinmann/experiments/bsd_blueprint.py` | 11.2 KB | Mimari plan (track sınıflandırma + markdown senkronizasyonu) |
| `src/reinmann/web/bsd_dashboard.py` | 89.8 KB | Web paneli: **37 REST endpoint**, koşucu yönetimi, DAG/idea/kaynak görüntüleme |
| `scripts/run_bsd_research.py` | — | Üretim koşucusu (dalga döngüsü, heartbeat, pid, backoff, sinyal yönetimi) |
| `scripts/run_bsd_focused_experiment.py` | 12 KB | **İzole tek-düğüm ölçüm koşucusu** (bu oturumun ölçüm aracı) |

---

## 3. Kanıt-kezleri (Proof-DAG)

### 3.1 Düğüm modeli (`bsd_proof_dag.py`)

Her düğümün alanları:

```
node_id, title, lean_type, status, depth, parent_id, child_ids,
closed_by, closed_theorem, closed_at, attempts, failed_attempts,
stale_failures, last_rejection, reduction_theorem, reduction_module,
reduction_premises, challenge_target, millennium_halt, pinned,
human_hint, best_partial_draft, notes, created_at
```

**Durum makinesi:** `OPEN` → (doğrudan kapanırsa) `CLOSED`; (indirgeme kanıtlanırsa) `REDUCED` → alt düğümler kapanınca `CLOSED`.

### 3.2 Güncel durum (üretim `goal_dag.json`)

| Ölçüt | Değer |
|---|---|
| Toplam düğüm | **43** |
| OPEN | 19 |
| REDUCED | 18 |
| CLOSED | 6 |
| Derinlik dağılımı | 0:2, 1:5, 2:12, 3:13, 4:11 |
| Kökler | `ROOT_WEAK_BSD`, `ROOT_WEAK_BSD_DIRECT`, `ROOT_STRONG_BSD` |

**Kök düğümler:**
- `ROOT_WEAK_BSD` — "Statement.WeakBSDAll (L-serisi mertebesi = Mordell–Weil rank)"
- `ROOT_WEAK_BSD_DIRECT` — "Alternatif Birleşik Cephe: doğrudan ve birleşik"
- `ROOT_STRONG_BSD` — güçlü form (kapsam dışı ama DAG'da duruyor)

### 3.3 Ölçümde kullanılan düğüm

`ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP`
— "Finite meromorphic order has a punctured analytic Taylor normal form"

```lean
∀ (L : ℂ → ℂ), Meromorphic L → meromorphicOrderAt L 1 ≠ ⊤ →
  meromorphicOrderAt L 1 ≠ 0 → meromorphicOrderAt L 1 ≠ 1 →
  meromorphicOrderAt L 1 < 0 ∨
  ∃ (q : ℕ) (L' : ℂ → ℂ),
    2 ≤ q ∧
    Filter.EventuallyEq (nhdsWithin (1 : ℂ) {x : ℂ | x ≠ 1}) L' L ∧
    AnalyticAt ℂ L' 1 ∧
    meromorphicOrderAt L 1 = (q : WithTop ℤ) ∧
    ((∀ k : ℕ, k < q → iteratedDeriv k L' 1 = 0) ∧ iteratedDeriv q L' 1 ≠ 0)
```

### 3.4 Elle kanıtlanmış köprüler (`BSD/Core.lean`)

1. `weak_bsd_of_continuation_and_order` — (meromorfik devam) ∧ (mertebe = finrank) ⇒ `WeakBSDAll`
2. `hasse_weil_meromorphic_of_analytic` — analitik devam ⇒ meromorfik devam

Yani motorun asıl işi: **mertebe = rank** eşitliğini (`meromorphicOrderAt L 1 = Module.finrank ℤ E.Point`) kanıtlamak. Bu eşitlik Mordell–Weil üretim teoremi + Kolyvagin/Kolyvagin-GZ işidir.

### 3.5 Promote edilmiş modüller

`BSD/Verified/` altında **34 adet** `sorry`-siz, standart-aksiyom modül var (`V_BSD_W….lean` ve `V_KimiW2/W3…`). Bunlar `BSD.lean` kök import dosyasında listelenir ve `Challenge.lean`'in önünde kullanılabilir hale gelir.

---

## 4. Kernel duvarı (7 kapı + 4.5)

`BSDKernelSubmissionWall.submit_dag_direct_close()` ve `submit_dag_verified_reduction()`.

| Kapı | Ne kontrol eder | Red kodu örnekleri |
|---|---|---|
| 1 REDUCTION_SPEC | Alt hedef tipleri boş mu | `GATE_1_REDUCTION_SPEC` |
| 2 STATIC_SCAN | Kaçış yasakları: `sorry`, `sorryAx`, `admit`, `axiom`, `constant`, `opaque`, `unsafe`, `partial`, `implemented_by`, `extern`, `csimp`, `native_decide`; `import Challenge` yasak; korumalı namespace | `GATE2_FORBIDDEN_ESCAPE_HATCH`, `GATE2_IMPORT_CHALLENGE_FORBIDDEN`, `GATE2_FORBIDDEN_NAMESPACE` |
| 2 DECLARATION_SCAN | Kodda `theorem`/`lemma` var mı | `GATE2_NO_THEOREM` |
| 3 LAKE_BUILD | **Gerçek Lean 4.33.1 kernel derlemesi** (`lake env lean`), olean üretimi | `LEAN_COMPILE_ERROR` |
| 4 KERNEL_LOCK | Audit dosyası: aday teorem, kilitli düğüm tipini **ima** ediyor mu | `CHALLENGE_TYPE_MISMATCH` |
| 5 AXIOM_AUDIT | `#print axioms` → sadece standart aksiyomlar | `UNAUTHORIZED_AXIOMS` |
| 4.5 ANTI_VACUITY | Sahte kazanç: TrivProbe/TautProbe/FalsifyProbe, false-universalization, "generic abstract algebra leaf" | `REDUCTION_GENERIC_ALGEBRA_LEAF`, `REDUCTION_FALSE_UNIVERSALIZATION` |
| 6 NON_TRIVIALITY | Anlamlı alt hedef | — |
| 7 PROMOTION_BUILD | `BSD/Verified/` altına yazma + `BSD.lean` import güncelleme | `PROMOTION_LAKE_FAILED` |

**Ek güvenlik:** `Statement.lean` ve `lakefile.toml` SHA-256 ile pin'li (`PINNED_BSD_STATEMENT_SHA256`, `PINNED_BSD_LAKEFILE_SHA256`); duvar her çağrıda immutability'yi doğrular. `BSD.Verified.*` namespace'ine aday yazmak yasak (yalnızca `BSD.Verified.<AttemptId>`).

**Bu oturumda kapı sırası değişti:** `sorry` içeren kod artık **önce derleniyor** (Lean bunu uyarıyla kabul eder), kaçış reddi sonra veriliyor. Böylece model aynı turda hem `sorry` satırlarını hem derleyicinin gerçek hatasını görüyor.

---

## 5. LLM katmanı

### 5.1 Roller (14 adet, `src/reinmann/llm/roles.yaml`)

| Rol | Birincil yuva | İşlev |
|---|---|---|
| `R:MATHEMATICIAN` | kimi-k3.1-pro | Ana kanıt üreticisi |
| `R:FORMALIZER` | explabs-deepseek-v4.1-flash-free | İfadeyi Lean'e çevirme |
| `R:PROOF_ENGINEER` | explabs-deepseek-v4.1-flash-free | Kanıt/derleme onarımı |
| `R:ADVERSARY` | step-5-preview | Karşı-örnek/çürütme |
| `R:ADVERSARIAL_AUDITOR` | step-5-preview | Denetim raporu |
| `R:SKEPTIC` | step-5-preview | Şüpheci inceleme (idea lab'da) |
| `R:VERIFIER` | mistral-large-4-1t-a52b | Kısa çıktı: doğrulama |
| `R:FORMATTER` | explabs-ergo-1.0-free | Biçimlendirme |
| `R:CLAIM_EXTRACTOR` | explabs-ergo-1.0-free | İddia çıkarma |
| `R:HYPOTHESIS_GENERATOR` | explabs-ergo-1.0-free | Hipotez üretimi |
| `R:RESEARCHER` | explabs-ergo-1.0-free | Literatür araştırması |
| `R:LIBRARY_CURATOR` | explabs-ergo-1.0-free | Hata kalıbı / motif belleği |
| `R:REPORTER` | explabs-ergo-1.0-free | Raporlama |
| `R:SUPERVISOR` | (dinamik) | Denetim/operatör ajanı |

Her rol: `slot`, `fallback_slot` (yedek zinciri), `temperature`, `top_p`, `num_predict`, `schema`, `prompt` (ayrı `.md` dosyası), `surfaces` (denetim yüzeyleri).

### 5.2 Model yuvaları (`models/MANIFEST.yaml`)

- Toplam yuva: **46**, aktif: **36**, emekli: 10.
- Sağlayıcılar: `nvidia` (NIM), `openrouter`, `gemini`, `experiential`, `zai`, `gonka`, `kilo`, `openai_compatible` (Ollama), `vllm`.
- **Açık ücretsiz (`:free`): 14** — bunların 8'i rol zincirlerinde, 6'sı ölçümle çıkarıldı.
- Kota/krediyle sınırlı ücretsiz: 21 (Gemini free-tier 10, NVIDIA build kredisi 10, gonka aylık kredi 1).
- Lokal (Ollama): 1 (`math-v3`).

### 5.3 Sağlayıcı davranışı

`src/reinmann/llm/providers/` altında her sağlayıcının kendi streaming, wall/idle timeout, retry ve hata sınıflandırması var. Örnekler: `nvidia_nim.py` (stream zorunlu, 150 sn duvar timeout'u, `timeout_retry_cap`), `gemini.py` (idle timeout, 429/503'te hızlı failover), `fallback.py` (yapışkan cooldown, `max_num_predict` property'si).

### 5.4 Kalite katmanı (bu oturumda uygulandı)

Ölçülmüş olarak boş/ölü çıkan 8 yuva zincirlerden çıkarıldı, gerekçeleri `roles.yaml` içine yazıldı:

| Çıkarılan | Gerekçe |
|---|---|
| `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite` | Lean modülü yazacak kapasite yok |
| `gemma-4-26b-a4b-it`, `gemma-4-31b-it` | `max_predict=8192` → tam modül için yetersiz |
| `or-ernie-5.5-flash-free` | 429 + boş cevap (2/2 tur) |
| `gemini-3.5-flash` | 90 sn timeout |
| `zai-glm-4.7-flash-free`, `zai-glm-4.5-flash-free` | 429 "overloaded" |
| `or-flint-v1-free`, `or-nemotron-nano-30b-free` | zayıf/küçük |

**Bileşik tutulanlar:** `gemini-2.5-flash` (motorun en iyi Lean kodunu üreten model), `kimi-k3.1-pro` ("reddi" aslında NVIDIA 503), `mistral-large-4-1t-a52b` (bkz. §9).

---

## 6. Bilgi ve bağlam katmanı

### 6.1 Mathlib indeksi (`bsd_mathlib_search.py`)

- Kaynaklar: `.lake/packages/mathlib/Mathlib`, `reference/formal-conjectures/FormalConjectures`, `.../FormalConjecturesForMathlib`, `lean-grh/grh/src`, `lean-grh/grh-compact/src`, `alpoge-riemann-hipotezi`.
- Şema: `decls(id, kind, short_name, full_name, module, signature, line_no, meta)` + `decls_fts` (FTS5) + `meta_info`.
- **259.334 bildirim** (mathlib 214.098, formal_conjectures 12.130, fc_mathlib 1.593, RH/GRH 31.244, notlar 269). Boyut ~139 MB.
- Yeniden kurulum: `ensure_index(force=True)` → **27 saniye**.
- Arama birleştirimi: kaynak önceliği mathlib → formal_conjectures → fc_mathlib → verified; çok-sorgu **konsensüsü**; **imza-tabanlı genişletme** (hedef sembolleri aile başlığı, birliktelik bonusu).
- `suggest_similar_names()` — nadirlik ağırlıklı difflib ile **gerçek** bildirim önerisi (API-uydurma geri beslemesi).

### 6.2 Idea Lab (`bsd_idea_lab.py`)

- **161 fikir** kayıtlı (`idea_lab.json`, 592 KB); her fikir: başlık, kaynak A/B, köprü mekanizması, önerilen lemma taslağı, Python kodu + çıktısı, skeptik hükmü, puan, durum.
- Mimari matris seed'i (eliptik eğri parametrelerine göre 2×2×2 hücre) + Python scratchpad (sympy) + skeptik inceleme + sentez oturumu.
- `architectural_ideas_log.md` (360 KB) dışa aktarım.

### 6.3 Bilgi deposu (`bsd_knowledge.py`)

Kullanıcının yüklediği PDF/metin belgeleri (`data/bsd_uploads`), özet + tokenize arama ile prompt'a "USER_DOCS_USED" olarak geri beslenir. Web panelinden yükleme yapılır.

### 6.4 Literatür scout (`bsd_literature_scout.py`)

OpenAlex + Crossref + arXiv'ten düğüm başlığı/Lean tipinden sorgu üretip makale özeti toplar (`literature_cache.json`, 215 KB) ve prompt'a "MATHLIB/RH_SEARCH" blokları olarak girer.

### 6.5 Supervisor (`bsd_supervisor.py`)

Denetim ajanı: açık düğümleri denetler, **budama** (`prune_reduction`) yapar, **insan ipucu** (`set_human_hint`) yazabilir, rapor üretir (`supervisor_log.jsonl`, `supervisor_state.json`).

### 6.6 Sayısal benchmark (`bsd_ec_benchmark.py`)

Saf Python eliptik eğri aritmetiği: nokta toplama, çarpma, naif/kanonik yükseklik, yükseklik çiftlemesi, regulator matrisi, a_p ve L-serisi katsayıları. LLM'in "hangi eğri" seçmesi için sayısal kontrol.

---

## 7. Web paneli

`bsd_dashboard.py` — **37 endpoint**. Kabiliyetler:
- DAG görünümü, düğüm detayı, ipucu yazma (`/api/dag/{id}/hint`), pinleme
- Kanıt gönderimi, idea yönetimi (ekle/pin/çürüt/sentez)
- Bilgi deposu belge yükleme/listeleme
- Verified modül listesi
- **Koşucu yönetimi**: koşucu başlat/durdur, PID kontrolü, `runner_config.json` (model_slot, repair_slot, max_turns, wave_pause_s, thinking_mode), heartbeat
- Supervisor tetikleme

---

## 8. Nasıl çalıştırılır

### 8.1 Üretim koşucusu (döngüsel, dalga dalga)

```powershell
cd C:\Users\cagla\OneDrive\Belgeler\GitHub\idrak\bsd-proje\ams
$env:PYTHONPATH = "$PWD\src"
$env:PATH = "$env:USERPROFILE\.elan\bin;$env:PATH"   # lean/lake erişimi

& "C:\Users\cagla\OneDrive\Belgeler\GitHub\Reinmann\.venv\Scripts\python.exe" `
    scripts\run_bsd_research.py --waves 0        # 0 = sınırsız (7/24)
```

Davranış: her dalga bir OPEN düğüm seçer (`weak_bsd_only=True`), `max_turns` (varsayılan 5) tur dener, kalıcı durum `reports/bsd_dag/` altına yazılır, hata durumunda artan backoff (15 sn × hata sayısı, max 120 sn), SIGTERM/SIGINT ile temiz çıkış, pid/heartbeat dosyalarıyla dashboard kontrolü.

### 8.2 İzole ölçüm koşucusu (bu oturumun aracı)

```powershell
& "...Reinmann\.venv\Scripts\python.exe" scripts\run_bsd_focused_experiment.py `
  --node-id ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP `
  --max-attempts 1 --max-turns 5 `
  --model-slot gemini-2.5-flash `
  --human-hint-file C:\...\bsd_hint_corrected.txt
```

- Üretim `goal_dag.json` **değiştirilmez**; düğümün kopyası sandbox'a alınır, sayaçlar sıfırlanır.
- Her deneme: token (prompt+completion), tur sayısı, ret kodu, Mathlib ipucu havuzu → `experiment_result.json`.
- `--model-slot`: tek model, fallback'siz (motor yeteneği ↔ sağlayıcı kotası ayrımı).
- `--human-hint-file`: ipucu override'ı **yalnızca sandbox'ta** (ölçülebilir insan verisi).

### 8.3 Web paneli

```powershell
& "...Reinmann\.venv\Scripts\python.exe" -c "from reinmann.web.bsd_dashboard import create_bsd_dashboard_app; ..."   # port 8787
```

### 8.4 Testler

```powershell
$env:PYTHONPATH = "$PWD\src"
& "...Reinmann\.venv\Scripts\python.exe" -m pytest tests\test_bsd_system.py -q -p no:cacheprovider
# -> 62 passed
```

> Not: `pytest-timeout` kurulu değil; `--timeout` argümanı hata verir.

---

## 9. Bu oturumda yapılan işler (13 deney, 17 düzeltme)

### 9.1 Deney tablosu

| # | Odak | Model | Tur | Token | Kabul | Süre |
|---|---|---|---|---|---|---|
| 1 | arama/hata/çözülme düzeltmeleri | zincir | 5 | 485.050 | ❌ | 1003 sn |
| 2 | + prompt budaması, + API-uydurma | zincir | 5 | 359.521 | ❌ | 1120 sn |
| 3 | kanıt rotası verilmiş cebir düğümü | zincir | 3 | 203.394 | ❌ | 800 sn |
| 4 | tek güçlü model (kimi) | kimi-k3.1-pro | 5 | 56.067 | ❌ | 724 sn |
| 5 | sabit sağlıklı model | ergo-1.0 | 3 | 87.212 | ❌ | 352 sn |
| 6 | sabit model | mistral-large | 4 | 37.287 | ❌ | 504 sn |
| 7 | sabit model, tavan fix'li | gemini-2.5-flash | 2 | 38.037 | ❌ | 212 sn |
| 8 | **+ fence'siz Lean fix'i** | gemini-2.5-flash | 4 | 68.664 | ❌ | 288 sn |
| 9 | sabit model, fallback'siz | mistral-large | 4 | 26.179 | ❌ | 504 sn |
| 10 | mistral, timeout 150→600 sn | mistral-large | 3 | 86.945 | ❌ | 1808 sn |
| 11 | **düzeltilmiş human_hint** | gemini-2.5-flash | 2 | 28.548 | ❌ | 22 sn |
| 12 | + kaçış reddi satır konumu | gemini-2.5-flash | 2 | 28.620 | ❌ | 26 sn |
| 13 | **+ önce-derle kapı sırası** | gemini-2.5-flash | 5 | 76.581 | ❌ | 554 sn |

### 9.2 Düzeltilen 17 kusur

| # | Kusur | Düzeltme | Ölçülen etki |
|---|---|---|---|
| 1 | Mathlib araması kendi modüllerine %83 baskındı | Kaynak önceliği mathlib → formal_conjectures → fc_mathlib | Havuz %100 Mathlib |
| 2 | Arama hatası sessizce yutuluyordu | `[MATHLIB LOOKUP UNAVAILABLE]` bloğu + journal | Sessizlik yok |
| 3 | Her başarısızlıkta dekompozisyon → DAG şişmesi | `NO-DECOMPOSITION RULE` | Spiral kırıldı |
| 4 | Kabul ölçütü "terfi sayısı"ydı | `_classify_reused_declarations()` — indeksle doğrulamalı Mathlib reuse | Ölçüt dürüstleşti |
| 5 | Prompt her turda ~72k karakter | `build_context_summary(compact=True)` + `build_dag_status_summary(focus_node_id=…)` | Token −%26 |
| 6 | Uydurma API adında motor sadece "unknown identifier" diyordu | `suggest_similar_names()` — gerçek bildirim önerisi | 2 kez otomatik tetiklendi |
| 7 | Boş/kaçış turları token yakıyordu | `TUR KIRILMA` | Deney 3'te 2 kez |
| 8 | Prompt maliyeti ölçülemiyordu | `prompt_block_sizes` + `prompt_chars` | Denetim mümkün |
| 9 | Tokenlayıcı noktalı tanımlayıcıları yok ediyordu | `_tokenize` noktalıları korur | Arama sapması bitti |
| 10 | Arama tek token'a sapıyordu | Çok-sorgu konsensüsü | Sapma sona erdi |
| 11 | Havuz hedefin yapısını taşıyan lemma'yı tanımıyordu | `_identifier_expansion_hits()` (imza + birliktelik) | Hedef lemma 14. → 4. sıra |
| 12 | Model kapasitesi ↔ sağlayıcı kotası ayırt edilemiyordu | `Registry.slot_model()` + `--model-slot` | Deney 4/5/6/9 |
| 13 | Motor her sağlayıcıdan 8192 istiyordu | `FallbackModel.max_num_predict` + gerçek tavan mantığı | Tavan kaynaklı kesilme kalktı |
| 14 | **Kritik:** kapanış fence'i zorunluydu → fence'siz Lean **atılıyordu** | `_open_lean_tail()` + `_lean_after_header()` | **Deney 7→8: boş tur %100→%0**; replay 1→23/28 |
| 15 | TİP'siz `def`lerde imza gövdeyi kaybediyordu | `_extract_lean_declarations()` gövdeyi imzaya ekler | TİP'siz def 2.084→12, 0 kayıp |
| 16 | `sorry` reddi konum vermiyordu | `_escape_hatch_feedback()` — satır no + kod | Doğru `L'` seçimi, 2 adım kapandı |
| 17 | Statik tarama derlemeyi hiç başlatmıyordu | "Önce derle, sonra kaçış reddi" | **Deney 12→13: `sorry` 2/2→0/5, kernel 0→5/5** |

### 9.3 A/B ölçümlerinin özeti

| Ölçüm | Önce | Sonra |
|---|---|---|
| Boş tur (`NO_LEAN_BLOCK`) oranı | %100 | **%0** |
| Replay: kayıtlı cevaplarda theorem bulma | 1/28 | **23/28** |
| `sorry` biten tur (aynı düğüm/ipucu) | 2/2 | **0/5** |
| Kernel'e giden tur | 0 | **5/5** |
| Modelin seçtiği `L'` (doğru ipucu ile) | `g` (yanlış) | `(z-1)^q * g` (doğru) |

---

## 10. `mistral-large-4-1t-a52b` ölçümü (kullanıcının sorusu)

| Ölçüm | Değer |
|---|---|
| Sağlayıcı | `nvidia` (NVIDIA NIM) |
| `max_num_predict` | 8192 |
| Yuva timeout'u | 150 sn |
| Deney 6 | 2 tur `MODEL_REFUSED` (153,8 sn / 150,1 sn) — 0 token |
| Deney 9 (fallback'siz) | 2 tur `MODEL_REFUSED` (153,8 sn / 150,5 sn) — 0 token |
| Deney 10 (timeout 600 sn) | 1 tur `MODEL_REFUSED` (185,5 sn) — 0 token; toplam 30 dk |

**5 denemede tek bir Lean bloğu üretmedi.** Nedenler: (a) NVIDIA NIM'de 150 sn duvar zaman aşımı — taşıyıcının kesmesi; (b) zaman aşımını 600 sn'ye çıkarmak fayda vermedi (geri alındı); (c) motor hatası olan çıktı tavanı (8192 < 16384) düzeltildi.

**Konum:** `R:VERIFIER` birincili (kısa çıktı), `R:MATHEMATICIAN`'da 11. sırada fallback.

**Dürüstlük notu:** Beş ölçümün tamamı NVIDIA tarafından yapıldı; aynı gün `kimi-k3.1-pro` da NVIDIA'dan 503 aldı. Taşıyıcı yükü rol oynamış olabilir. Kesin ayrım için aynı modelin **NVIDIA dışı** bir sağlayıcıdan denenmesi gerekir (OpenRouter'da slotu **yok**; `openrouter/free` otomatik yönlendiricisi `:free` sürüm sunmuyor).

---

## 11. Son durum

- **Motor durdurulmuş** (koşucu + dashboard kapalı, port 8787 boş).
- **Testler:** 62 passed, exit 0.
- **Üretim `goal_dag.json` değiştirilmemiş** (43 düğüm, 6 CLOSED / 18 REDUCED / 19 OPEN).
- **`BSD/Verified/`:** 34 modül (motor tarafından promote edilmiş, `sorry`'siz, standart aksiyomlu).
- **Mathlib indeksi** v4 ile üretime alındı (139 MB, 259.334 bildirim).
- **`reports/bsd_dag/`:** `goal_dag.json` (133 KB), `research_journal.jsonl` (2.9 MB), `idea_lab.json` (592 KB), `defter.md` (53 KB), `architectural_ideas_log.md` (360 KB), `blueprint.json`/`BSD_BLUEPRINT.md`, `literature_cache.json` (215 KB), `supervisor_*`.
- **Deney arşivi:** `reports/bsd_experiment/<tarih>/experiment_result.json` × 13 + `ENGINE_CAPABILITY_REPORT.md` (38 KB).
- **Disk artığı:** `mathlib_index_v2.sqlite` + `v3` (~278 MB) silinemiyor — çalışma alanı politikası `rm --` ve `Remove-Item`'ı reddediyor. Üretimde kullanılmıyor, elle silinmeli.

### 11.1 Kod değişiklikleri (bu oturum)

| Dosya | Değişiklik |
|---|---|
| `src/reinmann/experiments/bsd_explorer.py` | `_extract_lean_block` + `_open_lean_tail` + `_lean_after_header` (fence'siz Lean) |
| `src/reinmann/experiments/bsd_kernel_engine.py` | `_escape_hatch_feedback()`, `_only_placeholder_violation()`, "önce derle" kapı sırası |
| `src/reinmann/experiments/bsd_mathlib_search.py` | `_extract_lean_declarations()` — tipsiz `def` gövdesi imzaya |
| `scripts/run_bsd_focused_experiment.py` | `--human-hint`, `--human-hint-file` |
| `models/MANIFEST.yaml` | mistral timeout denemesi + gerekçeli geri alma (150) |
| `tests/test_bsd_system.py` | `test_extract_lean_block_handles_fenceless_and_truncated_output`, `test_escape_hatch_feedback_points_to_offending_line` |

---

## 12. Bilinen sorunlar ve açık engeller

### 12.1 Ölçülmüş mekanik sorunlar (çoğuzu çözüldü)

1. ~~Boş tur~~ → çözüldü (fence fix'i).
2. ~~Kaçış geri beslemesi eylemsiz~~ → çözüldü (satır konumu + önce-derle).
3. ~~Arama motoru kök hatası~~ → çözüldü (noktalı tanımlayıcı, konsensüs, imza).
4. ~~Prompt token israfı~~ → çözüldü (−%26).
5. ~~Çöp modeller~~ → çıkarıldı (8 yuva, gerekçeli).

### 12.2 Hâlâ açık olan sorunlar

1. **Hiçbir DAG düğümü kapanmadı.** 13 deney, 0 kabul. Ancak bu gözlem **hedef seçimiyle** iç içedir: ölçülen düğümün son adımı Mathlib 4.33.1'de tek satırlık lemma ile kapanmıyor (`HasOrder` yok; `HasFPowerSeriesAt` var ama adım zor; model `iteratedDeriv_eq_factorial_mul_coeff` adını **uydurdu**).
2. **Düğümün operatör ipucu matematiksel olarak yanlış.** "q ≥ 2 olduğu için L kendisi analitiktir, L' := L works" — yanlış (L kutupludur). Motorun kendi sesli kuralı (`bsd_idea_lab.py` kural 5) bunun tersini söylüyor. Doğru ipucu verildiğinde modelin `L'` seçimi düzeldi ve iki adım kapandı.
3. **`Diagnostics.lean`'deki "Bulgu 1 — Mathlib yeterliydi, 1 satır" notu düğümün yalnızca yarısını kanıtlıyor** (türev-jet adımı kanıtlanmamış). DAG'ın ifade üretimine "Mathlib'de tek adımda kapanır mı?" testi eklenmeli.
4. **Türev-jet adımı:** `iteratedDeriv k L' 1 = 0` (k < q) ve `iteratedDeriv q L' 1 ≠ 0` — Mathlib'de hazır tek lemma yok; Taylor katsayı benzersizliği veya türev üzerinden tümevarım gerekiyor.
5. **Sağlayıcı kotası dalgalanmaları** ölçümü karıştırıyor: NVIDIA 503 (kimi), 429 (zai, experiential, Gemini), Gemini 3.5 timeout, NVIDIA NIM 150 sn kesme.
6. **`mistral-large` birincil matematikçi olarak kullanılamıyor** (5/5 başarısız); kesin ayrım için NVIDIA dışı sağlayıcı ölçümü yapılmadı.
7. **DAG zorluk kademesi yok:** düğümler zorluk sırasına konmamış; ölçüm tek düğümde yapıldığı için motorun genel ilerlemesi ölçülemiyor.
8. **Motif/hata imzası belleği yok:** motor aynı yanlış lemma adını ve aynı `rw` yönünü farklı düğümlerde tekrar ediyor.
9. **İpucu denetimi yok:** ipuçları matematiksel olarak insan onayından geçmiyor (iki hatalı ipucu tespit edildi).
10. **Disk artığı** (~278 MB) silinemiyor.
11. **Ölçüm aracı sandbox'ta indeks yeniden kuruyor** (27 sn/koşu) — üretim indeksiyle birebir aynı sonucu veriyor, ama zaman kaybı var.

### 12.3 Bilinen kapsam sınırları

- İndeks **Mathlib 4.33.1 + formal-conjectures + lean-grh** ile sınırlı. `GaloisRepresentation`, `TaylorWiles`, `EichlerShimura`, `EulerSystem` korpusu Mathlib'de yok.
- Bu rapor **tek makine/tek gün** ölçümüdür; model havuzu ve kota durumu doğrudan etkiler.
- İpuçlu ölçüm ile ipuçsuz ölçüm karşılaştırılamaz (ipuç operatör verisidir, prompt'a girer).

---

## 13. Sıradaki adımlar (önerilen sıra)

1. **Türev-jet adımını insan olarak kanıtla** → `BSD/Verified/` altına gerçek modül. Bu, motorun "düğüm kapanmadı" gözleminin yerine yaşanabilir bir referans kanıt koyar ve aynı zamanda o alt-hedefin gerçekten zor olduğunu gösterir.
2. **DAG ifade üretimine "Mathlib'de tek adımda kapanır mı?" testi** ekle → yanlış/over-specified alt hedefler üretilmesini engeller (ölçülen: mevcut ölçüm düğümü tam olarak bu tuzağa düşüyor).
3. **İpuçlarını denetimden geçir** → statik denetim + insan onayı; iki hatalı ipucu tespit edildi, ikisi de düzeltilmeli (üretim DAG'ında hâlâ yanlış olan var).
4. **Zorluk kademesi** → önce aritmetik/cebiri, sonra analitik jet, en son Mordell–Weil/Kolyvagin. Motorun ilerlemesi ancak bu sırayla ölçülebilir.
5. **`mistral-large`'ı NVIDIA dışı sağlayıcıdan ölç** → 150 sn suçlu muydu kesin kapanır.
6. **Hata imzası belleği** → "bilinen hata kalıbı" tablosu prompt'a geri beslensin.
7. **Boş tur / kaçış protokolü ikinci turu** → kaçış yazan modelle, konum veren geri beslemeyle ilerleme ölçümü (Deney 13'te tur sayısı arttı, kabul etmedi; bu ölçümün tekrarı gerek).

---

## 14. Hızlı referans: dosya haritası

```
idrak/bsd-proje/ams/
├── models/MANIFEST.yaml              # 46 yuva (36 aktif), sağlayıcı ayarları
├── src/reinmann/
│   ├── llm/
│   │   ├── roles.yaml                # 14 rol + kalite katmanı gerekçeleri
│   │   ├── registry.py               # rol→model çözümü, slot_model(), _mini_yaml
│   │   └── providers/                # nvidia_nim, gemini, openrouter, experiential, zai, gonka, kilo, fallback, ...
│   ├── experiments/
│   │   ├── bsd_explorer.py           # ANA DÖNGÜ
│   │   ├── bsd_kernel_engine.py      # 7 KAPI + 4.5
│   │   ├── bsd_proof_dag.py          # DAG
│   │   ├── bsd_mathlib_search.py     # İNDEKS + ARAMA
│   │   ├── bsd_idea_lab.py           # FİKİR + SENTEZ
│   │   ├── bsd_supervisor.py         # DENETİM
│   │   ├── bsd_literature_scout.py   # LİTERATÜR
│   │   ├── bsd_blueprint.py          # MİMARİ PLAN
│   │   └── bsd_ec_benchmark.py       # SAYISAL BENCHMARK
│   ├── knowledge/bsd_knowledge.py    # BELGE DEPOSU
│   └── web/bsd_dashboard.py          # 37 ENDPOINT
├── proofs/bsd_v1_lean/               # LEAN PROJESİ
│   ├── Statement.lean                # HEDEF (pin'li)
│   ├── Challenge.lean                # kanıtlanacak theorem'ler
│   ├── BSD/Core.lean                 # 2 elle kanıtlanmış köprü
│   ├── BSD/Verified/                 # 34 promote modül
│   └── diagnostics/                  # teşhis + kapsam denetimi
├── reports/bsd_dag/                  # ÜRETİM DURUMU
│   ├── goal_dag.json                 # 43 düğüm
│   ├── research_journal.jsonl        # 2.9 MB deney geçmişi
│   ├── idea_lab.json                 # 161 fikir
│   ├── mathlib_index.sqlite          # 259.334 bildirim (v4)
│   └── supervisor_*, literature_cache.json, defter.md, blueprint.json
├── reports/bsd_experiment/           # ÖLÇÜM ARŞİVİ (13 deney + rapor)
├── scripts/
│   ├── run_bsd_research.py           # üretim koşucusu
│   └── run_bsd_focused_experiment.py # izole ölçüm koşucusu
└── tests/test_bsd_system.py          # 62 test
```

---

## 15. Sık kullanılan komutlar

```powershell
# Ortam
cd C:\Users\cagla\OneDrive\Belgeler\GitHub\idrak\bsd-proje\ams
$env:PYTHONPATH = "$PWD\src"
$env:PATH = "$env:USERPROFILE\.elan\bin;$env:PATH"

# Testler
& "C:\Users\cagla\OneDrive\Belgeler\GitHub\Reinmann\.venv\Scripts\python.exe" `
  -m pytest tests\test_bsd_system.py -q -p no:cacheprovider

# İzole tek düğüm ölçümü
& "C:\Users\cagla\OneDrive\Belgeler\GitHub\Reinmann\.venv\Scripts\python.exe" `
  scripts\run_bsd_focused_experiment.py `
  --node-id ROOT_WEAK_BSD_DIRECT_STEP2_STEP2_FINITEMEROMORP `
  --max-attempts 1 --max-turns 5 --model-slot gemini-2.5-flash

# Üretim koşucusu (sınırsız)
& "C:\Users\cagla\OneDrive\Belgeler\GitHub\Reinmann\.venv\Scripts\python.exe" `
  scripts\run_bsd_research.py --waves 0

# İndeks yeniden kurulumu (27 sn)
& "C:\Users\cagla\OneDrive\Belgeler\GitHub\Reinmann\.venv\Scripts\python.exe" -c "
from reinmann.experiments.bsd_mathlib_search import BSDMathlibSearch
from pathlib import Path
s = BSDMathlibSearch(Path('proofs/bsd_v1_lean'), Path('reports/bsd_dag/mathlib_index.sqlite'))
print(s.ensure_index(force=True))"
```

---

*Belge sonu. Sayısal iddiaların tamamı `reports/bsd_experiment/*/experiment_result.json` ve `reports/bsd_experiment/ENGINE_CAPABILITY_REPORT.md` dosyalarından alınmıştır.*
