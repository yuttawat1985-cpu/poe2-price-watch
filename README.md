# PoE2 Price Watch

เว็บแจ้งเตือนราคาไอเทม Path of Exile 2 จาก trade ทางการ — ทำงานบนคลาวด์ทั้งหมด ไม่ต้องเปิดคอมทิ้งไว้

**หน้าเว็บ:** https://yuttawat1985-cpu.github.io/poe2-price-watch/

- **ล็อกอิน:** Google (Firebase Authentication) — ใครล็อกอินก็มีรายการของตัวเอง ข้อมูลแยกกันตามบัญชี
- **ผู้ดูแลระบบ:** บัญชี `yuttawat28@gmail.com` เท่านั้น (เห็นแท็บ “ผู้ดูแล” จัดการผู้ใช้/สั่งตรวจราคาทั้งหมด)
- **ฐานข้อมูล:** Firestore (แยกข้อมูลตาม uid, กฎความปลอดภัยใน `firestore.rules`)
- **ตัวตรวจราคา:** GitHub Actions ทุก 5 นาที (`poller.py`)
- **แจ้งเตือนมือถือ:** ntfy (ตั้งหัวข้อในหน้าตั้งค่า)
- **ข้อมูลไอเทม/mod:** รีเฟรชอัตโนมัติทุกวันจาก trade ทางการ (`.github/workflows/update-data.yml`)
  เมื่อมีลีกใหม่ ไอเทม/mod/ลีกจะถูกดึงชุดใหม่ให้เอง

## ไฟล์

| ไฟล์ | หน้าที่ |
|---|---|
| `docs/` | หน้าเว็บ static (GitHub Pages) + `data/` ไอเทมและ mod |
| `poller.py` | ตัวตรวจราคาใน Actions (อ่าน Firestore → trade API → เขียนกลับ) |
| `app.py` | ตัวช่วยสร้าง query trade (ใช้ร่วมกับ poller) |
| `update_data.py` | ดึงไอเทม/mod/สกุลเงินมาอัปเดต `docs/data/` |
| `firestore.rules` | กฎความปลอดภัยของฐานข้อมูล |
| `.github/workflows/check.yml` | ตรวจราคาทุก 5 นาที |
| `.github/workflows/update-data.yml` | รีเฟรชข้อมูลไอเทม/modทุกวัน |

## หมายเหตุ

- Firebase project: `poe2-price-watch` (Spark plan)
- Secrets ที่ใช้ใน Actions: `FIREBASE_PROJECT_ID`, `FIREBASE_API_KEY`, `POLLER_EMAIL`, `POLLER_PASSWORD`
- ตัวตรวจราคารันด้วยบัญชี poller แยก (`poller@poe2watch.app`) ซึ่งมีสิทธิ์เฉพาะที่กำหนดในกฎ
