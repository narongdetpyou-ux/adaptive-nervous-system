# ผลเริ่มงาน V7 บน OCR-D

30 พฤศจิกายน 2569 · [Draft PR #24](https://github.com/narongdetpyou-ux/adaptive-nervous-system/pull/24)

ตรวจตัวเชื่อมแล้วและประมวลผล OCR-D บนภาพจริงของชุดพัฒนาครบ 121 หน้า จาก 19 รายการ ผล OCR มีอัตราผิดพลาดระดับอักขระ (CER) รวม 16.72% ผลการเปรียบเทียบ V7 ยังเป็น `NOT_EVALUATED` ชุดยืนยัน 227 หน้าอยู่ในบัญชีที่ตรึงไว้และยังไม่เปิดไฟล์ภาพหรือคำถอด

## หลักฐานที่ตรวจได้

| งาน | ผลและขอบเขต |
|---|---|
| แหล่งข้อมูล | ZIP จาก Zenodo ตรง MD5 ที่ระเบียนประกาศ และบันทึก SHA-256 `19490ee8b2f945d44bbbca053f931c0e18678513838f486184e4a325c3223975` แตก TIFF กับ PAGE-XML เฉพาะ 19 รายการของชุดพัฒนา และบันทึก hash รายหน้า [แหล่งข้อมูล](https://zenodo.org/records/17395956) |
| OCR และคำตอบ | ใช้ OCR-D 3.13.3, wrapper 0.21.2, Tesseract 5.5.4, โมเดล Fraktur และ dinglehopper 0.11.0 ได้ผล PAGE-XML ตรงบัญชีครบทุกหน้า เก็บ CER เป็นจำนวนแก้ไขหารด้วยจำนวนกราฟีมในคำถอดอ้างอิง รันซ้ำชุดย่อย 4 หน้าได้เนื้อหาและผังหน้าตรงกันหลังตัด Metadata [ผล OCR](development_ocr_summary.json) · [hash รายหน้า](development_page_hashes.csv) |
| ตัวเชื่อมรุ่นเดิม | ABC เดิมและแบบ Persistent เทียบการตัดสินใจตรงกับตัวจำลองเดิมครบ 60 จุดต่อ seed ที่กำหนด V0.2–V6 และ Capacity Balance เทียบผล Stage Limits ที่บันทึกไว้ตรงกัน การตรวจเหล่านี้ใช้ตรวจความเข้ากันได้ของตัวเชื่อม [ผลตรวจ](development_controller_parity.json) |
| โฮสต์สำหรับจำกัด CPU | เครื่องรัน OCR ชุดพัฒนาใช้ CPU สี่ตัวผ่าน affinity และไม่ได้บังคับโควตารายขั้น บน GitHub Actions ตรวจแยกว่าบริการ cgroup v2 แบบ delegated สลับโควตา 20% กับ 80% ระหว่างสองงานได้จริง อ่านโควตากลับตรง และ kernel รายงานการจำกัดทั้งก่อนและหลังสลับ [ผลตรวจโฮสต์](development_host_probe.json) · [บันทึกการรัน](https://github.com/narongdetpyou-ux/adaptive-nervous-system/actions/runs/46429125087/job/141883830931) |
| ร่างกติกา V7 | เมื่อวัดคิวและโควตาคงที่สองช่วงติดกัน กติกาเสนอให้ขยับ 7 หน่วยตาม catalog และคงกำลังขั้นต่ำของขั้นให้ ในบันทึก Mosaic เดิมเสนอ 9 ครั้งไปที่ขั้นส่งมอบใน `size_shift` ยังไม่มีการนำคำสั่งเหล่านั้นไปใช้กับ OCR จริง [ผลตรวจย้อนหลัง](development_quota_shadow.json) |

18 รายการสั้นประมวลผลเป็นราย PPN รวม 72 หน้า ส่วนรายการ `PPN735780412` ที่มี 49 หน้าใช้ผลจากการแบ่งเป็น 4 workspace ขนาด 13, 13, 13 และ 10 หน้า ผลชุดพัฒนาจึงมาจากสองการรันบนเครื่องเดียวกัน ไม่ใช้เวลารวมของสองการรันตัดสินความเร็ว เปรียบเทียบเวลาที่ OCR-D บันทึกว่าใช้ CPU ในแต่ละขั้นได้เพื่อวางแผนพัฒนา ขั้นเตรียมภาพใช้ 161.60 วินาที ขั้นวิเคราะห์ผังหน้าใช้ 1,030.32 วินาที และขั้นอ่านข้อความใช้ 654.07 วินาที คำตัดสิน V7 ใช้การรันจับคู่ภายใต้โควตาที่บังคับจริงตามกติกาในร่าง

## ทำซ้ำในเครื่องพัฒนา

ใช้ Python 3.12 และติดตั้ง [รุ่น OCR-D ที่ใช้](requirements-ocr-development.txt) ใน venv ดาวน์โหลดไฟล์ทั้งสามจาก Zenodo ตรวจแฮชโมเดล Tesseract กับ `model_sha256` ในผล OCR ตั้งค่าที่เก็บโมเดลให้มี Fraktur, osd และ eng แล้วรันจากราก repo โดยเตรียม path ผลลัพธ์ใหม่

```bash
python benchmarks/v7_practical/check_controllers.py
python benchmarks/v7_practical/check_quota_policy.py
python benchmarks/v7_practical/prepare_development.py \
  OCR-D-GT-VD-SBB.zip OCR-D-GT-VD-SBB-filelisting.csv \
  MappingDirectoryName-PPN.csv development-data
python benchmarks/v7_practical/run_ocr_development.py \
  development-data tessdata development-run --jobs 4
python benchmarks/v7_practical/audit_development_outputs.py \
  development-data development-run > development-audit.json
```

หากรันเล่มยาวแยก ให้ใช้ `--work PPN735780412 --workspace-page-limit 13` กับ `run_ocr_development.py` แล้วส่ง `--sharded-run` และ `--sharded-work PPN735780412` ให้ตัวตรวจ ตัวตรวจจะรวมบัญชีผลตามเลขหน้าและปฏิเสธหน้าขาดหรือซ้ำ

รุ่นพัฒนาใช้ [Fraktur จาก tessdata_best](https://github.com/tesseract-ocr/tessdata_best/blob/main/script/Fraktur.traineddata) และ osd กับ eng จากแพ็กเกจ Tesseract บนเครื่องที่บันทึกไว้ ผล OCR ใช้ตรวจเอกสารชุดเดียวกันกับคำถอดของหอสมุด ควบคู่กับ hash ของผล OCR ทั้งไบต์ดิบและ XML หลังตัด Metadata สำหรับตรวจซ้ำ

งานที่ยังเปิดอยู่ใน Draft PR คือการต่อ OCR-D ที่ประมวลผลงานพร้อมกันกับตัวเชื่อม cgroup และตัวควบคุม ทดลองคู่บนชุดพัฒนา เลือกตัวตั้งต้นและตรึงตัวเปรียบเทียบก่อนเริ่มชุดยืนยัน [กติกาการพิสูจน์](README_TH.md)
