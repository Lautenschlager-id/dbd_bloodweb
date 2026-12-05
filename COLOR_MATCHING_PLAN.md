# Color-Aware Bloodweb Image Matching Plan

## 1. Executive Summary & Clarification of Current Pipeline

Currently, bloodweb node recognition is handled by `src/core/bloodweb_grinding/ImageMatcher.py` together with `src/core/bloodweb_grinding/Resource.py` using **OpenCV (`cv2`) + NumPy + `threading`** (while Tesseract / `pytesseract` is only used in `src/core/bloodweb_grinding/BloodwebHandler.py` for OCR of `"BLOODWEB LEVEL <n>"`).

In the current pipeline:
1. `Resource.__init__` loads every processed template `.png` with `cv2.IMREAD_GRAYSCALE`, discarding both **color (`BGR`)** and **transparency (`Alpha`)**.
2. `ImageMatcher.__init__` converts the captured bloodweb screenshot (`image_source`) to grayscale via `cv2.cvtColor(..., cv2.COLOR_BGR2GRAY)`.
3. `ImageMatcher.match_with_resource` runs `cv2.matchTemplate(grayed_image_source, resource.grayed_image, cv2.TM_CCOEFF_NORMED)` across threads that share a mutable `image_mask_against_duplicates` array.

---

## 2. Root-Cause Analysis on the Example (`result/2026-12-05T20-25-21.980867/001/bloodweb.png`)

Inspecting `result/2026-12-05T20-25-21.980867/001/bloodweb.png` (`1080x1073`), `match_result.png`, and `logs.txt` alongside `src/config/presets.json` (`survivor` preset) reveals **four compounding issues** — not only grayscale matching.

### What actually happened in `001/bloodweb.png`
In `logs.txt`, the survivor preset loaded:
- `IconAddon_longLifeBattery.png` (`template_3`, blue, `threshold=0.762`, `priority=7`)
- `IconAddon_heavyDutyBattery.png` (`template_2`, green, `threshold=0.762`, `priority=8`)
- `IconAddon_battery.png` (`template_1`, brown, `threshold=0.762`, `priority=9`)

Yet `logs.txt` recorded **only one match**:
```text
Match(name=IconAddon_battery.png, threshold=0.76909, position=[(731, 874), (808, 951)])
```
That means:
- The **green** battery at the bottom-right (`(731, 874)`) was **NOT** identified by `IconAddon_heavyDutyBattery.png` — it was **false-matched by the brown `IconAddon_battery.png`**.
- The **blue** battery near center-right (`~(620, 413)`) was **completely missed** by `IconAddon_longLifeBattery.png`.

### Four Measured Root Causes

#### Cause A — Template Scale Mismatch (~12%–21% oversized templates)
At `screen_width: 2560`, `ImageProcessorAddon` generates `77x77` templates (`ResolutionAdapter.get_width(77)`), `ImageProcessorItem` generates `73x73`, and `ImageProcessorOffering` generates `93x93`. However, in `001/bloodweb.png`, the rendered addon nodes are **`~68x68` px** and offerings are **`~73x73` px**.

Measured `cv2.matchTemplate(..., cv2.TM_CCOEFF_NORMED)` peak scores on `001/bloodweb.png`:

| Template | At `77x77` (Gray) | At `77x77` (BGR) | At `68x68` (Gray) | At `68x68` (BGR) | True Node Location |
| --- | --- | --- | --- | --- | --- |
| `IconAddon_battery.png` (brown) | `0.79058` | `0.77519` | `0.8440` | `0.8266` | `(736, 880)` *(false match on green node!)* |
| `IconAddon_heavyDutyBattery.png` (green) | `0.73268` | `0.72554` | **`0.9336`** | **`0.9288`** | `(736, 880)` *(green battery)* |
| `IconAddon_longLifeBattery.png` (blue) | `0.65302` | `0.65665` | **`0.9312`** | **`0.9330`** | `(626, 417)` *(blue battery)* |

Because `77x77` misaligns the inner emblem (lightning bolt / arrows) and the `+` corner icon, both `heavyDutyBattery` (`0.73268`) and `longLifeBattery` (`0.65302`) fell below `0.762`, while the simpler white silhouette of the brown `battery` (`0.79058`) slipped above `0.762`.

#### Cause B — Grayscale + Why Raw BGR `TM_CCOEFF_NORMED` Alone Is Still Not Enough
1. **Grayscale collapses rarity colors**: Brown (`template_1`), green (`template_2`), blue (`template_3`), purple (`template_4`), red (`template_5`), and orange (`template_6`) backgrounds all map to similar dark-to-mid grayscale intensities behind a bright white (`~255`) icon and black (`~0`) border.
2. **Even in 3-channel BGR, `TM_CCOEFF_NORMED` suppresses color differences**:
   OpenCV's `TM_CCOEFF_NORMED` subtracts each channel's mean ($T'_c = T_c - \bar{T}_c$, $I'_c = I_c - \bar{I}_c$) and divides by standard deviation. Because the bright white icon and black border dominate variance equally across B, G, and R, the background's hue/color shift is largely canceled out.
   - Even at the exact `68x68` scale, `IconAddon_battery.png` (brown) still scores **`0.8266` in BGR `TM_CCOEFF_NORMED`** (`0.8323` masked) on the green node — still well above `0.762`!
   - By contrast, measuring **CIELAB chromaticity `(a*, b*)`** on the node's background pixels (opaque pixels with `25 < gray < 170`, excluding the white icon and black border) separates the rarities cleanly:

| Comparison (at `68x68`) | Masked `BGR CCOEFF` | Masked `1 - SQDIFF` | Background `mean Δab` | Background `mean ΔE_ab` |
| --- | --- | --- | --- | --- |
| **green** vs green node `(736, 880)` | `0.9411` | `0.9362` | **`4.1`** | **`9.4`** |
| **brown** vs green node `(736, 880)` | `0.8323` *(still > 0.762!)* | `0.8003` | **`35.4`** | **`36.3`** |
| **blue** vs blue node `(626, 417)` | `0.9524` | `0.9539` | **`3.0`** | **`4.7`** |
| **brown** vs blue node `(626, 417)` | `0.6553` | `0.5964` | **`23.4`** | **`23.5`** |
| **green** vs blue node `(626, 417)` | `0.7072` | `0.6779` | **`47.4`** | **`47.7`** |

This also explains why `src/config/presets.json` currently needs brittle threshold overrides and `match_and_skip` workarounds (such as `["blue addon: discipline", 0.88]`, `["brown addon: power bulb", 0.79]`, `"brown item: worn out tools"`, `"brown offer: *"`, `"green offer: *"`, `"red addon: tape"`).

#### Cause C — Alpha Channel Discarded
Processed templates in `image/processed/` are 4-channel `BGRA` images (`5718 / 5929` opaque pixels on a `77x77` addon). Discarding alpha forces `matchTemplate` to match transparent corners against whatever bloodweb chrome sits behind the node:
- Purchasable inner-ring nodes (like the blue battery at `(620, 413)`) have a bright golden/beige circular ring around them.
- Outer nodes have dark gray rings and spoke lines at varying angles.
Using the alpha channel as a `cv2.matchTemplate(..., mask=...)` mask isolates matching to the node itself.

#### Cause D — Thread Race Condition & Raster-Order Duplicate Masking
In `ImageMatcher.match_with_resource`:
1. `self.image_mask_against_duplicates[cy, cx] == 255` is read **outside** `with lock:`, creating a check-then-act race condition across threads.
2. Threads start in `self.resources` priority order, but OS thread scheduling decides which template finishes `matchTemplate` first and claims `image_mask_against_duplicates` — meaning a lower-scoring or lower-priority resource can block a `0.94` true match.
3. Within a single resource, `numpy.where(match_result >= threshold)` iterates in **top-to-bottom, left-to-right raster order** rather than descending score order. The first top-left pixel above threshold masks out the true center peak (which is why `logs.txt` recorded `(731, 874)` with `0.76909` instead of the peak `(732, 875)` with `0.79058`).

---

## 3. Proposed Fix & Improvement Plan

### Phase 1 — Preserve Color (`BGR` + `CIELAB`) and Alpha Mask in `Resource.py`
Update `src/core/bloodweb_grinding/Resource.py` to load templates with `cv2.IMREAD_UNCHANGED`:
1. Keep `bgr_image` (`image[:, :, :3]`) and `alpha_mask` (`(image[:, :, 3] > 128).astype(np.uint8) * 255` when 4 channels are present, else all-255).
2. Precompute per-template color verification metadata once at startup:
   - `lab_image = cv2.cvtColor(bgr_image, cv2.COLOR_BGR2LAB)`
   - `bg_mask`: boolean mask inside `alpha_mask` excluding the black border (`gray <= 25`) and bright white foreground sprite (`gray >= 170`) — i.e., the colored rarity background pixels. (Fallback to full `alpha_mask` if an icon has very few mid-tone pixels.)
   - `bg_mean_ab`: mean `(a*, b*)` vector over `bg_mask`.
   - `rarity_id`: parsed from `template_<id>` in `self.path` (if present), used for diagnostics and optional strict rarity gating.
3. In `ImageMatcher.__init__`, keep `self.image_source` in `BGR` (for matching) and precompute `self.lab_image_source = cv2.cvtColor(self.image_source, cv2.COLOR_BGR2LAB)` once per screenshot (alongside a clean copy for `match_result.png` painting so bounding boxes drawn in `Match.paint()` never affect anything else).

### Phase 2 — Two-Stage Color-Aware Matching in `ImageMatcher.py`
Replace single-pass grayscale `TM_CCOEFF_NORMED` with a two-stage pipeline per candidate:

1. **Stage 1 — Masked Color Shape Localization**:
   - Run `cv2.matchTemplate(image_bgr, template_bgr, cv2.TM_CCOEFF_NORMED, mask=mask_3)` (and optionally verify `1 - TM_SQDIFF_NORMED` only at candidate peaks, which is nearly free and does not subtract channel means).
   - Extract **local maxima** above a slightly permissive candidate floor (e.g., `min(threshold, 0.70)` when color verification is active, or `threshold`) using a `3x3` / `5x5` dilation peak filter + descending score sort instead of raster-order `numpy.where`.

2. **Stage 2 — CIELAB Chromaticity & Brightness Verification**:
   For each candidate `(x1, y1)` with patch `p_lab = self.lab_image_source[y1:y2, x1:x2]`:
   - Compute:
     - `mean_ab_diff = ||mean(p_lab[bg_mask, 1:]) - template.bg_mean_ab||_2`
     - `bg_dE_ab = mean(||p_lab[bg_mask, 1:] - template.lab_image[bg_mask, 1:]||_2)`
     - `mean_L_diff = |mean(p_lab[bg_mask, 0]) - mean(template.lab_image[bg_mask, 0])|` (guards against already-purchased/darkened or Entity-consumed red/black nodes)
   - **Color Gate + Composite Score**:
     - Reject cross-rarity false matches when `mean_ab_diff > max_ab_diff` (e.g., `18.0` in OpenCV 8-bit `Lab`, where true matches are `3–9` and cross-rarity mismatches are `23–55`) or `bg_dE_ab > max_de_ab` (e.g., `24.0`).
     - Compute a combined confidence score (or penalty) so exact color + shape matches always outrank wrong-color near-misses:
       $$\text{score} = w_{\text{shape}} \cdot S_{\text{ccoeff}} + w_{\text{sqdiff}} \cdot (1 - S_{\text{sqdiff}}) + w_{\text{color}} \cdot \exp\!\left(-\frac{\Delta E_{ab}}{\sigma}\right)$$
     - Keep `resource.threshold` compatibility from `settings.json` and `presets.json` (no breaking schema changes to `presets.json`).

### Phase 3 — Resolve Template Scale Mismatch & Add Lightweight Scale Calibration
Even with perfect color matching, a `77x77` template against a `68x68` node degrades scores by `~0.20–0.28`.
1. **Fix base template widths / padding**:
   - Audit `resource_icon_width` in `ImageProcessorAddon.py` (`77` vs `~68`), `ImageProcessorItem.py` (`73` vs `~66–69`), `ImageProcessorOffering.py` (`93` vs `~73`), `ImageProcessorBox.py`, and `ImageProcessorPerk.py` relative to `image/template/` transparent margins and `2560x1440` / `1920x1080` captures.
2. **Add automatic per-category scale calibration / small scale band in `ImageMatcher`**:
   - Cache resized template variants per `Resource` (e.g., `[0.88, 0.94, 1.00, 1.06]` or `64..77px`) or auto-calibrate the best scale factor per `(icon_category)` on the first bloodweb iteration of a run and reuse that exact scale on all subsequent webs in the session.
   - This protects against minor game UI-scale changes, resolution differences, or slight size differences between inner-ring and outer-ring bloodweb nodes with negligible runtime cost.

### Phase 4 — Thread-Safe, Score-Ordered Global Non-Maximum Suppression (NMS)
Eliminate the shared mutable `image_mask_against_duplicates` inside worker threads:
1. Each worker thread operates **read-only** on `self.image_source` / `self.lab_image_source` and returns its own list of candidate `Match` objects (using per-resource local-peak detection).
2. After `thread.join()`, run **deterministic global NMS** on the single-threaded main list:
   - Sort all candidates by **descending match confidence** (tie-breaking by `skip=True` first or `resource.priority` ascending).
   - Suppress overlapping candidates whose bounding-box IoU > `0.3` (or center distance < `0.5 * min(w, h)`).
3. **Why this matters for `match_and_skip` and priorities**:
   - The **highest-confidence true match** (both shape + color) owns each physical bloodweb node — regardless of thread completion order.
   - If the winning match at a node is a `match_and_skip` resource (`skip=True`), the node is skipped and no lower-scoring `match_and_grind` resource can accidentally claim it.
   - `BloodwebHandler._set_node_locations` still controls **click ordering** among the winning non-skipped nodes using `resource.priority` and `grind_strategy`.

### Phase 5 — Additional Accuracy & Robustness Improvements
1. **Explicit Rarity Classifier from `image/template/`**:
   - Sample canonical background color centroids directly from `image/template/{item,offering,perk,box}/{1..6}.png` in `CIELAB` (`a*, b*`) at startup.
   - For any candidate region, classify its nearest rarity `(1..6)` and reject if `candidate_rarity != resource_rarity` (when the resource specifies a `template_<id>`), with a small margin for borderline brown/orange tones.
2. **Inner-Detail / Gradient Verification for Visually Identical Variants**:
   - Items like `battery` / `heavyDutyBattery` / `longLifeBattery` or `flashlight` / `sportFlashlight` / `utilityFlashlight` share nearly identical outer silhouettes. Once color + scale are aligned, adding an optional inner-region edge/gradient check (`Sobel` magnitude or `TM_CCOEFF_NORMED` on the inner 60% crop) further increases margin between distinct variants of the same family.
3. **Entity-Consumed & Already-Purchased Node Filtering**:
   - Nodes already claimed or consumed by the Entity exhibit significantly lower luminance (`L*`) or a strong dark-red tint; checking `bg_mask` luminance bounds and color distance rejects dead nodes cleanly.
4. **Better Observability in `match_result.png` & `logs.txt`**:
   - Log both shape score and color distance (`dE_ab`) per match in `logs.txt`.
   - Optionally annotate `match_result.png` (`Match.paint()`) with short labels and scores (e.g., `longLifeBattery 0.95 (dE=4.7)`) and optionally draw skipped/rejected candidates in debug mode to make tuning `settings.json` and `presets.json` effortless.
5. **Backward Compatibility with `src/config/presets.json`**:
   - No changes to `src/config/presets.json` are required. Existing custom thresholds (e.g., `["blue addon: battery", 0.762]`) continue to work, while improved scale + color scoring will raise true matches into the `0.90–0.96` range and push cross-rarity false matches well below threshold.

---

## 4. Verification & Testing Plan (Offline + Live)

1. **Offline Regression Suite on Saved Captures (no game client required)**:
   - Add a repeatable script/test (outside `presets.json`) that instantiates `ResourceHandler('survivor')` and `ImageMatcher` against saved `result/*/bloodweb.png` fixtures.
   - On `result/2026-12-05T20-25-21.980867/001/bloodweb.png`, assert:
     - `IconAddon_heavyDutyBattery.png` (`template_2`, green) matches at `~(736, 880)`.
     - `IconAddon_longLifeBattery.png` (`template_3`, blue) matches at `~(626, 417)`.
     - `IconAddon_battery.png` (`template_1`, brown) produces **0 matches**.
2. **Cross-Rarity Confusion Matrix Check**:
   - Test all variants of multi-rarity families (`battery`, `flashlight`, `toolbox`, `discipline`, `oak`, `reagent`, `ward`) against saved bloodwebs to verify zero cross-color false positives at `default_match_and_grind_threshold: 0.75`.
3. **Performance Benchmark**:
   - Measure total `match_with_all_resources()` latency before/after color + scale changes to keep per-bloodweb matching well under ~200–300 ms.
