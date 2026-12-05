# Adaptive Nervous System (ANS) · ผลของกฎปรับตัวเมื่อภาระงานเปลี่ยน

รายงานปิดการวิจัย · 5 ธันวาคม 2569 · Narongdetpyou-ux

## บทคัดย่อ

ANS ศึกษาว่ากฎที่ปรับตามสภาพงานช่วยลดเวลารอหรือความคลาดเคลื่อนได้หรือไม่เมื่อเทียบกับวิธีที่ง่ายกว่า งานวิจัยนี้ใช้สามกรณี คือ การจัดคิวสร้างภาพ Mosaic การเลือกขนาดชุดสำหรับเผยแพร่แผนที่ OpenStreetMap ประเทศไทย และการพยากรณ์ยอดเที่ยวบินรายชั่วโมงจากข้อมูล BTS ของสหรัฐฯ ทั้งสามกรณีพบผลดีเฉพาะบางตัวชี้วัด และแต่ละกรณีไม่ผ่านเกณฑ์รวมในชุดยืนยัน Mosaic ให้ภาพถูกต้องแต่เพิ่มเวลาของคำขอที่รอนาน OSM ลดช่วงห่างระหว่างฉบับพร้อมอ่านแต่ใช้เวลารวมเพิ่ม ส่วนกฎขาลงของ BTS ลดการทายเกินขณะสนามบินหยุดแต่ทายขาดมากขึ้นเมื่อเปิดใหม่ ผู้ตรวจคำนวณผลเหล่านี้ซ้ำจากหลักฐานบน GitHub ได้ และกรณี Mosaic มีเส้นทางรันใหม่จากภาพต้นทางพร้อมผลรันบน GitHub Actions

## คำถามและวิธีทดลอง

คำถามร่วมคือ เมื่อกฎปรับตัวทำให้ตัวชี้วัดที่ตั้งใจแก้ดีขึ้น ผลดีนั้นอยู่ได้นานพอหรือครอบคลุมงานมากพอโดยรักษาเกณฑ์อื่นไว้หรือไม่ แต่ละกรณีใช้คู่เทียบและคำตัดสินของตัวเอง จึงไม่รวมตัวเลขสามงานเป็นคะแนนเดียว

| กรณี | กฎและคู่เทียบ | ข้อมูลและขอบเขต |
|---|---|---|
| Mosaic | เปรียบเทียบ Mosaic Queue v1, V5 เดิมที่ตรึงไว้ และการให้งานเก่าสุดที่พร้อมเริ่มก่อน ทั้งสามวิธีสร้างภาพด้วยขั้นตอนเดียวกันและใช้ 4 logical CPU ในแต่ละรอบ | ชุดเดิมใช้ประกอบการพัฒนาและทดสอบ กรณียืนยันใช้ภาพจริง 2MASS 36 เฟรมจาก 6 พื้นที่ที่แยกจากชุดเดิม จังหวะและขนาดคำขอถูกกำหนดไว้สำหรับ 12 คิวจับคู่ มี 240 คำขอต่อวิธีต่อรอบ |
| OSM | กฎปรับขนาดชุดตามขนาดไฟล์และเวลาที่วัดได้ เทียบวิธีเดิมที่ใช้ขอบเขต 500 MB และชุดคงที่ 8 ไฟล์ที่เลือกจากรอบพัฒนา | พัฒนาในเดือนกันยายนและยืนยันด้วยข้อมูลแผนที่จริงเดือนตุลาคม 2569 เล่นย้อนหลังแบบที่ไฟล์ทั้งหมดพร้อมบนดิสก์ มี 6 กลุ่มสลับลำดับ สามวิธีต่อกลุ่ม |
| BTS | เทียบกฎพยากรณ์เดิม กฎเดิมพร้อมเงื่อนไขลดคำพยากรณ์เมื่อเห็นขาลง ค่าเฉลี่ยรายสัปดาห์ และยอดจริงชั่วโมงก่อน | ใช้บันทึกเที่ยวบินจริงย้อนหลัง ชุดยืนยันมีช่วงหยุด–เปิด 8 เหตุการณ์จาก 5 สนามบิน และช่วงขาลงต่อเนื่องที่แทมปา สมมติว่ายอดจริงของชั่วโมงก่อนพร้อมใช้ทันทีเมื่อชั่วโมงนั้นสิ้นสุด |

[โปรโตคอล Mosaic][mosaic-protocol] · [แผนตรึง OSM และประวัติ Git][osm-plan] · [แผนตรึง BTS][bts-plan]

## ผลและคำตัดสิน

| กรณี | เกณฑ์ที่ใช้ตัดสิน | ผลที่วัด | คำตัดสิน |
|---|---|---|---|
| Mosaic ชุดเดิม | เกณฑ์เวลา 22 ข้อและการตรวจครบถ้วนของชุดเดิม | V5 เดิม 21/22 และ Mosaic Queue v1 22/22 | Mosaic ผ่านชุดเดิม [รายงาน][mosaic-original] |
| Mosaic ชุดยืนยันภาพใหม่ | ภาพต้องตรงอ้างอิง P95 รวมต้องลดอย่างน้อย 10% ส่วน P99 งานใหญ่และ CPU ต่อภาพเพิ่มได้ไม่เกิน 5% เทียบวิธีที่ดีที่สุดรายตัวชี้วัด เกณฑ์ผ่านใช้ขอบบนของช่วง 95% จากการสุ่มซ้ำแบบจับคู่ทั้งคิว | ภาพตรงค่าอ้างอิง 2,151 คู่ P95 เพิ่ม 8.40% และ P99 งานใหญ่เพิ่ม 22.53% ส่วน CPU ต่อภาพลด 0.41% | ไม่ผ่านเกณฑ์เวลาสองข้อ [ผลและช่วงความไม่แน่นอน][mosaic-result] |
| Mosaic รันใหม่จากภาพต้นทางบน GitHub Actions | ใช้ภาพ คิว และเกณฑ์เดียวกับชุดยืนยัน | P95 เพิ่ม 16.58% และ P99 งานใหญ่เพิ่ม 29.54% ส่วน CPU ต่อภาพลด 0.46% ค่า P95 และ P99 ของ Mosaic อยู่ที่ 13.483 และ 15.433 วินาที | ไม่ผ่านสองข้อเดิม [รอบรันใหม่][mosaic-actions] · [บันทึกและ SHA-256 ของสำเนา](../benchmarks/mosaic_runner/evidence/source-reproduction-47441349931/manifest.json) |
| OSM ชุดยืนยันตุลาคม | ตรวจความถูกต้องของข้อมูล จำกัดเวลารวมไม่เกิน 105% ของคู่เทียบทั้งสอง และมีเพดานช่วงรอสูงสุด | ข้อมูลตรง 18/18 รอบ เมื่อเทียบชุด 8 ไฟล์ ช่วงรอสูงสุดลด 28.8% และเวลารวมเพิ่ม 12.2% จากมัธยฐานของอัตราส่วนรายกลุ่ม | ไม่ผ่านเกณฑ์เวลารวมเมื่อเทียบทั้งสองวิธี [ผลรายกลุ่ม][osm-result] |
| BTS ชุดยืนยัน | ยอดทายเกินช่วงหยุดและขาลงต่อเนื่องต้องลดอย่างน้อย 20% มีเกณฑ์เพิ่มเติมสำหรับช่วงเปิดใหม่และช่วงอื่นตามแผน | ทายเกินช่วงหยุดลด 63.68% ขาลงต่อเนื่องลด 2.67% และยอดทายขาดใน 6 ชั่วโมงแรกหลังเปิดเพิ่มจาก 31.42 เป็น 118.17 เที่ยวตามผลรวมของคำพยากรณ์ | ไม่ผ่าน 18 ข้อ ผ่าน 34 ข้อ และประเมินไม่ได้ 2 ข้อ [ผลรายเกณฑ์][bts-result] |

P95 คือเวลาที่คำขอประมาณ 95% ส่งมอบเสร็จภายในค่านั้น ส่วน P99 ของงานใหญ่ใช้เฉพาะคำขอที่มีอย่างน้อย 4 ภาพ ตัวเลขเวลาข้ามเครื่องใช้เปรียบเทียบคำตัดสินภายใต้เกณฑ์เดียวกัน ค่าที่วัดต่างกันได้ตามเครื่องและภาระร่วม ในรอบ GitHub โค้ดที่รันอยู่ที่ `dc6e93621bad1e2a4efb10c9ff26b0f15a5c7600` ซึ่งมีไฟล์ที่ Git ติดตามตรงกับชุดอ้างอิง `8554c6e4f49a5cc4903e6aeaba7122b51d161f67` ทั้งต้นไม้ไฟล์ V5 ที่ใช้เทียบอยู่ที่ `22676ec9848b4b28cb84edd73b61e5eef630bd55` [บัญชีรอบรัน](../benchmarks/mosaic_runner/evidence/source-reproduction-47441349931/manifest.json)

## ตีความผลและขอบเขต

- **Mosaic** เมื่อดูเส้นตาย 15 วินาทีย้อนหลัง Mosaic ส่งคำขอเล็กทัน 120/120 เทียบ V5 เดิม 82/120 แต่คำขอใหญ่ส่งทัน 76/120 เทียบ V5 เดิม 95/120 จำนวนภาพที่ส่งทันรวมลดจาก 540 เป็น 511 ภาพ ที่เส้นตาย 20 วินาที Mosaic ส่งทัน 227/240 ส่วนคู่เทียบทั้งสองส่งทัน 237/240 การนับตามเส้นตายเป็นการวิเคราะห์ย้อนหลัง ส่วนเกณฑ์ตัดสินหลักใช้ P95 และ P99 ตามแผน [ข้อมูลคำขอและการนับ][mosaic-result]
- **OSM** ผู้ใช้ที่รออ่านฉบับระหว่างทางมีช่วงรอสูงสุดสั้นลง ขณะที่ฉบับสุดท้ายมาช้าลง การจับเวลานี้รวมเวลาที่ใช้เพื่อให้ฉบับพร้อมอ่าน แต่เตรียมไฟล์ต้นทางไว้ก่อนเริ่มจับเวลา ผลจึงใช้กับการเล่นงานค้างบนเครื่องทดลอง [วิธีวัดและข้อจำกัด][osm-method]
- **BTS** ผลดีในช่วงยอดเป็นศูนย์อยู่ร่วมกับการทายขาดหลังฟื้นตัว ภายใต้สมมติฐานว่ารู้ยอดของชั่วโมงก่อนแล้ว การทดลองใช้ประกาศเปิดสนามบินภายหลังมีหลักฐานเวลาเผยแพร่ 4 เหตุการณ์ในรอบพัฒนา และยังให้คะแนนชุดยืนยันใหม่ 0 เหตุการณ์ [รายงาน BTS][bts-result] · [ผลรอบพัฒนา][bts-recovery]

วรรณกรรมเดิมครอบคลุมการจัดกำลังประมวลผลและความล่าช้าอยู่แล้ว DS2 ของ Kalavri และคณะ (2018) ประมาณอัตราประมวลผลเพื่อปรับกำลังให้แต่ละขั้นของระบบประมวลผลข้อมูลต่อเนื่อง ส่วน Dean และ Barroso (2013) อธิบายความสำคัญของงานส่วนน้อยที่ใช้เวลานานต่อบริการขนาดใหญ่ รายงาน ANS เพิ่มหลักฐานเฉพาะกรณีว่าผลดีด้านหนึ่งเกิดร่วมกับผลเสียอีกด้านอย่างไร การทดลองใช้คู่เทียบตามตารางและไม่ได้วัดเทียบกับ DS2 โดยตรง [DS2, USENIX OSDI][ds2] · [The Tail at Scale][tail]

ข้อสรุปของรอบวิจัยคือ กฎที่ทดสอบยังไม่มีหลักฐานว่าชนะคู่เทียบตามเกณฑ์รวมในสามกรณียืนยันนี้ หลักฐานจากข้อมูลจริงวัดบนเครื่องทดลองหรือจากการเล่นย้อนหลัง จึงยังไม่รองรับข้ออ้างเรื่องการประหยัดต้นทุนจริงหรือผลจากการใช้งานประจำ ส่วน V6, OCR, NEXRAD และชุดอื่นอยู่ในประวัติการวิจัยหรือหลักฐานประกอบ ข้อสรุปฉบับนี้อาศัยสามกรณีที่มีเส้นทางตรวจคะแนนด้านล่าง [ดัชนีการทดลอง][evidence]

## วิธีตรวจซ้ำจาก GitHub

**คำนวณจากไฟล์ที่เผยแพร่** ใช้ Linux, Git และ Python 3.12 จาก clone ปกติที่มีประวัติ Git หากอ้างรายงานจากลิงก์ถาวร ให้ใช้ SHA จาก URL กับ `git checkout --detach <SHA>` หลังเข้าโฟลเดอร์โครงการ คำสั่งตรวจคะแนนเขียนผลคำนวณชั่วคราวและไม่แก้หลักฐานเดิม

```bash
git clone https://github.com/narongdetpyou-ux/adaptive-nervous-system.git
cd adaptive-nervous-system
python3.12 -m venv .venv
.venv/bin/python -m pip install -r simulation/requirements.txt -r benchmarks/osm_pregrant/requirements.txt
```

| คำสั่งจากรากโครงการ | สิ่งที่ผู้ตรวจควรเห็น |
|---|---|
| `.venv/bin/python benchmarks/mosaic_v1/check_results.py` | V5 เดิม 21/22 (FAIL) และ Mosaic Queue v1 22/22 (PASS) ผลตรวจความครบถ้วนผ่านทั้งสองวิธี |
| `.venv/bin/python benchmarks/mosaic_runner/verify_published.py` | `verified` ผลตรวจ SHA-256 ตรง 98 ไฟล์ แฮชภาพในบันทึกตรงอ้างอิง 2,151 คู่ คะแนนและช่วงความไม่แน่นอนตรงเดิม คำตัดสิน FAIL |
| `.venv/bin/python benchmarks/mosaic_runner/verify_source_reproduction.py` | `verified` คะแนนรอบ GitHub ตรงกับที่เก็บไว้ 12 คิว 240 คำขอต่อวิธี คำตัดสิน FAIL |
| `.venv/bin/python docs/verify_published_runs.py` | `verified` OSM คำนวณไฟล์คะแนนตรงทุกไบต์ ข้อมูลถูกต้อง 18/18 แต่คำตัดสิน FAIL ส่วน BTS คำนวณตารางคะแนน 640 แถวตรงจากคำพยากรณ์ 4,330 แถว อ่านคำตัดสินเดิมว่าไม่ผ่าน และทวนผลรอบพัฒนาประกาศเปิดสนามบินแยกต่างหาก |

**รัน Mosaic ตั้งแต่ภาพต้นทาง** บน Linux x86-64 ที่มี Docker, 4 logical CPU และพื้นที่อย่างน้อย 12 GB ใช้ `bash benchmarks/mosaic_runner/reproduce.sh` จาก clone ปกติ หรืออ่านผลรอบที่รันแล้วบน GitHub คำสั่งตรวจ SHA-256 ของภาพต้นทาง 36 เฟรม สร้างภาพใหม่ทั้งสามวิธี และวัดเวลาใหม่ ดูคำตัดสินใน `evidence/report.md` ของรอบนั้น สถานะงาน Actions ผ่านหมายถึงรันครบและเก็บรายงานได้ คำตัดสินการทดลองอยู่ในรายงาน [คู่มือ Mosaic][mosaic-rerun] · [รอบ GitHub Actions][mosaic-actions]

การรัน OSM เต็มต้องเตรียมฐาน PostgreSQL/PostGIS และชุดเตรียมเดือนกันยายนที่จำกัดสิทธิ์ ส่วน BTS ต้องเตรียม ZIP ข้อมูลต้นทาง 41 เดือนตามรายการ URL และ SHA-256 การตรวจคะแนนในรายงานนี้ทำจากหลักฐานที่เผยแพร่ของสองชุดดังกล่าว การคำนวณซ้ำโดยผู้ประเมินภายนอกยังไม่มีบันทึกในรายงานฉบับนี้ [คู่มือและข้อกำหนดข้อมูล][reproduce]

## การอ้างอิง

Narongdetpyou-ux (2569). *Adaptive Nervous System (ANS) · ผลของกฎปรับตัวเมื่อภาระงานเปลี่ยน*. รายงานการวิจัยอิสระ อ้าง URL ของรายงานที่ตรึงด้วย commit และระบุชุดทดลองเมื่ออ้างตัวเลข ฐานอ้างอิงของโค้ดและหลักฐานหลักคือ `8554c6e4f49a5cc4903e6aeaba7122b51d161f67` [ชุดอ้างอิง GitHub][snapshot] · [ข้อมูลอ้างอิงซอฟต์แวร์](../CITATION.cff)

[snapshot]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/tree/8554c6e4f49a5cc4903e6aeaba7122b51d161f67
[mosaic-protocol]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/benchmarks/mosaic_runner/protocol.json
[mosaic-original]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/benchmarks/mosaic_v1/RESULTS_TH.md
[mosaic-result]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/benchmarks/mosaic_runner/RESEARCH_REVIEW_TH.md
[mosaic-rerun]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/benchmarks/mosaic_runner/README.md#รันชุดยืนยัน
[mosaic-actions]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/actions/runs/47441349931
[osm-plan]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/edd4139ee2b0da79ee14a3b9fea114140c60d6d8/benchmarks/osm_pregrant/timing/freeze.json
[osm-method]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/benchmarks/osm_pregrant/TIMING_TH.md
[osm-result]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/benchmarks/osm_pregrant/TIMING_RESULTS_TH.md
[bts-plan]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/docs/decline-guard-bts-validation/frozen.json
[bts-result]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/docs/decline-guard-bts-validation/README.md
[bts-recovery]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/docs/decline-guard-bts-validation/recovery-signal-audit/README.md
[evidence]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/docs/EVIDENCE_TH.md
[reproduce]: https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/8554c6e4f49a5cc4903e6aeaba7122b51d161f67/docs/REPRODUCIBILITY_TH.md
[ds2]: https://www.usenix.org/conference/osdi18/presentation/kalavri
[tail]: https://research.google/pubs/the-tail-at-scale/
