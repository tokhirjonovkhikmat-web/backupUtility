# Backup Utility v3.0.0

Mahalliy backup, restore va monitoring dasturi. Python 3.10+, Flask, Waitress, APScheduler, ZIP va SHA-256.

## Asosiy imkoniyatlar

- Fayl va papkalarni ZIP/ZIP64 arxivga zaxiralash.
- SHA-256 va ZIP CRC orqali arxiv yaxlitligini tekshirish.
- Kunlik/haftalik avtomatik backup (ilova ishlayotganida).
- Backup tarixini ko‘rish, yuklash, o‘chirish va saqlash limitini boshqarish.
- **Haqiqiy Restore:** barcha yoki tanlangan fayllarni ko‘rsatilgan papkaga tiklash.
- Fayl nomi to‘qnashganda yangi nom bilan saqlash, o‘tkazish yoki ustidan yozish.
- Tashqi diskka arxiv va metama’lumot nusxasini ko‘chirish, nusxani SHA-256 bilan tekshirish.
- Disk bo‘sh joyi, backup soni, scheduler holati, tashqi disklar va so‘nggi loglar monitoringi.
- Loglarni `logs/backup-utility.log` faylida aylantirib saqlash.

## Windows’da ishga tushirish

1. Python 3.10+ va Python Launcher (`py`) o‘rnating.
2. ZIP arxivni chiqaring.
3. `start.bat` faylini ishga tushiring.
4. Brauzerda `http://127.0.0.1:5000` manzilini oching.

Yoki PowerShell:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

## Windows EXE yaratish

1. `build_windows.bat` faylini ishga tushiring.
2. Yig‘ish tugagach `dist\BackupUtility\BackupUtility.exe` yaratiladi.
3. `dist\BackupUtility` papkasini to‘liq ko‘chiring; faqat EXE faylini ajratmang.
4. Ilovani yozish huquqi mavjud papkadan ishga tushiring.

## Restore xavfsizligi

- Restore uchun maqsad papka foydalanuvchi tomonidan aniq ko‘rsatiladi.
- ZIP ichidagi mutlaq yo‘llar va `..` orqali papkadan chiqish urinishlari rad etiladi.
- Symlink yozuvlari tiklanmaydi.
- Standart to‘qnashuv siyosati — mavjud faylni saqlab, tiklanayotgan faylga yangi nom berish.
- `Ustidan yozish` tanlansa, mavjud fayl o‘rniga arxivdagi nusxa yoziladi. Muhim ma’lumotlar uchun avval alohida nusxa oling.

## Tashqi disk

Sozlamalardagi disk ro‘yxatidan aniqlangan diskni tanlang. Dastur `BackupUtility` papkasini yaratib, ZIP va JSON metama’lumotlarini nusxalaydi. So‘ng SHA-256 ni tekshiradi. Asosiy nusxa `storage/` ichida qoladi.

## Saqlash joylari

- `storage/` — ZIP arxivlar va JSON metama’lumotlari.
- `settings.json` — foydalanuvchi sozlamalari.
- `logs/backup-utility.log` — operatsiyalar jurnali.
- `static/` — veb-interfeys.

## Muhim cheklovlar

- Avtomatik backup faqat ilova ishlab turganida bajariladi.
- Hozirgi versiya bitta kompyuterda `127.0.0.1` orqali mahalliy ishlashga mo‘ljallangan. Uni internetga bevosita ochmang.
- Tashqi diskka nusxalash uchun disk ulangan va yozish huquqi mavjud bo‘lishi kerak.
- Katta arxivlarni tiklashda yetarli disk bo‘sh joyi borligini tekshiring.

## Yangilashdan oldin

Eski versiyadan yangilashda `storage/`, `settings.json` va kerak bo‘lsa `logs/` papkalarini alohida nusxalab qo‘ying. v3.0.0 ni eski papka ustiga ko‘chirmasdan, yangi papkada ishga tushirib, avval backup ma’lumotlari bilan sinang.
