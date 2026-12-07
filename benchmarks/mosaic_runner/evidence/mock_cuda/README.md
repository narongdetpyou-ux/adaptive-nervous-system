# หลักฐาน Mosaic สำหรับ PR #50

ทาง CUDA ลบระนาบพื้นหลังและปรับหน้ากากกับแผนที่พื้นที่ตามกติกา Montage 6.1 ส่วนการฉายภาพ การสร้างโมเดลพื้นหลัง และการรวมภาพใช้ Montage วิธี CPU-first และค้ำคิวในตัวรันชุดพัฒนาใช้ขั้นประมวลผลภาพชุดเดียวกัน

| หลักฐาน | ผล |
| --- | --- |
| ตัววัด CPU บนภาพ 2MASS จริง | ตรวจแฮช FITS 17 เฟรม คำขอครบ 20 งาน ผลภาพและแผนที่พื้นที่ตรง 59 คู่ และพบ 437 เหตุการณ์ตามแผน |
| ชุดทดสอบใน Docker | ผ่าน 39/39 ข้อ รวมการจำลอง CUDA 21 ข้อ ครอบคลุมการเลือกอุปกรณ์ การถ่ายโอน เพดานคิว การคืนทรัพยากร การลองใหม่ และการเผยแพร่ผลครบคู่ |
| Mock CUDA บนภาพ 2MASS ชุดเดียวกัน | เผยแพร่ 20 งาน ผลภาพและแผนที่พื้นที่ตรง SHA-256 กับคำตอบ CPU ที่เก็บไว้ทั้ง 59 คู่ จำลองการเรียก kernel 319 ครั้ง และยอดจองปลายรอบเป็นศูนย์ |
| ผลยืนยันบน GPU จริง | **ยังไม่ได้ประเมิน** การตัดสิน P95/P99 เส้นตาย ต้นทุน CPU และ RAM/VRAM จริงรอเครื่องที่จัดสรร |

จำนวนและแฮชของผลแบบจำลองอยู่ใน [proof.json](proof.json) ข้อมูลมาจากคิว `mixed-burst-1` ที่เก็บไว้ก่อนหน้า สำหรับรอบ Mock CUDA ให้ทั้ง 20 งานเข้าที่เวลา 0 และเลือกสาย CUDA เพื่อให้ทุกผลภาพเดินผ่านขั้นที่ต้องการตรวจ [หลักฐาน CPU #49](https://github.com/narongdetpyou-ux/adaptive-nervous-system/actions/runs/47593599546)

## ทำซ้ำและตรวจแฮช

ใช้ Dockerfile ของ Mosaic Runner ที่ตรึง Python, Debian, Montage และ NumPy ร่วมกับชุด dependency สำหรับอ่าน FITS คำสั่งจากราก repository สร้างผลในไดเรกทอรีใหม่และเทียบหลักฐานที่เก็บใน repository

```bash
evidence_dir=$(mktemp -d)
docker build --platform linux/amd64 -t ans-mosaic-evidence benchmarks/mosaic_runner
docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$PWD,dst=/source,readonly" \
  --mount "type=bind,src=$evidence_dir,dst=/evidence" ans-mosaic-evidence \
  sh -ec 'python -m pip install --no-cache-dir --only-binary=:all: --no-deps \
    --target /tmp/mock-deps -r /source/benchmarks/mosaic_runner/mock-cuda-requirements.txt
    export PYTHONPATH=/tmp/mock-deps
    python -m unittest discover -s /source/benchmarks/mosaic_runner -v
    python /source/benchmarks/mosaic_runner/verify_stage_reproduction.py /evidence/cpu
    python /source/benchmarks/mosaic_runner/verify_mock_cuda_reproduction.py \
      --inputs /evidence/cpu/inputs --output /evidence/mock-cuda
    cmp /evidence/mock-cuda/proof.json /source/benchmarks/mosaic_runner/evidence/mock_cuda/proof.json'
```

ตัวตรวจ Mock CUDA อ่านคำตอบจาก ZIP ต้นฉบับ ตรวจ SHA-256 ของ ZIP และไฟล์ FITS แล้วเทียบแฮชของทั้งภาพและแผนที่พื้นที่ทีละผล หลักฐานบันทึกแฮชรวมของผลทั้งหมดเพื่อให้ตรวจซ้ำได้ ผลที่ต้องการจาก `cmp` คือรหัสออก 0 [เวิร์กโฟลว์ตรวจหลักฐาน](../../../../.github/workflows/mosaic-stage-evidence.yml)
