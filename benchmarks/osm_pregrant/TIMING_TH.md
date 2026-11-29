# ด่านวัดเวลา · การเผยแพร่แผนที่ OSM ประเทศไทย

[ผลวัดเวลา 18 รันและคำตัดสิน](TIMING_RESULTS_TH.md)

## ตรวจซ้ำจากบันทึก

รันจากราก repo ด้วย Python 3.12 ใน virtual environment ตัวตรวจอ่านบันทึกเหตุการณ์พร้อมอ่าน ทะเบียนฉบับ คำตอบอิสระ และบัญชีต้นทางจาก Git

```bash
python -m pip install -r benchmarks/osm_pregrant/requirements.txt
python benchmarks/osm_pregrant/verify_timing.py score \
  benchmarks/osm_pregrant/timing/october benchmarks/osm_pregrant/timing \
  --freeze benchmarks/osm_pregrant/timing/freeze.json --write /tmp/ans-osm-score.json
cmp benchmarks/osm_pregrant/timing/october/score.json /tmp/ans-osm-score.json
```

`cmp` สำเร็จและไม่มีข้อความเมื่อผลตรงกันทุกไบต์ คะแนนควรระบุ `correct_runs: 18`, `total_runs: 18` และ `decision: FAIL` เพราะเวลารวมเกินเพดาน 105% ของทั้ง A และ B [คะแนนที่บันทึกไว้](timing/october/score.json)

## วิธีวัด

ผู้อ่านฐานแผนที่รอให้ฉบับใหม่พร้อมอ่าน แขน ANS เลือกจำนวนไฟล์ถัดไปก่อนนำเข้าแต่ละชุด จากขนาดไฟล์ที่พร้อมอ่านและเวลาของชุดที่เสร็จแล้วบนเครื่องทดลอง

| สิ่งที่ใช้ตัดสิน | ที่มา |
|---|---|
| งานจริง | ไฟล์เปลี่ยนแปลงรายลำดับของ Geofabrik ประเทศไทย รอบพัฒนา 4879–4908 และรอบยืนยัน 4909–4939 |
| การเข้าคิว | จำลองการตามงานค้างโดยให้ไฟล์ทั้งเดือนอยู่บนดิสก์เมื่อเริ่มวัด เวลา state มาจากต้นทาง |
| คำตอบคั่นกลาง | นำเข้าไฟล์ต้นฉบับทีละไฟล์และเก็บตัวอย่างวัตถุที่เปลี่ยน ใช้การเชื่อมต่ออ่านใหม่ยืนยันตัวอย่างและ state ทุกครั้ง |
| คำตอบปลายรอบ | นำเข้า PBF ฉบับเต็มโดยตรงและตรวจทุกแถวทั้งสี่ตาราง |
| เวลาที่ใช้ตัดสิน | เวลาจริงที่วัดบนเครื่องเล่นข้อมูลย้อนหลัง เริ่มก่อนเลือกชุดแรกและจบเมื่อการเชื่อมต่อแยกยืนยันฉบับสุดท้าย |

- **A** ใช้ขอบเขตของตัวจำกัด 500 MB ของ `osm2pgsql-replication` 2.1.1 ในหน่วย byte ที่ `MergeInputReader.add_buffer` รายงาน สะสมจนถึงเกณฑ์รวมไฟล์ที่ข้ามเกณฑ์ด้วย ทุกแขนใช้ตัวเผยแพร่ตามลำดับฉบับเดียวกัน ข้อมูลขนาดไฟล์เตรียมล่วงหน้าเหมือนกัน
- **B** เลือกจากขนาด 1, 2, 4 และ 8 ในกันยายน ตามเกณฑ์ช่วงรอสูงสุดและงบเวลารวม 105% ของ A หากทุกขนาดเกินงบ ใช้ขนาดที่เวลารวมต่ำสุด
- **C** ใช้ `choose_size` และ `train_config` จากชุดหลักฐานกันยายน ค่าตั้งต้นและเป้าหมายช่วงรอมาจากเดือนพัฒนาเท่านั้น C0 ใช้ค่าตั้งต้นเดียวกันโดยปิดการปรับจากเวลารอบก่อน และตรวจ C/C0 เป็นงานเสริมในกันยายน
- ใช้คลัสเตอร์เดียวกัน รันทีละแขน สร้างฐานทำงานและฐานอ่านจากต้นทางเดียวกันทุกครั้ง ใช้นโยบายแคชตามที่บันทึกไว้ในเอกสารตรึง และนำการเตรียมฐาน การดาวน์โหลด และการเทียบทุกแถวออกจากช่วงจับเวลา
- ในตุลาคมรัน ABC, ACB, BAC, BCA, CAB, CBA ตามลำดับที่กำหนดไว้ คำนวณ G (ช่วงรอที่ยาวที่สุด รวมช่วงก่อนฉบับแรก) และ T (เวลารวม) ใหม่จากนาฬิกา monotonic ของเหตุการณ์อ่านสำเร็จ [ตัวตรวจอิสระ](verify_timing.py)

## รันการทดลองเต็ม

เริ่มจากด่านกันยายนที่ใช้ ZIP หลักฐานแยกจาก ChatGPT Library เพื่อเตรียมฐานทดสอบจาก PBF ลำดับ 4878 และ 4908 พร้อมคำตอบรายวันและ fingerprint อ้างอิง ติดตั้ง Python packages ตามคำสั่งเตรียมด่าน และใช้ `python -m pip install osmium==4.3.2` สำหรับตรวจขอบเขตชุดของ A [เครื่องมือทดสอบและ ZIP กันยายน](README.md)

```bash
python benchmarks/osm_pregrant/experiment.py september DATA_SEPTEMBER OUTPUT_SEPTEMBER \
  --base ans_osm_g1_base --prefix ans_osm_g2_sep \
  --oracle GATE1_EVIDENCE/oracle-samples.jsonl \
  --reference GATE1_EVIDENCE/direct-4908-fingerprints
```

คำสั่งเตรียมข้อมูลยืนยันตรวจเอกสารตรึงและบัญชี SHA-256 ก่อนดาวน์โหลด ตัวรันตรวจไฟล์ทุกไฟล์อีกครั้งก่อนใช้

```bash
umask 022
python benchmarks/osm_pregrant/stage_october.py \
  local_runs/osm-pregrant/data/september local_runs/osm-pregrant/data/october \
  benchmarks/osm_pregrant/timing/freeze.json

benchmarks/osm_pregrant/run_october_prepared.sh \
  local_runs/osm-pregrant local_runs/osm-pregrant/runs/october-review ans_osm_g1_ref ans_osm_g2_review
```

ถ้ารันค้างเพราะเครื่องหรือการเก็บหลักฐานขัดข้องหลังเตรียมฐานเสร็จ ใช้ชื่อเดิมและระบุเหตุขัดข้องเป็นอาร์กิวเมนต์ที่ห้าของตัวรัน คำสั่งเก็บกลุ่มที่ค้างไว้และเริ่มกลุ่มนั้นใหม่ทั้งหมด ให้รายงานข้อผิดพลาดของนโยบายตามที่พบ

## แหล่งข้อมูล

ฉบับอ้างอิงตุลาคม `thailand-261101.osm.pbf` ขนาด 329,645,367 ไบต์ SHA-256 `e6e178c15fc4131f1581be23f4be6662ff38b367b66115f9a8d7b8c9b9530304` ขอบเขต 4939 เวลา 2026-11-01T21:21:36Z ไฟล์เปลี่ยนแปลง 31 ไฟล์รวม 9,313,305 ไบต์และไฟล์ state 32 ไฟล์อยู่ในบัญชีต้นทางที่ตรึงไว้ [ดาวน์โหลด PBF](https://download.geofabrik.de/asia/thailand/thailand-261101.osm.pbf) · [ข้อมูลรายลำดับ](https://download.geofabrik.de/asia/thailand/updates/) · [สิทธิ์ข้อมูล OpenStreetMap](https://www.openstreetmap.org/copyright)
