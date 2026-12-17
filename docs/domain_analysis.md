# CIPM Domain Analysis & Technical Specification

> Technical specification for `cipm-cli` downstream engineers (Agent 2: PDF Parser + SQLite, Agent 3: CLI + CIMA integration).
> Based on live inspection of the Spanish Ministry of Health CIPM portal (`sanidad.gob.es`), 5 downloaded PDF fixtures spanning 2019–2026 (Sessions 191, 210, 235, 253, 275), and a live CIMA REST API query (`CN 706934`).

---

## 1. Ministry of Health CIPM Index Page (`scraper.py`)

### 1.1 Source URL
- **Index URL**: `https://www.sanidad.gob.es/areas/farmacia/precios/comisionInteministerial/acuerdosNotasInformativas/home.htm`
- **HTTP status**: `200 OK`, static HTML (no JavaScript rendering required).
- **Politeness policy**: Always send `User-Agent: cipm-cli/0.1.0` and rate-limit to `>= 1.0` second between HTTP requests.

### 1.2 HTML Structure
All historical and recent documents (Sessions **177 through 275**, 2018–2026) live on this **single page** — there are no year subpages or pagination.

```html
<div class="container-fluid contenido">
  ...
  <section role="main" class="col-sm-8 col-md-9 informacion">
    <h1>Acuerdos y notas informativas CIPM</h1>
    <p>...</p>
    <ul>
      <li>
        <a href="../../../../../areas/farmacia/precios/comisionInteministerial/acuerdosNotasInformativas/docs/Nota_informativa_CIPM_Noviembre_2026.pdf"
           target="_blank" title="Se abrirá en una nueva ventana">
          Nota informativa CIPM Noviembre 2026
        </a>
      </li>
      <li>
        <a href="../../../../../areas/farmacia/precios/comisionInteministerial/acuerdosNotasInformativas/docs/Acuerdos_CIPM_275_.pdf"
           target="_blank" title="Se abrirá en una nueva ventana">
          Acuerdos CIPM 275
        </a>
      </li>
      ...
    </ul>
  </section>
</div>
```

- **Selector**: `section[role="main"] ul li a[href$=".pdf"]` (case-insensitive `.pdf` check; 134 `<li>` entries as of Dec 2026).
- **URL resolution**: Always use `urllib.parse.urljoin(BASE_URL, a["href"])`. Relative paths vary wildly:
  - `../../../../../areas/farmacia/precios/comisionInteministerial/acuerdosNotasInformativas/docs/...` (sessions 266–275)
  - `docs/...` (sessions 177–265)
  - Occasional missing `docs/` directory (e.g., `.../acuerdosNotasInformativas/Nota_informativa_CIPM_Octubre_2026.pdf`)

### 1.3 Document Types & Filename Variants
The list interleaves two document types:
1. **Acuerdos CIPM** (full structured decisions with tables, CNs, PVLs, ATCs, indications — **primary target**):
   - Link text patterns:
     - `Acuerdos CIPM 275`
     - `Acuerdos CIPM EXTRAORDINARIA 216`
     - `Acuerdos de la CIPM 177`
   - Filename variants observed on the portal:
     - `Acuerdos_CIPM_275_.pdf` (trailing underscore!)
     - `Acuerdos_CIPM_270-.pdf` (trailing hyphen!)
     - `Acuerdos_CIPM_269.pdf` (title case)
     - `ACUERDOS_CIPM_264.pdf` (uppercase)
     - `ACUERDOS_CIPM_2592.pdf` (revision digit suffix `2` appended directly to session number!)
     - `20230504_ACUERDOS_CIPM_233v2.pdf` (`YYYYMMDD_` prefix + `v2`)
     - `20222909_ACUERDOS_CIPM_226.pdf` (note Ministry date typo `YYYYDDMM`!)
     - `20211025_ACUERDOS_CIPM_EXTRAORDINARIA_2162.pdf` (`EXTRAORDINARIA` + revision digit `2`)
     - `ACUERDOS_CIPM_210_3_marzo_2021_web.pdf` (embedded Spanish date + `_web`)
     - `ACUERDOS_DE_LA_CIPM_191_web.pdf` (`_DE_LA_` + `_web`)
2. **Notas informativas** (short 1–3 page press summaries without full PVL tables):
   - Link text: `Nota informativa CIPM Noviembre 2026`, `Nota informativa CIPM 190`..`178`.
   - Note: Sessions **178–190** only have `Nota informativa CIPM XXX` (no separate `Acuerdos` PDF).

### 1.4 Scraper Extraction Rules & Known Portal Quirks
- **Extract `session_number` from anchor text, NOT filename** (because filenames append revision digits like `2592` for session 259 or `2283` for session 228!):
  ```python
  ACUERDOS_RE = re.compile(r"(?i)^Acuerdos\s+(?:de\s+la\s+)?CIPM\s+(?:EXTRAORDINARIA\s+)?(\d+)\b")
  ```
- **Known broken link on Ministry portal**:
  - `Acuerdos CIPM 273` currently points to `docs/Nota_informativa_CIPM_Septiembre_2026.pdf` (a copy-paste error by the Ministry webmaster).
  - **Mitigation**: `scraper.py` should flag or warn when an `Acuerdos CIPM N` link resolves to a URL containing `Nota_informativa` / `NOTAINFORMATIVA`, or verify the PDF page-1 header before indexing as full `Acuerdos`.
- **Session gaps**: Some session numbers are absent on the portal (e.g., 201, 202, 204, 207, 220) — never assume contiguous numbering.

---

## 2. Downloaded Fixture PDFs

Saved in `/home/chrglez/projects/cimp-cli/tests/fixtures/`:

| File | Session | Session Date | Pages | Era | Bookmarks |
|---|---:|---|---:|---|---|
| `Acuerdos_CIPM_275_.pdf` | 275 | 21 de octubre de 2026 | 46 | Era 2 (Modern) | Yes (46) |
| `ACUERDOS_CIPM_253.pdf` | 253 | 18 de diciembre de 2024 | 34 | Era 2 (Modern) | No (0) |
| `ACUERDOS_CIPM_235.pdf` | 235 | 15 de junio de 2023 | 35 | Era 2 (Modern) | No (0) |
| `ACUERDOS_CIPM_210_3_marzo_2021_web.pdf` | 210 | 3 de marzo de 2021 | 32 | Era 1 (Legacy) | No (0) |
| `ACUERDOS_DE_LA_CIPM_191_web.pdf` | 191 | 30 de mayo de 2019 | 23 | Era 1 (Legacy) | No (0) |

> **Library note**: `import pymupdf` is preferred over `import fitz` (PyMuPDF emits a `FutureWarning` for `fitz`).

---

## 3. PDF Document Structure & Template Evolution

All CIPM `Acuerdos` PDFs are Word-exported documents with a consistent running header on every page:
```text
SECRETARIA DE ESTADO DE SANIDAD    <page_num>    MINISTERIO DE SANIDAD
```
(In 2019 Session 191: `SECRETARIA GENERAL DE SANIDAD Y CONSUMO`).
**Important**: Strip running headers/page numbers before parsing body text, and ignore the header box if `pdfplumber` detects it as a 3-column table (`['', 'SECRETARIA DE ESTADO DE', '']`).

### 3.1 Session Metadata (Page 1)
Verbatim examples across eras:
- **275 (2026)**: `Sesión 275 de 21 de octubre de 2026` / body: `reunida el 21 de octubre de 2026.`
- **253 (2024)**: `Sesión 253 de 18 de diciembre de 2024`
- **235 (2023)**: `Sesión 235 de 15 de junio de 2023`
- **210 (2021)**: `SESIÓN 210 DE 3 DE MARZO DE 2021` / body: `reunida el 03 de marzo de 2021.`
- **191 (2019)**: `SESIÓN 191 DE 30 DE MAYO DE 2019`

Regex (matches all 5 fixtures):
```python
SESSION_META_RE = re.compile(
    r"(?i)Sesi[oó]n\s+(?:extraordinaria\s+)?(\d+)\s+de\s+(\d{1,2})\s+de\s+([a-záéíóúñ]+)\s+de\s+(\d{4})"
)
```
Convert Spanish month names (`enero`..`diciembre`) to ISO `YYYY-MM-DD`.

Pages 1–2 also contain a standard legal preamble defining blocks (`A.`, `B.`, `C.`, `D.`) and RDL 1/2015 **Artículo 92.1 a)–f)**, **Artículo 92.2**, and **Artículos 93, 96 y 98**. **Do not parse headings on Pages 1–2 as body sections** — body sections always start at `1) Acuerdos de Precio...` or `1. ACUERDOS DE PRECIO...` (Page 3 or 4).

### 3.2 Two Template Eras

| Feature | Era 1 (~2019–2021, e.g. 191, 210) | Era 2 (~2023–2026, e.g. 235, 253, 275) |
|---|---|---|
| Textual TOC (`Contenido`) | Absent (body starts page 3) | Present on page 2–3 (may span 2 pages, e.g. 235) |
| PDF Bookmarks (`doc.get_toc()`) | Absent (0) | Rare (present in 275, absent in 235 & 253) — **do not rely on it** |
| Block headings (Decision) | `1. ACUERDOS DE PRECIO Y FINANCIACIÓN DE MEDICAMENTOS`<br>`2. ACUERDOS DENEGATORIOS` | `1) Acuerdos de Precio y Financiación de Medicamentos`<br>`2) Acuerdos denegatorios` (or `2)Acuerdos denegatorios` without space!) |
| Category headings | `A) NUEVOS MEDICAMENTOS` / `A.` + subheadings `A.1 ...` & `A.2 ...`<br>`B) NUEVAS INDICACIONES` / `B.`<br>`C) ALTERACIONES EN LA OFERTA` / `C. ALTERACIONES DE LA OFERTA.)`<br>`D) ALEGACIONES` / `D.` | `a) Nuevos Medicamentos`<br>`b) Nuevas indicaciones` / `b) Nuevas Indicaciones.`<br>`c) Alteraciones en la oferta`<br>`d) Alegaciones` |
| Medicine expediente heading | Bullet `o ` + UPPERCASE name:<br>`o DOPAVIEW`<br>`o \nBOSULIF` | Roman numeral + name + leader dots:<br>`i) Quadrixam® ....................................`<br>`xvi) Fosfomicina..................................` |

### 3.3 Table of Contents (`Contenido`) in Era 2
Verbatim snippet from `Acuerdos_CIPM_275_.pdf` (Page 3):
```text
Contenido
1) Acuerdos de Precio y Financiación de Medicamentos ................................................... 4
a) Nuevos Medicamentos.................................................................................................. 4
i) Quadrixam® .................................................................................................................. 4
ii) Ospolot®....................................................................................................................... 5
...
2) Acuerdos denegatorios .............................................................................................. 39
a) Nuevos Medicamentos ............................................................................................... 39
i) Nephodol® ................................................................................................................... 39
```
- **1:1 match verified**: In CIPM 275, excluding category headings, TOC lists **36** medicine expedientes and the body contains **36** medicine expedientes and **36** `Principio activo:` blocks (100% match).
- **CRITICAL REGEX TRAP**: In Roman-numeral regexes, `c)` (=100) and `d)` (=500) match `^[ivxlcdm]+\)` and will collide with `c) Alteraciones en la oferta` and `d) Alegaciones`!
  - **Fix**: Always match category headings (`a)`/`b)`/`c)`/`d)`) **before** medicine headings, AND restrict Roman numerals in medicine headings to `^(?:x{0,3}(?:ix|iv|v?i{0,3}))\)` (i.e. 1–39, no `c`/`d`/`l`/`m`), with optional space after `)` (handles typos like `ii)Trulicity®` and `iii)Opdivo®` seen in Session 235).

### 3.4 Decision & Category Normalization
Map all heading variants to canonical enum values:
- `decision`:
  - `accepted` ← `1) Acuerdos de Precio y Financiación...` / `1. ACUERDOS DE PRECIO Y FINANCIACIÓN...`
  - `denied` ← `2) Acuerdos denegatorios` / `2)Acuerdos denegatorios` / `2. ACUERDOS DENEGATORIOS`
- `category`:
  - `new_medicine` ← `a) Nuevos Medicamentos` / `A) NUEVOS MEDICAMENTOS` / `A.1 ...` / `A.2 ...` (optionally preserve `subcategory`: `A.1` vs `A.2` when present in Era 1)
  - `new_indication` ← `b) Nuevas indicaciones` / `B) NUEVAS INDICACIONES`
  - `offer_alteration` ← `c) Alteraciones en la oferta` / `C) ALTERACIONES DE LA OFERTA`
  - `allegations` ← `d) Alegaciones` / `D) ALEGACIONES`

---

## 4. Presentations Table Structure & Extraction Strategy

### 4.1 Semantic Table Schemas
Across all 5 PDFs (2019–2026), presentation tables follow **4 semantic schemas**:

1. **Standard Financed (6 logical cols)** — `accepted` + `new_medicine` / `new_indication` / `allegations`:
   `LABORATORIO | MEDICAMENTO | FORMATO | CN | Precio € | Criterios para la financiación`
   (Era 1 uses `PRECIO €`; sometimes header says `Criterios para la revisión` or `Criterio`.)

2. **Price Revision (7 logical cols)** — `accepted` + `offer_alteration`:
   `LABORATORIO | MEDICAMENTO | FORMATO | CN | Precio Actual € | Precio Nuevo € | Criterios para la revisión`
   Verbatim example (`Cisplatino Accord EFG®`, CIPM 275 p.16):
   `ACCORD HEALTHCARE, S.L.U | CISPLATINO ACCORD 1 mg/ml CONCENTRADO PARA SOLUCION PARA PERFUSION EFG | 1 vial de 10 ml | 673372 | 2,23 | 7,5 | Art. 96.2`
   - Store `pvl_previous` (`2.23`) and `pvl` (`7.50`) — or at minimum `pvl = Precio Nuevo €` and `pvl_current = Precio Actual €`.

3. **Stepped Multi-Year Revision (8 logical cols, rare)** — observed in CIPM 235 `Briviact®` (p.18):
   `LABORATORIO | MEDICAMENTO | FORMATO | CN | Precio Actual € | Precio Nuevo € (Step 1) | Precio Nuevo € (Step 2) | Criterios`
   Example: `UCB PHARMA SA | BRIVIACT 10 MG/ML SOLUCION ORAL | 1 envase de 300 ml | 710029 | 96 | 80,64 | 76,80 | Art. 96.2`
   - Store final price (`76.80`) as `pvl` (and previous as `96.00`), preserving raw price list if desired.

4. **No-Price Table (5 logical cols)** — `denied` expedientes & `exclusion` alterations:
   `LABORATORIO | MEDICAMENTO | FORMATO | CN | Criterios para la financiación` (or `Criterios para la exclusión`)
   Verbatim example (`Rezdiffra®`, CIPM 275 p.44):
   `MADRIGAL PHARMACEUTICALS SPAIN S.L. | REZDIFFRA 100 MG COMPRIMIDOS RECUBIERTOS CON PELICULA | 28 comprimidos | 768843 | d)`
   - `pvl` is `NULL` (`None`). Note that denied tables frequently still label the last column `Criterios para la financiación`!

### 4.2 Critical Table Extraction Pitfalls & Recommended Algorithm

1. **Phantom empty columns & header/body column shift**:
   Both `pymupdf` (`page.find_tables()`) and `pdfplumber` (`page.extract_tables()`) produce phantom `""` columns when Word borders shift by 1pt between header and body rows!
   Example from CIPM 275 p.4 (`Quadrixam`):
   ```python
   Header: ['LABORATORIO', 'MEDICAMENTO', 'FORMATO', 'CN', 'Precio €', '', 'Criterios', '']
   Row 1:  ['LABORATORIOS SERVIER SL', 'QUADRIXAM 5 MG/...', '30 cápsulas', '770716', '16', 'e)', '', '']
   ```
   Notice `'e)'` landed in column 5 (`''`), while `'Criterios'` was in column 6!

2. **Anchor-based row parsing (RECOMMENDED)**:
   Do **NOT** map body cells by raw header column index. Instead, for every candidate data row:
   - Normalize cell whitespace (`' '.join((c or '').split())`).
   - Skip header rows (rows containing `LABORATORIO` or `MEDICAMENTO` or `Criterios para`).
   - Find the **CN cell** matching `^\d{6}$` (6 digits). If no 6-digit CN is found, skip the row (filters out Ministry page headers, wrapped header fragments like `['', '', '', '', '', 'para la']`, etc.).
   - **Left of CN**:
     - If 3 non-empty cells: `(laboratorio, medicamento, formato)`
     - If cells are empty due to vertical merge (see #3 below), positionally preserve non-phantom columns left of CN and **forward-fill (`ffill`)** `laboratorio` and `formato` from the previous row in the same table/expediente!
   - **Right of CN**: collect non-empty cells `right = [c for c in row[cn_idx+1:] if c]`:
     - Last cell matching criteria pattern (`[a-f]\)`, `Art\.`, `92`, `93`, `96`, `98`) → `criteria_raw`; remaining cells → `prices`.
     - `len(prices) == 0` → `pvl = None`, `pvl_previous = None`
     - `len(prices) == 1` → `pvl = parse_es_decimal(prices[0])`
     - `len(prices) >= 2` → `pvl_previous = parse_es_decimal(prices[0])`, `pvl = parse_es_decimal(prices[-1])`

3. **Vertically merged cells (`LABORATORIO` and `FORMATO`)**:
   - In `Quadrixam®` (275 p.4), `LABORATORIO` is merged across 3 rows (`''` in rows 2–3).
   - In `Rezdiffra®` (275 p.44), **both** `LABORATORIO` AND `FORMATO` (`28 comprimidos`) are merged across 3 rows (`''` in rows 2–3).
   - **Rule**: Forward-fill `laboratorio` and `formato` within the same expediente when empty.

4. **Tables split across page breaks (continuation tables without headers)**:
   - Example: `xvi) Fosfomicina` (CIPM 275, pages 28–29) — 6+ different laboratories; page 29 starts directly with `NEURAXPHARM SL. | FOSFOMICINA QUALIGEN ... | 672514 | 1,60 | 2,24 | Art. 96.2` with **no header row**.
   - Also seen in CIPM 235 (`Briviact®`) and CIPM 210 (`Aproxxamlo`).
   - **Rule**: Associate every table on a page with the **currently active expediente** (tracking page order and y-coordinates), so headerless continuation tables automatically attach to the previous page's open expediente!

5. **Expedientes with 0 tables**:
   - Example: `i) Teceos®` (CIPM 275, p.8–9, `Nuevas indicaciones`) has **no presentations table at all** in the PDF.
   - **Rule**: Never require `len(presentations) > 0` for an expediente to be valid.

6. **Table position relative to metadata**:
   - Usually the table appears immediately after the medicine heading (`Quadrixam®`, `Ospolot®`, `Opdivo®`).
   - Sometimes `Principio activo:` and `Indicación terapéutica autorizada:` appear **before** the table (`Rezdiffra®`, CIPM 275 p.44).
   - **Rule**: Segment the document into expediente text/table blocks by medicine heading boundaries first, then extract tables and metadata independently from the entire expediente block.

### 4.3 Spanish Price & Criteria Parsing
- **Price formats observed**:
  - Integer: `16`, `21`, `70`, `570`, `1300`
  - Decimal comma: `1,60`, `2,23`, `7,5`, `274,72`, `198,9`
  - Thousands dot + decimal comma: `2.886,59`, `1.425`
  - **Parser**: Strip `€` and spaces, remove `.` (thousands separator), replace `,` with `.`, parse as `float` / `Decimal`:
    ```python
    def parse_es_price(raw: str) -> float | None:
        s = re.sub(r"[€\s]", "", raw.strip())
        if not re.match(r"^\d{1,3}(?:\.\d{3})*(?:,\d+)?$|^\d+(?:,\d+)?$", s):
            return None
        return float(s.replace(".", "").replace(",", "."))
    ```
- **Criteria formats observed**:
  - Art. 92.1 letters: `a)`, `c)`, `d)`, `e)`, `a) y c)`, `c) y d)`, `a), c) y d)`
  - Legal articles: `Art. 96.2`, `Art. 92.2`, `Art. 93`, `Art. 98`
  - Store both `criteria_raw` (verbatim) and normalized list/codes (e.g., `["a", "c"]` or `["Art. 96.2"]`).

---

## 5. Per-Expediente Metadata Fields

### 5.1 `Principio activo` & ATC Decomposition
Observed variants across all 5 PDFs:
- Standard (100% of CIPM 275, ~90% of 235/253):
  - `Principio activo: C09BX06 - Perindopril, bisoprolol, amlodipino e indapamida`
  - `Principio activo: V09BA04 – butedronato tetrasódico` (en-dash `–`!)
- Reversed order (253, 191):
  - `Principio activo: denosumab- M05BX04`
  - `Principio activo: patiromer, V03AE09`
- Period / space / prefix separators (235, 210, 191):
  - `Principio activo: V07AB92.Sodio cloruro (disolvente/diluyente).`
  - `Principio activo: ATC S01AA27- Cefuroxima`
  - `Principio activo: código ATC: L01XC17 Nivolumab`
  - `Principio activo: C10BX05 rosuvastatina y ácido acetilsalicílico`
- Missing ATC or Ministry typos (253, 210, 191):
  - `Principio activo: Ibuprofeno 400 mg (aportados por 770 mg de ibuprofeno arginina).` (no ATC)
  - `L04AC2` (6 chars), `V09X05` (6 chars), `L002BB04` (8 chars), `B05Z B` (space in ATC)

**Recommended extraction**:
1. Match line starting with `Principios?\s+activos?\s*:` (case-insensitive).
2. Search for canonical 7-char ATC `r"\b([A-Z]\d{2}[A-Z]{2}\d{2})\b"`.
3. Extract `active_ingredient` by stripping the matched ATC code, `código ATC:`, `ATC`, and leading/trailing punctuation (`-`, `–`, `—`, `.`, `,`, `:`).
4. Hierarchical decomposition (for valid 7-char ATC, e.g. `C09BX06`):
   - `atc_code` / `atc_level5`: `C09BX06` (7 chars)
   - `atc_level4`: `C09BX` (5 chars)
   - `atc_level3`: `C09B` (4 chars)
   - `atc_level2`: `C09` (3 chars)
   - `atc_level1`: `C` (1 char)

### 5.2 Therapeutic Indications
Depending on category, an expediente may have 1 to 3 indication blocks:
- `Indicación terapéutica autorizada:` / `Indicaciones terapéuticas autorizadas:` / `Indicación terapéutica:` (Era 1)
- `Indicaciones terapéuticas autorizadas y financiadas:` (common in `offer_alteration`)
- `Indicación terapéutica financiada:` / `Indicaciones terapéuticas financiadas:` (common in `new_indication`)
- `Indicación terapéutica objeto de este expediente:` / `Indicaciones terapéuticas objetos de estos expedientes:` (`new_indication`)

Capture multi-paragraph text between these labels and the next known label (`Condiciones de prescripción y dispensación:` or `Con respecto a este medicamento`).

### 5.3 Prescription & Dispensing Conditions
Label: `Condiciones de prescripción y dispensación:` (may wrap across 2 lines, e.g. `Diagnóstico hospitalario. Dispensación en Servicios\nde Farmacia de los Hospitales`).
Observed raw values:
- `Con receta médica.` / `Receta médica.` / `Con receta.`
- `Con receta médica. Uso hospitalario.` / `Receta médica. Uso Hospitalario.` / `Con receta médica. UH.`
- `Con receta médica. Diagnóstico hospitalario.` / `Con receta. Diagnostico Hospitalario.` (missing accent)
- `Receta médica. Visado inspección.`
- `Sin receta médica.`

Also check the agreement bullets (`Asimismo, acuerda:`) for structured flags:
- **Visado**: `mediante visado` vs `sin necesidad de visado`
- **Hospital pharmacy dispensing (DH without visado)**: `Servicios de Farmacia de los Hospitales`
- **SEGUIMED tracking**: `SEGUIMED`
- **Annual price/sales review**: `Revisión anual de las ventas y de los precios`

### 5.4 Resolution / Agreement Text
Starts with `Con respecto a este medicamento, la Comisión acuerda...` (or `Con respecto a estos medicamentos, la Comisión acuerda...`) and continues through `Asimismo, acuerda:` bullets until the next medicine heading or section boundary.

---

## 6. CIMA REST API Verification (`CN 706934` — Opdivo)

Live test request:
- `GET https://cima.aemps.es/cima/rest/medicamento?cn=706934`
- `User-Agent: cipm-cli/0.1.0`, `Accept: application/json`
- Status: `200 OK`

### Key JSON Fields Returned
| Field | Example (`CN 706934`) | Type & Notes |
|---|---|---|
| `nregistro` | `"1151014002"` | AEMPS registration number |
| `nombre` | `"OPDIVO 10 MG/ML CONCENTRADO PARA SOLUCION PARA PERFUSION"` | Full authorized medicine name |
| `pactivos` | `"NIVOLUMAB"` | Active ingredient(s) summary string |
| `labtitular` | `"Bristol-Myers Squibb Pharma Eeig"` | Marketing Authorization Holder (MAH) |
| `labcomercializador` | `"Bristol Myers Squibb S.A."` | Local commercializing lab in Spain |
| `cpresc` | `"Uso Hospitalario"` | Prescription/dispensing condition |
| `estado.aut` | `1436133600000` | Authorization date (Unix epoch ms) |
| `comerc` | `true` | Currently commercialized in Spain (`bool`) |
| `receta` | `true` | Requires prescription (`bool`) |
| `generico` | `false` | Generic (`bool`) |
| `biosimilar` | `false` | Biosimilar (`bool`) |
| `huerfano` | `false` | Orphan drug (`bool`) |
| `triangulo` | `false` | Additional monitoring black triangle (`bool`) |
| `conduc` | `true` | Affects driving (`bool`) |
| `psum` | `false` | Active supply shortage flag (`bool`) |
| `ema` | `true` | Centrally authorized via EMA (`bool`) |
| `nosustituible` | `{"id": 1, "nombre": "Biológicos"}` | Non-substitutable category (optional) |
| `dosis` | `"10 mg/ml"` | Strength string |
| `formaFarmaceutica.nombre` | `"CONCENTRADO PARA SOLUCIÓN PARA PERFUSIÓN"` | Pharmaceutical form |
| `viasAdministracion` | `[{"id": 42, "nombre": "VÍA INTRAVENOSA"}]` | Administration routes |
| `atcs` | `[{"codigo": "L01F", "nivel": 3, ...}, {"codigo": "L01FF", "nivel": 4, ...}, {"codigo": "L01FF01", "nombre": "Nivolumab", "nivel": 5}]` | ATC hierarchy with official Spanish descriptions (levels 3–5) |
| `presentaciones` | `[{"cn": "706934", "nombre": "...", "comerc": true, "psum": false, "estado": {"aut": ...}}]` | Presentation-level status |
| `docs` | `[{"tipo": 1, "url": "...FT_1151014002.pdf", "urlHtml": "..."}, {"tipo": 2, ...}, {"tipo": 3, ...}]` | `tipo 1` = Ficha Técnica (SmPC), `tipo 2` = Prospecto (PIL), `tipo 3` = IPE |
| `fotos` | `[{"tipo": "materialas", "url": "..."}, {"tipo": "formafarmac", "url": "..."}]` | Packaging & dosage form thumbnails |

> **Note for Agent 3**: Newly authorized or denied CIPM medicines (e.g., recently evaluated in Session 275) may return `204 No Content` or empty body from CIMA if not yet registered/authorized in Spain — handle non-200 / empty responses gracefully with caching in SQLite (`cima_cache`).

---

## 7. Summary of Edge Cases Checklist for Parser Tests

1. **Broken Ministry link**: `Acuerdos CIPM 273` links to `Nota_informativa_CIPM_Septiembre_2026.pdf`.
2. **Filename session-number traps**: `ACUERDOS_CIPM_2592.pdf` is Session `259` (rev 2), `Acuerdos_CIPM_275_.pdf` has trailing `_`, `Acuerdos_CIPM_270-.pdf` has trailing `-`.
3. **Roman-numeral vs category collision**: `c)` and `d)` are valid Roman numerals — must match categories before medicine headings.
4. **Missing spaces in headings**: `2)Acuerdos denegatorios`, `ii)Trulicity®`, `iii)Opdivo®`.
5. **Era 1 vs Era 2 headings**: `1. ACUERDOS...` / `A.1` / `o BOSULIF` (2019–2021) vs `1) Acuerdos...` / `a)` / `i) Quadrixam® ...` (2023–2026).
6. **Phantom table columns & header/body shift**: Must anchor row parsing on 6-digit `CN`, not raw header column index.
7. **Vertically merged `LABORATORIO` AND `FORMATO`**: Forward-fill both within an expediente (`Quadrixam®`, `Rezdiffra®`).
8. **Page-break split tables without repeated headers**: `Fosfomicina` (CIPM 275 p.28–29), `Briviact®` (CIPM 235), `Aproxxamlo` (CIPM 210).
9. **Multi-laboratory single expediente**: `Fosfomicina` (CIPM 275) has 6+ laboratories under one expediente.
10. **0-table expedientes**: `Teceos®` (CIPM 275 p.8–9) has no presentations table.
11. **Table after metadata**: `Rezdiffra®` (CIPM 275 p.44) puts `Principio activo` and `Indicación` before the table.
12. **0, 1, 2, or 3 price columns**: Denied/exclusion (0), standard accepted (1), offer alteration (2: `Precio Actual €` & `Precio Nuevo €`), stepped revision (3: `Briviact®` in 235).
13. **Spanish number formatting**: `16`, `7,5`, `274,72`, `1.425`, `2.886,59`.
14. **Non-standard `Principio activo` / ATC**: En-dash `–`, period `.`, reversed `denosumab- M05BX04`, missing ATC, or 6/8-char Ministry typos.
15. **Multi-line `Condiciones de prescripción y dispensación` & running page headers**: Strip `SECRETARIA DE ESTADO DE SANIDAD` / `MINISTERIO DE SANIDAD` headers and page numbers before text extraction.
