import csv
import hashlib
import io
import json
import math
import multiprocessing
import os
import re
import sys
import unicodedata
import webbrowser


from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import pymupdf
from PIL import Image, ImageTk


APP_NAME = "AutoSigned by chiv"

BASE = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)

SETTINGS_DIR = (
    Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    / "AutoSigned by chiv"
)

# Terpisah dari pengaturan aplikasi lama.
RULES_FILE = SETTINGS_DIR / "scanner_rules.json"
SETTINGS_FILE = SETTINGS_DIR / "pengaturan_v2.json"

def normalize_name(text):
    text = unicodedata.normalize("NFKC", text).upper()
    text = text.replace("_", " ")
    text = re.sub(r"[^\w\s]", "", text)
    return " ".join(text.split())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_pdf(doc):
    if doc.needs_pass:
        raise ValueError("PDF dilindungi kata sandi.")

    if not (doc.permissions & pymupdf.PDF_PERM_MODIFY):
        raise ValueError("PDF tidak mengizinkan perubahan.")

    # Pemeriksaan konservatif, bukan validasi signature digital.
    if doc.get_sigflags() > 0:
        raise ValueError("PDF memiliki penanda signature; dilewati.")

    for page in doc:
        for widget in page.widgets() or ():
            if widget.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE:
                raise ValueError(
                    "PDF memiliki field tanda tangan digital; dilewati."
                )

    if APP_NAME in (doc.metadata.get("keywords") or ""):
        raise ValueError(
            "PDF ini sudah pernah diproses oleh AutoSigned by chiv."
        )


def lines_in_area(page, textpage, area):
    words = page.get_text("words", textpage=textpage)
    selected = []

    for word in words:
        rect = pymupdf.Rect(word[:4])
        cx = (rect.x0 + rect.x1) / 2
        cy = (rect.y0 + rect.y1) / 2

        if area.contains(pymupdf.Point(cx, cy)):
            selected.append(word)

    # Gabungkan kata yang berada pada baris yang sama.
    rows = []

    for word in sorted(selected, key=lambda w: (w[1], w[0])):
        center_y = (word[1] + word[3]) / 2
        tolerance = max(3, (word[3] - word[1]) * 0.4)

        for row in rows:
            if abs(center_y - row["y"]) <= tolerance:
                row["words"].append(word)
                break
        else:
            rows.append({"y": center_y, "words": [word]})

    result = []

    for row in rows:
        items = sorted(row["words"], key=lambda w: w[0])
        text = " ".join(str(w[4]) for w in items)

        rect = pymupdf.Rect(
            min(w[0] for w in items),
            min(w[1] for w in items),
            max(w[2] for w in items),
            max(w[3] for w in items),
        )

        result.append((text, rect))

    return result
def inspect_page(page, textpage, signatures, rules):
    results = [[], []]
    bounds = page.rect
    middle = (bounds.x0 + bounds.x1) / 2

    for role, side in enumerate(("left", "right")):
        headings = []
        seen_headings = set()

        for keyword in rules[side]:
            found = page.search_for(
                keyword.strip(),
                textpage=textpage,
            )

            for rect in found:
                position = tuple(round(v, 2) for v in rect)

                if position not in seen_headings:
                    seen_headings.add(position)
                    headings.append(rect)

        for heading in headings:
            cx = (heading.x0 + heading.x1) / 2

            if role == 0 and cx >= middle:
                continue
            if role == 1 and cx <= middle:
                continue

            left = bounds.x0 if role == 0 else middle
            right = middle if role == 0 else bounds.x1

            area = pymupdf.Rect(
                left + 4,
                heading.y1 + 5,
                right - 4,
                min(bounds.y1, heading.y1 + bounds.height * 0.25),
            )

            lines = lines_in_area(page, textpage, area)
            matches = []

            for text, rect in lines:
                key = normalize_name(text)

                if key in signatures:
                    matches.append({
                        "key": key,
                        "name_rect": tuple(rect),
                    })

            results[role].append({
                "heading": tuple(heading),
                "matches": matches,
                "text": " | ".join(t for t, _ in lines)[:180],
            })

    return results
    
def scan_one(source, config, signatures):
    record = {
        "source": source,
        "file": Path(source).name,
        "status": "Error",
        "detail": "",
        "pages": 0,
        "placements": [],
        "hash": "",
    }

    try:
        data = Path(source).read_bytes()
        record["hash"] = digest(data)

        with pymupdf.open(stream=data, filetype="pdf") as doc:
            record["pages"] = len(doc)
            check_pdf(doc)

            sections = [[], []]

            for page in doc:
                if page.rotation:
                    raise ValueError(
                        f"Halaman {page.number + 1} berotasi. "
                        "Versi ini belum mendukungnya."
                    )

                native = inspect_page(
                    page,
                    page.get_textpage(),
                    signatures,
                    config["rules"],
                )

                needs_ocr = any(
                    not entries
                    or any(len(e["matches"]) != 1 for e in entries)
                    for entries in native
                )

                if needs_ocr:
                    tessdata = Path(config["tessdata"])

                    for language in ("ind", "eng"):
                        model = tessdata / f"{language}.traineddata"
                        if not model.is_file():
                            raise ValueError(
                                f"Data OCR tidak ditemukan: {model}"
                            )

                    ocr = page.get_textpage_ocr(
                        language="ind+eng",
                        dpi=300,
                        full=True,
                        tessdata=str(tessdata),
                    )

                    alternative = inspect_page(
                        page,
                        ocr,
                        signatures,
                        config["rules"],
                    )

                    for role in range(2):
                        # Teks asli yang sudah cocok didahulukan.
                        native_ok = (
                            len(native[role]) == 1
                            and len(native[role][0]["matches"]) == 1
                        )

                        if not native_ok and alternative[role]:
                            native[role] = alternative[role]

                for role in range(2):
                    for section in native[role]:
                        section["page"] = page.number
                        sections[role].append(section)

            issues = []
            placements = []

            for role, entries in enumerate(sections):
                label = ("Bagian kiri", "Bagian kanan")[role]

                if len(entries) != 1:
                    issues.append(
                        f"{label}: ditemukan {len(entries)} bagian; "
                        "harus tepat satu."
                    )
                    continue

                section = entries[0]
                matches = section["matches"]

                if not matches:
                    issues.append(
                        f"{label}: nama/PNG tidak cocok atau "
                        f"nama belum terbaca. Teks area: "
                        f"{section['text'] or '(kosong)'}"
                    )
                    continue

                if len(matches) != 1:
                    issues.append(
                        f"{label}: ada {len(matches)} kecocokan; "
                        "perlu diperiksa."
                    )
                    continue

                match = matches[0]
                heading = pymupdf.Rect(section["heading"])
                name = pymupdf.Rect(match["name_rect"])
                page = doc[section["page"]]
                bounds = page.rect
                middle = (bounds.x0 + bounds.x1) / 2

                cx = (name.x0 + name.x1) / 2 + config["dx"]
                cy = (heading.y1 + name.y0) / 2 + config["dy"]

                target = pymupdf.Rect(
                    cx - config["width"] / 2,
                    cy - config["height"] / 2,
                    cx + config["width"] / 2,
                    cy + config["height"] / 2,
                )

                safe = pymupdf.Rect(
                    bounds.x0 + 4 if role == 0 else middle + 4,
                    heading.y1 + 4,
                    middle - 4 if role == 0 else bounds.x1 - 4,
                    name.y0 - 4,
                )

                if safe.is_empty or not safe.contains(target):
                    issues.append(
                        f"{label}: posisi tidak aman. "
                        "Kurangi ukuran atau ubah pergeseran."
                    )
                    continue

                placements.append({
                    "page": section["page"],
                    "rect": tuple(target),
                    "key": match["key"],
                })

            if issues:
                record["status"] = "Perlu diperiksa"
                record["detail"] = " | ".join(issues)
            else:
                record["status"] = "Siap"
                record["placements"] = placements
                record["detail"] = " ; ".join(
                    f"{signatures[p['key']]['name']} "
                    f"(hal. {p['page'] + 1})"
                    for p in placements
                )

    except Exception as error:
        record["status"] = "Error"
        record["detail"] = str(error)

    return record


def render_one(record, page_number, zoom, signatures):
    data = Path(record["source"]).read_bytes()

    if record["hash"] and digest(data) != record["hash"]:
        raise ValueError("PDF berubah. Lakukan pemeriksaan ulang.")

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass:
            raise ValueError("PDF dilindungi kata sandi.")

        page = doc[page_number]

        for placement in record["placements"]:
            if placement["page"] != page_number:
                continue

            rect = pymupdf.Rect(placement["rect"])

            page.insert_image(
                rect,
                stream=signatures[placement["key"]]["bytes"],
                keep_proportion=True,
                overlay=True,
            )

            page.draw_rect(
                rect, color=(1, 0, 0), width=1, overlay=True
            )

        page.insert_text(
            (page.rect.x0 + 12, page.rect.y0 + 18),
            "PRATINJAU - BELUM DISIMPAN",
            fontsize=8,
            color=(1, 0, 0),
        )

        pixmap = page.get_pixmap(
            matrix=pymupdf.Matrix(zoom, zoom),
            alpha=False,
        )

        return pixmap.tobytes("png")


def save_one(record, output_folder, signatures):
    data = Path(record["source"]).read_bytes()

    if digest(data) != record["hash"]:
        raise ValueError(
            "PDF berubah sejak pratinjau. Periksa ulang."
        )

    destination = (
        Path(output_folder)
        / f"{Path(record['source']).stem}_signed.pdf"
    )

    if destination.exists():
        raise ValueError("File hasil sudah ada; tidak ditimpa.")

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        check_pdf(doc)

        for placement in record["placements"]:
            doc[placement["page"]].insert_image(
                pymupdf.Rect(placement["rect"]),
                stream=signatures[placement["key"]]["bytes"],
                keep_proportion=True,
                overlay=True,
            )

        metadata = dict(doc.metadata)
        old_keywords = metadata.get("keywords") or ""
        metadata["keywords"] = (
            old_keywords + "; " + APP_NAME
        ).strip("; ")
        doc.set_metadata(metadata)

        doc.save(str(destination), garbage=4, deflate=True)

    return str(destination)


class AutoSignedApp:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_NAME)
        
        try:
            self.root.iconphoto(
                True,
                tk.PhotoImage(file=str(BASE / "logo.png"))
            )
        except Exception:
            pass
            
        self.root.geometry("1180x850")
        self.root.minsize(950, 720)

        self.pool = ProcessPoolExecutor(
            max_workers=1,
            mp_context=multiprocessing.get_context("spawn"),
        )

        self.busy = False
        self.valid = False
        self.records = []
        self.signatures = {}
        self.approved = set()
        self.seen = {}
        self.current = None
        self.page_number = 0
        self.zoom = 1.0
        self.photo = None
        self.controls = []
        self.last_output = None
        self.about_window = None
        self.rules_window = None
        
        self.default_rules = {
            "left": [
                "Yang Menyerahkan",
                "PIHAK PERTAMA",
                "Prepared By",
                "Diserahkan Oleh",
                "Pihak Penyerah"
            ],
            "right": [
                "Yang Menerima",
                "PIHAK KEDUA",
                "Approved By",
                "Product Received By",
                "Penerima Barang",
                "Pihak Penerima"
            ]
        }

        defaults = {
            "input": str(BASE / "pdf_input"),
            "png": str(BASE / "tanda_tangan"),
            "output": str(BASE / "hasil"),
            "tessdata": str(BASE / "tessdata"),
            "width": "110",
            "height": "45",
            "dx": "0",
            "dy": "0",
        }

        try:
            data = json.loads(
                SETTINGS_FILE.read_text(encoding="utf-8")
            )
            if isinstance(data, dict):
                for key in defaults:
                    if isinstance(data.get(key), (str, int, float)):
                        defaults[key] = str(data[key])
        except FileNotFoundError:
            pass
        except Exception:
            messagebox.showwarning(
                APP_NAME,
                "Pengaturan lama tidak dapat dibaca. "
                "Pengaturan bawaan digunakan.",
            )

        self.vars = {
            key: tk.StringVar(value=value)
            for key, value in defaults.items()
        }

        outer = ttk.Frame(root, padding=10)
        outer.pack(fill="both", expand=True)
        
        top_row = ttk.Frame(outer)
        top_row.pack(fill="x", pady=(0, 5))

        ttk.Button(
            top_row,
            text="About",
            command=self.show_about
        ).pack(side="left", padx=(0, 5))

        ttk.Button(
           top_row,
           text="Scanner Rules",
           command=self.show_rules
        ).pack(side="left")

        header = ttk.Frame(outer)
        header.pack(anchor="w", pady=(0, 5))

        self.logo_image = None

        try:
            logo_path = BASE / "logo.png"

            if logo_path.exists():

                logo = Image.open(logo_path)

                logo.thumbnail((40, 40))

                self.logo_image = ImageTk.PhotoImage(logo)

                tk.Label(
                    header,
                    image=self.logo_image,
                    borderwidth=0
                ).pack(side="left", padx=(0, 8))

        except Exception:
            pass

        ttk.Label(
            header,
            text=APP_NAME,
            font=("Segoe UI", 17, "bold"),
        ).pack(side="left")

        for label, key in [
            ("Folder PDF", "input"),
            ("Folder PNG TTD", "png"),
            ("Folder hasil", "output"),
            ("Folder data OCR", "tessdata"),
        ]:
            row = ttk.Frame(outer)
            row.pack(fill="x", pady=3)

            ttk.Label(row, text=label, width=18).pack(side="left")
            entry = ttk.Entry(row, textvariable=self.vars[key])
            entry.pack(side="left", fill="x", expand=True)
            self.controls.append(entry)

            self.button(
                row, "Pilih...",
                lambda k=key: self.choose_folder(k),
            ).pack(side="left", padx=(6, 0))

        row = ttk.Frame(outer)
        row.pack(fill="x", pady=5)

        for label, key in [
            ("Lebar", "width"), ("Tinggi", "height"),
            ("Geser X", "dx"), ("Geser Y", "dy"),
        ]:
            ttk.Label(row, text=label).pack(side="left", padx=4)
            entry = ttk.Entry(
                row, textvariable=self.vars[key], width=7
            )
            entry.pack(side="left", padx=(0, 8))
            self.controls.append(entry)

        ttk.Label(
            row, text="Point | X+: kanan | Y+: bawah"
        ).pack(side="left")

        row = ttk.Frame(outer)
        row.pack(fill="x", pady=5)

        self.button(
            row, "1. Simpan Pengaturan", self.save_settings
        ).pack(side="left", padx=(0, 8))

        self.button(
            row, "2. Baca & Buat Pratinjau", self.start_scan
        ).pack(side="left")

        preview_frame = ttk.LabelFrame(
            outer, text="Pratinjau dokumen", padding=5
        )
        preview_frame.pack(fill="both", expand=True, pady=5)

        toolbar = ttk.Frame(preview_frame)
        toolbar.pack(fill="x")

        for label, command in [
            ("◀", lambda: self.change_page(-1)),
            ("▶", lambda: self.change_page(1)),
            ("Zoom −", lambda: self.change_zoom(-0.2)),
            ("Zoom +", lambda: self.change_zoom(0.2)),
            ("Pas layar", self.fit_page),
        ]:
            self.button(toolbar, label, command).pack(
                side="left", padx=3
            )

        self.page_label = ttk.Label(
            toolbar, text="Pilih file pada laporan di bawah."
        )
        self.page_label.pack(side="left", padx=12)

        canvas_frame = ttk.Frame(preview_frame)
        canvas_frame.pack(fill="both", expand=True, pady=(5, 0))

        self.canvas = tk.Canvas(
            canvas_frame, background="#424242",
            highlightthickness=0,
        )
        vertical = ttk.Scrollbar(
            canvas_frame, orient="vertical",
            command=self.canvas.yview,
        )
        horizontal = ttk.Scrollbar(
            canvas_frame, orient="horizontal",
            command=self.canvas.xview,
        )

        self.canvas.configure(
            yscrollcommand=vertical.set,
            xscrollcommand=horizontal.set,
        )

        self.canvas.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        canvas_frame.rowconfigure(0, weight=1)
        canvas_frame.columnconfigure(0, weight=1)

        report_frame = ttk.LabelFrame(
            outer, text="Laporan pemeriksaan — klik baris untuk pratinjau",
            padding=5,
        )
        report_frame.pack(fill="x", pady=5)

        self.table = ttk.Treeview(
            report_frame,
            columns=("file", "status", "approved", "detail"),
            show="headings",
            height=7,
            selectmode="browse",
        )

        for key, title, width in [
            ("file", "File PDF", 220),
            ("status", "Status", 130),
            ("approved", "Disetujui", 90),
            ("detail", "Keterangan", 650),
        ]:
            self.table.heading(key, text=title)
            self.table.column(key, width=width, minwidth=70)

        table_y = ttk.Scrollbar(
            report_frame, orient="vertical",
            command=self.table.yview,
        )
        table_x = ttk.Scrollbar(
            report_frame, orient="horizontal",
            command=self.table.xview,
        )

        self.table.configure(
            yscrollcommand=table_y.set,
            xscrollcommand=table_x.set,
        )

        self.table.grid(row=0, column=0, sticky="nsew")
        table_y.grid(row=0, column=1, sticky="ns")
        table_x.grid(row=1, column=0, sticky="ew")
        report_frame.columnconfigure(0, weight=1)

        self.table.tag_configure("ready", foreground="#14712c")
        self.table.tag_configure("issue", foreground="#a33a14")
        self.table.bind("<<TreeviewSelect>>", self.select_record)

        row = ttk.Frame(outer)
        row.pack(fill="x", pady=5)

        for label, command in [
            ("3. Setujui / Batalkan file", self.toggle_approval),
            ("4. Simpan PDF Disetujui", self.start_save),
            ("Ekspor CSV", self.export_csv),
            ("5. Buka Folder Hasil", self.open_output),
        ]:
            self.button(row, label, command).pack(
                side="left", padx=(0, 8)
            )

        self.status = tk.StringVar(
            value="Siap. Pilih folder dan mulai pemeriksaan."
        )
        ttk.Label(
            outer, textvariable=self.status
        ).pack(anchor="w", pady=4)

        for key, variable in self.vars.items():
            if key != "output":
                variable.trace_add("write", self.invalidate)

        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def show_about(self):

        if (
            self.about_window
            and self.about_window.winfo_exists()
        ):
            self.about_window.lift()
            self.about_window.focus_force()
            return

        self.about_window = tk.Toplevel(self.root)
        about = self.about_window
        about.title("About AutoSigned")
        about.resizable(False, False)

        content = ttk.Frame(about, padding=15)
        content.pack(fill="both", expand=True)

        try:
            logo = Image.open(BASE / "logo.png")
            logo.thumbnail((80, 80))

            self.about_logo = ImageTk.PhotoImage(logo)

            tk.Label(
                content,
                image=self.about_logo
            ).pack(pady=(0, 10))
        except Exception:
            pass

        ttk.Label(
            content,
            text="AutoSigned by chiv",
            font=("Segoe UI", 14, "bold")
        ).pack()

        ttk.Label(
            content,
            text="Versi 1.0"
        ).pack(pady=(0, 10))

        info = (
            "Aplikasi gratis untuk membantu proses\n"
            "penandatanganan PDF secara otomatis.\n\n"
            "Dibuat oleh:\n"
            "Chiv\n\n"
            "Email:\n"
            "officials.chivers@gmail.com\n\n"
            "Kerja sesimple mungkin dan tuntaskan pulang tenggo.\n\n"
        )

        ttk.Label(
            content,
            text=info,
            justify="center"
        ).pack(pady=5)

        ttk.Separator(
            content,
            orient="horizontal"
        ).pack(fill="x", pady=10)

        ttk.Label(
            content,
            text="Dukungan Pengembangan",
            font=("Segoe UI", 10, "bold")
        ).pack()

        ttk.Label(
            content,
            text="Jika aplikasi ini membantu pekerjaan Anda,\n"
                 "dukungan secangkir kopi jeung ududna sangat berarti\n"
                 "untuk pengembangan selanjutnya silahkan scan dibawah ini ⬇️",
            justify="center"
        ).pack(pady=(5, 10))

        try:
            qris = Image.open(BASE / "qris.png")

            qris.thumbnail((220, 220))

            self.about_qris = ImageTk.PhotoImage(qris)

            tk.Label(
                content,
                image=self.about_qris,
                borderwidth=0
            ).pack(pady=5)

        except Exception:
            pass

        # Taruh di bawah widget gambar QRIS pada fungsi show_about:
        def buka_trakteer(event):
            webbrowser.open_new(
                "https://trakteer.id/officialchivers/gift"
            )

        link_trakteer = tk.Label(
            content,
            text="trakteer.id/officialchivers",
            fg="#be1e2d",
            cursor="hand2",
            font=("Segoe UI", 9, "underline")
        )
        link_trakteer.pack(pady=(2, 8))
        link_trakteer.bind(
            "<Button-1>",
            buka_trakteer
        )

        ttk.Label(
            content,
            text="Terima kasih atas dukungannya ☕ 🚬",
            justify="center"
        ).pack(pady=(5, 8))

        ttk.Label(
            content,
            text="Lisensi: GNU AGPLv3 | Copyright © 2026 Chiv | https://github.com",
            foreground="#555555",
            font=("Segoe UI", 8),
            justify="center"
        ).pack(pady=(0, 8))


        ttk.Button(
            content,
            text="Tutup",
            command=about.destroy
        ).pack(pady=(5, 0))


    def show_rules(self):

        if (
            self.rules_window
            and self.rules_window.winfo_exists()
        ):
             self.rules_window.lift()
             self.rules_window.focus_force()
             return

        self.rules_window = tk.Toplevel(self.root)
        rules = self.rules_window
        rules.title("Scanner Rules")
        rules.geometry("700x650")

        content = ttk.Frame(rules, padding=10)
        content.pack(fill="both", expand=True)
        
        rules_data = self.load_rules()

        ttk.Label(
            content,
            text="Scanner Rules v1.0",
            font=("Segoe UI", 12, "bold")
        ).pack(anchor="w")

        ttk.Label(
            content,
            text="Satu keyword per baris."
        ).pack(anchor="w", pady=(0, 10))

        ttk.Label(
            content,
            text="Keyword Kiri"
        ).pack(anchor="w")

        left_text = tk.Text(content, height=10)
        left_text.pack(fill="x", pady=(0, 10))

        left_text.insert(
             "1.0",
             "\n".join(
                 rules_data["left"]
            )
        )

        ttk.Label(
            content,
            text="Keyword Kanan"
        ).pack(anchor="w")

        right_text = tk.Text(content, height=10)
        right_text.pack(fill="x")

        right_text.insert(
             "1.0",
             "\n".join(
                 rules_data["right"]
            )
        )

        button_row = ttk.Frame(content)
        button_row.pack(pady=10)

        ttk.Button(
            button_row,
            text="Simpan",
            command=lambda: self.save_rules(
                left_text,
                right_text
            )
        ).pack(side="left", padx=5)

        ttk.Button(
            button_row,
            text="Kembalikan Default",
            command=lambda: self.reset_rules(
                left_text,
                right_text
            )
        ).pack(side="left", padx=5)

        ttk.Button(
            button_row,
            text="Tutup",
            command=rules.destroy
        ).pack(side="left", padx=5)

    def save_rules(self, left_text, right_text):

        rules = {
            "left": [
                x.strip()
                for x in left_text.get(
                    "1.0",
                    "end"
                ).splitlines()
                if x.strip()
            ],
            "right": [
                x.strip()
                for x in right_text.get(
                    "1.0",
                    "end"
                ).splitlines()
                if x.strip()
            ]
        }

        try:
            
            SETTINGS_DIR.mkdir(
                parents=True,
                exist_ok=True
            )
            RULES_FILE.write_text(
                json.dumps(
                    rules,
                    ensure_ascii=False,
                    indent=2
                ),
                encoding="utf-8"
            )

            self.invalidate()

            messagebox.showinfo(
                APP_NAME,
                "Scanner Rules berhasil disimpan."
            )

        except Exception as error:
            messagebox.showerror(
                APP_NAME,
                str(error)
            )

    def reset_rules(
        self,
        left_text,
        right_text
    ):

        left_text.delete(
           "1.0",
           "end"
        )

        right_text.delete(
            "1.0",
            "end"
        )

        left_text.insert(
           "1.0",
           "\n".join(
               self.default_rules["left"]
           )
        )

        right_text.insert(
            "1.0",
            "\n".join(
                self.default_rules["right"]
            )
        )

    def load_rules(self):
        
        try:
             if RULES_FILE.exists():
                 
                 return json.loads(
                    RULES_FILE.read_text(
                        encoding="utf-8"
                    )
                )
                
        except Exception:
               pass
            
        return self.default_rules

    def button(self, parent, text, command):
        widget = ttk.Button(parent, text=text, command=command)
        self.controls.append(widget)
        return widget

    def choose_folder(self, key):
        selected = filedialog.askdirectory()
        if selected:
            self.vars[key].set(selected)

    def invalidate(self, *args):
        self.valid = False
        self.approved.clear()
        self.seen.clear()
        self.refresh_table()
        self.status.set(
            "Pengaturan berubah. Klik Baca & Buat Pratinjau lagi."
        )

    def set_busy(self, busy):
        self.busy = busy
        for widget in self.controls:
            widget.configure(state="disabled" if busy else "normal")

    def task(self, function, args, callback):
        try:
            future = self.pool.submit(function, *args)
        except Exception as error:
            callback(None, error)
            return

        def poll():
            if not future.done():
                self.root.after(100, poll)
                return
            try:
                result = future.result()
            except Exception as error:
                callback(None, error)
            else:
                callback(result, None)

        self.root.after(100, poll)

    def save_settings(self, notify=True):
        try:
            SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
            data = {
                key: variable.get()
                for key, variable in self.vars.items()
            }
            temporary = SETTINGS_FILE.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temporary.replace(SETTINGS_FILE)

            if notify:
                messagebox.showinfo(APP_NAME, "Pengaturan disimpan.")
            return True

        except Exception as error:
            messagebox.showerror(
                APP_NAME, f"Gagal menyimpan pengaturan:\n{error}"
            )
            return False

    def read_config(self):
        config = {
            key: variable.get().strip()
            for key, variable in self.vars.items()
        }

        for key in ("width", "height", "dx", "dy"):
            config[key] = float(config[key])
            if not math.isfinite(config[key]):
                raise ValueError("Ukuran/pergeseran tidak valid.")

        if config["width"] <= 0 or config["height"] <= 0:
            raise ValueError("Lebar dan tinggi harus lebih dari nol.")

        for key in ("input", "png"):
            if not Path(config[key]).is_dir():
                raise ValueError(f"Folder {key} tidak ditemukan.")

        if not config["output"]:
            raise ValueError("Pilih folder hasil.")

        input_path = Path(config["input"]).resolve()
        output_path = Path(config["output"]).resolve()

        if input_path == output_path:
            raise ValueError(
                "Folder input dan hasil harus berbeda."
            )

        return config

    def read_signatures(self, folder):
        signatures = {}

        for path in sorted(Path(folder).iterdir()):
            if not path.is_file() or path.suffix.lower() != ".png":
                continue

            key = normalize_name(path.stem)
            if not key:
                raise ValueError(f"Nama PNG tidak valid: {path.name}")

            if key in signatures:
                raise ValueError(
                    f"Nama PNG duplikat setelah dirapikan: {path.name}"
                )

            data = path.read_bytes()

            with Image.open(io.BytesIO(data)) as image:
                if image.format != "PNG":
                    raise ValueError(
                        f"File bukan PNG asli: {path.name}"
                    )
                image.verify()

            signatures[key] = {
                "name": path.stem,
                "path": str(path),
                "bytes": data,
            }

        if not signatures:
            raise ValueError("Folder tanda tangan tidak berisi PNG.")

        return signatures

    def start_scan(self):
        if self.busy:
            return

        try:
            config = self.read_config()
            config["rules"] = self.load_rules()

            # Jangan scan jika rules kosong atau formatnya salah.
            for side in ("left", "right"):
                keywords = config["rules"].get(side)

                if (
                    not isinstance(keywords, list)
                    or not keywords
                    or not all(
                        isinstance(k, str) and k.strip()
                        for k in keywords
                    )
                ):
                    raise ValueError(
                        f"Scanner Rules '{side}' harus berisi "
                        "minimal satu keyword yang valid."
                    )

            files = sorted(
                str(path)
                for path in Path(config["input"]).iterdir()
                if path.is_file() and path.suffix.lower() == ".pdf"
            )

            if not files:
                raise ValueError("Tidak ada PDF pada folder input.")
            if len(files) > 50:
                raise ValueError("Maksimal 50 PDF per batch.")

            signatures = self.read_signatures(config["png"])

        except Exception as error:
            messagebox.showerror(APP_NAME, str(error))
            return

        self.records = []
        self.signatures = signatures
        self.approved.clear()
        self.seen.clear()
        self.valid = False
        self.current = None
        self.canvas.delete("all")
        self.photo = None
        self.refresh_table()
        self.save_settings(notify=False)
        self.set_busy(True)

        def next_file(index):
            if index >= len(files):
                self.valid = True
                self.set_busy(False)
                ready = sum(r["status"] == "Siap" for r in self.records)
                self.status.set(
                    f"Selesai: {ready} siap, "
                    f"{len(self.records) - ready} perlu diperiksa. "
                    "Klik baris untuk melihat pratinjau."
                )

                if self.records:
                    self.table.selection_set("0")
                    self.table.focus("0")
                return

            self.status.set(
                f"Memeriksa {index + 1}/{len(files)}: "
                f"{Path(files[index]).name} — tunggu OCR jika diperlukan."
            )

            def finished(record, error):
                if error:
                    record = {
                        "source": files[index],
                        "file": Path(files[index]).name,
                        "status": "Error",
                        "detail": str(error),
                        "pages": 0,
                        "placements": [],
                        "hash": "",
                    }

                self.records.append(record)
                self.refresh_table()
                next_file(index + 1)

            self.task(
                scan_one,
                (files[index], config, signatures),
                finished,
            )

        next_file(0)

    def refresh_table(self):
        selected = self.table.selection()

        for iid in self.table.get_children():
            self.table.delete(iid)

        for index, record in enumerate(self.records):
            tag = (
                "ready"
                if record["status"] in ("Siap", "Disimpan")
                else "issue"
            )

            self.table.insert(
                "", "end", iid=str(index),
                values=(
                    record["file"],
                    record["status"],
                    "Ya" if index in self.approved else "—",
                    record["detail"],
                ),
                tags=(tag,),
            )

        if selected and self.table.exists(selected[0]):
            self.table.selection_set(selected[0])

    def select_record(self, event=None):
        if self.busy or not self.valid:
            return

        selection = self.table.selection()
        if not selection:
            return

        index = int(selection[0])

        if self.current != index:
            self.current = index
            record = self.records[index]
            self.page_number = (
                record["placements"][0]["page"]
                if record["placements"]
                else 0
            )
            self.zoom = 1.0

        self.show_preview()

    def show_preview(self):
        if self.busy or self.current is None or not self.valid:
            return

        index = self.current
        record = self.records[index]

        self.canvas.delete("all")
        self.photo = None

        if record["pages"] == 0:
            self.page_label.configure(text=record["file"])
            self.status.set(record["detail"])
            return

        self.set_busy(True)
        page_number = self.page_number
        self.page_label.configure(
            text=f"{record['file']} | "
            f"Halaman {page_number + 1}/{record['pages']}"
        )

        def finished(data, error):
            self.set_busy(False)

            if error:
                self.approved.discard(index)
                self.refresh_table()
                self.status.set(f"Pratinjau gagal: {error}")
                messagebox.showerror(
                    APP_NAME, f"Pratinjau gagal:\n{error}"
                )
                return

            try:
                with Image.open(io.BytesIO(data)) as image:
                    self.photo = ImageTk.PhotoImage(image.copy())

                self.canvas.create_image(
                    10, 10, anchor="nw", image=self.photo
                )
                self.canvas.configure(
                    scrollregion=self.canvas.bbox("all")
                )
                self.canvas.xview_moveto(0)
                self.canvas.yview_moveto(0)

                self.seen.setdefault(index, set()).add(page_number)
                self.status.set(
                    f"{record['status']}: {record['detail']}"
                )

            except Exception as error:
                self.status.set(f"Gagal menampilkan gambar: {error}")

        self.task(
            render_one,
            (record, page_number, self.zoom, self.signatures),
            finished,
        )

    def change_page(self, step):
        if self.busy or self.current is None:
            return

        pages = self.records[self.current]["pages"]
        new_page = self.page_number + step

        if 0 <= new_page < pages:
            self.page_number = new_page
            self.show_preview()

    def change_zoom(self, step):
        if self.busy:
            return
        self.zoom = min(2.5, max(0.4, self.zoom + step))
        self.show_preview()

    def fit_page(self):
        if self.busy or not self.photo:
            return

        available_width = max(100, self.canvas.winfo_width() - 25)
        available_height = max(100, self.canvas.winfo_height() - 25)

        ratio = min(
            available_width / self.photo.width(),
            available_height / self.photo.height(),
        )

        self.zoom = min(2.5, max(0.3, self.zoom * ratio))
        self.show_preview()

    def toggle_approval(self):
        if self.busy or not self.valid:
            return

        self.approved.clear()

        ready_count = 0

        for index, record in enumerate(self.records):
            if record["status"] == "Siap":
                self.approved.add(index)
                ready_count += 1

        print("APPROVED =", self.approved)

        self.refresh_table()

        self.status.set(
            f"{ready_count} dokumen berstatus Siap disetujui."
        )

    def start_save(self):
        if self.busy or not self.valid:
            return

        indices = sorted(self.approved)
        if not indices:
            messagebox.showinfo(
                APP_NAME, "Belum ada dokumen yang disetujui."
            )
            return

        try:
            config = self.read_config()

            # Pastikan PNG tidak berubah setelah pratinjau.
            for signature in self.signatures.values():
                if Path(signature["path"]).read_bytes() != signature["bytes"]:
                    raise ValueError(
                        "PNG tanda tangan berubah. "
                        "Baca & Buat Pratinjau ulang."
                    )

        except Exception as error:
            messagebox.showerror(APP_NAME, str(error))
            return

        if not messagebox.askyesno(
            APP_NAME,
            f"Simpan {len(indices)} PDF yang sudah disetujui?\n\n"
            "Pastikan posisi dan pemilik tanda tangan benar, "
            "serta penggunaannya sudah diizinkan.\n\n"
            "PDF asli tidak akan ditimpa.",
        ):
            return

        try:
            folder = Path(config["output"]) / (
                f"batch_{datetime.now():%Y%m%d_%H%M%S}_"
                f"{uuid4().hex[:6]}"
            )
            folder.mkdir(parents=True, exist_ok=False)
        except Exception as error:
            messagebox.showerror(
                APP_NAME, f"Folder hasil gagal dibuat:\n{error}"
            )
            return

        self.last_output = folder
        self.save_settings(notify=False)
        self.set_busy(True)

        def next_file(position):
            if position >= len(indices):
                self.approved.clear()
                self.refresh_table()
                self.set_busy(False)

                try:
                    self.write_csv(folder / "laporan.csv")
                except Exception as error:
                    messagebox.showwarning(
                        APP_NAME,
                        f"PDF sudah diproses, tetapi CSV gagal:\n{error}",
                    )

                self.status.set(f"Proses selesai. Hasil: {folder}")
                messagebox.showinfo(
                    APP_NAME,
                    f"Proses selesai.\n\nHasil:\n{folder}\n\n"
                    "Periksa status pada tabel laporan.",
                )
                return

            index = indices[position]
            record = self.records[index]
            self.status.set(
                f"Menyimpan {position + 1}/{len(indices)}: "
                f"{record['file']}"
            )

            def finished(destination, error):
                if error:
                    record["status"] = "Gagal disimpan"
                    record["detail"] = str(error)
                else:
                    record["status"] = "Disimpan"
                    record["detail"] = destination

                self.refresh_table()
                next_file(position + 1)

            self.task(
                save_one,
                (record, str(folder), self.signatures),
                finished,
            )

        next_file(0)

    def write_csv(self, path):
        with Path(path).open(
            "w", newline="", encoding="utf-8-sig"
        ) as file:
            writer = csv.writer(file)
            writer.writerow(["File PDF", "Status", "Keterangan"])

            for record in self.records:
                cells = [
                    record["file"],
                    record["status"],
                    record["detail"],
                ]

                # Hindari teks diperlakukan sebagai formula spreadsheet.
                cells = [
                    "'" + str(cell)
                    if str(cell).lstrip().startswith(("=", "+", "-", "@"))
                    else str(cell)
                    for cell in cells
                ]

                writer.writerow(cells)

    def export_csv(self):
        if not self.records:
            messagebox.showinfo(APP_NAME, "Belum ada laporan.")
            return

        destination = filedialog.asksaveasfilename(
            defaultextension=".csv",
            initialfile="laporan_autosigned.csv",
            filetypes=[("Laporan CSV", "*.csv")],
        )

        if destination:
            try:
                self.write_csv(destination)
                messagebox.showinfo(APP_NAME, "CSV berhasil disimpan.")
            except Exception as error:
                messagebox.showerror(APP_NAME, str(error))

    def open_output(self):
        folder = (
            self.last_output
            if self.last_output
            else Path(self.vars["output"].get())
        )

        if folder.is_dir():
            try:
                os.startfile(str(folder.resolve()))
            except Exception as error:
                messagebox.showerror(APP_NAME, str(error))
        else:
            messagebox.showinfo(APP_NAME, "Folder hasil belum tersedia.")

    def close(self):
        if self.busy:
            messagebox.showinfo(
                APP_NAME, "Tunggu proses selesai sebelum menutup."
            )
            return

        if not self.save_settings(notify=False):
            return

        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    root = tk.Tk()
    app = AutoSignedApp(root)
    root.mainloop()