<div dir="rtl">

# موتور و سرور با Rust

| فایل Rust | جایگزینِ |
|---|---|
| `src/core.rs` | بخش پردازش `app/shenava-core.js` |
| `src/bin/tmvoice-engine.rs` | `asr_engine.js` |
| `src/bin/tmvoice-server.rs` | `server.py` |

ویجت (Python) و صفحهٔ وب (HTML/JS) تغییر زبان نداده‌اند. موتور و سرور اصلی همین نسخهٔ Rust است؛ اگر فایل‌های Rust ساخته نشده باشند، برنامه مثل قبل با Node و Python کار می‌کند.

## ساخت روی ویندوز

۱. [Rust](https://rustup.rs) را نصب کنید.

۲. در پوشهٔ `rust` اجرا کنید: `cargo build --release`

۳. فایل `onnxruntime.dll` نسخهٔ ۱٫۲۲ یا جدیدتر (۶۴ بیتی) را از [انتشارهای ONNX Runtime](https://github.com/microsoft/onnxruntime/releases) بگیرید و کنار `tmvoice-engine.exe` در `rust\target\release` بگذارید. DLL قدیمیِ خود ویندوز استفاده نمی‌شود.

۴. برای به‌روز شدن شورتکات‌ها: `py -3 install_shortcuts.py`

## آزمون

`cargo test --release`

</div>
