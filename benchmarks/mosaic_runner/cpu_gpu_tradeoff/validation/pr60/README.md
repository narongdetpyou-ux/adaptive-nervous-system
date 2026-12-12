# ค้ำคิว #60 · ยืนยันอิสระในแบบจำลอง

**FAIL หนึ่งข้อ** ช่วงกระชาก GPU P99 ลด 0.875763 วินาที ต่ำกว่าเป้า 1.00 อยู่ 0.124237 วินาที ผลนี้มาจากคิวใหม่ 24 ปกติ 24 กระชาก และ 8 ขัดข้อง อิสระเฉพาะการสุ่มคิวและเวลาเข้า ใช้คลังเวลาบริการเดิมและ GPU จำลอง ยังไม่ประเมินบนเครื่องจริง

[แผน #61](https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/61) · [ประกาศแฮชก่อนเปิด](https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/61#issuecomment-7644570459) · [รุ่น #60](https://github.com/narongdetpyou-ux/adaptive-nervous-system/commit/c78a2cc75639ea41aac42d3a9cb6e5bb05512228) · [ตัวรันที่ตรึง](https://github.com/narongdetpyou-ux/adaptive-nervous-system/commit/b202d10ca99f119752e4771da877c270df306720) · [ตรวจชุดเปิดก่อนสุ่ม](https://github.com/narongdetpyou-ux/adaptive-nervous-system/actions/runs/48931609071)

## ผลครั้งแรกเทียบ CPU-first

| ตัวชี้วัด | ปกติ | กระชาก | เกณฑ์ |
|---|---:|---:|---|
| CPU ล้วนเกิน 8 วินาที | 0/240 | 0/240 | ต้องไม่มี |
| CPU P95 เพิ่ม (วินาที) | 0.055182 | 0.239534 | ≤ 0.50 |
| ต้นทุน CPU ต่อภาพเพิ่ม | 0.559% | 0.546% | ≤ 3% |
| GPU P99 ลด (วินาที) | 0.039100 | 0.875763 | ≥ 1.00 เฉพาะกระชาก |
| GPU ทัน 16 วินาที | 240/240 | 240/240 | กระชากต้องไม่น้อยกว่าฐาน |

CPU ล้วนใช้เวลาสูงสุด 4.718857 วินาทีในสองช่วง ผลจำลองครบ อยู่ในเพดานทุกข้อ หยุดและฟื้นครบ 8/8 คิวขัดข้อง ใช้ค่าก่อนปัดตัดสิน

| วิธี | GPU P99 กระชาก (s) | CPU P95 กระชาก (s) | ผล | ข้อที่ตก |
|---|---:|---:|---|---|
| cpu_first | 12.114122 | 3.727503 | ฐาน | — |
| no_priority | 11.937479 | 3.603414 | FAIL | burst.gpu_p99_gain |
| full | 10.857909 | 4.016831 | PASS | — |
| p2-d1.00-a3.00 | 11.414604 | 3.943275 | FAIL | burst.gpu_p99_gain |
| no_repeat | 11.238359 | 3.967038 | FAIL | burst.gpu_p99_gain |

- gpu_p99_gain_s ช่วง 95% จากการสุ่มซ้ำคิวคู่ [0.480533, 1.197718]
- cpu_p95_change_s ช่วง 95% จากการสุ่มซ้ำคิวคู่ [-0.020438, 0.570589]

ช่วง 95% สุ่มซ้ำคิวกระชากแบบจับคู่ 2,000 ครั้งตาม #61 คร่อมเกณฑ์ทั้งสองตัว ใช้อธิบายความไวเท่านั้น เทียบเต็มกฎ NoRepeat ลด CPU P95 ประมาณ 0.050 วินาที แต่ GPU P99 เพิ่ม 0.380 วินาที กฎเต็มผ่านในฐานะตัวเทียบ ห้ามเปลี่ยนตัวตัดสินหลังเห็นผล และผลเดิม #53 ยังอยู่

## สำรวจแยกจากคำตัดสิน

| GPU P99 ลดจาก CPU-first (วินาที) | พัก 64 MiB | พัก 32 MiB |
|---|---:|---:|
| จังหวะเดิม | 0.875763 | 0.975182 |
| เร่งงานเข้า | 0.861948 | 0.975670 |

ทั้งสี่กรณีไม่มีงาน CPU ล้วนเกิน 8 วินาที

## ตรวจซ้ำ

ประกาศแฮช 12 ธันวาคม 2026 เวลา 04:38:52 UTC ผู้ตรวจรันครั้งแรก 04:39:10–04:39:14 UTC รหัสออก 0 หมายถึงคำนวณเสร็จ เก็บผล FAIL ทันที ไม่มีการสุ่มใหม่ แพ็กนี้เปิดแล้ว ห้ามนับการเล่นซ้ำเป็นการยืนยันรอบใหม่

[แพ็ก](pack.json) · [บัญชีคิว](queue-manifests.json) · [ผลครั้งแรกทุกข้อ](first.json) ใช้ตัวแปรแทนพาธเครื่องใน metadata.command เพียงช่องเดียว ผลต้นฉบับ SHA-256 `8aca20dc04fd96744e0186b77e5fbc84ac2b631a7b9cc096be1d595921065590`

จากราก repo ที่มีรายงานนี้ ใช้ Python 3.12.16 และ NumPy 2.3.5 เก็บผลในพื้นที่ใหม่

```bash
set -e
trial=benchmarks/mosaic_runner/cpu_gpu_tradeoff
PACK="$PWD/$trial/validation/pr60/pack.json"
tmp=$(mktemp -d)
SHA=b202d10ca99f119752e4771da877c270df306720
HASH=564247787df57a308654fe0e7fa8ee2ddf24fb5525fe7937bb1e741d77443fc3
git worktree add --detach "$tmp/frozen" "$SHA"
cd "$tmp/frozen"
python -B "$trial/khamq_confirm.py" --seed-pack "$PACK" --seed-sha256 "$HASH" --expected-commit "$SHA" --output "$tmp/out"
cd "$tmp/out"
sha256sum queue-manifests.json episodes.json.gz
```

- บัญชีคิว SHA-256 `cb93a809823330462725d82452793ff74196981cee2b122413d9d899d2878d6b`
- เหตุการณ์และผลรายคำขอ SHA-256 `6b98f7bb291023d02dc74916239ce4b7bce55141c305e68d52830d96922acf0f`

ดูไฟล์รายคำขอใน artifact ของ ANS Buffer gate reproduction ที่ confirm-pr60/episodes.json.gz เมื่อ artifact หมดอายุให้ใช้คำสั่งด้านบน
