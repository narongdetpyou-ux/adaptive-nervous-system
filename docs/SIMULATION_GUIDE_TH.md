# รุ่นจำลอง ANS v0.1–v0.6

สายงานนี้ศึกษาการย้ายกำลังคนหรือกำลังประมวลผลระหว่างขั้น เมื่อคอขวดเปลี่ยนที่ ตัวควบคุมรับข้อมูลคิวที่มาช้าและมีสัญญาณรบกวน ทรัพยากรที่ย้ายต้องใช้เวลาก่อนเริ่มทำงาน สิ่งที่วัดคือผลต่องานค้าง งานตกหล่น และความเสี่ยงในกรณีแย่ที่สุดเมื่อเทียบวิธีพื้นฐาน

ชื่อ ANS ใช้คำว่า “ระบบประสาท” อธิบายวงจรรับสถานะคิว ตัดสินใจ สั่งย้ายทรัพยากร และรับผลเพื่อปรับครั้งต่อไป ส่วน Neuron Flow คือ runtime สำหรับ workflow ในการทดลองรุ่นแรก [ที่มาของชื่อ](../simulation/README_v010.md)

## ประวัติรุ่น

v0.6 เป็นรุ่นล่าสุดในสายจำลอง เอกสารรายรุ่นเชื่อมไปยังโปรโตคอลและหลักฐานที่ใช้ตัดสิน

| รุ่น | สิ่งที่ลอง | ผล | เอกสาร |
|---|---|---|---|
| v0.1 | ตัวตัดสินใจ ABC Causal Service บน Neuron Flow | มีงานค้างมากกว่าการไม่ย้าย (Static) 45.69% การสำรวจตัวกรองภายหลังพบงานค้างมากกว่า Static 3.56% | [README_v010.md](../simulation/README_v010.md) |
| v0.2 | ประเมินกำลังประมวลผลก่อนอนุญาตให้ย้าย | ลดงานค้างจาก Static ได้ 23.39% แต่ยังแพ้ Static ใน 20 จาก 176 สถานการณ์ | [README_v020.md](../simulation/README_v020.md) |
| v0.3 | จับการย้ายผิดจังหวะ จำลองเวลาขนย้าย และวัดงานค้างช่วงท้าย | ลดจาก Static ได้ 18.83% แต่มีงานค้างมากกว่า v0.2 จึงไม่ผ่าน | [README_v030.md](../simulation/README_v030.md) |
| v0.4 | ตัวควบคุมแบบผสมที่ระวังกรณีแย่ที่สุด | ลดความเสี่ยงกรณีแย่ที่สุดจาก v0.3 ได้ 36.84% แต่แพ้ Capacity Balance ด้านงานค้างปลายช่วง จึงไม่ผ่านทุกเกณฑ์ | [README.md](../simulation/README.md) |
| v0.5 | ระวังงานตกหล่น ประมาณคิวที่มองไม่เห็น และตรวจคอขวดที่ย้าย | ไม่ผ่าน (FAIL) แม้ลดงานตกหล่นจาก v0.4 ได้ 10.2% | [V5_VALIDATION_TH.md](../simulation/V5_VALIDATION_TH.md) |
| **v0.6** | ระบายงานค้างตอนท้าย และกลับไปแบ่งคนเท่ากันเมื่อการย้ายไม่ทันการเปลี่ยนของคอขวด | ไม่ผ่าน (FAIL) 4 ข้อ (v0.5 ไม่ผ่าน 8 ข้อ) ผ่านเกณฑ์ OOD และสมมติฐานของรอบได้รับการยืนยันทั้งสองข้อ | [V6_VALIDATION_TH.md](../simulation/V6_VALIDATION_TH.md) |

## การตรึงโปรโตคอลและชุดยืนยัน

- **v0.1** บันทึกโปรโตคอลก่อนรันการทดลองหลัก ตัวกรอง Persistent Backlog Gate เป็นการสำรวจภายหลังจากที่เห็นผลหลักแล้ว โดยใช้ seed ใหม่จากแหล่งข้อมูลและตัวสร้างสถานการณ์ชุดเดิม [การทดลองหลักและการสำรวจเพิ่มเติม](../simulation/README_v010.md)
- **v0.2 และ v0.3** ตรึงโปรโตคอล ค่าตั้งต้น และซอร์สในเครื่องก่อนรันชุดยืนยัน [โปรโตคอล v0.2](../simulation/capacity_protocol.json) · [โปรโตคอล v0.3](../simulation/v3_protocol.json)
- **v0.4, v0.5 และ v0.6** มีเอกสารประกาศเกณฑ์รายรุ่นและใช้ชุดยืนยันแยกจากชุดพัฒนา รายงาน v0.6 บันทึกการแก้แผนหลังเห็นข้อมูลพัฒนาและก่อนเปิดชุดคัดเลือกและชุดยืนยัน [เกณฑ์ v0.4](../simulation/v4_acceptance_predeclared.json) · [เกณฑ์ v0.5](../simulation/v5_acceptance_predeclared.json) · [เกณฑ์ v0.6](../simulation/v6_acceptance_predeclared.json) · [ลำดับการทดลอง v0.6](../simulation/V6_VALIDATION_TH.md)

## แผนที่ไฟล์ใน `simulation/`

ไฟล์ทุกรุ่นอยู่ระดับเดียวกันภายใน `simulation/` เพราะโค้ด import กันและอ่านไฟล์ตามตำแหน่งนี้ จัดกลุ่มตามรุ่นได้ดังนี้

### v0.6 · [V6_DESIGN.md](../simulation/V6_DESIGN.md)

- กลไกใหม่ที่ต่อจาก V5 โดยไม่แก้ไฟล์ V5:
  - `v6_forecast.py`: ต้นทุนแบบนับขั้นที่เหลือ
  - `v6_restraint.py`: สัญญาณยั้งการย้าย
  - `v6_policy.py`: ตัวควบคุม V6
  - `v6_simulation.py`: ตัวรันที่ส่งตัวควบคุม V6 เข้าแบบจำลองเดิม
- วินิจฉัย หาค่า ชุดพัฒนา และชุดคัดเลือก: `v6_diagnose.py`, `v6_grid.py`
- ชุดยืนยัน การประเมิน ผู้ตรวจอิสระ และการตรึง: `v6_validation.py`, `v6_evaluate.py`, `v6_review.py`, `v6_decide.py`, `v6_freeze.py`
- เกณฑ์และแผนที่ประกาศไว้ก่อนสร้างข้อมูล: `v6_acceptance_predeclared.json` (รวม amendment 1), `v6_selection_plan.json`, `v6_validation_plan.json`
- บันทึกการตรึง: `v6_freeze_record.json` (SHA-256 ของ 21 ไฟล์ และ config ของ V6 Full)
- tests: `test_v6*.py`
- หลักฐาน: [`v6_results/`](../simulation/v6_results) แบ่งเป็น `diagnosis/`, `tuning/`, `development_grid/`, `selection_grid/` และ `validation/`
- รายงานภาษาไทย: `V6_VALIDATION_TH.md`

### v0.5 · [V5_DESIGN.md](../simulation/V5_DESIGN.md)

- ตัวควบคุม: `v5_policy.py`, `v5_observer.py`, `v5_regime.py`, `v5_forecast.py` และตัวรันแบบจำลอง `v5_simulation.py`
- สถานการณ์ OOD หกครอบครัว: `v5_ood.py`
- ขั้นพัฒนาและคัดเลือก: `v5_smoke.py`, `v5_known_study.py`, `v5_development.py`, `v5_development_cohort.py`, `v5_switch_study.py`, `v5_intervention.py`, `v5_grid.py`, `diagnose_v4_for_v5.py`
- ชุดยืนยัน การประเมิน ผู้ตรวจอิสระ และการตรึง: `v5_validation.py`, `v5_evaluate.py`, `v5_review.py`, `v5_decide.py`, `v5_freeze.py`
- เกณฑ์และแผนที่ประกาศไว้ก่อนสร้างข้อมูล: `v5_acceptance_predeclared.json`, `v5_switch_study_plan.json`, `v5_selection_plan.json`, `v5_ood_plan.json`
- บันทึกการตรึง: `v5_freeze_record.json` (SHA-256 ของ 38 ไฟล์และ config ของ V5 Full)
- tests: `test_v5*.py`
- หลักฐาน: [`v5_results/`](../simulation/v5_results) แบ่งเป็น `development_grid/`, `selection/` และ `validation/`
- รายงานภาษาไทย: `V5_DEVELOPMENT_RESULTS_TH.md`, `V5_SWITCH_STUDY_TH.md`, `V5_SELECTION_TH.md`, `V5_VALIDATION_TH.md`

### v0.4 · [README.md](../simulation/README.md)

- โมดูลหลัก (ตัวควบคุม แบบจำลอง และการวิเคราะห์): `v4_*.py`
- ขั้นตอนรัน ตรึง ตรวจ และทำรายงาน: ไฟล์ `.py` อื่นที่มี `_v4` ในชื่อ เช่น `run_v4.py`, `freeze_v4.py`, `evaluate_v4.py`
- protocol เกณฑ์ และ config: `v4_*.json`, `v4_*.sha256`
- หลักฐาน: [`v4_results/`](../simulation/v4_results)
- บันทึก: `V4_*_NOTES.md`, `v040_provenance.json`, `START_COLAB_v040.ipynb`

### v0.3 · [README_v030.md](../simulation/README_v030.md)

- โมดูลหลัก: `v3_*.py`
- ขั้นตอนรันและตรวจ: ไฟล์ `.py` อื่นที่มี `_v3` ในชื่อ และ `diagnose_v2.py`
- protocol: `v3_*.json`, `v3_*.sha256`
- shadow replay: `shadow_replay.py`, `synthetic_example.json`, `telemetry_schema.json`, [`telemetry/`](../simulation/telemetry/README_TH.md)
- หลักฐาน: [`v3_results/`](../simulation/v3_results)
- บันทึก: `V3_DEVELOPMENT_NOTES.md`, `v030_provenance.json`, `START_COLAB_v030.ipynb`

### v0.2 · [README_v020.md](../simulation/README_v020.md)

- โมดูลหลัก: `capacity_*.py`
- ขั้นตอนรันและตรวจ: ไฟล์ `.py` อื่นที่มี `_capacity` ในชื่อ
- protocol: `capacity_*.json`, `capacity_*.sha256`
- หลักฐาน: [`capacity_results/`](../simulation/capacity_results)
- บันทึก: `DEVELOPMENT_NOTES.md`, `v020_provenance.json`, `START_COLAB_v020.ipynb`

### v0.1 · [README_v010.md](../simulation/README_v010.md)

- แบบจำลองและการรัน: `simulation.py`, `lab_agents.py`, `run_lab.py`, `test_lab.py`
- exploratory guard: `followup.py`, `followup_protocol.*`
- protocol และที่มา: `protocol.*`, `provenance.json`
- ข้อมูลและหลักฐาน: [`data/`](../simulation/data), [`results/`](../simulation/results)
- สมุดงาน: `START_COLAB_v010.ipynb`

### ใช้ร่วมกันทุกรุ่น

- [`neuron_flow/`](../simulation/neuron_flow): runtime ของ Neuron Flow
- [`abc_service/`](../simulation/abc_service): ABC Causal Service ที่ตรึงไว้
- `requirements.txt`: dependency ของ baseline (ตรึงไว้) และ `report_requirements.txt` บันทึก environment ที่ใช้สร้างรายงาน PDF ต้นฉบับ (ตรึงไว้)
- [`report_env/`](../simulation/report_env/requirements.txt): environment ปัจจุบันสำหรับสร้างรายงาน PDF ใหม่ (PyMuPDF 1.26.7)

### การนำเข้าและการตรวจ hash

- `source_checksums.sha256`, `SOURCE_IMPORT_*` และ [GITHUB_START.md](../simulation/GITHUB_START.md): hash ของไฟล์ต้นฉบับ บันทึกการตรวจ และคู่มือตอนนำเข้า
- `test_source_layout.py`: ตรวจว่าไฟล์ทั้ง 199 ไฟล์ที่บันทึกไว้ตอนนำเข้ายังมี SHA-256 เดิมหลังย้ายเข้าโฟลเดอร์นี้

## ก่อนแก้หรือย้ายไฟล์

คงชื่อ ตำแหน่ง และไบต์ของไฟล์ที่ผูกกับโปรโตคอลและชุดตรวจเดิม งานจำลองรุ่นใหม่วางข้างรุ่นเดิมตามข้อตกลงโครงการ และเขียนผลจากการรันใหม่ลง `local_runs/` หรือพื้นที่ผลแยก [ขอบเขตที่ตรึง](../CONTRIBUTING.md#ขอบเขตที่ถูกตรึงไว้)

Mosaic Queue v1 ใช้ซอร์ส V5 ที่ commit `22676ec` ซึ่งไฟล์อยู่ที่รากของ checkout หากใช้ checkout หลังการย้ายโฟลเดอร์ ให้ชี้ `ANS_SOURCE` ไปที่ `simulation/` [วิธีเลือกซอร์ส Mosaic](../benchmarks/mosaic_v1/README.md)

[ดัชนีผลและหลักฐาน](EVIDENCE_TH.md) · [หน้าแรก ANS](../README.md)
