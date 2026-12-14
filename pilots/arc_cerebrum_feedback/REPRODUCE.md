# ตรวจผลและทำซ้ำ

ใช้ Python 3.12 เปิด assertions ตลอดการตรวจ รันจากโฟลเดอร์ที่มีไฟล์นี้

## ตรวจจาก GitHub

```sh
sha256sum --quiet -c evidence/SHA256SUMS
python3 -B verify_results.py
python3 -B test_feedback.py
```

ตัวตรวจตัวแรกใช้ไลบรารีมาตรฐาน คำนวณตารางจาก 1,572 แถว ตรวจคู่ รหัสโจทย์ และแฮชซอร์ส การตรวจนี้ยังไม่สร้างคำตอบจากภาพซ้ำ ดูข้อมูลเวลาที่ [freeze.json](evidence/freeze.json) และ [timeline.json](evidence/timeline.json) เวลามาจากเครื่องทดลอง แฮชยืนยันความตรงกันของไฟล์ แต่ไม่รับรองเวลาจากบุคคลภายนอก

## ตรวจหลักฐานดิบ

ชุดเสริมของเจ้าของโครงการเก็บภาพฝึก เฉลย DEV และบันทึกลงลายเซ็นแยกจาก GitHub ตรวจจากราก ZIP แล้วเข้า adapt บน Linux ที่มี libseccomp.so.2 และติดตั้ง requirements.txt ใน virtual environment

```sh
sha256sum --quiet -c SHA256SUMS
cd adapt
python3 -m pip install -r requirements.txt
python3 -B review.py verify
python3 -B audit_receipts.py
python3 -B verify_results.py
```

review ตรวจลำดับและลายเซ็นแล้วสร้างคะแนนใหม่ ควรทำบนสำเนาเท่านั้น audit เล่นโปรแกรมที่ผ่านสาธิตซ้ำและตรวจการจัดอันดับโดยใช้ตัวประมวลผลกฎเดิม ตัวตรวจเสริมและตารางสรุปจัดทำหลังตรึงการทดลอง

## รันใหม่

กำหนด TRAIN เป็นพาธเต็มของ data/training จาก [ARC-AGI-2](https://github.com/arcprize/ARC-AGI-2/tree/f3283f727488ad98fe575ea6a5ac981e4a188e49/data/training) ดู [สัญญาอนุญาต](plans/ARC_LICENSE) คำสั่งด้านล่างอ่านเฉพาะรหัส 393 ข้อในบัญชี ใช้ Linux ที่อนุญาต CPU affinity และ seccomp ใช้ 8 แกนเพื่อให้ตรงรอบเดิม เริ่มจากโฟลเดอร์บน GitHub หลังติดตั้ง requirements.txt

```sh
set -eu
test -d "$TRAIN"
work=$(mktemp -d)
cp -r src plans *.py "$work/"
mkdir "$work/locks" "$work/qa" "$work/evidence"
cp locks/dev.json locks/budget.json "$work/locks/"
cd "$work"
python3 -B prepare.py "$TRAIN"
python3 -B run.py qa
python3 -B run.py dev
python3 -B review.py open "$TRAIN"
python3 -B audit_receipts.py
```

รันใหม่จะมีลายเซ็น เวลา และจำนวนรอบของตัวเอง งบ CPU ทำให้ผลใกล้ขอบอาจเปลี่ยนได้ ห้ามนำผลใหม่เขียนทับหลักฐานรอบนี้
