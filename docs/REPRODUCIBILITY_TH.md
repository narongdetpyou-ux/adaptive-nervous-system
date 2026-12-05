# วิธีตรวจซ้ำผล ANS

[รายงานปิดการวิจัยและรายการผลที่ควรได้](ANS_RESEARCH_TH.md#วิธีตรวจซ้ำจาก-github)

## ตรวจหลักฐานจาก clone ใหม่

ใช้ Python 3.12 และรันจากราก repo

### บันทึกรอบทดลอง

เปิด `run_manifest.json` ของชุดที่ต้องการตรวจ มี commit ของหลักฐาน ลิงก์โปรโตคอล คำสั่งคำนวณซ้ำ ผลที่ควรเห็น และคำตัดสินที่เผยแพร่แล้ว [BTS ชุดยืนยันเดิม](decline-guard-bts-validation/run_manifest.json) · [BTS ทดลองใช้ประกาศเปิดสนามบิน](decline-guard-bts-validation/recovery-signal-audit/run_manifest.json) · [OSM ตุลาคม](../benchmarks/osm_pregrant/timing/run_manifest.json)

```bash
python3.12 docs/verify_run_manifest.py \
  docs/decline-guard-bts-validation/run_manifest.json \
  docs/decline-guard-bts-validation/recovery-signal-audit/run_manifest.json \
  benchmarks/osm_pregrant/timing/run_manifest.json
```

ตัวตรวจคำนวณและเทียบ SHA-256 ของไฟล์ที่ระบุใน `artifacts` แล้วเทียบคำตัดสินจากไฟล์ผล ควรได้ `result: verified` พร้อมจำนวนไฟล์ 7 สำหรับ BTS ชุดยืนยันเดิม, 6 สำหรับ BTS รอบพัฒนา และ 5 สำหรับ OSM ใช้คำสั่งใน `verification.commands` เพื่อคำนวณคะแนนซ้ำตามขอบเขตที่ระบุ

### ตรวจ BTS และ OSM บน GitHub Actions

ผู้มีสิทธิ์รัน workflow เปิด **Actions → Verify published evidence → Run workflow** จาก `main` แล้วดู **Summary** ของรอบนั้น Workflow ตรวจแฮชตาม manifest และคำนวณคะแนนซ้ำสำหรับ BTS ชุดยืนยันเดิม, BTS รอบพัฒนา และ OSM [ไฟล์ workflow](../.github/workflows/published-evidence.yml)

ผลสรุปแสดง commit ที่ตรวจ จำนวนไฟล์ที่ผ่าน SHA-256 และคำตัดสินของการทดลองเดิม เมื่อเข้าสู่ระบบ GitHub และมีสิทธิ์อ่าน repo สามารถดาวน์โหลดรายงาน JSON จาก **Artifacts** ได้ ชื่อ artifact ลงท้ายด้วยเลขครั้งที่รัน เช่น `published-evidence-check-1` รายงานบันทึก commit ของตัวตรวจและ commit ของหลักฐานแยกกัน

### Mosaic Queue v1 · ชุดยืนยันภาพใหม่

GitHub Actions มีงาน **Verify Mosaic validation evidence** สำหรับตรวจประวัติซอร์สและไฟล์หลักฐาน คำนวณคะแนนกับช่วง bootstrap จากบันทึกเดิม และแสดงจำนวนคำขอที่ส่งทันแยกตามขนาด ดู [คำสั่งรันจาก clone](../benchmarks/mosaic_runner/RESEARCH_REVIEW_TH.md#ตรวจซ้ำจาก-github) และ [คำตัดสินเดิม](../benchmarks/mosaic_runner/results_summary.json)

งานเดียวกันคำนวณคะแนนจากสำเนาบันทึกรอบที่ GitHub Actions สร้างภาพใหม่ด้วย ใช้ NumPy รุ่นเดียวกับตัวตรวจชุดยืนยันแล้วรัน `python3.12 benchmarks/mosaic_runner/verify_source_reproduction.py` ควรได้ `verified` และคำตัดสิน `FAIL` [ที่มาและแฮชของสำเนา](../benchmarks/mosaic_runner/evidence/source-reproduction-47441349931/manifest.json) · [ไฟล์บันทึกรอบรัน](../benchmarks/mosaic_runner/evidence/source-reproduction-47441349931/mosaic-reproduction.zip)

### Mosaic Queue v1

```bash
python3.12 benchmarks/mosaic_v1/check_results.py
```

ตัวตรวจใช้ไลบรารีมาตรฐาน ควรเห็นสองบรรทัดนี้ [ตัวตรวจ](../benchmarks/mosaic_v1/check_results.py) · [หลักฐาน](../benchmarks/mosaic_v1/results/)

```text
current_v5 FAIL 21 of 22 timing checks; integrity passed
size_600_0.03 PASS 22 of 22 timing checks; integrity passed
```

### OpenStreetMap ประเทศไทย

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r benchmarks/osm_pregrant/requirements.txt
osm_score=$(mktemp)
python benchmarks/osm_pregrant/verify_timing.py score \
  benchmarks/osm_pregrant/timing/october benchmarks/osm_pregrant/timing \
  --freeze benchmarks/osm_pregrant/timing/freeze.json --write "$osm_score"
cmp benchmarks/osm_pregrant/timing/october/score.json "$osm_score"
```

`cmp` ไม่มีข้อความเมื่อผลตรงทุกไบต์ คะแนนควรได้ `correct_runs: 18`, `total_runs: 18` และ `decision: FAIL` เนื่องจากเวลารวมเกินเกณฑ์ [วิธีตรวจจากบันทึก](../benchmarks/osm_pregrant/TIMING_TH.md#ตรวจซ้ำจากบันทึก) · [คะแนนเดิม](../benchmarks/osm_pregrant/timing/october/score.json)

### เที่ยวบิน BTS

คำนวณคะแนนซ้ำจากหลักฐานใน clone โดยใช้ไลบรารีมาตรฐานของ Python

```bash
python3.12 docs/decline-guard-bts-validation/verify_published_scores.py
```

ควรได้ `result: verified`, `forecast_rows_checked: 4330` และ `scorecard_rows_recomputed: 640` ตัวตรวจเทียบชั่วโมงและยอดเที่ยวบินกับ `coverage.json` และตรวจ SHA-256 ของ `coverage.json` กับ `frozen.json` ตามค่าอ้างอิงในหลักฐาน ผลแสดงทางหน้าจอ และหากข้อมูลผิดจะจบด้วยรหัสข้อผิดพลาด [คำพยากรณ์](decline-guard-bts-validation/results/forecasts.csv) · [ตารางคะแนน](decline-guard-bts-validation/results/scorecard.csv)

ผลตรวจคะแนน `verified` ยืนยันว่าคำนวณจากหลักฐานที่บันทึกแล้วได้ตรงกัน คำตัดสินการทดลองที่บันทึกใน `published_bts_decision` คือ **ไม่ผ่าน** โดยผ่าน 34 ข้อ ไม่ผ่าน 18 ข้อ และประเมินไม่ได้ 2 ข้อ [รายงานและคำตัดสิน BTS](decline-guard-bts-validation/README.md)

ผลรอบทดลองใช้ประกาศเปิดสนามบินคำนวณซ้ำด้วย `python3.12 docs/decline-guard-bts-validation/verify_recovery_audit.py` จากเวลาเผยแพร่ที่บันทึกและคำพยากรณ์เดิม ตัวตรวจเทียบคะแนนรวมและรายเหตุการณ์กับไฟล์ผล รอบนี้ยังไม่ให้คะแนนชุดยืนยันใหม่ [รายงานรอบพัฒนา](decline-guard-bts-validation/recovery-signal-audit/README.md)

#### ตรวจข้อมูลต้นทาง BTS

การตรวจแฮชไฟล์ BTS ต้นทางครบ 41 เดือนใช้ตัวตรวจในชุด ZIP ให้แตก ZIP ไปยังไดเรกทอรีนอก clone วางไฟล์ต้นทางจาก manifest ที่ `reserved/<ปี>-<เดือน>.zip` เช่น `reserved/2017-6.zip` จากนั้นรัน `python3.12 verify_results.py` ในไดเรกทอรีที่แตกไฟล์ คำสั่งคำนวณตารางคะแนนซ้ำและตรวจแฮชไฟล์ต้นทางก่อนเขียน `results/verification.json` [ชุด ZIP](decline-guard-bts-validation/ANS_Decline_Guard_BTS_2026-12-03.zip) · [รายการไฟล์ต้นทางและ SHA-256](decline-guard-bts-validation/results/manifest.json)

## รันการทดลองเต็ม

- **Mosaic ชุดยืนยันภาพใหม่** ใช้คำสั่งเดียวจาก clone ปกติบน Linux x86-64 ที่มี Docker หรือเปิด workflow **Reproduce Mosaic from source images** บน GitHub Actions ทั้งสองทางดาวน์โหลดและตรวจ SHA-256 ของภาพต้นทาง 36 เฟรม แล้ววัดผลใหม่ครบสามวิธี [คำสั่งและตำแหน่งหลักฐาน](../benchmarks/mosaic_runner/README.md#รันชุดยืนยัน)
- **Mosaic Queue** ใช้ Linux, NumPy 2.3.5 และ Montage 6.1 สคริปต์ดาวน์โหลดภาพ 2MASS และใช้ checkout ซอร์ส V5 ที่ตรึงไว้ [คำสั่งรัน Mosaic Queue](../benchmarks/mosaic_v1/README.md)
- **Mosaic Stage Limits** ใช้ภาพ 2MASS, Montage และ Linux ที่จำกัด CPU ผ่าน cgroup ได้ [คำสั่งรัน Stage Limits](../benchmarks/mosaic_limits_v1/README.md#run-it)
- **OSM** ใช้ PostgreSQL/PostGIS, osm2pgsql และ osmium ด่านกันยายนต้องมีไฟล์ `ANS_OSM_Thailand_September_Evidence.zip` จาก ChatGPT Library และบัญชีที่มีสิทธิ์เข้าถึง ด่านตุลาคมใช้ต้นทาง Geofabrik ตามรายการที่ตรึง [เตรียมด่านกันยายน](../benchmarks/osm_pregrant/README.md#รันด่านความถูกต้องกันยายนซ้ำ) · [รันด่านเวลา](../benchmarks/osm_pregrant/TIMING_TH.md#รันการทดลองเต็ม)
- **BTS** ใช้แพ็กเกจและ ZIP ต้นทาง 41 เดือนตามขั้นตรวจข้างต้น ใช้ Python, NumPy, Pandas และ tzdata ตาม `frozen.json` จากสำเนาที่แตกไว้สำหรับรันใหม่ เรียก `python3.12 validate.py audit`, `python3.12 validate.py forecast` และ `python3.12 validate.py score` ตามลำดับ [สภาพแวดล้อมและแฮช](decline-guard-bts-validation/frozen.json) · [รายงานและแพ็กเกจ](decline-guard-bts-validation/README.md#ไฟล์สำหรับตรวจซ้ำ)
- **การบูรณาการ UCI และ BPI** ใช้ไฟล์เหตุการณ์ต้นฉบับและคำสั่งของแต่ละชุด เขียนผลลงโฟลเดอร์ใหม่ [วิธีรัน](WORKLOAD_INTEGRATION_TH.md#รันซ้ำ)
- **Colab v0.4 ต้นฉบับ** ใช้ `Adaptive_Nervous_System_v040.zip` จาก Dropbox และบัญชีที่เข้าถึงพื้นที่ ANS ได้ Notebook ตรวจ manifest ของแพ็กเกจเต็ม [ที่ตั้งไฟล์และคู่มือ](../simulation/GITHUB_START.md#ต้นฉบับและไฟล์ฉบับเต็มอยู่ที่ไหน)

## ที่มาของข้อมูล

- ภาพท้องฟ้า 2MASS ดาวน์โหลดจาก NASA/IPAC IRSA ตอนรัน เงื่อนไขและคำขอบคุณอยู่ในคู่มือ Mosaic [คู่มือและแหล่งภาพ](../benchmarks/mosaic_v1/README.md)
- ข้อมูลแผนที่ © OpenStreetMap contributors ใช้ ODbL โดย Geofabrik จัดทำไฟล์สกัดและไฟล์เปลี่ยนแปลงรายภูมิภาค [ข้อกำหนด OpenStreetMap](https://www.openstreetmap.org/copyright) · [แหล่งและ SHA-256](../benchmarks/osm_pregrant/README.md#แหล่งข้อมูลและ-sha-256)
- แหล่งข้อมูลบันทึกเหตุการณ์ BPI, Volvo และ UCI อยู่ในรายงานการบูรณาการ ส่วนไฟล์เที่ยวบิน BTS ระบุใน manifest [บันทึกเหตุการณ์](WORKLOAD_INTEGRATION_TH.md#ที่มาของข้อมูลและวิธี) · [แหล่งเที่ยวบิน](decline-guard-bts-validation/results/manifest.json)

[ดัชนีผลและคำตัดสิน](EVIDENCE_TH.md) · [หน้าแรก ANS](../README.md)
