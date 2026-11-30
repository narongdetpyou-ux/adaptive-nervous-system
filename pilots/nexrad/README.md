# รันด่านสำรวจ NEXRAD หลายสถานี

[ขอบเขตและเกณฑ์ตัดสิน](PLAN_TH.md) ใช้ Python 3.12 บน Linux ตัวรับอ่านรายการสแกนเต็มจากคลังสาธารณะ Unidata ตามเวลา UTC และใช้โฟลเดอร์ใหม่สำหรับแต่ละรอบ

```bash
python3.12 -m venv .venv-nexrad
.venv-nexrad/bin/python -m pip install -r pilots/nexrad/requirements.txt
.venv-nexrad/bin/python -m unittest discover -s pilots/nexrad -p 'test_*.py' -v
.venv-nexrad/bin/python -u pilots/nexrad/capture.py local_runs/nexrad-five-stations --minutes 60
```

เมื่อรายการสุดท้ายขึ้น `collection_finished` ให้ใช้ worker เดียวและตรึง logical CPU หนึ่งตัวเพื่อวัดเวลาสร้างกริด

```bash
mkdir -p local_runs/nexrad-plot-cache
cpu=$(.venv-nexrad/bin/python -c 'import os; print(min(os.sched_getaffinity(0)))')
MPLCONFIGDIR="$PWD/local_runs/nexrad-plot-cache" OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  taskset -c "$cpu" .venv-nexrad/bin/python -u pilots/nexrad/analyze.py \
    local_runs/nexrad-five-stations local_runs/nexrad-five-stations-results
```

ตัวรับเก็บผลตรวจคลังและเหตุการณ์ดาวน์โหลดใน `capture.sqlite3` ไฟล์ในรายการตั้งต้น รายการที่พบครั้งแรกโดยไม่มีผลตรวจคลังก่อนหน้า และการแทนที่ออบเจ็กต์เดิมมีสถานะแยกในฐานข้อมูล ไฟล์พร้อมใช้งานอยู่ใน `spool/` พร้อม SHA-256 และเวลา `ready_utc` ที่เครื่องรับบันทึกหลังบันทึกไฟล์ครบ ตัวรับใช้ SQLite WAL จึงควรเก็บทั้งไดเรกทอรี หรือใช้ SQLite backup API หากต้องการสำเนาฐานขณะทำงาน

ตัววิเคราะห์ตรวจไฟล์และกริดทีละสแกน เขียนบัญชีรายไฟล์พร้อม URL และ SHA-256 ใน `jobs.jsonl` และบันทึกผล FIFO พร้อมข้อผิดพลาดใน `summary.json` เหตุการณ์คิวหนึ่งช่วงคือช่วงที่ worker ยังไม่ว่างต่อเนื่องและมีไฟล์อย่างน้อยหนึ่งไฟล์รอ ผล FIFO ใช้เวลาบริการที่วัดในเครื่องนี้ประกอบกับเวลาเข้าคิวที่ตัวรับสังเกตได้
