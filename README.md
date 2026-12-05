# PoE2 Price Watch

เว็บแจ้งเตือนราคาไอเทม Path of Exile 2 จาก trade ทางการ — ทำงานบนคลาวด์ ไม่ต้องเปิดคอมทิ้งไว้

- **หน้าเว็บ:** GitHub Pages (`docs/`)
- **ล็อกอิน:** Google (Firebase Authentication) — ใครล็อกอินก็มีรายการของตัวเอง
- **ฐานข้อมูล:** Firestore (แยกข้อมูลตาม uid)
- **ตัวตรวจราคา:** GitHub Actions ทุก 5 นาที (`poller.py`)
- **แจ้งเตือนมือถือ:** ntfy (ตั้งหัวข้อในหน้า Settings)

## ต้องตั้งค่าครั้งเดียว

1. สร้างโปรเจกต์ Firebase → เปิด Google sign-in + Email/Password + Firestore
2. ใส่ค่าเว็บแอปใน `docs/firebase-config.js`
3. สร้างบัญชี poller (อีเมล/รหัส) แล้วใส่ uid ใน `firestore.rules` + วางกฎในคอนโซล
4. ใส่ GitHub Secrets: `FIREBASE_PROJECT_ID`, `FIREBASE_API_KEY`, `POLLER_EMAIL`, `POLLER_PASSWORD`
5. เปิด GitHub Pages จากโฟลเดอร์ `/docs`

## ไฟล์

| ไฟล์ | หน้าที่ |
|---|---|
| `docs/` | หน้าเว็บ static (Pages) + `data/` ไอเทมและ mod |
| `poller.py` | ตัวตรวจราคาใน Actions (อ่าน Firestore → trade API → เขียนกลับ) |
| `app.py` | ตัวช่วยสร้าง query trade (ใช้ร่วมกับ poller) |
| `firestore.rules` | กฎความปลอดภัยของฐานข้อมูล |
| `.github/workflows/check.yml` | ตารางรันทุก 5 นาที |
