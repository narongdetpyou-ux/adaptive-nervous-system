# จัดคิวงานสร้างภาพ Mosaic บน Linux

เครื่องมือรับรายการงานจากไฟล์ JSON ใช้ Montage ต่อภาพ FITS ตามพิกัดที่ระบุ
และใช้ Mosaic Queue v1 จัดลำดับงาน เลือกเทียบกับ V5 เดิมหรือกฎให้งานเก่าสุดที่พร้อมเริ่มก่อนได้
ทั้งสามวิธีใช้ขั้นตอนสร้างภาพและตรวจคำตอบชุดเดียวกัน

## ติดตั้งและลองตัวอย่าง

ใช้ Linux ที่มี Python 3.12 และโปรแกรม Montage 6.1 ใน PATH บน Debian ใช้แพ็กเกจ
`montage` หากต้องการทำซ้ำผลเวลาที่วัดไว้ ให้ดูรุ่นและ SHA-256 ในหลักฐานการทดลอง

จากราก repository

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r simulation/requirements.txt
python benchmarks/mosaic_runner/demo.py local_runs/mosaic-demo
python benchmarks/mosaic_runner/run.py local_runs/mosaic-demo/jobs.json \
  --output local_runs/mosaic-demo/ans --workers 4
```

ตัวอย่างดาวน์โหลดภาพ FITS จริง 3 เฟรมของ M104 จาก 2MASS และตรวจ SHA-256 ก่อนใช้งาน
ระบุ `--workers 2` หากเครื่องมี CPU ที่ใช้งานได้ 2 ตัว ตัวเลขเปรียบเทียบในชุดยืนยันใช้ 4 ตัว

## เตรียมงานของคุณ

ใน `jobs.json` ให้ระบุ `version` เป็น 1 กำหนด `products` เป็นรายการแบบมีชื่อ
แต่ละรายการมี `frames` เป็นพาธของไฟล์ FITS ที่แตกบีบอัดแล้วและครอบคลุมภาพปลายทาง
ตามด้วย `ra_deg`, `dec_deg`, `width_deg` และจำนวนพิกเซลต่อด้านใน `pixels`
พาธแบบสัมพัทธ์นับจากตำแหน่งไฟล์ JSON

ใน `requests` ให้กำหนด `id` เฉพาะของคำขอ `at_seconds` เป็นเวลาที่ส่งหลังเริ่มรอบ
และ `products` เป็นรายชื่อผลงานที่จะสร้างตามลำดับของคำขอนั้น งานที่มาพร้อมกันสามารถใช้เวลา 0 เท่ากัน

- `--policy ans` ใช้ Mosaic Queue v1
- `--policy v5` ใช้ V5 เดิม
- `--policy oldest-ready` ให้คำขอเก่าสุดที่มีงานพร้อมเริ่มก่อน

ดู `summary.json` สำหรับเวลาเริ่มปรับพิกัดภาพแรก เวลาที่ได้ผลครบ เวลารวมรายคำขอ และสถานะผลลัพธ์
CPU time เป็นผลรวมเวลาของกระบวนการลูกช่วงประมวลผล ไม่รวมการเตรียมข้อมูลกับภาพอ้างอิง
ใน `requests/<id>/<ลำดับผลงาน>/` มี `m.fits` กับ `m_area.fits`
แต่ละคู่ต้องตรงกับผลจาก Montage ที่ฉายภาพทั้งหมดในขั้นตอนอ้างอิงก่อนเผยแพร่ทั้งคำขอ

สั่งคำสั่งเดิมกับโฟลเดอร์ผลเดิมเพื่อทำรายการที่ยังค้างต่อ โปรแกรมตรวจ SHA-256 ของงานที่มีครบ
และใช้ผลนั้นอีกครั้ง หากไฟล์เสียหายหรือเปลี่ยนอินพุต ให้ใช้โฟลเดอร์ผลใหม่ สำหรับจับเวลาเปรียบเทียบ
ให้ใช้โฟลเดอร์ว่างทุกวิธี เวลาจากรอบที่ทำต่อจะแสดงรายการที่ใช้ซ้ำใน `reused`

### บันทึกเวลารายขั้นจากงาน CPU จริง

เปิดการบันทึกด้วยคำสั่ง `record` ในโฟลเดอร์ผลที่ยังไม่มี โปรแกรมใช้ตัวรันเดิมและเขียน
`stage-evidence.json` พร้อมเวลาที่คำขอเข้าคิว เวลาฉายภาพ ปรับพื้นหลัง รวมภาพ และเผยแพร่ผล
คำสั่ง `verify` ตรวจความครบถ้วนและลำดับเหตุการณ์กับรายการงานและ `summary.json` ได้โดยตรง

```bash
python benchmarks/mosaic_runner/stage_evidence.py record local_runs/mosaic-demo/jobs.json \
  --output local_runs/mosaic-demo/trace --policy oldest-ready --workers 4
python benchmarks/mosaic_runner/stage_evidence.py verify local_runs/mosaic-demo/jobs.json \
  --output local_runs/mosaic-demo/trace
```

เวลาทั้งหมดในหลักฐานอิงนาฬิกา monotonic จุดเริ่มเดียวกับคิว เวลางานย่อยที่ทำพร้อมกันอาจซ้อนกัน
ผลนี้วัดการทำงานบน CPU และสถานะ GPU คือ `NOT_EVALUATED` [เกณฑ์รอบตัววัด](https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/48)

### ตรวจความพร้อมสำหรับรอบค้ำคิวบนเครื่องจริง

จากสภาพแวดล้อมที่จะใช้รันจริง ให้ตรวจความพร้อม CPU หรือ CPU/GPU ด้วยคำสั่งต่อไปนี้

```bash
python benchmarks/mosaic_runner/physical_validation_preflight.py --mode cpu
python benchmarks/mosaic_runner/physical_validation_preflight.py --mode physical
```

โปรแกรมรายงาน JSON และคืนรหัส 0 เมื่อโหมดที่เลือกพร้อมตามรายการตรวจเบื้องต้น หรือ 2 เมื่อพบข้อขาด
โหมด CPU ตรวจ Python, NumPy, CPU affinity และโปรแกรม Montage ที่จำเป็น ให้ยืนยันรุ่นและผลภาพด้วย
ชุด CPU ที่ตรึงไว้ใน GitHub Actions ทั้งนี้โหมด CPU จะข้ามการตรวจ GPU
โหมด physical ตรวจการอ่านบัญชี RAM ของ cgroup v2
และตรวจว่า NVIDIA telemetry กับ CUDA driver เห็นอุปกรณ์ UUID เดียวกัน การตรวจนี้อ่านสถานะ
และเริ่มต้น CUDA driver เพื่อดูรายชื่ออุปกรณ์ โดยยังไม่รันงานภาพหรือวัดเวลา
สถานะระบบ Mosaic GPU จะเป็น `BLOCKED` จนกว่าจะมีหลักฐานรายคำขอจาก GPU เป้าหมายและค่ารันที่ตรวจทานแล้ว
[แผนทดสอบค้ำคิวบนเครื่องจริง](../../docs/protocols/KHAMQ_PHYSICAL_MOSAIC_VALIDATION_TH.md)

### เส้นทาง CUDA สำหรับชุดพัฒนา PR #50

`cuda_runner.py` ใช้ CUDA ลบระนาบพื้นหลังและปรับหน้ากากกับแผนที่พื้นที่ตามกติกาของ
Montage 6.1 ขั้นฉายภาพ สร้างโมเดลพื้นหลัง และรวมภาพใช้ Montage ทั้งสองนโยบายจึงใช้
ตัวคำนวณภาพชุดเดียวกัน ผล FITS ต้องตรงทั้งคู่กับ SHA-256 จากการรัน Montage แยก
ก่อนเผยแพร่คำขอทั้งชุด

ใช้ manifest รูปแบบเดิมและเพิ่ม `"gpu_eligible": true` ให้คำขอที่จะเข้าคิว CUDA
ค่าเริ่มต้นเป็น CPU ล้วน แต่ละกลุ่มมีได้สองผลภาพ ระบุ `frame_sha256` ในผลิตภัณฑ์เมื่อต้องการ
ตรวจแฮชอินพุตที่คาดไว้ งาน CUDA ที่จองไม่ได้จะรอภายในเวลาที่กำหนด งานที่ใหญ่เกินงบจะถูกปฏิเสธ
และงานที่อุปกรณ์ขัดข้องจะลองใหม่จากขั้นเตรียมตามจำนวนที่กำหนด

ตรวจบน CPU ด้วยสภาพแวดล้อม Montage ที่ตรึงไว้และ dependency สำหรับ FITS ดังนี้

```bash
python -m pip install -r benchmarks/mosaic_runner/mock-cuda-requirements.txt
python -m unittest discover -s benchmarks/mosaic_runner -p 'test_cuda*.py' -v
```

ชุด Mock CUDA ใช้ NumPy จำลองผล kernel และตรวจลำดับการเรียกอุปกรณ์ ผ่านทางเข้าเดียวกับ
การรันจริงในชุดทดสอบ FITS ส่วนการรันชุดพัฒนาบนเครื่องที่มี GPU ใช้ CUDA 12 และ
`cupy-cuda12x==13.6.0` โดยระบุ UUID จาก NVIDIA telemetry และลำดับอุปกรณ์ใน CUDA

```bash
python benchmarks/mosaic_runner/cuda_runner.py jobs.json --output mosaic-cuda-dev \
  --policy khamq --limits limits.json --cuda-ordinal 0 --gpu-uuid "$GPU_UUID"
```

`limits.json` รับ `cpu_slots`, `cpu_reserved`, `host_bytes`, `cpu_reserved_bytes`,
`vram_bytes`, `staging_bytes`, `staging_groups`, `waiting_requests`, `wait_seconds`,
`retries` และ `recovery_seconds` ให้กำหนดจากทรัพยากรที่จัดสรรสำหรับชุดพัฒนา
ใช้ `--policy cpu-first` เพื่อทดสอบตัวเปรียบเทียบกับชุดข้อมูลและงบเดียวกัน
`run.json` เก็บแฮชและค่ารัน ส่วน `summary.json` เก็บสถานะรายคำขอ ขั้น CUDA
เวลาจาก CUDA event และยอดจอง/คืน หากรันต่อจากผลเดิม คำขอที่ตรวจแฮชแล้วจะแสดงเป็น `reused`

การเปรียบเทียบนี้เป็นตัวรันชุดพัฒนา กติกาช่วงยืม CPU ยังไม่ได้สอบเทียบกับเวลาบริการจริงของ
ค้ำคิวรุ่น #47 และค่าเวลาจาก Mock CUDA ใช้ตรวจลำดับเหตุการณ์ ชุดยืนยัน PR #50
ยังต้องวัดความหน่วง ต้นทุน CPU และยอด RAM/VRAM บนเครื่องเป้าหมายตามแผนเดิม

## รันชุดยืนยัน

จากรากของ clone ปกติ บน Linux x86-64 ที่มี Docker และ CPU ที่ใช้ได้อย่างน้อย 4 ตัว
ให้รันคำสั่งเดียวเพื่อเตรียมสภาพแวดล้อม ตรึงรุ่น V5 และสร้างผลภาพใหม่

```bash
bash benchmarks/mosaic_runner/reproduce.sh
```

คำสั่งใช้ซอร์สจาก commit ที่ checkout อยู่ พร้อม Docker image ที่ตรึงด้วย digest,
Debian snapshot, Montage 6.1 และ NumPy 2.3.5 ที่ตรวจ SHA-256 การรันแต่ละครั้งสร้างโฟลเดอร์ใหม่ใน
`local_runs/mosaic-reproduction/` โดยดาวน์โหลดและตรวจ SHA-256 ของภาพทั้ง 36 เฟรมก่อนเริ่มจับเวลา
ดูคำตัดสินที่ `evidence/report.md` และเปิด `evidence/mosaic-reproduction.zip`
เพื่อดูสภาพแวดล้อม โปรโตคอล บัญชีภาพต้นทาง คะแนน เวลาแต่ละคำขอ และแฮชผลภาพ
ไฟล์ FITS ที่สร้างแล้วอยู่ใน `validation/` ของการรันในเครื่อง ควรเผื่อพื้นที่ว่างอย่างน้อย 12 GB

บน GitHub ให้เปิด **Actions → Reproduce Mosaic from source images** ผู้มีสิทธิ์รัน workflow
เลือก **Run workflow** แล้วดู **Summary** และ **Artifacts** ของรอบนั้น ผล workflow
แสดงว่าการทดลองรันครบและมีรายงาน ส่วน PASS, FAIL หรือ INCONCLUSIVE ตามเกณฑ์อยู่ในรายงาน
ค่าเวลาขึ้นกับเครื่องที่ใช้รัน

### รันด้วยสภาพแวดล้อมที่ติดตั้งเอง

`protocol.json` กำหนดข้อมูล เกณฑ์ วิธีสลับลำดับนโยบาย และการประเมินความไม่แน่นอน
ใช้ directory ใหม่สำหรับทดสอบเต็มรอบ สคริปต์เก็บภาพที่สร้างและ SHA-256 ของคำขอแต่ละรายการ
รอบอ้างอิงตรึงซอร์ส V5 ที่ commit `22676ec` และจำกัดสี่ logical CPU ชุดเดียวกันตลอดการรัน

```bash
git worktree add --detach ../ans-v5-frozen 22676ec9848b4b28cb84edd73b61e5eef630bd55
ANS_SOURCE="$(realpath ../ans-v5-frozen)" OPENBLAS_NUM_THREADS=1 \
  python benchmarks/mosaic_runner/validate.py --inputs local_runs/atlas-2mass \
  --output local_runs/mosaic-validation
python -m unittest discover -s benchmarks/mosaic_runner -v
```

รัน `validate.py` พร้อม `--score-only` และพาธเดิมเพื่อคำนวณคำตัดสินอีกครั้งจากผลที่เก็บ
ชุดยืนยันใช้เฟรม Atlas จริง แต่กำหนดเวลาเข้าคิวและขนาดคำขอขึ้นเพื่อทดสอบบนเครื่อง

ชุดนี้ผ่านการตรวจผลภาพทุกคู่ แต่ Mosaic Queue v1 ไม่ผ่านเกณฑ์ P95 และ P99 ของงานใหญ่
V5 เดิมเป็นคู่เทียบที่ดีที่สุดทั้งสองตัววัด ดู [คำตัดสินและตัวเลข](results_summary.json)

ข้อมูลมาจาก Two Micron All Sky Survey (2MASS) โครงการร่วมของ University of Massachusetts
และ IPAC/Caltech ซึ่งได้รับทุนจาก NASA และ NSF ดู [2MASS Image Services](https://irsa.ipac.caltech.edu/applications/2MASS/IM/)
