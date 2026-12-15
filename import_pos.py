# -*- coding: utf-8 -*-
import os
import json
import platform
import socket
import sqlite3
import subprocess
import shutil
import threading
import signal
import time
import sys
import telebot
from flask import Flask, jsonify

if os.name == "nt":
    os.system("chcp 65001 > nul")

for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

BOT_TOKEN = (
    os.environ.get("BOT_TOKEN")
    or "8731921068:AAG50jKV8wNvwQo_BIUlvAo-hkvEI5tYL-o"
).strip()
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_NAME = os.path.join(APP_DIR, "pos_database.db")


def init_db():
    conn = sqlite3.connect(DB_NAME)
    try:
        cursor = conn.cursor()

        # جدول المستخدمين
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password TEXT NOT NULL,
                role TEXT NOT NULL
            )
        """)

        # إضافة مستخدم افتراضي
        cursor.execute("""
            INSERT OR IGNORE INTO users (username, password, role)
            VALUES ('admin', 'admin1', 'manager')
        """)

        # جدول إعدادات الجهاز
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS device_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                device_mode TEXT DEFAULT 'tablet',
                pc_ip TEXT DEFAULT '127.0.0.1',
                printer_name TEXT DEFAULT 'Auto-Detect',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            INSERT OR IGNORE INTO device_config (id, device_mode, pc_ip, printer_name)
            VALUES (1, 'tablet', '127.0.0.1', 'Auto-Detect')
        """)

        # جدول المنتجات
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                barcode TEXT UNIQUE,
                name TEXT NOT NULL,
                category TEXT,
                price_iqd REAL NOT NULL,
                price_usd REAL NOT NULL,
                image_path TEXT
            )
        """)

        # جدول الطلبات
        default_products = [
            ("\u0646\u0627\u0631\u0643\u064a\u0644\u0629 \u0639\u0644\u0643 \u0648\u0646\u0639\u0646\u0627\u0639", "hookah", 2500),
            ("\u0646\u0627\u0631\u0643\u064a\u0644\u0629 \u062a\u0641\u0627\u062d\u062a\u064a\u0646", "hookah", 2500),
            ("\u0634\u0627\u064a", "hot_drinks", 500),
            ("\u0644\u0628\u0644\u0628\u064a \u0639\u0631\u0627\u0642\u064a", "hot_drinks", 2000),
            ("\u0645\u0627\u064a", "cold_drinks", 500),
            ("\u0643\u0648\u0643\u062a\u064a\u0644 \u0641\u0648\u0627\u0643\u0647", "cold_drinks", 2000),
            ("\u0628\u064a\u0628\u0633\u064a", "cold_drinks", 500),
            ("\u0633\u0641\u0646 \u0623\u0628", "cold_drinks", 500),
            ("\u0625\u064a\u0631\u0627\u0646\u062f\u0627", "cold_drinks", 500),
        ]
        for product_name, product_category, price in default_products:
            cursor.execute(
                """
                INSERT INTO products(name, category, price_iqd, price_usd, image_path)
                SELECT ?, ?, ?, 0, NULL
                WHERE NOT EXISTS (SELECT 1 FROM products WHERE lower(name)=lower(?))
                """,
                (product_name, product_category, price, product_name)
            )
        hookah_image = os.path.join(APP_DIR, "product_images", "hookah-product.png")
        if os.path.isfile(hookah_image):
            cursor.execute(
                "UPDATE products SET image_path=? WHERE category='hookah' AND (image_path IS NULL OR image_path='')",
                (hookah_image,)
            )

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                total_iqd REAL DEFAULT 0,
                total_usd REAL DEFAULT 0,
                items TEXT,
                status TEXT DEFAULT 'Pending',
                total REAL DEFAULT 0
            )
        """)
        order_columns = {row[1] for row in cursor.execute("PRAGMA table_info(orders)")}
        for column, definition in (
            ("order_date", "TIMESTAMP"),
            ("total_iqd", "REAL DEFAULT 0"),
            ("total_usd", "REAL DEFAULT 0"),
            ("items", "TEXT"),
            ("status", "TEXT DEFAULT 'Pending'"),
            ("total", "REAL DEFAULT 0"),
        ):
            if column not in order_columns:
                cursor.execute(f"ALTER TABLE orders ADD COLUMN {column} {definition}")
                order_columns.add(column)
        legacy_date = "timestamp" if "timestamp" in order_columns else "NULL"
        cursor.execute(
            f"UPDATE orders SET total_iqd=CASE WHEN total_iqd=0 AND total IS NOT NULL THEN total ELSE COALESCE(total_iqd,0) END, "
            f"total=CASE WHEN total=0 AND total_iqd IS NOT NULL THEN total_iqd ELSE COALESCE(total,0) END, "
            f"order_date=COALESCE(order_date,{legacy_date},CURRENT_TIMESTAMP), "
            "status=COALESCE(status,'Pending')"
        )
        cursor.execute("CREATE TABLE IF NOT EXISTS remembered_login (id INTEGER PRIMARY KEY CHECK(id=1), user_id INTEGER NOT NULL)")
        cursor.execute("CREATE TABLE IF NOT EXISTS cashier_shifts (id INTEGER PRIMARY KEY AUTOINCREMENT, closed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, order_count INTEGER NOT NULL, total_iqd REAL NOT NULL)")
        cursor.execute("CREATE TABLE IF NOT EXISTS cashier_order_archive (id INTEGER PRIMARY KEY AUTOINCREMENT, shift_id INTEGER NOT NULL, original_order_id INTEGER, order_date TEXT, total_iqd REAL, items TEXT, status TEXT)")
        cursor.execute("CREATE TABLE IF NOT EXISTS cashier_table_archive (id INTEGER PRIMARY KEY AUTOINCREMENT, shift_id INTEGER NOT NULL, table_name TEXT NOT NULL, item_name TEXT, quantity INTEGER, price_iqd REAL, price_usd REAL, timestamp TEXT)")

        # جدول سحوبات الموظفين
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS employee_withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_name TEXT NOT NULL,
                amount_iqd REAL DEFAULT 0,
                amount_usd REAL DEFAULT 0,
                notes TEXT,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # جدول يوميات الموظفين
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS employee_daily (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_name TEXT NOT NULL UNIQUE,
                daily_wage_iqd REAL DEFAULT 0,
                paid_iqd REAL DEFAULT 0,
                withdrawn_iqd REAL DEFAULT 0,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # جداول الطاولات والكوفي والبلايستيشن (1 إلى 30)
        for i in range(1, 31):
            cursor.execute(f"""
                CREATE TABLE IF NOT EXISTS coffee_table_{i} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_name TEXT,
                    quantity INTEGER,
                    price_iqd REAL,
                    price_usd REAL,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(f"""
                CREATE TABLE IF NOT EXISTS ps_table_{i} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_name TEXT,
                    quantity INTEGER,
                    price_iqd REAL,
                    price_usd REAL,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

        # جدول ربط طاولات البلايستيشن بطاولات الكوفي
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS linked_tables (
                ps_table_id INTEGER PRIMARY KEY,
                coffee_table_id INTEGER NOT NULL,
                linked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.commit()
    finally:
        conn.close()


def detect_printer():
    system_name = platform.system().lower()
    detected = []
    try:
        if "windows" in system_name:
            out = subprocess.check_output(
                ["powershell", "-Command", "Get-Printer | Select-Object -ExpandProperty Name"],
                text=True,
                stderr=subprocess.DEVNULL
            )
            detected = [line.strip() for line in out.splitlines() if line.strip()]
        elif "linux" in system_name:
            out = subprocess.check_output(["lpstat", "-e"], text=True, stderr=subprocess.DEVNULL)
            detected = [line.strip() for line in out.splitlines() if line.strip()]
    except Exception:
        detected = []

    if detected:
        return detected[0], detected
    return "Default Thermal Printer (Auto)", ["Default Thermal Printer (Auto)"]


def is_valid_ip(ip_str):
    try:
        socket.inet_aton(ip_str.strip())
        return True
    except OSError:
        return False


# --- دمج سيرفر Flask ---
flask_app = Flask(__name__)


@flask_app.route("/health", methods=["GET"])
def flask_health():
    conn = sqlite3.connect(DB_NAME)
    try:
        cur = conn.cursor()
        cur.execute("SELECT device_mode, pc_ip, printer_name FROM device_config WHERE id = 1")
        row = cur.fetchone()
    finally:
        conn.close()
    mode, pc_ip, printer_name = row if row else ("tablet", "127.0.0.1", "Auto")
    return jsonify({
        "status": "ok",
        "bot_running": bot is not None,
        "device_mode": mode,
        "pc_ip": pc_ip,
        "printer_name": printer_name,
    })


def flask_listener():
    host = os.environ.get("FLASK_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT") or os.environ.get("FLASK_PORT", "5000"))
    while True:
        try:
            flask_app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)
            break
        except Exception as exc:
            print(f"[Flask] خطأ أثناء التشغيل: {exc}", flush=True)
            time.sleep(5)


bot = telebot.TeleBot(BOT_TOKEN) if BOT_TOKEN else None


def register_bot_handler(commands):
    def decorate(handler):
        if bot is not None:
            bot.message_handler(commands=commands)(handler)
        return handler
    return decorate


@register_bot_handler(["start", "help"])
def handle_start(message):
    bot.reply_to(
        message,
        "أهلاً بك في بوت كوفي كلشي وكلاشي.\n"
        "الأوامر المتاحة:\n"
        "/status - حالة النظام والربط"
    )


@register_bot_handler(["status"])
def handle_status(message):
    conn = sqlite3.connect(DB_NAME)
    try:
        cur = conn.cursor()
        cur.execute("SELECT device_mode, pc_ip, printer_name FROM device_config WHERE id = 1")
        row = cur.fetchone()
    finally:
        conn.close()
    mode, pc_ip, printer_name = row if row else ("tablet", "127.0.0.1", "Auto")
    bot.reply_to(
        message,
        f"النظام يعمل بنجاح ✅\nالوضع: {mode}\nIP الحاسبة: {pc_ip}\nالطابعة: {printer_name}"
    )


def bot_listener():
    if bot is None:
        print("[Telegram] BOT_TOKEN غير مضبوط؛ تم تخطي تشغيل البوت.", flush=True)
        return
    while True:
        try:
            bot.polling(none_stop=True, interval=0, timeout=20)
        except Exception as exc:
            print(f"[Telegram] إعادة محاولة الاتصال بالبوت: {exc}", flush=True)
            time.sleep(5)


def should_launch_gui():
    if "--headless" in sys.argv or os.environ.get("HEADLESS", "").strip() == "1":
        return False
    wants_gui = "--gui" in sys.argv or os.environ.get("ENABLE_GUI", "").strip() == "1"
    if not wants_gui:
        return False
    if platform.system().lower() == "linux" and not os.environ.get("DISPLAY"):
        return False
    return True


def run_gui():
    import customtkinter as ctk
    from tkinter import messagebox, filedialog
    from PIL import Image

    class LoginWindow(ctk.CTkToplevel):
        def __init__(self, parent, on_authenticated):
            super().__init__(parent)
            self.on_authenticated = on_authenticated
            self.title("تسجيل الدخول - كوفي كلشي وكلاشي")
            self.geometry("500x430")
            self.resizable(False, False)
            self.grab_set()
            self.protocol("WM_DELETE_WINDOW", parent.destroy)

            self.configure(fg_color="#181C20")
            ctk.CTkLabel(
                self,
                text="تسجيل الدخول للنظام",
                font=("Arial", 20, "bold"),
                text_color="#FFFFFF"
            ).pack(pady=(20, 10))

            self.mode_var = ctk.StringVar(value="آيباد")
            self.mode_switch = ctk.CTkSegmentedButton(
                self,
                values=["آيباد", "حاسبة"],
                variable=self.mode_var,
                command=self.switch_mode
            )
            self.mode_switch.pack(pady=8)

            self.tablet_frame = ctk.CTkFrame(self, fg_color="#222831", corner_radius=12)
            self.tablet_frame.pack(fill="x", padx=28, pady=12)

            ctk.CTkLabel(self.tablet_frame, text="دخول الآيباد (مستخدم وكلمة مرور)", font=("Arial", 13, "bold")).pack(pady=(12, 6))
            self.user_entry = ctk.CTkEntry(self.tablet_frame, placeholder_text="اسم المستخدم (مثال: admin)")
            self.user_entry.pack(pady=6, padx=20, fill="x")

            self.pass_entry = ctk.CTkEntry(self.tablet_frame, placeholder_text="كلمة المرور (مثال: admin1)", show="*")
            self.pass_entry.pack(pady=(6, 14), padx=20, fill="x")
            self.remember_var = ctk.BooleanVar(value=True)
            ctk.CTkCheckBox(
                self.tablet_frame, text="\u062a\u0630\u0643\u0631 \u062a\u0633\u062c\u064a\u0644 \u0627\u0644\u062f\u062e\u0648\u0644 \u0639\u0644\u0649 \u0647\u0630\u0627 \u0627\u0644\u062c\u0647\u0627\u0632",
                variable=self.remember_var
            ).pack(pady=(0, 10), padx=20, anchor="w")

            self.pc_frame = ctk.CTkFrame(self, fg_color="#222831", corner_radius=12)
            ctk.CTkLabel(self.pc_frame, text="دخول الحاسبة (إدخال عنوان IP الحاسبة)", font=("Arial", 13, "bold")).pack(pady=(14, 6))
            self.ip_entry = ctk.CTkEntry(self.pc_frame, placeholder_text="أدخل IP الحاسبة (مثال: 192.168.1.25)")
            self.ip_entry.insert(0, "192.168.1.25")
            self.ip_entry.pack(pady=(6, 16), padx=20, fill="x")

            ctk.CTkButton(
                self,
                text="دخول وتفعيل النظام",
                height=42,
                fg_color="#4EA8DE",
                hover_color="#3B8AC4",
                text_color="#111111",
                font=("Arial", 14, "bold"),
                command=self.submit_login
            ).pack(pady=14, padx=28, fill="x")

            self.switch_mode("آيباد")

        def switch_mode(self, mode):
            if mode == "آيباد":
                self.pc_frame.pack_forget()
                self.tablet_frame.pack(fill="x", padx=28, pady=12)
            else:
                self.tablet_frame.pack_forget()
                self.pc_frame.pack(fill="x", padx=28, pady=12)

        def submit_login(self):
            mode = self.mode_var.get()
            printer_name, _ = detect_printer()
            tablet_mode = mode == "\u0622\u064a\u0628\u0627\u062f"
            if tablet_mode:
                username = self.user_entry.get().strip()
                password = self.pass_entry.get().strip()
                with sqlite3.connect(DB_NAME) as conn:
                    user = conn.execute(
                        "SELECT id, role FROM users WHERE username=? AND password=?",
                        (username, password)
                    ).fetchone()
                    if not user:
                        messagebox.showerror("\u062e\u0637\u0623 \u062f\u062e\u0648\u0644", "\u0627\u0633\u0645 \u0627\u0644\u0645\u0633\u062a\u062e\u062f\u0645 \u0623\u0648 \u0643\u0644\u0645\u0629 \u0627\u0644\u0645\u0631\u0648\u0631 \u063a\u064a\u0631 \u0635\u062d\u064a\u062d\u0629.")
                        return
                    conn.execute(
                        "UPDATE device_config SET device_mode='tablet', printer_name=? WHERE id=1",
                        (printer_name,)
                    )
                info = {
                    "mode": "\u0622\u064a\u0628\u0627\u062f", "user": username,
                    "user_id": user[0], "role": user[1], "remember": self.remember_var.get(),
                    "pc_ip": "-", "printer": printer_name
                }
            else:
                pc_ip = self.ip_entry.get().strip()
                if not is_valid_ip(pc_ip):
                    messagebox.showerror("\u062e\u0637\u0623 IP", "\u0623\u062f\u062e\u0644 \u0639\u0646\u0648\u0627\u0646 IP \u0635\u062d\u064a\u062d\u0627\u064b.")
                    return
                with sqlite3.connect(DB_NAME) as conn:
                    conn.execute(
                        "UPDATE device_config SET device_mode='pc', pc_ip=?, printer_name=? WHERE id=1",
                        (pc_ip, printer_name)
                    )
                info = {"mode": "PC", "user": "PC-Host", "role": None,
                        "remember": False, "pc_ip": pc_ip, "printer": printer_name}
            self.grab_release()
            self.destroy()
            self.on_authenticated(info)

    class PosApp(ctk.CTk):
        def __init__(self):
            super().__init__()
            self.title("كوفي كلشي وكلاشي - نظام الكاشير والكابتن")
            self.geometry("1200x750")

            ctk.set_appearance_mode("Dark")
            ctk.set_default_color_theme("blue")

            self.bg_main = "#181C20"
            self.bg_card = "#222831"
            self.accent_soft = "#4EA8DE"
            self.text_soft = "#EAEAEA"
            self.configure(fg_color=self.bg_main)

            self.session_info = {"mode": "غير محدد", "user": "-", "pc_ip": "-", "printer": "جاري الفحص..."}
            self.sidebar_visible = True
            self.build_layout()
            self.withdraw()
            self.after(150, self.open_login_modal)

        def open_login_modal(self, restore=True):
            if restore:
                with sqlite3.connect(DB_NAME) as conn:
                    row = conn.execute(
                        "SELECT u.id, u.username, u.role FROM remembered_login r "
                        "JOIN users u ON u.id=r.user_id WHERE r.id=1"
                    ).fetchone()
                if row:
                    printer_name, _ = detect_printer()
                    self.on_login_success({"mode": "\u0622\u064a\u0628\u0627\u062f", "user": row[1],
                                           "user_id": row[0], "role": row[2], "remember": True,
                                           "pc_ip": "-", "printer": printer_name})
                    return
            LoginWindow(self, self.on_login_success)

        def on_login_success(self, info):
            self.session_info = info
            with sqlite3.connect(DB_NAME) as conn:
                if info.get("remember") and info.get("user_id"):
                    conn.execute("INSERT OR REPLACE INTO remembered_login(id,user_id) VALUES(1,?)", (info["user_id"],))
                else:
                    conn.execute("DELETE FROM remembered_login WHERE id=1")
            if info.get("role") == "manager":
                if not hasattr(self, "admin_products_button") or not self.admin_products_button.winfo_exists():
                    self.admin_products_button = ctk.CTkButton(self.sidebar, text="\u0625\u062f\u0627\u0631\u0629 \u0627\u0644\u0645\u0646\u062a\u062c\u0627\u062a", height=40, command=self.show_products_management)
                    self.admin_products_button.pack(pady=8, padx=16, fill="x")
            elif hasattr(self, "admin_products_button") and self.admin_products_button.winfo_exists():
                self.admin_products_button.destroy()
            self.deiconify()
            self.show_tables()

        def build_layout(self):
            self.top_bar = ctk.CTkFrame(self, height=52, fg_color=self.bg_card, corner_radius=0)
            self.top_bar.pack(side="top", fill="x")

            self.btn_toggle_menu = ctk.CTkButton(
                self,
                text="☰",
                width=44,
                height=44,
                corner_radius=22,
                fg_color=self.accent_soft,
                hover_color="#3B8AC4",
                text_color="#111111",
                font=("Arial", 18, "bold"),
                command=self.toggle_sidebar
            )
            self.btn_toggle_menu.place(x=10, y=4)

            self.lbl_brand = ctk.CTkLabel(
                self,
                text="كوفي كلشي وكلاشي",
                font=("Arial", 20, "bold"),
                text_color="#FFFFFF"
            )
            self.lbl_brand.place(x=68, y=10)

            self.sidebar = ctk.CTkFrame(self, width=220, fg_color=self.bg_card, corner_radius=0)
            self.sidebar.pack(side="left", fill="y")

            ctk.CTkLabel(
                self.sidebar,
                text="القائمة الرئيسية",
                font=("Arial", 15, "bold"),
                text_color=self.accent_soft
            ).pack(pady=(24, 12))

            nav_items = [
                ("الطاولات و PS (1-30)", self.show_tables),
                ("الطلبات والأوامر", self.show_orders),
                ("يوميات وسحوبات الموظفين", self.show_employees),
                ("الإعدادات والتصفير", self.show_settings),
            ]
            for label, cmd in nav_items:
                ctk.CTkButton(
                    self.sidebar,
                    text=label,
                    height=40,
                    corner_radius=10,
                    fg_color="#2D3540",
                    hover_color="#394352",
                    text_color=self.text_soft,
                    command=cmd
                ).pack(pady=8, padx=16, fill="x")

            self.main_frame = ctk.CTkFrame(self, fg_color=self.bg_main, corner_radius=12)
            self.main_frame.pack(side="right", fill="both", expand=True, padx=12, pady=12)

        def toggle_sidebar(self):
            if self.sidebar_visible:
                self.sidebar.pack_forget()
                self.sidebar_visible = False
            else:
                self.sidebar.pack(side="left", fill="y", before=self.main_frame)
                self.sidebar_visible = True

        def clear_main(self):
            for widget in self.main_frame.winfo_children():
                widget.destroy()

        def show_tables(self):
            self.clear_main()

            header = ctk.CTkFrame(self.main_frame, fg_color=self.bg_card, corner_radius=10)
            header.pack(fill="x", padx=10, pady=(10, 8))

            ctk.CTkLabel(
                header,
                text=f"طاولات الكوفي والبلايستيشن (1 - 30) | الوضع: {self.session_info['mode']} | IP: {self.session_info['pc_ip']}",
                font=("Arial", 14, "bold"),
                text_color="#FFFFFF"
            ).pack(side="left", padx=14, pady=10)

            link_bar = ctk.CTkFrame(self.main_frame, fg_color=self.bg_card, corner_radius=10)
            link_bar.pack(fill="x", padx=10, pady=6)

            ctk.CTkLabel(link_bar, text="طاولة PS:", text_color=self.text_soft).pack(side="left", padx=(12, 4), pady=10)
            self.ps_select = ctk.CTkComboBox(link_bar, values=[f"PS {i}" for i in range(1, 31)], width=110)
            self.ps_select.set("PS 5")
            self.ps_select.pack(side="left", padx=4)

            ctk.CTkLabel(link_bar, text="ربط مع طاولة كوفي:", text_color=self.text_soft).pack(side="left", padx=(12, 4))
            self.coffee_select = ctk.CTkComboBox(link_bar, values=[f"طاولة {i}" for i in range(1, 31)], width=120)
            self.coffee_select.set("طاولة 1")
            self.coffee_select.pack(side="left", padx=4)

            ctk.CTkButton(
                link_bar,
                text="ربط ودمج الحساب",
                fg_color="#2A9D8F",
                hover_color="#21867A",
                command=self.link_ps_to_coffee
            ).pack(side="left", padx=10)

            grid_container = ctk.CTkScrollableFrame(self.main_frame, fg_color="transparent")
            grid_container.pack(fill="both", expand=True, padx=10, pady=8)

            ctk.CTkLabel(
                grid_container,
                text="طاولات الكوفي (1 - 30)",
                font=("Arial", 14, "bold"),
                text_color=self.accent_soft
            ).pack(anchor="w", pady=(4, 6))

            coffee_grid = ctk.CTkFrame(grid_container, fg_color="transparent")
            coffee_grid.pack(fill="x", pady=(0, 14))

            for i in range(1, 31):
                r, c = divmod(i - 1, 6)
                ctk.CTkButton(
                    coffee_grid,
                    text=f"طاولة {i}",
                    width=110,
                    height=38,
                    fg_color=self.bg_card,
                    hover_color="#323B48",
                    command=lambda idx=i: self.open_table_popup("coffee", idx)
                ).grid(row=r, column=c, padx=5, pady=5)

            ctk.CTkLabel(
                grid_container,
                text="طاولات البلايستيشن PS (1 - 30)",
                font=("Arial", 14, "bold"),
                text_color="#E9C46A"
            ).pack(anchor="w", pady=(6, 6))

            ps_grid = ctk.CTkFrame(grid_container, fg_color="transparent")
            ps_grid.pack(fill="x")

            for i in range(1, 31):
                r, c = divmod(i - 1, 6)
                ctk.CTkButton(
                    ps_grid,
                    text=f"PS {i}",
                    width=110,
                    height=38,
                    fg_color="#262D37",
                    hover_color="#364150",
                    command=lambda idx=i: self.open_table_popup("ps", idx)
                ).grid(row=r, column=c, padx=5, pady=5)

        def link_ps_to_coffee(self):
            ps_num = int(self.ps_select.get().replace("PS ", ""))
            coffee_num = int(self.coffee_select.get().replace("طاولة ", ""))

            conn = sqlite3.connect(DB_NAME)
            try:
                cur = conn.cursor()
                cur.execute(
                    "INSERT OR REPLACE INTO linked_tables (ps_table_id, coffee_table_id) VALUES (?, ?)",
                    (ps_num, coffee_num)
                )
                cur.execute(f"SELECT item_name, quantity, price_iqd, price_usd FROM ps_table_{ps_num}")
                ps_items = cur.fetchall()
                for item_name, qty, p_iqd, p_usd in ps_items:
                    cur.execute(
                        f"INSERT INTO coffee_table_{coffee_num} (item_name, quantity, price_iqd, price_usd) VALUES (?, ?, ?, ?)",
                        (f"[PS {ps_num}] {item_name}", qty, p_iqd, p_usd)
                    )
                cur.execute(f"DELETE FROM ps_table_{ps_num}")
                conn.commit()
                messagebox.showinfo("تم الربط", f"تم ربط PS {ps_num} بالطاولة {coffee_num} ودمج الحساب بنجاح.")
            finally:
                conn.close()

        def open_table_popup(self, table_type, table_num):
            popup = ctk.CTkToplevel(self)
            popup.title(f"{'\u0637\u0627\u0648\u0644\u0629 \u0643\u0648\u0641\u064a' if table_type == 'coffee' else 'PS'} {table_num}")
            popup.geometry("980x720")
            popup.transient(self)
            popup.product_images = []
            table_name = f"{'coffee_table' if table_type == 'coffee' else 'ps_table'}_{int(table_num)}"
            cart = {}
            ctk.CTkLabel(popup, text=f"{table_name} | \u0627\u0644\u0637\u0644\u0628 \u0644\u0644\u0643\u0627\u0634\u064a\u0631", font=("Arial", 18, "bold")).pack(pady=8)
            category_bar = ctk.CTkFrame(popup, fg_color="transparent")
            category_bar.pack(fill="x", padx=10)
            listing = ctk.CTkScrollableFrame(popup, fg_color="transparent")
            listing.pack(fill="both", expand=True, padx=10, pady=6)
            cart_label = ctk.CTkLabel(popup, text="\u0627\u0644\u0633\u0644\u0629 \u0641\u0627\u0631\u063a\u0629", anchor="w")
            cart_label.pack(fill="x", padx=14, pady=4)

            def add_item(name, price):
                row = cart.setdefault(name, {"quantity": 0, "price_iqd": float(price)})
                row["quantity"] += 1
                count = sum(x["quantity"] for x in cart.values())
                total = sum(x["quantity"] * x["price_iqd"] for x in cart.values())
                cart_label.configure(text=f"\u0627\u0644\u0633\u0644\u0629: {count} | {total:,.0f} \u062f.\u0639")

            def send_order():
                if not cart:
                    messagebox.showwarning("\u0627\u0644\u0637\u0644\u0628", "\u0623\u0636\u0641 \u0635\u0646\u0641\u0627\u064b \u0642\u0628\u0644 \u0627\u0644\u0625\u0631\u0633\u0627\u0644.")
                    return
                rows = [{"name": n, **v} for n, v in cart.items()]
                total = sum(x["quantity"] * x["price_iqd"] for x in rows)
                payload = json.dumps({"table": table_name, "items": rows}, ensure_ascii=False)
                try:
                    with sqlite3.connect(DB_NAME, timeout=10) as conn:
                        conn.execute(
                            "INSERT INTO orders(order_date,total_iqd,total_usd,items,status,total) "
                            "VALUES(CURRENT_TIMESTAMP,?,0,?,'Pending',?)",
                            (total, payload, total)
                        )
                        conn.executemany(
                            f"INSERT INTO {table_name}(item_name,quantity,price_iqd,price_usd) VALUES(?,?,?,0)",
                            [(x["name"], x["quantity"], x["price_iqd"]) for x in rows]
                        )
                except sqlite3.Error as exc:
                    messagebox.showerror("\u062e\u0637\u0623", str(exc))
                    return
                messagebox.showinfo("\u062a\u0645 \u0627\u0644\u0625\u0631\u0633\u0627\u0644", "\u0627\u0646\u0631\u0633\u0644 \u0627\u0644\u0637\u0644\u0628 \u0644\u0644\u0643\u0627\u0634\u064a\u0631.")
                popup.destroy()

            def show_category(category):
                for child in listing.winfo_children():
                    child.destroy()
                if category == "games":
                    image_path = os.path.join(APP_DIR, "product_images", "playstation-console.png")
                    if os.path.isfile(image_path):
                        try:
                            with Image.open(image_path) as im:
                                image = im.copy()
                            photo = ctk.CTkImage(light_image=image, dark_image=image, size=(380, 240))
                            popup.product_images.append(photo)
                            ctk.CTkLabel(listing, text="", image=photo).pack(pady=8)
                        except (OSError, ValueError):
                            pass
                    ctk.CTkLabel(listing, text="\u0627\u0644\u0628\u0644\u0627\u064a\u0633\u062a\u064a\u0634\u0646 \u0648\u0627\u0644\u0623\u0644\u0639\u0627\u0628", font=("Arial", 17, "bold")).pack(pady=4)
                    for minutes, price in ((20, 2000), (40, 4000)):
                        ctk.CTkButton(
                            listing, text=f"PlayStation {minutes} minutes | {price:,} IQD", height=50,
                            command=lambda m=minutes, p=price: add_item(f"PlayStation {m} minutes", p)
                        ).pack(fill="x", padx=28, pady=6)
                    return
                with sqlite3.connect(DB_NAME) as conn:
                    products = conn.execute("SELECT name,price_iqd,image_path FROM products WHERE category=? ORDER BY name", (category,)).fetchall()
                if not products:
                    ctk.CTkLabel(listing, text="\u0644\u0627 \u062a\u0648\u062c\u062f \u0623\u0635\u0646\u0627\u0641 \u0641\u064a \u0647\u0630\u0627 \u0627\u0644\u0642\u0633\u0645").pack(pady=20)
                    return
                for i, (name, price, path) in enumerate(products):
                    card = ctk.CTkFrame(listing, fg_color=self.bg_card, corner_radius=10)
                    card.grid(row=i // 3, column=i % 3, sticky="nsew", padx=7, pady=7)
                    if path and os.path.isfile(path):
                        try:
                            with Image.open(path) as im:
                                image = im.copy()
                            photo = ctk.CTkImage(light_image=image, dark_image=image, size=(190, 130))
                            popup.product_images.append(photo)
                            ctk.CTkLabel(card, text="", image=photo).pack(padx=8, pady=8)
                        except (OSError, ValueError):
                            pass
                    ctk.CTkLabel(card, text=name, font=("Arial", 15, "bold"), wraplength=220).pack(padx=8, pady=4)
                    ctk.CTkLabel(card, text=f"{price:,.0f} \u062f.\u0639").pack(pady=3)
                    ctk.CTkButton(card, text="\u0625\u0636\u0627\u0641\u0629 \u0644\u0644\u0637\u0644\u0628", command=lambda n=name, p=price: add_item(n, p)).pack(fill="x", padx=8, pady=(3, 8))
                    listing.grid_columnconfigure(i % 3, weight=1)

            for category, label in (
                ("hookah", "\u0627\u0644\u0646\u0627\u0631\u062c\u064a\u0644\u0629"),
                ("hot_drinks", "\u0627\u0644\u0645\u0634\u0631\u0648\u0628\u0627\u062a \u0627\u0644\u0633\u0627\u062e\u0646\u0629"),
                ("cold_drinks", "\u0627\u0644\u0645\u0634\u0631\u0648\u0628\u0627\u062a \u0627\u0644\u0628\u0627\u0631\u062f\u0629"),
                ("games", "\u0627\u0644\u0628\u0644\u0627\u064a\u0633\u062a\u064a\u0634\u0646 / \u0627\u0644\u0623\u0644\u0639\u0627\u0628"),
            ):
                ctk.CTkButton(category_bar, text=label, command=lambda c=category: show_category(c)).pack(side="left", expand=True, fill="x", padx=4, pady=4)
            ctk.CTkButton(popup, text="\u0625\u0631\u0633\u0627\u0644 \u0627\u0644\u0637\u0644\u0628 \u0644\u0644\u0643\u0627\u0634\u064a\u0631", height=45, fg_color="#2A9D8F", command=send_order).pack(fill="x", padx=12, pady=8)
            show_category("hookah")

        def show_products_management(self):
            if self.session_info.get("role") != "manager":
                messagebox.showerror("\u0645\u0645\u0646\u0648\u0639", "\u0647\u0630\u0627 \u0627\u0644\u0642\u0633\u0645 \u0644\u0644\u0645\u062f\u064a\u0631 \u0641\u0642\u0637.")
                return
            self.clear_main()
            ctk.CTkLabel(self.main_frame, text="\u0625\u062f\u0627\u0631\u0629 \u0627\u0644\u0645\u0646\u062a\u062c\u0627\u062a \u0648\u0627\u0644\u0623\u0633\u0639\u0627\u0631", font=("Arial", 18, "bold")).pack(pady=10)
            categories = {"\u0627\u0644\u0646\u0627\u0631\u062c\u064a\u0644\u0629": "hookah", "\u0627\u0644\u0645\u0634\u0631\u0648\u0628\u0627\u062a \u0627\u0644\u0633\u0627\u062e\u0646\u0629": "hot_drinks", "\u0627\u0644\u0645\u0634\u0631\u0648\u0628\u0627\u062a \u0627\u0644\u0628\u0627\u0631\u062f\u0629": "cold_drinks"}
            form = ctk.CTkFrame(self.main_frame, fg_color=self.bg_card)
            form.pack(fill="x", padx=10, pady=6)
            name = ctk.CTkEntry(form, placeholder_text="\u0627\u0633\u0645 \u0627\u0644\u0635\u0646\u0641")
            name.pack(side="left", padx=5, pady=8, fill="x", expand=True)
            cat = ctk.CTkComboBox(form, values=list(categories))
            cat.set(list(categories)[0])
            cat.pack(side="left", padx=5)
            price = ctk.CTkEntry(form, placeholder_text="\u0627\u0644\u0633\u0639\u0631 \u062f.\u0639", width=110)
            price.pack(side="left", padx=5)
            selected = {"path": None}

            def choose_image():
                path = filedialog.askopenfilename(filetypes=[("Images", "*.png *.jpg *.jpeg *.webp")])
                if path:
                    selected["path"] = path
                    image_btn.configure(text=os.path.basename(path))

            image_btn = ctk.CTkButton(form, text="\u0627\u062e\u062a\u064a\u0627\u0631 \u0635\u0648\u0631\u0629", command=choose_image, width=120)
            image_btn.pack(side="left", padx=5)
            listing = ctk.CTkScrollableFrame(self.main_frame, fg_color="transparent")
            listing.pack(fill="both", expand=True, padx=10, pady=8)

            def save_new():
                title = name.get().strip()
                try:
                    amount = float(price.get().strip())
                    assert title and amount > 0
                except (ValueError, AssertionError):
                    messagebox.showerror("\u062e\u0637\u0623", "\u0623\u062f\u062e\u0644 \u0627\u0633\u0645\u0627\u064b \u0648\u0633\u0639\u0631\u0627\u064b \u0635\u062d\u064a\u062d\u064a\u0646.")
                    return
                path = None
                if selected["path"]:
                    folder = os.path.join(APP_DIR, "product_images")
                    os.makedirs(folder, exist_ok=True)
                    ext = os.path.splitext(selected["path"])[1].lower() or ".png"
                    path = os.path.join(folder, f"product-{int(time.time() * 1000)}{ext}")
                    shutil.copy2(selected["path"], path)
                with sqlite3.connect(DB_NAME) as conn:
                    conn.execute("INSERT INTO products(name,category,price_iqd,price_usd,image_path) VALUES(?,?,?,0,?)", (title, categories[cat.get()], amount, path))
                name.delete(0, "end")
                price.delete(0, "end")
                selected["path"] = None
                image_btn.configure(text="\u0627\u062e\u062a\u064a\u0627\u0631 \u0635\u0648\u0631\u0629")
                refresh()

            ctk.CTkButton(form, text="\u0625\u0636\u0627\u0641\u0629", command=save_new).pack(side="left", padx=5)

            def refresh():
                for w in listing.winfo_children():
                    w.destroy()
                with sqlite3.connect(DB_NAME) as conn:
                    rows = conn.execute("SELECT id,name,category,price_iqd,image_path FROM products ORDER BY category,name").fetchall()
                labels = {v: k for k, v in categories.items()}
                for pid, title, category, amount, path in rows:
                    row = ctk.CTkFrame(listing, fg_color=self.bg_card)
                    row.pack(fill="x", pady=3)
                    label = f"{title} | {labels.get(category, category)}"
                    ctk.CTkLabel(row, text=label, anchor="w", width=310).pack(side="left", padx=6)
                    entry = ctk.CTkEntry(row, width=100)
                    entry.insert(0, str(int(amount or 0)))
                    entry.pack(side="left", padx=4)

                    def save_price(product_id=pid, e=entry):
                        try:
                            value = float(e.get())
                            assert value > 0
                        except (ValueError, AssertionError):
                            messagebox.showerror("\u062e\u0637\u0623", "\u0627\u0644\u0633\u0639\u0631 \u063a\u064a\u0631 \u0635\u062d\u064a\u062d.")
                            return
                        with sqlite3.connect(DB_NAME) as conn:
                            conn.execute("UPDATE products SET price_iqd=? WHERE id=?", (value, product_id))
                        refresh()

                    def change_image(product_id=pid):
                        source = filedialog.askopenfilename(filetypes=[("Images", "*.png *.jpg *.jpeg *.webp")])
                        if not source:
                            return
                        folder = os.path.join(APP_DIR, "product_images")
                        os.makedirs(folder, exist_ok=True)
                        ext = os.path.splitext(source)[1].lower() or ".png"
                        dest = os.path.join(folder, f"product-{int(time.time() * 1000)}{ext}")
                        shutil.copy2(source, dest)
                        with sqlite3.connect(DB_NAME) as conn:
                            conn.execute("UPDATE products SET image_path=? WHERE id=?", (dest, product_id))
                        refresh()

                    def delete_product(product_id=pid):
                        if messagebox.askyesno("\u062d\u0630\u0641", "\u062a\u062d\u0630\u0641 \u0647\u0630\u0627 \u0627\u0644\u0635\u0646\u0641\u061f"):
                            with sqlite3.connect(DB_NAME) as conn:
                                conn.execute("DELETE FROM products WHERE id=?", (product_id,))
                            refresh()

                    ctk.CTkButton(row, text="\u062d\u0641\u0638", width=65, command=save_price).pack(side="left", padx=3)
                    ctk.CTkButton(row, text="\u0635\u0648\u0631\u0629", width=65, command=change_image).pack(side="left", padx=3)
                    ctk.CTkButton(row, text="\u062d\u0630\u0641", width=65, fg_color="#A33A3A", command=delete_product).pack(side="left", padx=3)

            refresh()

        def show_orders(self):
            self.clear_main()
            ctk.CTkLabel(self.main_frame, text="\u0642\u0627\u0626\u0645\u0629 \u0627\u0644\u0643\u0627\u0634\u064a\u0631", font=("Arial", 18, "bold")).pack(pady=10)
            listing = ctk.CTkScrollableFrame(self.main_frame, fg_color="transparent")
            listing.pack(fill="both", expand=True, padx=12, pady=8)

            def refresh():
                if not listing.winfo_exists():
                    return
                for child in listing.winfo_children():
                    child.destroy()
                with sqlite3.connect(DB_NAME) as conn:
                    rows = conn.execute("SELECT id,order_date,total_iqd,items,status FROM orders ORDER BY id DESC").fetchall()
                if not rows:
                    ctk.CTkLabel(listing, text="\u0645\u0627\u0643\u0648 \u0637\u0644\u0628\u0627\u062a \u0648\u0627\u0631\u062f\u0629 \u062d\u0627\u0644\u064a\u0627\u064b").pack(pady=25)
                    return
                for oid, when, total, raw, status in rows:
                    try:
                        data = json.loads(raw or "{}")
                    except (TypeError, json.JSONDecodeError):
                        data = {"table": "", "items": []}
                    card = ctk.CTkFrame(listing, fg_color=self.bg_card, corner_radius=9)
                    card.pack(fill="x", pady=5)
                    ctk.CTkLabel(card, text=f"Order #{oid} | {data.get('table', '')} | {when}", font=("Arial", 14, "bold")).pack(anchor="w", padx=10, pady=(8, 3))
                    detail = "  |  ".join(f"{x.get('name', '')} x{x.get('quantity', 1)}" for x in data.get('items', []) if isinstance(x, dict))
                    ctk.CTkLabel(card, text=detail, wraplength=900, anchor="w").pack(fill="x", padx=10, pady=3)
                    row = ctk.CTkFrame(card, fg_color="transparent")
                    row.pack(fill="x", padx=8, pady=6)
                    ctk.CTkLabel(row, text=f"{(total or 0):,.0f} \u062f.\u0639 | {status}", text_color=self.accent_soft).pack(side="left", padx=6)
                    for new_status, label in (("Preparing", "\u0642\u064a\u062f \u0627\u0644\u062a\u062d\u0636\u064a\u0631"), ("Ready", "\u062c\u0627\u0647\u0632"), ("Delivered", "\u062a\u0645 \u0627\u0644\u062a\u0633\u0644\u064a\u0645")):
                        ctk.CTkButton(row, text=label, width=100, height=30, command=lambda i=oid, v=new_status: update(i, v)).pack(side="right", padx=3)

            def update(oid, status):
                with sqlite3.connect(DB_NAME) as conn:
                    conn.execute("UPDATE orders SET status=? WHERE id=?", (status, oid))
                refresh()

            ctk.CTkButton(self.main_frame, text="\u062a\u062d\u062f\u064a\u062b", command=refresh).pack(anchor="e", padx=12)
            refresh()

            def auto_refresh():
                if listing.winfo_exists():
                    refresh()
                    self.after(5000, auto_refresh)

            self.after(5000, auto_refresh)

        def print_sample_order(self):
            printer_name, _ = detect_printer()
            receipt_text = (
                "كوفي كلشي وكلاشي\n"
                "--------------------\n"
                "الطلب: نارجيلة (1) ، شاي (2) ، ماي (1)\n"
                "السعر: 15,000 د.ع\n"
            )
            with open("latest_receipt.txt", "w", encoding="utf-8") as f:
                f.write(receipt_text)
            messagebox.showinfo("طباعة تلقائية", f"تم تجهيز الوصل وإرساله إلى الطابعة المكتشفة: {printer_name}")

        def show_employees(self):
            self.clear_main()
            ctk.CTkLabel(
                self.main_frame,
                text="يوميات وسحوبات الموظفين",
                font=("Arial", 17, "bold"),
                text_color="#FFFFFF"
            ).pack(pady=(12, 8))

            form = ctk.CTkFrame(self.main_frame, fg_color=self.bg_card, corner_radius=10)
            form.pack(fill="x", padx=12, pady=6)

            emp_name = ctk.CTkEntry(form, placeholder_text="اسم الموظف (أحمد / علي)", width=210)
            emp_name.pack(side="left", padx=8, pady=10)

            wage_entry = ctk.CTkEntry(form, placeholder_text="اليومية الكاملة (د.ع)", width=160)
            wage_entry.pack(side="left", padx=8, pady=10)

            withdraw_entry = ctk.CTkEntry(form, placeholder_text="مبلغ السحب من الكاشير (د.ع)", width=190)
            withdraw_entry.pack(side="left", padx=8, pady=10)

            log_box = ctk.CTkTextbox(self.main_frame, height=280, fg_color=self.bg_card, text_color=self.text_soft)
            log_box.pack(fill="both", expand=True, padx=12, pady=10)

            def refresh_log():
                log_box.configure(state="normal")
                log_box.delete("1.0", "end")
                conn = sqlite3.connect(DB_NAME)
                try:
                    cur = conn.cursor()
                    cur.execute("SELECT employee_name, daily_wage_iqd, withdrawn_iqd FROM employee_daily")
                    rows = cur.fetchall()
                    for name, wage, withdrawn in rows:
                        net_due = (wage or 0) - (withdrawn or 0)
                        log_box.insert(
                            "end",
                            f"الموظف: {name} | اليومية: {wage:,.0f} | المسحوب: {withdrawn:,.0f} | الصافي المستحق بعد الخصم: {net_due:,.0f} د.ع\n"
                        )
                finally:
                    conn.close()
                log_box.configure(state="disabled")

            def record_withdrawal():
                name = emp_name.get().strip()
                if not name:
                    messagebox.showwarning("تنبيه", "اكتب اسم الموظف.")
                    return
                try:
                    wage = float(wage_entry.get().strip() or "0")
                    amt = float(withdraw_entry.get().strip() or "0")
                except ValueError:
                    messagebox.showerror("خطأ", "أدخل أرقاماً صحيحة.")
                    return

                conn = sqlite3.connect(DB_NAME)
                try:
                    cur = conn.cursor()
                    cur.execute(
                        "INSERT INTO employee_withdrawals (employee_name, amount_iqd, amount_usd) VALUES (?, ?, 0)",
                        (name, amt)
                    )
                    cur.execute("SELECT daily_wage_iqd, withdrawn_iqd FROM employee_daily WHERE employee_name = ?", (name,))
                    existing = cur.fetchone()
                    if existing:
                        new_wage = wage if wage > 0 else existing[0]
                        new_withdrawn = (existing[1] or 0) + amt
                        cur.execute(
                            "UPDATE employee_daily SET daily_wage_iqd = ?, withdrawn_iqd = ? WHERE employee_name = ?",
                            (new_wage, new_withdrawn, name)
                        )
                    else:
                        cur.execute(
                            "INSERT INTO employee_daily (employee_name, daily_wage_iqd, withdrawn_iqd) VALUES (?, ?, ?)",
                            (name, wage, amt)
                        )
                    conn.commit()
                finally:
                    conn.close()
                withdraw_entry.delete(0, "end")
                refresh_log()

            ctk.CTkButton(
                form,
                text="تسجيل السحب والخصم",
                fg_color="#E9C46A",
                hover_color="#D4B056",
                text_color="#111111",
                command=record_withdrawal
            ).pack(side="left", padx=8, pady=10)

            refresh_log()

        def show_settings(self):
            self.clear_main()
            printer_name, _ = detect_printer()
            ctk.CTkLabel(self.main_frame, text="\u0627\u0644\u0625\u0639\u062f\u0627\u062f\u0627\u062a", font=("Arial", 18, "bold")).pack(pady=12)
            ctk.CTkLabel(self.main_frame, text=f"{self.session_info.get('mode')} | {self.session_info.get('pc_ip')} | {printer_name}").pack(pady=6)
            row = ctk.CTkFrame(self.main_frame, fg_color=self.bg_card)
            row.pack(fill="x", padx=18, pady=12)
            ctk.CTkButton(row, text="\u0646\u0633\u062e\u0629 \u0627\u062d\u062a\u064a\u0627\u0637\u064a\u0629", command=self.backup_orders).pack(side="left", padx=6, pady=12)
            ctk.CTkButton(row, text="\u0625\u063a\u0644\u0627\u0642 \u0627\u0644\u062f\u0648\u0627\u0645 \u0648\u062d\u0633\u0627\u0628 \u0627\u0644\u0648\u0627\u0631\u062f", fg_color="#E76F51", command=self.reset_orders).pack(side="left", padx=6, pady=12)
            ctk.CTkButton(row, text="\u0633\u062c\u0644 \u0627\u0644\u062f\u0648\u0627\u0645\u0627\u062a", command=self.show_shift_history).pack(side="left", padx=6, pady=12)
            ctk.CTkButton(row, text="\u062a\u0633\u062c\u064a\u0644 \u0627\u0644\u062e\u0631\u0648\u062c", fg_color="#6C757D", command=self.logout).pack(side="left", padx=6, pady=12)

        def show_shift_history(self):
            self.clear_main()
            ctk.CTkLabel(self.main_frame, text="\u0633\u062c\u0644 \u0625\u064a\u0631\u0627\u062f \u0627\u0644\u062f\u0648\u0627\u0645\u0627\u062a", font=("Arial", 18, "bold")).pack(pady=10)
            listing = ctk.CTkScrollableFrame(self.main_frame, fg_color="transparent")
            listing.pack(fill="both", expand=True, padx=12, pady=8)
            with sqlite3.connect(DB_NAME) as conn:
                rows = conn.execute("SELECT id,closed_at,order_count,total_iqd FROM cashier_shifts ORDER BY id DESC").fetchall()
            for sid, closed, count, total in rows:
                ctk.CTkLabel(listing, text=f"Shift #{sid} | {closed} | {count} \u0637\u0644\u0628 | {total:,.0f} \u062f.\u0639", anchor="w").pack(fill="x", padx=8, pady=5)
            if not rows:
                ctk.CTkLabel(listing, text="\u0644\u0627 \u062a\u0648\u062c\u062f \u062f\u0648\u0627\u0645\u0627\u062a \u0645\u062d\u0641\u0648\u0638\u0629.").pack(pady=20)
            ctk.CTkButton(self.main_frame, text="\u0631\u062c\u0648\u0639", command=self.show_settings).pack(pady=8)

        def logout(self):
            with sqlite3.connect(DB_NAME) as conn:
                conn.execute("DELETE FROM remembered_login WHERE id=1")
            if hasattr(self, "admin_products_button") and self.admin_products_button.winfo_exists():
                self.admin_products_button.destroy()
            self.withdraw()
            self.open_login_modal(restore=False)

        def backup_orders(self):
            conn = sqlite3.connect(DB_NAME)
            try:
                backup_conn = sqlite3.connect("orders_backup.db")
                try:
                    conn.backup(backup_conn)
                finally:
                    backup_conn.close()
            finally:
                conn.close()
            messagebox.showinfo("نسخة احتياطية", "تم حفظ نسخة احتياطية بنجاح في orders_backup.db.")

        def reset_orders(self):
            if not messagebox.askyesno("\u0625\u063a\u0644\u0627\u0642 \u0627\u0644\u062f\u0648\u0627\u0645", "\u0633\u064a\u062a\u0645 \u0623\u0631\u0634\u0641\u0629 \u0627\u0644\u0637\u0644\u0628\u0627\u062a \u0648\u0641\u0631\u0627\u063a \u0627\u0644\u0637\u0627\u0648\u0644\u0627\u062a. \u0645\u062a\u0623\u0643\u062f\u061f"):
                return
            with sqlite3.connect(DB_NAME, timeout=15) as conn:
                cur = conn.cursor()
                orders = cur.execute("SELECT id,order_date,total_iqd,items,status FROM orders ORDER BY id").fetchall()
                revenue = sum(float(row[2] or 0) for row in orders)
                table_data = []
                for prefix in ("coffee_table", "ps_table"):
                    for number in range(1, 31):
                        table = f"{prefix}_{number}"
                        for item in cur.execute(f"SELECT item_name,quantity,price_iqd,price_usd,timestamp FROM {table}").fetchall():
                            table_data.append((table, *item))
                if not orders and not table_data:
                    messagebox.showinfo("\u0625\u063a\u0644\u0627\u0642 \u0627\u0644\u062f\u0648\u0627\u0645", "\u0644\u0627 \u062a\u0648\u062c\u062f \u0637\u0644\u0628\u0627\u062a \u0623\u0648 \u0637\u0627\u0648\u0644\u0627\u062a \u0644\u0623\u0631\u0634\u0641\u062a\u0647\u0627.")
                    return
                cur.execute("INSERT INTO cashier_shifts(order_count,total_iqd) VALUES(?,?)", (len(orders), revenue))
                shift_id = cur.lastrowid
                cur.executemany("INSERT INTO cashier_order_archive(shift_id,original_order_id,order_date,total_iqd,items,status) VALUES(?,?,?,?,?,?)", [(shift_id, *o) for o in orders])
                cur.executemany("INSERT INTO cashier_table_archive(shift_id,table_name,item_name,quantity,price_iqd,price_usd,timestamp) VALUES(?,?,?,?,?,?,?)", [(shift_id, *x) for x in table_data])
                cur.execute("DELETE FROM orders")
                for prefix in ("coffee_table", "ps_table"):
                    for number in range(1, 31):
                        cur.execute(f"DELETE FROM {prefix}_{number}")
            messagebox.showinfo("\u062a\u0645 \u0625\u063a\u0644\u0627\u0642 \u0627\u0644\u062f\u0648\u0627\u0645", f"\u0639\u062f\u062f \u0627\u0644\u0637\u0644\u0628\u0627\u062a: {len(orders)}\n\u0627\u0644\u0648\u0627\u0631\u062f: {revenue:,.0f} \u062f.\u0639\n\u0627\u0644\u0637\u0627\u0648\u0644\u0627\u062a \u062a\u0641\u0631\u063a\u062a \u0648\u0627\u0644\u0623\u0631\u0634\u064a\u0641 \u0645\u062d\u0641\u0648\u0638.")

    app = PosApp()
    app.mainloop()


if __name__ == "__main__":
    init_db()

    # تشغيل سيرفر Flask تلقائياً في الخلفية
    flask_thread = threading.Thread(target=flask_listener, daemon=True)
    flask_thread.start()

    # تشغيل بوت التليجرام تلقائياً في الخلفية
    if bot is not None:
        bot_thread = threading.Thread(target=bot_listener, daemon=True)
        bot_thread.start()

    if should_launch_gui():
        run_gui()
    else:
        print("[System] يعمل في وضع الخلفية بدون واجهة رسومية (Headless Mode).", flush=True)
        stop_event = threading.Event()

        def _handle_stop(signum, frame):
            stop_event.set()

        signal.signal(signal.SIGINT, _handle_stop)
        signal.signal(signal.SIGTERM, _handle_stop)
        try:
            while not stop_event.is_set():
                time.sleep(1)
        except KeyboardInterrupt:
            pass
