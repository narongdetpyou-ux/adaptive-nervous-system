# ค้ำคิว · Mosaic ในแบบจำลอง

[Issue #52](https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/52) กำหนดเกณฑ์ล่วงหน้าสำหรับเทียบ CPU-first ค้ำคิวแบบปิดสิทธิ์แซง และค้ำคิวเต็มกฎ ใช้ตัวประเมิน #46 ที่สภาพเดิม และสำรวจจังหวะเข้าและพื้นที่พักเป็นตาราง 2×2 แยกจากคำตัดสินเดิม

## ตรวจซ้ำชุดพัฒนา

รันจากราก repo ด้วย Python 3.12 และใช้โฟลเดอร์ผลใหม่แต่ละครั้ง

```bash
python -m pip install --only-binary=:all: --require-hashes -r benchmarks/mosaic_runner/reproduction-requirements.txt
python -m unittest discover -s benchmarks/mosaic_runner/cpu_gpu_tradeoff -v
python benchmarks/mosaic_runner/cpu_gpu_tradeoff/khamq_mosaic_trial.py --output /tmp/khamq-52-development
```

คำสั่งนี้ใช้คิวที่เผยแพร่แล้ว 28 และ 56 คิว และตรวจผล CPU-first กับค้ำคิวเต็มกฎรายคิวเทียบตัวรันเดิม `queue-manifests.json` เก็บเหตุการณ์ที่ป้อนทุกกรณี `result.json` เก็บ SHA ของโค้ดและบัญชีคิว คะแนน ข้อมูลรายคำขอ เวลาตั้งแต่เข้าคิวของแต่ละขั้นจนเริ่มขั้นนั้น และเส้นทาง CPU/GPU ในแต่ละกลุ่ม `report.md` อ่านผลรวมได้โดยตรง

## ตรวจชุดยืนยันหลังตรึงโค้ด

ให้ผู้ตรวจเก็บค่าเริ่มต้นแยกจากชุดพัฒนา ประกาศ SHA-256 ของ JSON เรียงคีย์ ไม่มีช่องว่าง และลงท้ายด้วย LF ก่อนเปิดค่าเริ่มต้น ใช้ `pack` เป็น `issue-52-confirmation` และใช้จำนวนเต็ม 64 บิตแบบไม่ติดลบสามค่าที่ต่างกันสำหรับ `normal_seed`, `burst_seed` และ `fault_seed` เก็บไฟล์นี้นอก checkout ที่สะอาดและอยู่ที่ commit ที่ตรึงแล้ว

```bash
python benchmarks/mosaic_runner/cpu_gpu_tradeoff/khamq_mosaic_trial.py \
  --seed-pack /path/outside/repo/issue-52-pack.json \
  --seed-sha256 "$ANNOUNCED_SEED_SHA256" \
  --expected-commit "$FROZEN_TRIAL_COMMIT" \
  --output /tmp/khamq-52-confirmation
```

เวลาที่รายงานมาจากแบบจำลองและตรวจความถูกต้องด้วยบัญชีผลจำลอง ตัวรันบันทึกคำตัดสินของแต่ละวิธีในไฟล์ผล รหัสจบการทำงานบอกว่าตัวรันสร้างหลักฐานได้ตามที่ขอ
