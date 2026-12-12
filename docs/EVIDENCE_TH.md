# ผลและหลักฐานของ ANS

| ชุดงาน | ประเภทหลักฐาน | คำตัดสิน | รายงาน |
|---|---|---|---|
| V6 Full | แบบจำลอง | ไม่ผ่านเกณฑ์เลื่อนรุ่น 4 ข้อ | [ผลรายเกณฑ์](../simulation/V6_VALIDATION_TH.md) |
| Mosaic Queue v1 | แบบจำลองและรันบนเครื่องทดลอง | V5 เดิมผ่าน 21/22 เกณฑ์เวลา (FAIL) ส่วน V5 พร้อมตัวจัดลำดับคิวผ่าน 22/22 (PASS) | [ผลคิวภาพ](../benchmarks/mosaic_v1/RESULTS_TH.md) |
| Mosaic Queue v1 · ชุดยืนยันภาพใหม่ | ภาพ 2MASS จริง คิวทดสอบสามรูปแบบบนเครื่องเดียว | ผลภาพตรง 2,151 คู่ ผลรวมไม่ผ่าน P95 ทุกคำขอและ P99 งานใหญ่ | [รายงานและตัวตรวจ](../benchmarks/mosaic_runner/RESEARCH_REVIEW_TH.md) |
| Mosaic Stage Limits v1 | แบบจำลองและรันบนเครื่องทดลอง | V6 Full ไม่ผ่าน ช้ากว่าแบ่ง CPU เท่ากัน 13.7% บนเครื่องทดลอง | [ผลจำกัด CPU](../benchmarks/mosaic_limits_v1/RESULTS_TH.md) |
| OSM ประเทศไทย | เล่นข้อมูลแผนที่จริงย้อนหลังบนเครื่องทดลอง | ข้อมูลตรง 18/18 รอบ ผลรวมไม่ผ่านเกณฑ์เวลา | [ผลตุลาคม](../benchmarks/osm_pregrant/TIMING_RESULTS_TH.md) |
| UCI ServiceNow | เล่นบันทึกเหตุการณ์จริงย้อนหลัง | กฎเดิมผ่าน 5/5 เกณฑ์ ชุดนี้ประเมินผลของกฎขาลงไม่ได้ | [ผลการบูรณาการ](WORKLOAD_INTEGRATION_TH.md) |
| เที่ยวบิน BTS | เล่นบันทึกเที่ยวบินจริงย้อนหลัง | กฎขาลงไม่ผ่าน 18 ข้อ ผ่าน 34 ข้อ และประเมินไม่ได้ 2 ข้อ | [รายงาน](decline-guard-bts-validation/README.md) · [คำตัดสิน](decline-guard-bts-validation/results/decision.json) |
| ค้ำคิว · NoRepeat [#62](https://github.com/narongdetpyou-ux/adaptive-nervous-system/pull/62) | ยืนยันอิสระในแบบจำลอง 56 คิวใหม่ | **FAIL** ช่วงกระชาก GPU P99 ลด 0.875763 วินาที ต่ำกว่าเกณฑ์ 1.00 วินาที | [รายงานและวิธีตรวจซ้ำ](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/validation/pr60/README.md) · [ผลรายข้อ](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/validation/pr60/first.json) |

คำตัดสินอิงเกณฑ์ของแต่ละชุด ผล **PASS** หมายถึงผ่านครบตามเกณฑ์ ผล **FAIL** หมายถึงมีอย่างน้อยหนึ่งเกณฑ์ที่ไม่ผ่าน ส่วนข้อที่ **ประเมินไม่ได้** ขาดข้อมูลหรือเหตุการณ์ที่ต้องใช้ตัดสิน ผลที่ดีขึ้นบางด้านและผลที่แย่ลงอ่านได้จากรายงานรายเกณฑ์

## ค้ำคิว · จากชุดพัฒนาถึงชุดยืนยัน

**NoRepeat ห้ามเตรียมงาน GPU แซงซ้ำขณะที่งาน CPU เดิมยังรออยู่หัวคิว** รุ่นที่ตรึงจาก [#60](https://github.com/narongdetpyou-ux/adaptive-nervous-system/pull/60) ผ่านทั้งสองชุดพัฒนา แต่ไม่ผ่านชุดยืนยันใน [#62](https://github.com/narongdetpyou-ux/adaptive-nervous-system/pull/62) ตาม [แผน #61](https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/61) ตัวเปรียบเทียบหลักคือ CPU-first ส่วน #58 ตรวจเฉพาะเวลารอระหว่างกฎเต็มกับกฎสลับ

| รอบ | ระยะและวิธีวัด | ผลที่พบ | หลักฐาน |
|---|---|---|---|
| [#53](https://github.com/narongdetpyou-ux/adaptive-nervous-system/pull/53) สิทธิ์แซง | ยืนยันในแบบจำลอง | **FAIL ทั้งคู่** ช่วงกระชาก กฎเต็มทำให้ CPU P95 เพิ่ม 0.542653 วินาที เกินเพดาน 0.50 ส่วนแบบปิดสิทธิ์ลด GPU P99 ได้เพียง 0.466604 วินาที | [วิธีทดสอบ](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/KHAMQ_MOSAIC_TH.md) · [ผลครั้งแรก](https://github.com/narongdetpyou-ux/adaptive-nervous-system/pull/53) |
| [#55](https://github.com/narongdetpyou-ux/adaptive-nervous-system/pull/55) สลับสิทธิ์ | พัฒนาในแบบจำลอง | **FAIL** ผ่าน 2 จาก 8 แบบในชุด 28 คิว และ 0 จาก 8 แบบในชุด 56 คิว ยังไม่ได้ยืนยันอิสระ | [ผลคัดรุ่น](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/KHAMQ_SWITCH_TH.md) |
| [#58](https://github.com/narongdetpyou-ux/adaptive-nervous-system/pull/58) เวลารอ CPU | ตรวจย้อนหลังในชุดพัฒนา | ใน 24 คิวกระชาก กฎเต็มกับกฎสลับเลือกงานต่างกัน 18 คิว เมื่อใช้กฎเต็ม หัวคิวยังรอต่อหลังช่อง CPU แรกว่างใน 14 จาก 18 คิวนั้น | [ผลตรวจเวลารอ](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/CPU_REMAINING_AUDIT_TH.md) |
| #60 ห้ามแซงซ้ำ | พัฒนาในแบบจำลอง | **PASS** ช่วงกระชาก GPU P99 ลด 1.433907 วินาทีในชุด 28 คิว และ 1.184150 วินาทีในชุด 56 คิว | [ผลพัฒนา](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/KHAMQ_REPEAT_TH.md) |
| #62 ห้ามแซงซ้ำ | ยืนยันในแบบจำลอง | **FAIL** ช่วงกระชาก GPU P99 ลดจาก 12.114122 เหลือ 11.238359 วินาที ขาดอีก 0.124237 วินาทีจึงจะถึงเกณฑ์ | [ผลครั้งแรก](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/validation/pr60/first.json) |

**ขอบเขตของ #62** ชุดยืนยันเป็นอิสระเฉพาะการสุ่มคิวและเวลาเข้า แบ่งเป็นปกติ 24 คิว กระชาก 24 คิว และขัดข้อง 8 คิว ใช้คลังเวลาบริการเดิมและ GPU จำลอง ผลบน GPU จริงยังไม่ได้ประเมิน (NOT EVALUATED) แผนกำหนดให้ตัดสิน NoRepeat เท่านั้น กฎเต็มที่ผ่านในฐานะตัวเปรียบเทียบจึงไม่เปลี่ยนคำตัดสินของ #53 หรือ #62

**เกณฑ์ที่ผ่าน** งาน CPU ล้วนช่วงปกติและกระชากทัน 8 วินาทีครบ 480 งาน ช่วงกระชาก CPU P95 เพิ่ม 0.239534 วินาที อยู่ในเพดาน 0.50 วินาที งานที่ใช้ GPU ได้ทั้ง 240 งานเสร็จภายใน 16 วินาทีเท่าฐาน และระบบฟื้นครบ 8 คิวขัดข้อง

**ตรวจซ้ำ #62** [ประกาศแฮชก่อนเปิดชุด](https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/61#issuecomment-7644570459) · [ตัวรันที่ตรึง](https://github.com/narongdetpyou-ux/adaptive-nervous-system/commit/b202d10ca99f119752e4771da877c270df306720) · [แพ็กสุ่ม](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/validation/pr60/pack.json) · [บัญชีคิว](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/validation/pr60/queue-manifests.json) · [คำสั่งตรวจซ้ำ](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/validation/pr60/README.md) · [ผลตรวจบน Actions](https://github.com/narongdetpyou-ux/adaptive-nervous-system/actions/runs/48932071061)

การตรวจบน Actions ให้ผลตรงกับครั้งแรก การเล่นซ้ำชุดเดิมไม่นับเป็นการยืนยันอิสระรอบใหม่ หลังรวม #62 เข้า `main` ระบบยังใช้ตัวจัดคิวเดิม

### หลักฐานที่ใช้ชุดทดสอบต่างกัน

- **[ANS Buffer #47](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/cpu_gpu_tradeoff/BUFFER_GATE_TH.md)** ผ่านชุดยืนยัน A ในแบบจำลอง GPU P99 ช่วงกระชากลด 1.290736 วินาทีตาม [เกณฑ์ CPU/GPU](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/docs/protocols/ANS_CPU_GPU_TRADEOFF_PROTOCOL_TH.md)
- **[Mosaic CPU #49](https://github.com/narongdetpyou-ux/adaptive-nervous-system/pull/49) และ [Mock CUDA #50](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mosaic_runner/evidence/mock_cuda/README.md)** ภาพและแผนที่พื้นที่ตรงกับผลอ้างอิง 59/59 คู่จาก 20 คำขอ ยังไม่ได้วัดประสิทธิภาพบน GPU จริง
- **[MIT Supercloud #51](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mit_supercloud/evidence/stress/README_TH.md)** เล่นบันทึกจริงบนคลัสเตอร์จำลอง 224 โหนด [ชุดยืนยัน](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/9b957579cc2d2c96974826de1b7368252dd4ed05/benchmarks/mit_supercloud/evidence/placement/paired_results.json) **FAIL** เวลารอเริ่มงาน V100 ที่ P99 เท่ากับ 0 วินาทีทั้งฐาน oldest-fit และกฎเลือกโหนด ผลจากการเร่งงานเข้าใช้ศึกษาความไวแยกต่างหาก

## ตัวเปรียบเทียบและขอบเขต

- **V6 Full** เปรียบเทียบความเสี่ยง งานตกหล่น และงานค้างปลายช่วงกับรุ่นก่อนและ Capacity Balance บนชุดยืนยันที่กันไว้ ผล OOD ดีขึ้นจาก v0.4 แต่ไม่ผ่านสามเกณฑ์ใน `finite_pipeline` และเกณฑ์ความเสี่ยงใน `legacy_instant` [เกณฑ์ที่ประกาศ](../simulation/v6_acceptance_predeclared.json) · [ผลรายกรณี](../simulation/V6_VALIDATION_TH.md)
- **Mosaic Queue** ใช้ V5 ที่ commit `22676ec` เดียวกันและวัดเวลาตั้งแต่ส่งคำขอจนได้ภาพสุดท้าย ผลรันจริงมาจาก 48 คำขอต่อวิธีต่อเครื่อง งานรันซ้ำต่างเครื่องใช้ชุดเดิม ส่วนการตรวจแยกกลไกทำในชุดจำลอง [เกณฑ์และการตรวจกลไก](../benchmarks/mosaic_v1/RESULTS_TH.md) · [รันซ้ำต่างเครื่อง](../benchmarks/mosaic_v1/reproductions/20261125/README_TH.md)
- **Mosaic Stage Limits** เทียบ V6 Full กับการแบ่ง CPU เท่ากัน ผลช้าลง 13.7% มาจากการเทียบสามครอบครัวงาน วิธีละหนึ่งรอบต่อครอบครัวบนเครื่องเดียว ส่วนการแบ่งคงที่ที่ดีที่สุดลดเวลารอเฉลี่ย 41% ในชุดพัฒนาและ 52.5% ในชุดให้คะแนนของการจำลองซ้ำ [เกณฑ์และผลรายรอบ](../benchmarks/mosaic_limits_v1/RESULTS_TH.md)
- **OSM** ด่านกันยายนตรวจผ่าน 58 จุดเผยแพร่และการเริ่มซ้ำ 4 จุด ตุลาคมเปรียบเทียบนโยบายปรับขนาดชุดกับวิธีเดิม 500 MB และชุดคงที่ 8 ไฟล์ เมื่อเทียบชุด 8 ไฟล์ ช่วงรอสูงสุดลด 28.8% และเวลารวมเพิ่ม 12.2% จากมัธยฐานของอัตราส่วนรายกลุ่ม 6 กลุ่ม ทุกไฟล์พร้อมบนดิสก์เมื่อเริ่มวัดเพื่อจำลองงานค้างบนเครื่องเดียว [ผลกันยายน](../benchmarks/osm_pregrant/RESULTS_TH.md) · [เกณฑ์ที่ตรึง](../benchmarks/osm_pregrant/timing/freeze.json) · [คะแนนตุลาคม](../benchmarks/osm_pregrant/timing/october/score.json)
- **UCI ServiceNow** กฎเดิมเทียบค่าเฉลี่ยรายสัปดาห์บนชุดยืนยันซึ่งมีเหตุการณ์จริง 120 ครั้ง ช่วงดังกล่าวไม่มีชั่วโมงที่เข้ากฎขาลง ค่า 9.9% คือส่วนต่างของยอดคาดรวมเหนือยอดจริงจากช่วงพัฒนา ก่อนเปิดชุดเที่ยวบิน BTS [รายละเอียดการทดลอง](WORKLOAD_INTEGRATION_TH.md#ผลจากบันทึกจริง)
- **BTS** ใช้กลไกที่ commit `7be2184` เทียบกฎเดิม ค่าเฉลี่ยรายสัปดาห์ และยอดจริงชั่วโมงก่อน กฎขาลงลดการทายเกินช่วงสนามบินหยุดได้ 63.68% เทียบกฎเดิม แต่ช่วงขาลงต่อเนื่องลดได้ 2.67% ต่ำกว่าเกณฑ์ 20% และทายขาดเพิ่มช่วงกลับมาเปิด ผลวัดความแม่นของยอดเที่ยวบินรายชั่วโมง ข้อมูลสำหรับวัดเวลารอและกำลังคนอยู่นอกขอบเขตชุดนี้ [แผนที่ตรึง](decline-guard-bts-validation/frozen.json) · [ตารางคะแนน](decline-guard-bts-validation/results/scorecard.csv)

[ประวัติและเกณฑ์รายรุ่นจำลอง](SIMULATION_GUIDE_TH.md) · [คำสั่งตรวจผล](REPRODUCIBILITY_TH.md) · [หน้าแรก ANS](../README.md)
