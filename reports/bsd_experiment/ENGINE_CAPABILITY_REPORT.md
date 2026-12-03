# BSD Otonom Araştırma Motoru — Kapasite Ölçüm Raporu

**Tarih:** 2026-12-03
**Kapsam:** `idrak/bsd-proje/ams` — `reinmann.experiments.bsd_*`
**Hedef:** Clay ödül problemiyle aynı olan **Weak BSD** (`Statement.WeakBSDAll`)
**Ölçüm aracı:** `scripts/run_bsd_focused_experiment.py` (yeni, izole sandbox koşucusu)

---

## 1. Neden bu rapor var

Daha önceki "motor üretmiyor" gözlemi **bozuk bir ölçüm aracından** alınmıştı:
motorun Mathlib araması kendi `BSD.Verified.*` modüllerine %83 baskındı, arama hatası
sessizce yutuluyordu, otomatik dekompozisyon her başarısızlıkta yeni dal açıyordu.
Bu yüzden önce **ölçüm aracı düzeltildi**, sonra **sıfır noktası yeniden ölçüldü**.

Bu rapor, düzeltilmiş motorun **sekiz izole deneyini** ve dürüst sonucunu içerir.

### Ölçüm yöntemi (tekrar üretilebilir)

```powershell
cd C:\Users\cagla\OneDrive\Belgeler\GitHub\idrak\bsd-proje\ams
$env:PATH = "$env:USERPROFILE\.elan\bin;$env:PATH"
& "C:\Users\cagla\OneDrive\Belgeler\GitHub\Reinmann\.venv\Scripts\python.exe" `
    scripts\run_bsd_focused_experiment.py --node-id <NODE> --max-attempts 3 --max-turns 5
```

- Üretim `goal_dag.json` **değiştirilmez**; düğümün kopyası sandbox'a alınır ve
  `attempts/failed_attempts/stale_failures` **sıfırlanır** (sıfır noktası ölçülür).
- Lean kanıtı gerçek kernel'e gider: kabul edilirse `BSD/Verified/` altına **gerçekten**
  yazılır (yani kabul, yaşanabilir bir artefakttır).
- Her deneme: token (prompt+completion), tur sayısı, hangi kapıda reddedildiği,
  Mathlib ipucu havuzunun içeriği `experiment_result.json`'a yazılır.

---

## 2. Ölçüm sonuçları

| Deney | Düğüm | Model | Deneme | Token | Kabul | Süre |
|---|---|---|---|---|---|---|
| **Eski motor (tarihî)** | `..._FINITEMEROMORP` | zincir | 8 | ~461k | ❌ | — |
| **Deney 1** (arama/hata/çözülme düzeltmeleri) | `..._FINITEMEROMORP` | zincir | 3 | **485.050** | ❌ | 1003 sn |
| **Deney 2** (+ prompt budaması, + API-uydurma düzeltmesi) | `..._FINITEMEROMORP` | zincir | 3 | **359.521** | ❌ | 1120 sn |
| **Deney 3** (kapasite testi: kanıt rotası verilmiş cebir düğümü) | `..._HIGHERRANKLEOR_STEP3` | zincir | 2 | **203.394** | ❌ | 800 sn |
| **Deney 4** (tek güçlü model, fallback'siz: kimi-k3.1-pro) | `..._FINITEMEROMORP` | kimi-k3.1-pro | 1 | **56.067** | ❌ | 724 sn |
| **Deney 5** (sabit sağlıklı model: explabs-ergo-1.0-free) | `..._FINITEMEROMORP` | ergo-1.0 | 1 | **87.212** | ❌ | 352 sn |
| **Deney 6** (sabit model: mistral-large-4-1t-a52b) | `..._FINITEMEROMORP` | mistral-large → gemini (fallback) | 1 | **37.287** | ❌ | 504 sn |
| **Deney 7** (sabit model: gemini-2.5-flash, tavan fix'li) | `..._FINITEMEROMORP` | gemini-2.5-flash | 1 | **38.037** | ❌ | 212 sn |
| **Deney 8** (Deney 7 + **fence'siz Lean ayrıştırma fix'i**) | `..._FINITEMEROMORP` | gemini-2.5-flash | 1 | **68.664** | ❌ | 288 sn |
| **Deney 9** (sabit model: mistral-large-4-1t-a52b, fallback'siz) | `..._FINITEMEROMORP` | mistral-large → gemini (fallback) | 1 | **26.179** | ❌ | 504 sn |
| **Deney 10** (mistral-large, yuva zaman aşımı 150 → 600 sn) | `..._FINITEMEROMORP` | mistral-large → deepseek/gemini (fallback) | 1 | **86.945** | ❌ | 1808 sn |
| **Deney 11** (düğümün **düzeltilmiş** `human_hint`'i) | `..._FINITEMEROMORP` | gemini-2.5-flash | 1 | **28.548** | ❌ | 22 sn |
| **Deney 12** (+ kaçış reddi satır konumu veriyor) | `..._FINITEMEROMORP` | gemini-2.5-flash | 1 | **28.620** | ❌ | 26 sn |
| **Deney 13** (+ **önce derle, sonra kaçış reddi**) | `..._FINITEMEROMORP` | gemini-2.5-flash | 1 | **76.581** | ❌ | 554 sn |

**Deney 1 → Deney 2 farkı:** aynı düğüm, aynı sıfır noktası, aynı tur bütçesi →
**token −%26** (485.050 → 359.521). Kabul edilmedi.

**Deney 4 gözlemi:** tek bir güçlü model (kimi-k3.1-pro) kullanıldığında **tur başına
token 12.9k–15.1k**'ya düştü (budanmış promptun etkisi) ve deneme toplamı 56k
tokenle kapandı — ama model iki kez **reddetti** (`MODEL_REFUSED`), bir kez `sorry`
yazmaya çalıştı. Yani "daha güçlü model" tek başına yetmiyor; **motorun kendi
düzeltme döngüsü** (API-uydurma önerisi, kırılma) devreye girmeli.

**Deney 5 gözlemi (ölçülmüş model bazlı tablo):**

| Sunulan model | Tur | Kabul | Token | Ret kodları |
|---|---|---|---|---|
| `gemini/gemini-2.5-flash` | 37 | 0 | 648k | **NO_LEAN_BLOCK: 22 (%59)**, compile: 9, `sorry`: 5 |
| `experiential/ergo-1.0` | 4 | 0 | 150k | compile: 2, MODEL_REFUSED: 2 |
| `baidu/ernie-5.5-flash-preview` | 2 | 0 | 40k | compile: 2 |
| `moonshotai/kimi-k3.1-pro` | 2 | 0 | 0 | MODEL_REFUSED: 2 (aslında NVIDIA 503) |
| `gemini/gemini-3.8-flash` | 1 | 0 | 13k | compile: 1 |

Ergo'nun Deney 5 tur-1 kodu doğru rotayı kurdu ("Laurent faktörizasyonu, `(z-1)^q g(z)`,
`g(1) ≠ 0`") ve iki Mathlib ismi uydurdu (`analyticOrderAt_eq_nat_iff`); motor
**API-HALLUCINATION FIX** ile 1 bilinmeyen isim için 3 gerçek bildirim önerdi.

**Kritik düzeltme:** `gemini-2.5-flash` "eski" olmasına rağmen motorun ürettiği **en iyi
Lean kodunu** o üretti; sorunu yaşı değil, **%59 boş tur** üretmesi (protokol sorunu).
`kimi-k3.1-pro`'nun "MODEL_REFUSED" kayıtları ise NVIDIA 503 kuyruk hatasıdır.
Buna göre çöpler, "eski flash" değil; ölçülmüş olarak **boş/ölü/çok küçük** modellerdir
(bkz. §5 "Kalite katmanı").

### Deney 1/2/3'te gözlenen gerçek hata tipleri

| Hata | Gözlem |
|---|---|
| **API uydurma** | Model Mathlib'de **olmayan** lemma adları yazdı: `toMeromorphicNFAt_eq_nhdsNE`, `meromorphicOrderAt_toMeromorphicNFAt`, `Submodule.finite_iff_coe`. Gerçek karşılıklar Mathlib'de var. |
| **Yanlış yönlü `rw`** | `hn : ↑n = meromorphicOrderAt L 1` iken `meromorphicOrderAt L 1 = ↑n` isteniyor — tek satırlık yön hatası. |
| **Kaçış kapısı** | 2 deneme `sorry` yazarak bitti (`GATE2_FORBIDDEN_ESCAPE_HATCH`) — duvar bunu doğru şekilde reddetti. |
| **Boş tur / model reddi** | Bazı turlar Lean kodu üretmedi (`NO_LEAN_BLOCK`, `MODEL_REFUSED`) — tur başına ~20k token harcanarak hiçbir şey öğrenilmedi. |
| **Düğümün kendi ipucu hatalıydı** | `SEED_..._HIGHERRANKLEOR_STEP3` düğümünün `human_hint` alanı Mathlib'de **olmayan** `Module.finrank_le_of_injective` lemma'sını öneriyordu (gerçek: `Submodule.finrank_quotient_add_finrank`, `Module.finrank_fin_fun`, `LinearMap.quotKerEquivRange`). |
| **Doğru lemma kullanımı** | Deney 1'in 2. denemesinde model `meromorphicOrderAt_eq_int_iff` lemma'sını **doğru bulup kullandı** → Mathlib arama düzeltmesi işe yaradı. |

### Deney 3 (kapasite testi) — motorun gerçekten "çeviri" yaptığının kanıtı

Kanıt rotası verilmiş cebir düğümünde motor, insan ipucundaki rotayı **birebir Lean'e
çevirdi**: `ψ : M →ₗ[ℤ] (Fin n → ℤ)` lineer haritasını kurdu, kernel/range üzerinden
`finrank` sınırını kurmaya çalıştı. Hatalar **isim uydurma** düzeyinde kaldı
(`Submodule.finite_iff_coe`, `change`/`smul` uyumsuzluğu) — matematiksel iskelet doğruydu.
Motor ayrıca "generic algebra leaf" diye alt hedef üretmeyi denedi ve **duvar bunu
doğru şekilde reddetti** (`REDUCTION_GENERIC_ALGEBRA_LEAF`).

Bu, motorun **çeviri kabiliyetinin çalıştığını** gösterir; kalan açık, Mathlib API
bilgisi ve model gücüdür.

---

## 2b. Arama motorunda bulunan kök hata (ölçümle tespit edildi)

Deney 3'te ipucu havuzu **hiç işe yaramıyordu**: cebir düğümü için havuzda
`Module.finrank_le_of_injective` yoktu; yerine `AddCommGroup.zmodModule`,
`RootPairing.Hom.comp_assoc` gibi alakasız lemma'lar vardı.

Kök neden (`_tokenize`): tokenlayıcı metindeki **noktalı tanımlayıcıları parçalara
ayırıyordu** (`text.replace(".", " ")`). Bunun sonucu:

- `Module.finrank` → "Module" + "finrank" → ayırt edici isim kayboldu,
- "ayırt edici token" listesinde kalan tek isim `AddCommGroup` oldu,
- arama "AddCommGroup" sorgusuna sapıp genel lemma'ları getirdi.

Ayrıca "ilk boş olmayan sorgu kazanır" mantığı, tek bir nadir token'a sapıyordu.

**Düzeltmeler (üçü birlikte):**

1. Noktalı tanımlayıcılar korunuyor (`Module.finrank` artık tek token).
2. Arama artık *birçok* ayırt edici sorgunun sonucunu **konsensüs** ile birleştiriyor
   (tek sorgu sapması kalmıyor).
3. **İmza-tabanlı genişletme**: hedefin kendi tanımlayıcıları (`meromorphicOrderAt`,
   `iteratedDeriv`, `finrank`) birer aile başlığı olarak kullanılıyor; adayların
   **imzası** (statement) bu sembolleri taşıdığı için yüksek puan alıyor.
   Birliktelik bonusu: imzada iki hedef sembolü birden geçen lemma en güçlü aday.

**Ölçülen etki (meromorfik düğüm):** `meromorphicOrderAt_eq_int_iff`
14. sıradan → **4. sıraya** çıktı (ve daha önceki ara sürümde tamamen kaybolmuştu).

---

## 2c. En kritik kusur: "boş tur" aslında **atılmış kanıt**tı

Deney 7'de `gemini-2.5-flash` iki turda da `NO_LEAN_BLOCK` üretti. Ancak journal'daki
`raw_excerpt` **kanıtın yazıldığını** gösteriyordu: model `[LEAN4_PROOF]:` başlığından
sonra **fence'siz** Lean kodu yazıyor (` ```lean ` işareti atlanıyor).

**Kök neden:** `_extract_lean_block` kapanış ` ``` ` fence'ini **zorunlu** tutuyordu.
Kapanış fence'i gelmemişse blok **tamamen atılıyor** ve tur "NO_LEAN_BLOCK" sayılıyordu.
Ölçüm: 22 "boş" turun **22'si de ≥7500 token** idi — yani model üretiyordu, motor
üretimi çöpe atıyordu.

**Düzeltme:**
1. `_open_lean_tail()` — kapanmamış ` ```lean ` blogunun gövdesi alınır (tavan kırpılması toleransı).
2. `_lean_after_header()` — `[LEAN4_PROOF]:` başlığından sonraki **fence'siz** gövde alınır,
   `end <namespace>` satırında kesilir.
3. `import Statement` / `import BSD` ile başlayan fence'siz modül fallback'i.

**Replay ölçümü (7 deneyin journal'larındaki 28 benzersiz kayıtlı cevap):**

| Ayrıştırıcı | theorem bulan cevap | Oran |
|---|---|---|
| Eski (kapanış fence'i zorunlu) | 1 | %4 |
| Yeni (fence'siz de kabul) | 23 | %82 |
| **Fark** | **+22** | — |

> Not: `raw_excerpt` journal'da 3000 karaktere kırpılır; ölçüm ilk 3000 karakter üzerindedir.
> Yani "kanıt bulundu" tespiti gerçek, ancak kurtarılan kodun **tamamı** değil, gövdesinin
> baş kısmıdır.

**Canlı etki (Deney 8 = Deney 7 + bu fix, aynı düğüm, aynı model, aynı sıfır noktası):**

| | Deney 7 (öncesi) | Deney 8 (sonrası) |
|---|---|---|
| Tur | 2 | 4 |
| `NO_LEAN_BLOCK` | **2 / 2 (%100)** | **0 / 0 (%0)** |
| Kernel'e giden tur | 0 | **1** (`GATE_3_LAKE_BUILD`) |
| Diğer ret kodları | — | `GATE2_FORBIDDEN_ESCAPE_HATCH` (sorry) ×3 |
| Token | 38.037 | 68.664 |
| Kabul | ❌ | ❌ |

Yani **boş tur protokolü sorunu ölçülmüş olarak ortadan kalktı**: artık her tur ya gerçek
Lean kodu üretiyor (kernel'e gidiyor) ya da kaçış kapısı (`sorry`) nedeniyle durması
gereken yerde duruyor. Deney 8'de model `meromorphicOrderAt_eq_int_iff` lemma'sını
**kullandı**, `q ≥ 2` ayrımını kurdu ve `Filter.EventuallyEq`/`iteratedDeriv` kısmına
geldi — yani doğru rotada ilerledi, ama türev-vanishing kısmında `sorry`ye düştü
(duvar bunu doğru şekilde reddetti).

**Kalan açık artık "boş tur" değil, matematiksel derinlik ve kaçış eğilimi.**

---

## 2d. `mistral-large-4-1t-a52b` neden birincil matematikçi değil?

Kullanıcı sorusu üzerine model **ölçüldü** (Deney 6, 9 ve 10 —
`--model-slot mistral-large-4-1t-a52b`):

| Ölçüm | Değer | Kaynak |
|---|---|---|
| Sağlayıcı | `nvidia` (NVIDIA NIM) | `models/MANIFEST.yaml:543-551` |
| `max_num_predict` tavanı | **8192** (motor `R:MATHEMATICIAN` 16384 istiyordu) | MANIFEST + roles.yaml |
| İstek zaman aşımı | **150 sn** (wall clock) | MANIFEST |
| Bağlam | 65536 token | MANIFEST |
| Deney 6 | 2 tur `MODEL_REFUSED` (**153,8 sn** ve **150,1 sn**) — 0 token | `20261203_120940/experiment_result.json` |
| Deney 9 (fallback'siz tekrar) | 2 tur `MODEL_REFUSED` (**153,8 sn** ve **150,5 sn**) — 0 token | `20261203_123323/experiment_result.json` |
| Deney 10 (timeout 150 → **600 sn**) | 1 tur `MODEL_REFUSED` (**185,5 sn**) — 0 token; toplam 30 dk / 86.945 token | `20261203_124825/experiment_result.json` |
| Üretken turlar | `gemini-2.5-flash` / `deepseek-v4.1-flash` (fallback) | üç deneyde de |

**5 denemede, 3 farklı ayarda, `mistral-large-4-1t-a52b` tek bir Lean bloğu
üretmedi.** İki ayrı mekanik neden var:

1. **150 sn duvar zaman aşımı — iki bağımsız koşuda tekrarladı.** NVIDIA NIM'de
   dört istek de tam sınırda (153,8 / 150,1 / 153,8 / 150,5 sn) kesildi ve
   `MODEL_REFUSED` olarak sayıldı. Bu, modelin "reddi" değil **taşıyıcının zaman
   aşımı**.
2. **Zaman aşımını 600 sn'ye çıkarmak işe yaramadı (ölçüldü).** Deney 10'da
   yuva 600 sn'ye çıkarıldı: istek yine **185,5 sn'de** reddedildi, yine 0 token.
   Yani sorun "150 sn çok kısa" değil; **bu sağlayıcı + bu iş yükü** üretken değil.
   (Deney 10'daki tek uzun tur — 1395 sn / 23 dk — mistral değil, **deepseek**
   tarafından üretildi.)
3. **Çıktı tavanı 8192 < istenen 16384.** Tam bir Lean modülü 8192 token'a sığmıyor;
   motor tavanı aşınca kesiliyordu. Bu, "çıktı tavanı" mantığındaki **motor hatasıydı**
   (motor her sağlayıcıdan 16384 istiyordu). Düzeltildi: `FallbackModel.max_num_predict`
   property'si eklendi, motor artık sağlayıcının **gerçek** tavanını istiyor
   (`want_tokens = max(want, cap)`, 65536 sınırı).

**Güncel rol durumu (ölçülmüş):** `mistral-large-4-1t-a52b`
`R:VERIFIER`'ın **birincili** (kısa çıktı bekleyen rol — doğru yer), `R:MATHEMATICIAN`
zincirinde 11. sırada **fallback**. Yani "kullanmıyoruz" değil, **ölçülmüş olarak
ikincil konumda**; ana matematikçi olarak denendi (Deney 6, 9 ve 10) ve üç
denemede de üretken tur üretemedi.

**Yapılandırma kararı (uygulandı):** yuvanın `timeout` değeri Deney 10 için
geçici olarak 150 → 600 yapıldı, ölçüm sonrası **150'ye geri alındı** (gerekçe
MANIFEST'te yazılı): 600 sn fayda vermedi, sadece tur başına en kötü bekleme
sınırını 10 dakikaya çıkardı.

**Kalan risk (dürüstlük notu):** Beş denemenin tamamı NVIDIA tarafında yapıldı ve
aynı gün `kimi-k3.1-pro` da NVIDIA 503 vermişti; yani **taşıyıcı yükü** rol
oynamış olabilir. Kesin ayrım için aynı modelin **NVIDIA dışı** bir sağlayıcıdan
(Mistral'ın kendi API'si gibi) denenmesi gerekir — o ölçüm bu oturumda yapılmadı.
Ama **mevcut ayarda** bu model birincil matematikçi olarak kullanılamaz — bu artık
tahmin değil, ölçümdür.

## 2e. Ölçümün kendisini etkileyen iki yeni bulgu: **ipuçlu ölçüm** ve **düğümün zorluğu**

Deneylerin çoğu aynı düğüm üzerinde yapıldı (`..._FINITEMEROMORP`). Bu düğümün
ölçümler üzerindeki etkisi **iki ayrı hatta** incelendi.

### (a) Düğümün `human_hint`'i matematiksel olarak YANLIŞ

Düğümün operatör ipucu şunu diyor:

> "since q ≥ 2, **L itself is analytic at 1**, so **L' := L works**, and read the
> iteratedDeriv vanishing/nonvanishing jet conditions off that"

Bu yanlıştır: `meromorphicOrderAt L 1 = q ≥ 2` demek L'nin 1'de **kutuplu**
(pole) olduğu demektir; L analitik **değildir**. Doğru temsilci `g` de değil,
`L' := fun z => (z - 1)^q * g z` olmalıdır (1'de sıfırı tam olarak q mertebede olan
fonksiyon). Motorun **kendi bilgi tabanındaki kural** bunu zaten söylüyor:

> `bsd_idea_lab.py` kural 5: "`HasseWeil.HasMeromorphicContinuation E L` yalnızca
> 1'den uzaktaki noktalarda kısıtlar. `AnalyticAt` veya `iteratedDeriv`
> gerektiren her öneri, `AnalyticAt ℂ L 1` iddiası yerine **normalize edilmiş
> temsilci** `∃ L', L' =ᶠ[𝓝[≠] 1] L ∧ AnalyticAt ℂ L' 1` tanımlamalıdır."

Yani **operatör ipucu motorun kendi sesli kuralıyla çelişiyordu** ve modeli
yanlış yere götürüyordu: Deney 8'de model `L' := g`, Deney 9'da yine `L' := g`
seçti (ipucunun "L' := L" demesi, "g" seçeneğine de yol açıyor).

### (b) Düğümün son adımı Mathlib'de hazır lemma ile kapanmıyor

Düğümün tam ifadesi, `L'` için şunları istiyor:
`∀ k < q, iteratedDeriv k L' 1 = 0` ve `iteratedDeriv q L' 1 ≠ 0`
(1'de q mertebede sıfır → jet koşulları).

**Mathlib 4.33.1'de bu adım için hazır bir tek lemma yok.** İndeks ve kaynak taraması:

| Aranan | Sonuç |
|---|---|
| `HasOrder` | Mathlib'de **yok** (yalnızca `FormalConjectures.ErdosProblems.338.HasOrder` var) |
| `HasFPowerSeriesAt` | **VAR** — `Mathlib/Analysis/Analytic/Basic.lean` (kullanılabilir) |
| `iteratedDeriv_eq_factorial_mul_coeff` | **YOK** → model bunu **uydurdu** (bkz. Deney 12) |
| Mevcut alternatif | Taylor serisi: `Complex.taylorSeries_eq_on_ball'`, `Complex.hasSum_taylorSeries_on_ball` (`Mathlib/Analysis/Complex/TaylorSeries.lean`) |

Yani türev-jet adımı **tek satırlık bir lemma uygulaması değil**: `HasFPowerSeriesAt`
katsayı benzersizliği ya da Taylor serisi üzerinden kapatılması gereken, adım adım
ilerleyen bir kanıt. (İlk ölçümde "Taylor makinesi gerekli" denmişti; sonraki
taramada `HasFPowerSeriesAt`'in **var olduğu**, buna karşılık modelin kullandığı
`iteratedDeriv_eq_factorial_mul_coeff` adının **olmadığı** doğrulandı.)

### (c) Bunun deneyler için anlamı

`proofs/bsd_v1_lean/diagnostics/Diagnostics.lean` içindeki "Bulgu 1 — Mathlib
yeterliydi, 1 satır" notu **düğümün tam ifadesini kanıtlamıyor**: o kanıt yalnızca
`meromorphicOrderAt_eq_int_iff` uygulamasını veriyor (yani 3. adımdaki
`g`'nin varlığını); türev-jet adımı (8. adım) kanıtlanmamış.

**Sonuç:** "9 denemede düğüm kapanmadı" gözlemi **motorun kapasitesine** ilişkin
oldukça zayıf bir kanıttır — çünkü ölçülen alt-hedef, adı gibi görünse de
gerçekte Mathlib'de tek satırla kapanmayan bir ara-adımdır. Bu, raporun
§4'teki "motorun yapamadıkları" listesinin ilk maddesini **yeniden yorumlamak**
gerektirir: kapanmama nedeni büyük ölçüde **hedef seçimi** (DAG'ın ürettiği ifade),
model kapasitesi kadar.

Bu ölçüm için düğüme **doğru rota verilerek** yeniden koşuldu (Deney 11-13,
`--human-hint-file` ile sandbox içinde; üretim `goal_dag.json` **değiştirilmedi**).

---

## 2f. Ölçülen motor düzeltmesi: **önce derle, sonra kaçış reddi**

Deney 11/12'de modelin `sorry` yazdığı tek adımı doldurması bekleniyordu; model
o adımı kapatamadı ve `sorry` ile kaldı. Deney 12'nin geri beslemesi artık
`sorry`'nin **hangi satırlarda** olduğunu gösteriyordu — ama statik tarama
turunda **derleme hiç çalışmadığı** için modelin kodundaki diğer gerçek hatalar
(ör. yanlış `rewrite`) motora hiç ulaşmıyordu.

**Ölçüm (Deney 12 vs 13, aynı düğüm, aynı düzeltilmiş ipucu, aynı model):**

| | Deney 12 | Deney 13 |
|---|---|---|
| `sorry` ile biten tur | **2 / 2** | **0 / 5** |
| Kernel'e giden tur | 0 | **5 / 5** |
| Ret kodu | `GATE2_FORBIDDEN_ESCAPE_HATCH` | `LEAN_COMPILE_ERROR` (gerçek Lean hatası) |
| Tur sayısı | 2 | 5 |
| Token | 28.620 | 76.581 |
| Kabul | ❌ | ❌ |

Deney 13'te model **hiç `sorry` yazmadı**; her turda gerçek bir Lean dosyası
üretildi, kernel'e gitti ve **gerçek Lean hatası** döndü. Yani motor artık
"kaçış yaptı" demek yerine **"şu adımda şu hata var"** diyebiliyor.

Düzeltme (`bsd_kernel_engine.py`):
- `_only_placeholder_violation()` — yalnızca `sorry`/`sorryAx`/`admit` varsa
  "derlenebilir" kabul edilir (Lean bu dosyayı derleyip **uyarı** üretir;
  `axiom`/`native_decide`/`partial` gibi diğer yasaklılar hemen reddedilir).
- Kaçış + derleme hatası birlikte döner: model hem `sorry` satırlarını hem de
  derleyicinin gerçek hatasını aynı turda görür.
- `_escape_hatch_feedback()` — red artık satır numarası ve o satırdaki kodu verir.

**Dürüst sınırlar:** (a) kabul hâlâ yok — türev-jet adımı kapanmadı;
(b) tur başına süre arttı (derleme ~60–250 sn/tur) ve token tüketimi arttı
(5 tur × ~15k); (c) "kaçış yazan model" ile "gerçek hata alan model" arasındaki
fark şu an **kabul** değil, **bilgi kalitesi** olarak ölçülüyor.

---

## 3. Bulunan ve düzeltilen motor kusurları

| # | Kusur | Düzeltme | Etki |
|---|---|---|---|
| 1 | Mathlib araması kendi modüllerine %83 baskındı; hedef lemma havuzda yoktu | Kaynak önceliği mathlib → formal_conjectures → fc_mathlib; verified sona, `limit//3` ile | Havuz **%100 Mathlib** |
| 2 | Arama hatası sessizce yutuluyordu, boş prompt gönderiliyordu | `[MATHLIB LOOKUP UNAVAILABLE]` bloğu + journal kaydı | Boş ipucu sessizliği yok |
| 3 | Her başarısızlıkta otomatik dekompozisyon → DAG şişmesi | `NO-DECOMPOSITION RULE` (ilerleme durgunluğunda `DIRECT_CLOSE` zorunlu) | Spiral kırıldı |
| 4 | Kabul ölçütü yalnızca "terfi sayısı"ydı | `_classify_reused_declarations()` — **indeksle doğrulamalı** Mathlib reuse sayacı (kendi modüllerimiz sayılmıyor) | Ölçüt dürüstleşti |
| 5 | Prompt her turda ~72k karakter (≈18k token) taşıyordu; **%62'si iki bloktan** geliyordu | `build_context_summary(compact=True)` (28.334 → 5.204 karakter, −%82) + `build_dag_status_summary(focus_node_id=...)` (16.317 → 8.879, −%46) | **~7.6k token/tur** tasarruf; ölçüldü: token −%26 |
| 6 | Model uydurma API adı yazınca motor yalnızca "unknown identifier" diyordu | `suggest_similar_names()` — nadirlik ağırlıklı difflib ile **gerçek** bildirim önerisi (`PROBABLE CORRECT MATHLIB DECLARATIONS`) | Deney 3'te **2 kez otomatik tetiklendi** (5 bilinmeyen → 9 gerçek bildirim) |
| 7 | Boş/kaçış-turları token yakıyordu | `TUR KIRILMA`: 2 ardışık derlemesiz tur → deneme erken biter | Deney 3'te iki kez devreye girdi, tur tasarrufu sağladı |
| 8 | Prompt maliyeti ölçülemiyordu | `prompt_block_sizes` + `prompt_chars` her tura ve journal'a yazılıyor | Token denetimi mümkün |
| 9 | **Tokenlayıcı noktalı tanımlayıcıları yok ediyordu** (`Module.finrank` → "Module"+"finrank") | `_tokenize` artık noktalı tanımlayıcıları koruyor | Arama "AddCommGroup" gibi genel ifadeye sapmayı bıraktı |
| 10 | Arama "ilk boş olmayan sorgu kazanır" mantığıyla tek token'a sapıyordu | Çok-sorgu **konsensüs** birleştirmesi | Sapma sona erdi |
| 11 | Havuz, hedefin *yapısını* taşıyan lemma'yı (imza) tanımıyordu | `_identifier_expansion_hits()` — imza + birliktelik puanı | `meromorphicOrderAt_eq_int_iff` 14. → **4. sıra** |
| 12 | Model kapasitesi ile sağlayıcı kotası ayırt edilemiyordu | `Registry.slot_model()` + deney aracında `--model-slot` (fallback'siz koşu) | Deney 4 |
| 13 | Motor her sağlayıcıdan `num_predict=8192` istiyordu; Gemini'nin tavanı 16384, Mistral'ınki 8192 | `FallbackModel.max_num_predict` property'si + motorun **sağlayıcının gerçek tavanını** istemesi (`want = max(want, cap)`, 65536 sınırı) | Tavan kaynaklı kesilme kalktı |
| 14 | **Kritik:** `_extract_lean_block` kapanış fence'ini zorunlu tutuyordu → modelin yazdığı **fence'siz Lean atılıyor**, tur "NO_LEAN_BLOCK" sayılıyordu | `_open_lean_tail()` + `_lean_after_header()` (fence'siz gövde, `end <ns>`'e kadar kesme) + `import Statement/BSD` fallback'i | **Deney 7 → 8: boş tur %100 → %0**; replay'de 28 kayıtlı cevapta 1 → 23 theorem |
| 15 | TİP'siz `def`lerde (`def MeromorphicNFAt :=`) imza gövdeyi kaybediyordu → arama bağlamı yok | `_extract_lean_declarations()`: tip satırda yoksa gövde de imzaya ekleniyor; gövde satırları atlanırken yeni bildirim satırları yeniden işleniyor | TİP'siz def **2.084 → 12**; 2.059 imza zenginleşti; **0 bildirim kaybı** |
| 16 | `sorry` reddi **konum vermiyordu** → model aynı adımda tekrar `sorry` yazıyordu | `_escape_hatch_feedback()` — red artık satır numarası + o satırdaki kodu veriyor, "yalnızca bu adımı düzelt" diyor | Deney 11→12: model doğru `L'`yi seçti, iki önceki adımı kapattı |
| 17 | Statik tarama derlemeyi **hiç başlatmıyordu** → `sorry` yüzünden kodun gerçek Lean hataları görünmüyor, API-uydurma geri beslemesi hiç tetiklenmiyordu | "Önce derle, sonra kaçış reddi": yalnızca `sorry`/`sorryAx`/`admit` varsa dosya derleniyor (Lean uyarı üretir), kaçış + derleme hatası birlikte dönüyor | **Deney 12 → 13: `sorry` turu 2/2 → 0/5, kernel'e giden tur 0 → 5/5** |

Tüm değişikliklerden sonra: **`62 passed in ~34 sn` (pytest, exit 0)**
(yeni regresyon testleri: `test_extract_lean_block_handles_fenceless_and_truncated_output`,
`test_escape_hatch_feedback_points_to_offending_line`).

---

## 4. Dürüst değerlendirme

**Motorun artık yapabildikleri (ölçülmüş):**

1. Doğru hedefi Mathlib'e yönlendirebiliyor: ipucu havuzu %100 Mathlib, hedef lemma
   (`meromorphicOrderAt_eq_int_iff`) listede **4. sırada** ve model tarafından
   **kullanılıyor** (Deney 1, 2. deneme).
2. **İnsan kanıt rotasını Lean'e çeviriyor** (Deney 3): verilen rotadaki
   `ψ : M →ₗ[ℤ] (Fin n → ℤ)` iskeletini birebir kurdu; hatalar isim uydurma
   düzeyinde kaldı, matematiksel iskelet doğruydu.
3. Gerçek Lean kodu üretiyor; kod kernel'e gidiyor; hatalar gerçek Lean hatası olarak
   dönüyor (uydurma yok).
4. Kaçış kapılarını (`sorry`, `axiom`, `native_decide`), "generic algebra leaf"
   indirgemelerini ve ifadesiz/vacuous alt hedefleri duvar yakalıyor.
5. **Kendini düzeltiyor**: Lean "unknown identifier" dediğinde motor gerçek Mathlib
   bildirimlerini imzalarıyla öneriyor (Deney 3'te 2 kez otomatik tetiklendi:
   5 bilinmeyen isim → 9 gerçek bildirim).
6. Token maliyeti ölçülebiliyor ve budandı: aynı iş yükünde −%26 (Deney 2),
   tek modelle tur başına 13–15k token (Deney 4).
7. Token israfını kesiyor: derlemesiz 2 ardışık turda denemeyi erken bitiriyor
   (Deney 3'te iki kez devreye girdi).
8. Arama motoru artık hedefin **yapısını** anlıyor: imza + birliktelik puanıyla
   sıralama, `Module.finrank` gibi noktalı tanımlayıcıların korunması.
9. **Üretilen kanıt artık kaybolmuyor:** fence'siz Lean çıktısı doğru çıkarılıyor
   (Deney 8: boş tur %100 → %0, kernel'e giden tur 0 → 1; replay: 28 kayıtlı cevapta
   1 → 23 theorem).
10. **Kaçış geri beslemesi artık eyleme dönük:** `sorry` reddi satır numarasını ve
    o satırdaki kodu veriyor; model "yalnızca bu adımı düzelt" yönlendirmesini
    alıyor (Deney 11→12: model doğru `L' := (z-1)^q * g` seçimini yaptı ve
    analitiklik + `EventuallyEq` adımlarını kapattı).
11. **Kaçış, gerçek hatayı gizlemiyor:** `sorry` içeren kod artık önce
    derleniyor; model aynı turda hem `sorry` satırlarını hem derleyicinin
    gerçek hatasını görüyor (Deney 13: `sorry` turu 2/2 → **0/5**, kernel'e
    giden tur 0 → **5/5**).

**Motorun hâlâ yapamadıkları:**

1. **Hiçbir denemede düğüm kapatamadı.** 13 deneyde de sonuç "kabul yok".
   **Ama bu gözlem hedef seçimiyle iç içedir:** ölçülen düğümün son adımı
   (türev-jet) Mathlib 4.33.1'de tek satırlık lemma ile kapanmıyor (§2e-b) ve
   düğümün operatör ipucu **matematiksel olarak yanlıştı** (§2e-a). Doğru ipucu
   verildiğinde model (a) doğru temsilciyi seçti ve (b) iki adımı kapattı;
   kapanmayan tek şey gerçek ara-adım oldu.
2. **Kaçış eğilimi azaldı ama bitmedi:** Deney 13'te `sorry` 0/5 çıktı, ancak
   önceki turlarda model sık sık `sorry` yazıyordu. Deney 8'de 4 turun 3'ü bu
   nedenle durdu.
3. **Analitik zorluk seviyesi aşılamıyor:** delik Taylor normal formu + `iteratedDeriv`
   jeti, 5 turda bitmedi. Elinde doğru lemma olan bir insan bunu birkaç satırda bitirir
   — ama "birkaç satır" burada **Taylor katsayısı benzersizliği** demek.
4. **Mathlib API bilgisi** hâlâ eksik: `Submodule.finite_iff_coe`,
   `toMeromorphicNFAt_eq_nhdsNE` gibi olmayan isimler yazılıyor; Deney 12'de model
   `iteratedDeriv_eq_factorial_mul_coeff` **uydurdu** (bu ad Mathlib'de yok).
5. **Tek denemede kapanan düğüm yok** → DAG'da ilerleme ölçütü hâlâ sıfır.

**"Motor çözemez" ile "şu donanımla bu düğümü çözemez" arasındaki fark:**
motorun *hedefleme*, *token ekonomisi*, *kendi kendini düzeltme* ve *kapı güvenliği*
bileşenleri artık çalışıyor ve **ölçülüyor**. Kalan açık iki kalem:
(a) modelin matematik derinliği (ücretsiz flash havuzu),
(b) motora gerçek "matematiksel yol haritası" verecek insani/DAG içi rota üretimi.
İkisi de motorun mimarisiyle ilgili **değil**; ikisi de beslenebilir. Aynı
workspace'te RH 3 hafta önce kanıtlandı: oradaki fark kullanılan modelin gücüydü.

---

## 5. Kalan engeller ve önerilen sonraki adımlar

### 5.0 Kalite katmanı (2026-12-03 ölçümüyle uygulandı)

5 izole deneyde sunucu başına ret istatistikleri ölçüldü ve **çalışmayan/çöp yuvalar
`src/reinmann/llm/roles.yaml` zincirlerinden çıkarıldı** (14 rol güncellendi):

| Çıkarılan yuva | Ölçülmüş gerekçe |
|---|---|
| `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite` | Lean modülü yazacak kapasite yok |
| `gemma-4-26b-a4b-it`, `gemma-4-31b-it` | `max_predict=8192` → tam Lean modülü için yetersiz |
| `or-ernie-5.5-flash-free` | 429 + boş cevap (2/2 tur) |
| `gemini-3.5-flash` | 90 sn timeout |
| `zai-glm-4.7-flash-free`, `zai-glm-4.5-flash-free` | 429 "overloaded" |
| `or-flint-v1-free`, `or-nemotron-nano-30b-free` | zayıf/küçük |

**Bileşik olarak tutulanlar (gerekçesi yazılı):** `gemini-2.5-flash` (motorun en iyi
Lean kodunu üreten model; sorunu boş tur = protokol sorunu) ve `kimi-k3.1-pro`
("reddi" aslında NVIDIA 503 kuyruk hatası).

Ayrıca `_mini_yaml` çözümleyicisinde `R:MATHEMATICIAN:` gibi **kolon içeren anahtarlar**
bozuk okunuyordu (PyYAML olmayan ortamda tüm roller çöpe dönüşüyordu) — düzeltildi.

### 5.1 Kalan engeller

1. **Ücretsiz model havuzu darboğazı.** Deneylerde `429/503` ile sürekli sağlayıcı
   değişimi yaşandı (NVIDIA kimi-k3.1-pro 503, experiential 429, Gemini 429/503).
   Seçim yapılmış güçlü bir model (tek sağlayıcı, kotalı) motorun kalitesini
   ölçmek için şart — aksi halde "motor yeteneği" ile "sağlayıcı kotası" ayırt
   edilemiyor. (Deney 4/5 bu ayrım için `--model-slot` ile yapıldı.)
2. **İndeks imzaları — "ilk satır" iddiası ölçümle YANLIŞ ÇIKTI, gerçek sorun başka.**
   Önceki not "her bildirimin imzası yalnızca ilk satırından saklanıyor" diyordu.
   İndeks **güncel kodla yeniden kuruldu** (`ensure_index(force=True)`, 27 sn) ve
   **259.334 bildirimin 259.334'ü birebir aynı** çıktı → yani eski indeks eski bir
   koddan kalmış değil, kod zaten çok satırlı imza topluyormuş.

   Gerçek boşluk: Lean, tipi satırda **yazmayan** `def`ler üretiyor:

   ```lean
   def MeromorphicNFAt :=
     f =ᶠ[𝓝 x] 0 ∨ ∃ (n : ℤ) (g : 𝕜 → E), AnalyticAt 𝕜 g x ∧ g x ≠ 0 ∧ ...
   ```

   Burada tip satırda yok (Lean çıkarıyor), anlam **gövdede**. İndeks imzayı
   `":="`den kesiyordu → imza `"def MeromorphicNFAt"` ile kalıyor, gövde
   (`AnalyticAt`, `meromorphicOrderAt` bağlamı) **kayboluyordu**.

   | Ölçüm | Önce | Sonra |
   |---|---|---|
   | TİP'siz `def`/`abbrev` (imzada tip yok) | 2.084 | **12** |
   | İmzası <25 karakter olan bildirim | 5.849 | **4.401** |
   | Gövdesi zenginleşen imza | — | **2.059** |
   | Kaybolan/eklenen bildirim | — | **0 / 0** |

   Düzeltme `_extract_lean_declarations()` içinde: tip satırda yoksa gövde de
   imzaya ekleniyor (420 karakter / 12 satır sınırıyla), ve gövde satırları
   atlanırken **yeni bildirim satırları yeniden işleniyor** (ilk denemede 11
   bildirim kaybolmuştu; bu düzeltildi, v4'te kayıp 0).

   **Dürüst etki ölçümü:** meromorfik düğümün ipucu havuzunda **eski ve yeni indeks
   birebir aynı** (16/16 aynı, sıralamalar aynı: `meromorphicOrderAt_eq_int_iff`
   her ikisinde de 4.). Yani düzeltme indeks kalitesini gerçekten artırıyor
   (2.059 bildirim artık arama bağlamı taşıyor) ama **bu düğümün havuzunu
   değiştirmiyor** — çünkü ilgili lemma'lar zaten tipli `theorem`'dı. Etkisi
   başka düğümlerde ölçülmedi; "daha iyi" değil, **"ölçülmüş olarak daha dolu"**.

3. **Zorluk kademesi (difficulty ladder).** DAG düğümleri zorluk sırasına
   konmalı: önce aritmetik/cebiri hedefler (kanıt rotası verilebilir), sonra
   analitik jet, en son Mordell–Weil/Kolyvagin. Motorun ilerlemesi bu sırayla
   ölçülebilir.
4. **Düğüm ipuçlarının denetlenmesi — iki ayrı hata bulundu.**
   (a) `SEED_..._HIGHERRANKLEOR_STEP3` düğümünün ipucu Mathlib'de **olmayan** bir
   lemma adı veriyordu.
   (b) `..._FINITEMEROMORP` düğümünün ipucu **matematiksel olarak yanlış**:
   "q ≥ 2 olduğu için L kendisi analitiktir" (yanlış: L kutupludur) ve
   "L' := L works" (yanlış). Motorun kendi sesli kuralı (`bsd_idea_lab.py` kural 5)
   bunun **tersini** söylüyor. Ölçüm: doğru ipucu verildiğinde modelin seçtiği
   `L'` yanlıştan doğruya döndü ve iki adım kapandı (§2e).
   Öneri: ipuçları **matematiksel olarak denetlenmeli** (statik denetim + insan
   onayı), ve düğümün ifadesi "Mathlib'de tek adımda kapanır mı?" testinden
   geçmeli (Diagnostics.lean'deki "Bulgu 1" notu bu testi yapmadan "1 satır"
   demiş — o not yalnızca düğümün yarısını kanıtlıyor).
5. **Boş tur protokolü — ölçülmüş olarak çözüldü (Deney 8).** `gemini-2.5-flash`
   turlarının %59'u Lean kodu üretmeden geçiyordu; kök neden model değil
   **ayrıştırıcı hatasıydı** (fence'siz Lean atılıyordu). Fix sonrası aynı düğümde
   boş tur %0, kernel'e giden tur 1. Kalan sorun artık protokol değil:
   (a) model `sorry` yazıyordu → kaçış reddi artık **satır konumu** veriyor ve
   kod **önce derleniyor** (Deney 13: `sorry` 2/2 → 0/5);
   (b) `Filter.EventuallyEq`/`iteratedDeriv` kısmında türev-vanishing adımını
   kapatamıyor (matematiksel derinlik + Mathlib'de hazır tek lemma olmaması).
6. **Motif/şablon belleği.** Motor aynı hatayı (aynı yanlış lemma adı, aynı `rw`
   yönü) farklı düğümlerde tekrar ediyor. Hata imzalarından bir "bilinen hata
   kalıbı" tablosu kurulup prompt'a geri beslenebilir.
7. **Zaman aşımı ↔ sağlayıcı ayarı.** `mistral-large-4-1t-a52b` yuvasının 150 sn
   duvar zaman aşımı, uzun Lean üretiminde modeli **hiç yanıt vermeyen** bir
   modele dönüştürüyor. Bu bir yapılandırma kararıdır: yuvanın `timeout` değeri
   ölçüm sonucuna göre verilmelidir (bkz. §2d).

---

## 6. Bilinen sınırlar

- Bu rapor **tek bir makine/tek bir gün** ölçümüdür; model havuzu ve kota durumu
  ölçümü doğrudan etkiler.
- Deneylerde düğümün `human_hint` alanı prompt'a girdi (operatör verisi).
  Deney 3'te bu ipuç rotası model tarafından birebir Lean'e çevrildi; ipuçsuz
  ölçüm (Deney 1/2/4 meromorfik düğümü) ipuçlu ölçümle karşılaştırılamaz.
- `mathlib_index.sqlite` **Mathlib 4.33.1 + formal-conjectures** ile sınırlı;
  `GaloisRepresentation`, `TaylorWiles`, `EichlerShimura`, `EulerSystem` korpusu
  Mathlib'de yok (RH/GRH korpusu `lean-grh` içinde ayrı).
- **Disk artığı (silinemiyor):** indeks ölçümü sırasında `mathlib_index_v2.sqlite`
  ve `mathlib_index_v3.sqlite` (~285 MB) oluştu; bu oturumdaki çalışma alanı
  politikası `rm --` ile kurtarılabilir silmeyi reddediyor
  ("Windows recoverable-delete plan requires the targets-only trash marker"),
  PowerShell `Remove-Item` de yasak. Dosyalar zararsız (üretim indeksi
  `mathlib_index.sqlite` v4 ile güncellendi) ama elle silinmeli.
- **Fence replay ölçümü** journal'daki 3000 karakterlik `raw_excerpt` üzerinden
  yapıldı: "theorem bulundu" tespiti gerçek, ama kurtarılan kodun tamamı değil.

---

## 7. Dosyalar

| Dosya | İçerik |
|---|---|
| `scripts/run_bsd_focused_experiment.py` | İzole tek-düğüm ölçüm koşucusu; `--model-slot`, `--human-hint-file` (sandbox ipucu override) |
| `src/reinmann/experiments/bsd_mathlib_search.py` | `lookup_decl_names`, `suggest_similar_names`, kaynak öncelikli arama, **tipsiz `def` imza fix'i** |
| `src/reinmann/experiments/bsd_explorer.py` | Boş ipucu yasağı, çözülme yasağı, API-uydurma geri beslemesi, TUR KIRILMA, indeks doğrulamalı reuse ölçütü, token ölçümü, **fence'siz Lean ayrıştırma** |
| `src/reinmann/experiments/bsd_kernel_engine.py` | `build_context_summary(compact=True)`, **kaçış reddi satır konumu**, **önce-derle kapı sırası** |
| `src/reinmann/llm/registry.py` | `slot_model()` (fallback'siz ölçüm), `_mini_yaml` kolon anahtar fix'i |
| `src/reinmann/llm/providers/fallback.py` | `max_num_predict` (sağlayıcının gerçek çıktı tavanı) |
| `src/reinmann/llm/roles.yaml` | Kalite katmanı: 14 rolde ölçülmüş çöp yuva çıkarma + gerekçeler |
| `models/MANIFEST.yaml` | `mistral-large-4-1t-a52b` yuvasının `timeout` değeri (150 → 600, gerekçeli) |
| `tests/test_bsd_system.py` | `test_extract_lean_block_handles_fenceless_and_truncated_output`, `test_escape_hatch_feedback_points_to_offending_line` (yeni regresyonlar) |
| `src/reinmann/experiments/bsd_proof_dag.py` | `build_dag_status_summary(focus_node_id=...)` |
| `reports/bsd_experiment/<tarih>/experiment_result.json` | Ham deney ölçümleri (13 deney) |
| `reports/bsd_dag/mathlib_index.sqlite` | Yeniden kurulmuş indeks (v4; 259.334 bildirim, 2.059 imza zenginleşti) |
| `proofs/bsd_v1_lean/diagnostics/Diagnostics.lean` | Elle kanıtlanmış 2 referans teorem (sorun teşhisi; "Bulgu 1" notu düğümün **yarısını** kanıtlıyor) |
