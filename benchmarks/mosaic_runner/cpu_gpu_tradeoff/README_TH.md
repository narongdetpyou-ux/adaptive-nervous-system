# ANS · ทดลองตามเกณฑ์ CPU/GPU ฉบับที่ประกาศ

[ประกาศก่อนเขียนโค้ด](https://github.com/narongdetpyou-ux/adaptive-nervous-system/issues/42) · [เกณฑ์ที่ตรึงด้วย commit](https://github.com/narongdetpyou-ux/adaptive-nervous-system/blob/526a7aa1674742ee13f7d791155b9cad80aade13/docs/protocols/ANS_CPU_GPU_TRADEOFF_PROTOCOL_TH.md)

ทั้งสองวิธีแบ่งคำขอเป็นกลุ่มละไม่เกินสองผลภาพ คำขอพร้อมส่งเมื่อทุกกลุ่มทำเสร็จ และจัดกลุ่ม CPU ล้วนหรือใช้ GPU ได้ตั้งแต่รับเข้า ตัวอ้างอิงใช้ CPU กับคำขอ CPU ล้วนก่อน ส่วนตัวทดลองอนุญาตให้เตรียมงาน GPU ล่วงหน้าหนึ่งกลุ่มเมื่อ GPU ใกล้ขาดงานและตัวประมาณเวลาเห็นว่างาน CPU ล้วนยังมีเวลาสำรอง ใช้ตัวประมาณเวลาตาม payload เหมือนกัน และคิดต้นทุนตัดสินใจของตัวทดลองเพิ่ม 5 มิลลิวินาทีต่อกลุ่มในแบบจำลอง

`freeze.json` ตรึงชุดพารามิเตอร์ ทรัพยากร เกณฑ์ และที่มาของตัวแบบ CPU/GPU จาก [PR #41](https://github.com/narongdetpyou-ux/adaptive-nervous-system/pull/41) `holdout.json` ตรึงคำขอ 20 งานต่อคิว แบ่งเป็นปกติ 12 คิว งานกระชาก 12 คิว และขัดข้อง 4 คิว จังหวะเข้าคิวและการจับคู่งานเป็นข้อมูลจำลองที่สร้างใหม่ ส่วนตัวอย่างเวลาประมวลผล CPU ใช้ข้อมูลที่วัดและเปิดเผยแล้ว

เมื่อ GPU หยุดรับงาน งานที่เริ่มไปแล้วเดินจนจบเฟสได้ งานใหม่พักก่อนเตรียมหรือส่งเข้า GPU และสาย CPU ล้วนเดินต่อ หลังกลับมาเปิดรับให้คิวไหลต่อโดยใช้พื้นที่ที่จองไว้ตามจริงของแบบจำลอง ผลช่วงนี้รายงานแยกจากคะแนนปกติและงานกระชาก

## ตรวจซ้ำ

```bash
python -m pip install --only-binary=:all: --require-hashes -r benchmarks/mosaic_runner/reproduction-requirements.txt
python -m unittest discover -s benchmarks/mosaic_runner/cpu_gpu_tradeoff -v
python benchmarks/mosaic_runner/cpu_gpu_tradeoff/evaluate.py --output local_runs/ans-tradeoff
```

คำสั่งตรวจว่าชุดคำขอตรงตามกติกาที่ตรึงไว้ รายงานมีข้อมูลแยกทุกคำขอ คำตัดสินตามเกณฑ์ก่อนพัฒนา และ SHA-256 ของไฟล์ที่ใช้ ผลผ่านของ GitHub Actions หมายถึงรันและให้คะแนนได้ ส่วนคำตัดสินของนโยบายอยู่ในรายงาน ความถูกต้องที่ตรวจในรอบนี้คือการทำเฟสครบ ส่งผลจำลองถูกกลุ่ม และไม่มีผลซ้ำ การตรวจพิกเซลและการวัด GPU/หน่วยความจำจริงยังต้องรันบนเครื่องจริง
