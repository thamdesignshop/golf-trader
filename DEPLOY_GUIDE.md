# คู่มือ Deploy ขึ้น GitHub + Antigravity Remote + โฮสต์ฟรี (โหมดสาธารณะ ไม่มี Portfolio)

> **ความปลอดภัย:**
> - ไฟล์ `.env` (Telegram token) และ `portfolio.json` (พอร์ตลงทุนจริง) ถูกกันไว้ใน `.gitignore` แล้ว จะ **ไม่ถูก push ขึ้น GitHub**
> - หน้าเว็บ `dashboard/index.html` จะ **ซ่อนเมนู Portfolio อัตโนมัติ** เมื่อเปิดผ่านโดเมนสาธารณะ (จะแสดงเฉพาะตอนเปิดผ่าน `localhost` บนเครื่องของคุณเท่านั้น)
> - เซิร์ฟเวอร์ `dashboard_server.py --public-only` (หรือ `PUBLIC_ONLY=1`) จะปิด API `/api/portfolio` ทั้งหมด (คืน 404)
> - ระบบเป็นแบบ **อ่านข้อมูลและแจ้งเตือนเท่านั้น** ไม่เชื่อมต่อและไม่ส่งคำสั่งซื้อขายไปโบรกเกอร์

---

## 1. ตารางรอบสแกน 5 รอบต่อวัน (เวลาไทย UTC+7)

| รอบเวลา (ไทย) | วัน | สคริปต์ (`run_session.sh`) | กลุ่มสินทรัพย์ & โหมด | Cron (UTC) |
|---|---|---|---|---|
| **07:05** | ทุกวัน | `./run_session.sh crypto-morning` | ทองคำ & คริปโต (แท่งรายวัน UTC ที่ปิดแล้ว) | `5 0 * * *` |
| **11:30** | จ.–ศ. | `./run_session.sh th-morning` | หุ้นไทย (เช็กระหว่างวัน 1H + ราคาล่าสุด + สแกนหุ้นไทย) | `30 4 * * 1-5` |
| **15:30** | จ.–ศ. | `./run_session.sh th-afternoon` | หุ้นไทย (ก่อนปิดตลาด 1H + ราคาล่าสุด + สแกนหุ้นไทย) | `30 8 * * 1-5` |
| **20:00** | ทุกวัน | `./run_session.sh crypto-evening` | ทองคำ & คริปโต (เช็กระหว่างวัน 4H + แท่งล่าสุด) | `0 13 * * *` |
| **20:10** | จ.–ศ. | `./run_session.sh us-premarket` | หุ้นอเมริกา (Watchlist + สแกนหุ้น US) | `10 13 * * 1-5` |

---

## 2. เปรียบเทียบโฮสต์ฟรีสำหรับทดสอบระบบ

1. **GitHub Pages + GitHub Actions (แนะนำที่สุด — ฟรี 100%, ตั้งครั้งเดียวจบ)**
   - **หน้าเว็บ:** ฟรี URL `https://<username>.github.io/<repo>/dashboard/` (เว็บเร็ว ไม่หลับ)
   - **ตัวสแกน 5 รอบ/วัน:** รันอัตโนมัติผ่าน `.github/workflows/schedule_scan.yml` → ส่ง Telegram + อัปเดต JSON บนเว็บให้เอง
   - **ข้อจำกัด:** บนเว็บดูกราฟได้ `1D / 1W / 1M` (500 แท่ง) · กราฟรายชั่วโมง `15m/1H/4H` และ **Portfolio** ใช้บนเครื่องผ่านไอคอน Desktop
2. **Render.com (Free Web Service) — ถ้าอยากให้หน้าเว็บออนไลน์ดูกราฟสด `15m / 1H / 4H` ได้ด้วย**
   - ใช้ไฟล์ `render.yaml` ที่มีให้แล้ว เชื่อม GitHub repo → deploy ฟรี (750 ชม./เดือน, เปิด `PUBLIC_ONLY=1` ให้อัตโนมัติ)
   - **ข้อจำกัดแผนฟรี:** หากไม่มีคนเข้า 15 นาที เซิร์ฟเวอร์จะพัก (หลับ) รอตื่น ~30–50 วินาทีตอนเปิดครั้งแรก
3. **Cloudflare Pages (ฟรี ไม่จำกัด bandwidth)**
   - เชื่อม GitHub repo เลือก build command ว่าง / output directory `.` → ได้เว็บสถิตความเร็วสูง (เหมือน GitHub Pages)

---

## 3. ขั้นตอน Push ขึ้น GitHub

1. สร้าง Repository ใหม่บน GitHub (แนะนำตั้งเป็น **Private** หรือ Public ก็ได้ — ถ้าจะใช้ GitHub Pages ฟรี แผน Free ของ GitHub ต้องเป็น Public repo หรือใช้ Render/Cloudflare Pages กับ Private repo ได้ฟรี)
2. รันคำสั่งในโฟลเดอร์ `E:\# Ai เฝ้ากราฟ\ema-system`:
   ```powershell
   cd "E:\# Ai เฝ้ากราฟ\ema-system"
   git init
   git status   # ตรวจให้แน่ใจว่าไม่มี .env และไม่มี portfolio.json ในรายการ!
   git add .
   git commit -m "Initial Golf Trader multi-market system"
   git branch -M main
   git remote add origin https://github.com/<your-username>/<your-repo>.git
   git push -u origin main
   ```
3. **ตั้งค่า Telegram Secrets บน GitHub:**
   - ไปที่ Repo → **Settings → Secrets and variables → Actions → New repository secret**
   - เพิ่ม `TELEGRAM_BOT_TOKEN` และ `TELEGRAM_CHAT_ID`
   - *(ไม่บังคับ)* ในแท็บ **Variables** เพิ่ม `DASHBOARD_URL` = URL หน้า dashboard ของคุณ (เช่น `https://<username>.github.io/<repo>/dashboard/`) เพื่อให้ข้อความ Telegram มีลิงก์กดเปิดเว็บได้
4. **เปิด GitHub Pages (ถ้าเลือกโฮสต์ฟรีแบบที่ 1):**
   - ไปที่ Repo → **Settings → Pages → Source: Deploy from a branch → Branch: `main` / `/ (root)` → Save**
5. **ทดสอบรันมือครั้งแรก:**
   - ไปที่แท็บ **Actions → Golf Trader Scheduled Scans (5 Sessions BKK) → Run workflow** เลือกรอบที่ต้องการแล้วกดรันได้เลย

---

## 4. การเชื่อมต่อกับ Antigravity Remote (`https://antigravity.google.com/u/1/remote`)

1. เปิด https://antigravity.google.com/u/1/remote แล้วเชื่อมต่อกับ GitHub repository เดียวกันนี้
2. สามารถสั่ง Agent บน Remote รันสแกนรอบใดก็ได้ทันที เช่น:
   - `./run_session.sh crypto-morning`
   - `./run_session.sh th-morning`
   - `./run_session.sh us-premarket`
3. หากต้องการให้ **Antigravity Remote** เป็นตัวรัน cron เองแทน GitHub Actions ให้ตั้ง Secrets `TELEGRAM_BOT_TOKEN` และ `TELEGRAM_CHAT_ID` ใน Cloud environment ของโปรเจกต์ แล้วตั้ง Scheduled Automation ตามตารางเวลา 5 รอบด้านบนได้เลยครับ
