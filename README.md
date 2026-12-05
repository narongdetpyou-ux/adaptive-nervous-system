# Adaptive Nervous System (ANS)

ANS เป็นโครงการวิจัยอิสระว่าควรย้ายกำลังคนหรือกำลังประมวลผลระหว่างขั้นอย่างไรเมื่อคอขวดย้ายที่ อีกสายงานศึกษาการพยากรณ์ภาระงานรายชั่วโมงจากบันทึกเหตุการณ์จริงย้อนหลัง

[รายงานปิดการวิจัย](docs/ANS_RESEARCH_TH.md) · [ผลและหลักฐาน](docs/EVIDENCE_TH.md) · [วิธีตรวจซ้ำ](docs/REPRODUCIBILITY_TH.md) · [คู่มือพัฒนา](CONTRIBUTING.md)

## ผลการทดลองสำหรับผู้ประเมิน

- **Mosaic Queue v1 · ชุดยืนยันภาพใหม่ไม่ผ่านเกณฑ์เวลา** ผลภาพตรงกับอ้างอิงครบ 2,151 คู่ แต่ P95 ทุกคำขอเพิ่ม 8.40% และ P99 งานใหญ่เพิ่ม 22.53% เทียบ V5 เดิม ขณะที่ชุดทดสอบเดิมผ่าน 22/22 ข้อตามเกณฑ์ของชุดนั้น [รายงานและวิธีตรวจชุดยืนยัน](benchmarks/mosaic_runner/RESEARCH_REVIEW_TH.md) · [ผลชุดเดิม](benchmarks/mosaic_v1/RESULTS_TH.md)
- **OpenStreetMap ประเทศไทย · ไม่ผ่านเกณฑ์เวลารวม** ข้อมูลตรง 18/18 รอบ เมื่อเทียบชุดคงที่ 8 ไฟล์ ช่วงรอสูงสุดลด 28.8% และเวลารวมเพิ่ม 12.2% [รายงาน OSM](benchmarks/osm_pregrant/TIMING_RESULTS_TH.md)
- **เที่ยวบิน BTS · กฎขาลงไม่ผ่านการยืนยันอิสระ** ลดการทายเกินช่วงสนามบินหยุดได้ 63.68% ลดได้ 2.67% ในช่วงขาลงต่อเนื่อง และทายขาดเพิ่มหลังกลับมาเปิด [รายงาน BTS](docs/decline-guard-bts-validation/README.md)

ดัชนีระบุว่าผลแต่ละชุดมาจากแบบจำลอง การรันบนเครื่องทดลอง หรือการเล่นบันทึกจริงย้อนหลัง รวมถึงผล V6 Full, Mosaic Stage Limits และ UCI ServiceNow [ดัชนีผลทั้งหมด](docs/EVIDENCE_TH.md)

## ตรวจผลเดิมจาก clone ใหม่

จากราก repo ใช้ Python 3.12 ตรวจผล Mosaic Queue ด้วยไลบรารีมาตรฐาน

```bash
python3.12 benchmarks/mosaic_v1/check_results.py
```

ควรได้ **V5 เดิม 21/22 (FAIL)** และ **V5 พร้อมตัวจัดลำดับคิว 22/22 (PASS)** พร้อมผลตรวจความครบถ้วนผ่าน [คำสั่งตรวจ OSM และหลักฐาน BTS](docs/REPRODUCIBILITY_TH.md)

## เอกสารโครงการ

- [ภาพรวมเอกสาร](docs/README.md)
- [แผนที่และประวัติรุ่นจำลอง v0.1–v0.6](docs/SIMULATION_GUIDE_TH.md)
- [ชุดทดสอบบนเครื่องทดลอง](benchmarks/README.md)

## English summary

ANS studies adaptive resource allocation in multi-stage queues and hourly workload forecasting from historical event logs. Mosaic Queue passed its original benchmark and failed the timing gates on held-out 2MASS imagery. The Thailand OpenStreetMap replay exceeded its total-time limit, and the BTS decline guard did not pass independent forecast validation. [Evidence index](docs/EVIDENCE_TH.md) · [Reproduction guide](docs/REPRODUCIBILITY_TH.md)

## การอ้างอิง

อ้างอิง ANS ด้วยข้อมูลใน [CITATION.cff](CITATION.cff) เมื่ออ้างผลทดลอง ให้ระบุรายงานและ commit ที่ใช้ทดสอบด้วย [ดัชนีผลและหลักฐาน](docs/EVIDENCE_TH.md)

## License

โค้ดและเอกสารใช้ [MIT License](LICENSE) ดูแหล่งที่มาและเงื่อนไขของข้อมูลแต่ละชุดใน [คู่มือตรวจซ้ำ](docs/REPRODUCIBILITY_TH.md#ที่มาของข้อมูล)
