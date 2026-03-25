import cv2
import os
import csv
import json
import subprocess
import threading
import datetime
import shutil
import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from PIL import Image, ImageTk, ImageDraw
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg


# ─────────────────────────────────────────────
#  UTILIDADES GIT
# ─────────────────────────────────────────────
def _find_git() -> str:
    """Devuelve la ruta al ejecutable git, buscando en ubicaciones comunes de Windows."""
    import shutil
    git_in_path = shutil.which("git")
    if git_in_path:
        return git_in_path
    candidates = [
        r"C:\Program Files\Git\bin\git.exe",
        r"C:\Program Files (x86)\Git\bin\git.exe",
        r"C:\Users\{}\AppData\Local\Programs\Git\bin\git.exe".format(os.environ.get("USERNAME", "")),
        r"C:\Git\bin\git.exe",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return "git"


def _find_repo_root(start_path: str) -> str:
    """
    Sube por el árbol de directorios desde start_path hasta encontrar
    una carpeta que contenga .git/  Devuelve esa carpeta.
    Si llega a la raíz del sistema sin encontrar .git/, devuelve start_path
    como fallback (git init creará el repo allí).
    """
    current = os.path.abspath(start_path)
    while True:
        if os.path.isdir(os.path.join(current, ".git")):
            return current
        parent = os.path.dirname(current)
        if parent == current:          # raíz del sistema, no hay .git/
            return os.path.abspath(start_path)
        current = parent


def git_auto_commit(experiment_dir: str, message: str):
    """
    Inicializa repo si no existe, configura identidad, hace add + commit + push.
    Devuelve (ok: bool, log_detallado: str).
    """
    log = []
    try:
        git_exe   = _find_git()
        repo_root = _find_repo_root(os.path.dirname(os.path.abspath(__file__)))
        log.append(f"git exe  : {git_exe}")
        log.append(f"repo root: {repo_root}")
        log.append(f"exp dir  : {experiment_dir}")

        def run(args):
            full = [git_exe] + args
            log.append("$ " + " ".join(full))
            r = subprocess.run(
                full,
                cwd=repo_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
            )
            if r.stdout.strip():
                log.append("  stdout: " + r.stdout.strip())
            if r.stderr.strip():
                log.append("  stderr: " + r.stderr.strip())
            log.append(f"  code: {r.returncode}")
            return r

        run(["init"])
        run(["config", "user.email", "gravity-analyzer@lab"])
        run(["config", "user.name",  "Gravity Analyzer"])

        gitignore = os.path.join(repo_root, ".gitignore")
        if not os.path.exists(gitignore):
            with open(gitignore, "w") as f:
                f.write("__pycache__/\n*.pyc\n*.pycache\n")
            run(["add", ".gitignore"])

        add_r = run(["add", "-A"])
        if add_r.returncode != 0:
            return False, "\n".join(log)

        status_r = run(["status", "--short"])
        if status_r.stdout.strip():
            log.append("  archivos en stage:")
            for line in status_r.stdout.strip().splitlines():
                log.append(f"    {line}")

        commit_r = run(["commit", "-m", message])
        out_combined = (commit_r.stdout + commit_r.stderr).lower()

        if commit_r.returncode != 0:
            if "nothing to commit" in out_combined or "nothing added" in out_combined:
                log.append("ℹ️  Sin cambios nuevos — intentando push de todas formas")
            else:
                log.append("❌ COMMIT FALLÓ")
                return False, "\n".join(log)
        else:
            log.append("✅ COMMIT OK")

        remote_r = run(["remote", "-v"])
        if not remote_r.stdout.strip():
            log.append("⚠️  No hay remote configurado — push omitido")
            log.append("    Configura un remote con: git remote add origin <URL>")
            log.append("    O usa el botón 'Configurar Remote' en la app")
            return True, "\n".join(log)

        branch_r = run(["rev-parse", "--abbrev-ref", "HEAD"])
        branch = branch_r.stdout.strip() or "main"
        log.append(f"  rama: {branch}")

        push_r = run(["push", "origin", branch])
        push_out = (push_r.stdout + push_r.stderr).lower()

        if push_r.returncode == 0:
            log.append("✅ PUSH OK")
            return True, "\n".join(log)

        if "set-upstream" in push_out or "no upstream" in push_out:
            push_r2 = run(["push", "--set-upstream", "origin", branch])
            if push_r2.returncode == 0:
                log.append("✅ PUSH OK (upstream configurado)")
                return True, "\n".join(log)
            log.append("❌ PUSH FALLÓ")
            return False, "\n".join(log)

        log.append("❌ PUSH FALLÓ")
        return False, "\n".join(log)

    except FileNotFoundError as e:
        log.append(f"❌ FileNotFoundError: {e}")
        log.append("Git no encontrado. Instala Git for Windows: https://git-scm.com/download/win")
        return False, "\n".join(log)
    except Exception as e:
        log.append(f"❌ Excepción inesperada: {e}")
        return False, "\n".join(log)


def _silent_git_push(experiment_dir: str, message: str, status_cb=None):
    """
    Lanza git_auto_commit en un hilo separado.
    No muestra ningún diálogo; solo llama status_cb(msg) con el resultado.
    """
    def _task():
        ok, log_txt = git_auto_commit(experiment_dir, message)
        if status_cb:
            icon = "✅" if ok else "⚠"
            # Extraer la última línea significativa del log para el status
            lines = [l for l in log_txt.splitlines() if l.strip()]
            last  = lines[-1] if lines else ""
            status_cb(f"{icon} git: {last[:70]}")
    threading.Thread(target=_task, daemon=True).start()


# ─────────────────────────────────────────────
#  GENERACIÓN DE NOMBRE ÚNICO PARA EXPERIMENTO
# ─────────────────────────────────────────────
def next_experiment_folder(base_dir: str) -> str:
    """Devuelve la próxima carpeta experimento_NNN que no exista."""
    os.makedirs(base_dir, exist_ok=True)
    existing = [
        d for d in os.listdir(base_dir)
        if os.path.isdir(os.path.join(base_dir, d)) and d.startswith("experimento_")
    ]
    nums = []
    for d in existing:
        try:
            nums.append(int(d.split("_")[1]))
        except (IndexError, ValueError):
            pass
    n = max(nums) + 1 if nums else 1
    name = f"experimento_{n:03d}"
    return os.path.join(base_dir, name)


# ─────────────────────────────────────────────
#  ANÁLISIS / GRÁFICA
# ─────────────────────────────────────────────
GRAVITY_REF = 9.81   # m/s²

def generate_analysis_image(measurements: list, out_path: str):
    if not measurements:
        return

    labels = [m["video"] for m in measurements]
    gs     = [m["g"] for m in measurements]
    errs   = [abs(g - GRAVITY_REF) / GRAVITY_REF * 100 for g in gs]
    dts    = [m["delta_t"] for m in measurements]
    x      = np.arange(len(labels))

    fig, axes = plt.subplots(3, 1, figsize=(10, 11))
    fig.patch.set_facecolor("#0d0d0d")
    for ax in axes:
        ax.set_facecolor("#1a1a2e")
        for spine in ax.spines.values():
            spine.set_color("#333366")
        ax.tick_params(colors="#aaaacc", labelsize=8)
        ax.yaxis.label.set_color("#aaaacc")
        ax.xaxis.label.set_color("#aaaacc")
        ax.title.set_color("#e0e0ff")

    colors = ["#00ffcc" if abs(g - GRAVITY_REF) < 0.5 else "#ff6666" for g in gs]
    axes[0].bar(x, gs, color=colors, edgecolor="#444488", linewidth=0.8)
    axes[0].axhline(GRAVITY_REF, color="#ffdd00", linestyle="--", linewidth=1.5,
                    label=f"Referencia g={GRAVITY_REF}")
    axes[0].set_title("g Medido por Video", fontsize=12, fontweight="bold")
    axes[0].set_ylabel("g (m/s²)")
    axes[0].set_xticks(x); axes[0].set_xticklabels(labels, rotation=25, ha="right", fontsize=7)
    axes[0].legend(facecolor="#1a1a2e", edgecolor="#444488", labelcolor="#ffdd00", fontsize=8)
    for i, v in enumerate(gs):
        axes[0].text(i, v + 0.05, f"{v:.3f}", ha="center", va="bottom", fontsize=7, color="#ffffff")

    axes[1].bar(x, errs, color="#ff9933", edgecolor="#664400", linewidth=0.8)
    axes[1].set_title("Error Relativo vs g=9.81 m/s²", fontsize=12, fontweight="bold")
    axes[1].set_ylabel("Error (%)")
    axes[1].set_xticks(x); axes[1].set_xticklabels(labels, rotation=25, ha="right", fontsize=7)
    for i, v in enumerate(errs):
        axes[1].text(i, v + 0.1, f"{v:.2f}%", ha="center", va="bottom", fontsize=7, color="#ffffff")

    axes[2].plot(x, dts, marker="o", color="#66ccff", linewidth=2,
                 markersize=6, markerfacecolor="#ffffff")
    axes[2].fill_between(x, dts, alpha=0.15, color="#66ccff")
    axes[2].set_title("Tiempo de Caída (Δt) por Video", fontsize=12, fontweight="bold")
    axes[2].set_ylabel("Δt (s)")
    axes[2].set_xticks(x); axes[2].set_xticklabels(labels, rotation=25, ha="right", fontsize=7)
    for i, v in enumerate(dts):
        axes[2].text(i, v + 0.001, f"{v:.4f}s", ha="center", va="bottom", fontsize=7, color="#ffffff")

    fig.suptitle(
        f"Análisis de Gravedad  —  {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}",
        color="#ffffff", fontsize=14, fontweight="bold", y=0.98
    )
    plt.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(out_path, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)


# ─────────────────────────────────────────────
#  APP PRINCIPAL
# ─────────────────────────────────────────────
class GravityApp(tk.Tk):

    BG       = "#0d0d0d"
    PANEL    = "#121228"
    CARD     = "#1a1a2e"
    ACCENT   = "#00ffcc"
    ACCENT2  = "#7b61ff"
    TEXT     = "#e0e0ff"
    SUBTEXT  = "#888899"
    RED      = "#ff4466"
    YELLOW   = "#ffdd00"
    FONT     = ("Courier New", 10)

    def __init__(self):
        super().__init__()
        self.title("⚛  Analizador de Gravedad  ⚛")
        self.configure(bg=self.BG)
        self.geometry("1200x860")
        self.minsize(1000, 700)
        self.state("zoomed")

        self.cap          = None
        self.total_frames = 0
        self.fps          = 1
        self.current_frame= 0
        self.mark1        = None
        self.mark2        = None
        self.video_path   = ""
        self.altura       = 0.0
        self.playing      = False
        self._play_job    = None
        self._slider_updating = False
        self._video_rotation  = 0
        self._video_is_vertical = False

        self.base_results  = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resultados")
        self.exp_dir       = None
        self.measurements  = []

        self._build_ui()
        self._new_experiment()

    # ──────────────────────────────────────────
    #  CONSTRUCCIÓN DE UI
    # ──────────────────────────────────────────
    def _build_ui(self):
        self.columnconfigure(0, weight=0)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_main()

    def _build_sidebar(self):
        sb = tk.Frame(self, bg=self.PANEL, width=300)
        sb.grid(row=0, column=0, sticky="ns")
        sb.grid_propagate(False)
        sb.columnconfigure(0, weight=1)

        logo_frame = tk.Frame(sb, bg=self.PANEL)
        logo_frame.grid(row=0, column=0, pady=(18, 0), sticky="ew")
        tk.Label(logo_frame, text="⚛", font=("Courier New", 30),
                 bg=self.PANEL, fg=self.ACCENT).pack()
        tk.Label(logo_frame, text="GRAVITY ANALYZER",
                 font=("Courier New", 10, "bold"),
                 bg=self.PANEL, fg=self.TEXT).pack()
        tk.Label(logo_frame, text="caída libre", font=("Courier New", 7),
                 bg=self.PANEL, fg=self.SUBTEXT).pack(pady=(0, 10))

        ttk.Separator(sb, orient="horizontal").grid(row=1, column=0, sticky="ew", padx=16)

        exp_frame = tk.Frame(sb, bg=self.PANEL)
        exp_frame.grid(row=2, column=0, sticky="ew", padx=14, pady=(10, 4))
        tk.Label(exp_frame, text="EXPERIMENTO ACTIVO",
                 font=("Courier New", 6, "bold"),
                 bg=self.PANEL, fg=self.SUBTEXT).pack(anchor="w")
        self.lbl_exp = tk.Label(exp_frame, text="—",
                                font=("Courier New", 10, "bold"),
                                bg=self.PANEL, fg=self.ACCENT,
                                wraplength=260, anchor="w")
        self.lbl_exp.pack(fill="x", pady=(2, 6))
        self._sb_btn(sb, row=3, text="＋  Nuevo Experimento",
                     cmd=self._new_experiment, bg=self.CARD, fg=self.TEXT)

        ttk.Separator(sb, orient="horizontal").grid(
            row=4, column=0, sticky="ew", padx=16, pady=6)

        tk.Label(sb, text="VIDEO", font=("Courier New", 6, "bold"),
                 bg=self.PANEL, fg=self.SUBTEXT).grid(
                     row=5, column=0, sticky="w", padx=18, pady=(2, 1))
        self._sb_btn(sb, row=6, text="📂  Cargar Video",
                     cmd=self._load_video, bg=self.CARD, fg=self.TEXT)
        self.lbl_video = tk.Label(sb, text="Sin video",
                                  font=("Courier New", 7),
                                  bg=self.PANEL, fg=self.SUBTEXT,
                                  wraplength=270, anchor="w")
        self.lbl_video.grid(row=7, column=0, sticky="ew", padx=18, pady=(0, 4))

        tk.Label(sb, text="ALTURA DE CAÍDA (m)",
                 font=("Courier New", 6, "bold"),
                 bg=self.PANEL, fg=self.SUBTEXT).grid(
                     row=8, column=0, sticky="w", padx=18, pady=(4, 1))
        self.entry_altura = tk.Entry(sb, bg=self.CARD, fg=self.ACCENT,
                                     insertbackground=self.ACCENT,
                                     font=("Courier New", 13, "bold"),
                                     relief="flat", justify="center")
        self.entry_altura.insert(0, "1.0")
        self.entry_altura.grid(row=9, column=0, sticky="ew",
                               padx=18, pady=(0, 6), ipady=5)

        ttk.Separator(sb, orient="horizontal").grid(
            row=10, column=0, sticky="ew", padx=16, pady=4)

        tk.Label(sb, text="NAVEGACIÓN", font=("Courier New", 6, "bold"),
                 bg=self.PANEL, fg=self.SUBTEXT).grid(
                     row=11, column=0, sticky="w", padx=18, pady=(4, 2))

        nav_frame = tk.Frame(sb, bg=self.PANEL)
        nav_frame.grid(row=12, column=0, sticky="ew", padx=14, pady=(0, 2))
        nav_frame.columnconfigure((0, 1, 2), weight=1)
        for col, (txt, cmd, fg) in enumerate([
            ("◀◀", self._prev_frame,  self.TEXT),
            ("⏯",  self._toggle_play, self.ACCENT),
            ("▶▶", self._next_frame,  self.TEXT),
        ]):
            tk.Button(nav_frame, text=txt, command=cmd,
                      bg=self.CARD, fg=fg,
                      activebackground=self.ACCENT2, activeforeground="#fff",
                      relief="flat", font=("Courier New", 13, "bold"),
                      cursor="hand2", bd=0, pady=8).grid(
                          row=0, column=col, sticky="ew", padx=2)

        ttk.Separator(sb, orient="horizontal").grid(
            row=13, column=0, sticky="ew", padx=16, pady=4)

        tk.Label(sb, text="MARCAS DE TIEMPO",
                 font=("Courier New", 6, "bold"),
                 bg=self.PANEL, fg=self.SUBTEXT).grid(
                     row=14, column=0, sticky="w", padx=18, pady=(4, 2))

        marks_frame = tk.Frame(sb, bg=self.PANEL)
        marks_frame.grid(row=15, column=0, sticky="ew", padx=14, pady=(0, 2))
        marks_frame.columnconfigure((0, 1), weight=1)
        tk.Button(marks_frame, text="① INICIO", command=self._set_mark1,
                  bg="#002244", fg="#66aaff", activebackground="#0044aa",
                  activeforeground="#fff", relief="flat",
                  font=("Courier New", 10, "bold"), cursor="hand2",
                  bd=0, pady=10).grid(row=0, column=0, sticky="ew", padx=(0, 2))
        tk.Button(marks_frame, text="② FINAL", command=self._set_mark2,
                  bg="#220044", fg="#cc88ff", activebackground="#6600aa",
                  activeforeground="#fff", relief="flat",
                  font=("Courier New", 10, "bold"), cursor="hand2",
                  bd=0, pady=10).grid(row=0, column=1, sticky="ew", padx=(2, 0))

        self._sb_btn(sb, row=16, text="💾  Guardar Medición",
                     cmd=self._save_measurement, bg="#003322", fg=self.ACCENT, bold=True)
        self._sb_btn(sb, row=17, text="↺  Resetear Marcas",
                     cmd=self._reset_marks, bg="#221100", fg=self.YELLOW)

        ttk.Separator(sb, orient="horizontal").grid(
            row=18, column=0, sticky="ew", padx=16, pady=6)

        # ── Solo exportar análisis y configurar remote (git push es automático) ──
        self._sb_btn(sb, row=19, text="📊  Ver / Exportar Análisis",
                     cmd=self._export_analysis, bg="#1a0033", fg=self.ACCENT2, bold=True)
        self._sb_btn(sb, row=20, text="🔗  Configurar Remote Git",
                     cmd=self._configure_remote, bg="#0a0a22", fg="#6688ff")

        self.lbl_status = tk.Label(sb, text="Listo",
                                   font=("Courier New", 7),
                                   bg=self.PANEL, fg=self.SUBTEXT,
                                   wraplength=270, justify="left", anchor="w")
        self.lbl_status.grid(row=21, column=0, sticky="ew", padx=14, pady=(8, 6))

    def _sb_btn(self, parent, row, text, cmd, bg, fg, bold=False):
        font = ("Courier New", 9, "bold") if bold else ("Courier New", 9)
        tk.Button(parent, text=text, command=cmd,
                  bg=bg, fg=fg, activebackground=self.ACCENT2,
                  activeforeground="#fff", relief="flat", font=font,
                  cursor="hand2", bd=0, pady=9).grid(
                      row=row, column=0, sticky="ew", padx=14, pady=2)

    def _build_main(self):
        main = tk.Frame(self, bg=self.BG)
        main.grid(row=0, column=1, sticky="nsew")
        main.rowconfigure(0, weight=1)
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=0)

        self.canvas = tk.Canvas(main, bg="#000000",
                                highlightthickness=2,
                                highlightbackground=self.ACCENT2)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=(10, 4), pady=10)

        right_outer = tk.Frame(main, bg=self.CARD, width=340)
        right_outer.grid(row=0, column=1, sticky="nsew", padx=(0, 10), pady=10)
        right_outer.grid_propagate(False)
        right_outer.columnconfigure(0, weight=1)
        right_outer.rowconfigure(0, weight=1)

        rc = tk.Canvas(right_outer, bg=self.CARD, highlightthickness=0)
        rc.grid(row=0, column=0, sticky="nsew")
        vsb = ttk.Scrollbar(right_outer, orient="vertical", command=rc.yview)
        vsb.grid(row=0, column=1, sticky="ns")
        rc.configure(yscrollcommand=vsb.set)

        self.info_panel = tk.Frame(rc, bg=self.CARD)
        rc.create_window((0, 0), window=self.info_panel, anchor="nw")

        def _on_frame_configure(e):
            rc.configure(scrollregion=rc.bbox("all"))
            rc.itemconfig(1, width=rc.winfo_width())
        self.info_panel.bind("<Configure>", _on_frame_configure)
        rc.bind("<Configure>", lambda e: rc.itemconfig(1, width=e.width))

        self._build_info_panel(self.info_panel)

        self.bind("<Left>",  lambda e: self._prev_frame())
        self.bind("<Right>", lambda e: self._next_frame())
        self.bind("<Key-1>", lambda e: self._set_mark1())
        self.bind("<Key-2>", lambda e: self._set_mark2())
        self.bind("<g>",     lambda e: self._save_measurement())
        self.bind("<r>",     lambda e: self._reset_marks())
        self.bind("<space>", lambda e: self._toggle_play())

    def _build_info_panel(self, panel):
        BG  = self.CARD
        PAD = dict(fill="x", padx=12)

        def title(text, color=None):
            tk.Label(panel, text=text,
                     font=("Courier New", 8, "bold"),
                     bg=BG, fg=color or self.SUBTEXT,
                     anchor="w").pack(**PAD, pady=(12, 1))

        def val_lbl(attr, color, font_size=16):
            lbl = tk.Label(panel, text="—",
                           font=("Courier New", font_size, "bold"),
                           bg=BG, fg=color, anchor="w")
            lbl.pack(**PAD, pady=(0, 2))
            setattr(self, attr, lbl)

        def sep():
            ttk.Separator(panel, orient="horizontal").pack(fill="x", padx=8, pady=6)

        tk.Label(panel, text="⚛  DATOS EN VIVO",
                 font=("Courier New", 12, "bold"),
                 bg=BG, fg=self.ACCENT, anchor="w").pack(**PAD, pady=(16, 4))
        sep()

        title("ARCHIVO")
        self.ip_video = tk.Label(panel, text="—", font=("Courier New", 10),
                                 bg=BG, fg=self.TEXT, anchor="w", wraplength=310)
        self.ip_video.pack(**PAD, pady=(0, 6))
        sep()

        title("MARCA INICIO", "#66aaff")
        val_lbl("ip_m1", "#66aaff", 16)
        title("MARCA FINAL", "#cc88ff")
        val_lbl("ip_m2", "#cc88ff", 16)
        sep()

        title("ALTURA (m)")
        val_lbl("ip_h", self.TEXT, 16)
        title("Δ FRAMES")
        val_lbl("ip_df", self.YELLOW, 16)
        title("Δ TIEMPO (s)")
        val_lbl("ip_dt", self.YELLOW, 16)
        sep()

        title("g  (m/s²)", self.ACCENT)
        self.ip_g = tk.Label(panel, text="—",
                             font=("Courier New", 32, "bold"),
                             bg=BG, fg=self.ACCENT, anchor="w")
        self.ip_g.pack(**PAD, pady=(0, 2))
        title("ERROR vs 9.81 m/s²")
        self.ip_err = tk.Label(panel, text="—",
                               font=("Courier New", 14, "bold"),
                               bg=BG, fg=self.SUBTEXT, anchor="w")
        self.ip_err.pack(**PAD, pady=(0, 6))
        sep()

        title("FPS")
        self.ip_fps = tk.Label(panel, text="—", font=("Courier New", 13),
                               bg=BG, fg=self.SUBTEXT, anchor="w")
        self.ip_fps.pack(**PAD, pady=(0, 2))
        title("FRAME ACTUAL")
        self.lbl_frame = tk.Label(panel, text="—",
                                  font=("Courier New", 16, "bold"),
                                  bg=BG, fg="#66aaff", anchor="w")
        self.lbl_frame.pack(**PAD, pady=(0, 6))
        sep()

        title("POSICIÓN EN VIDEO")
        sf = tk.Frame(panel, bg=BG)
        sf.pack(fill="x", padx=8, pady=(2, 6))
        sf.columnconfigure(1, weight=1)
        tk.Label(sf, text="0", font=("Courier New", 8),
                 bg=BG, fg=self.SUBTEXT).grid(row=0, column=0, padx=(0, 4))
        self.slider = ttk.Scale(sf, from_=0, to=100,
                                orient="horizontal", command=self._on_slider)
        self.slider.grid(row=0, column=1, sticky="ew", ipady=3)
        self.lbl_slider_end = tk.Label(sf, text="0", font=("Courier New", 8),
                                       bg=BG, fg=self.SUBTEXT)
        self.lbl_slider_end.grid(row=0, column=2, padx=(4, 0))
        sep()

        row_m = tk.Frame(panel, bg=BG)
        row_m.pack(fill="x", padx=8, pady=(0, 6))
        for col, (lname, attr, color) in enumerate([
            ("M1", "lbl_m1", "#66aaff"),
            ("M2", "lbl_m2", "#cc88ff"),
            ("Δt", "lbl_dt", self.YELLOW),
        ]):
            cell = tk.Frame(row_m, bg="#0f0f22")
            cell.grid(row=0, column=col, sticky="ew", padx=2, pady=1)
            row_m.columnconfigure(col, weight=1)
            tk.Label(cell, text=lname, font=("Courier New", 8, "bold"),
                     bg="#0f0f22", fg=self.SUBTEXT).pack(pady=(6, 0))
            lbl = tk.Label(cell, text="—", font=("Courier New", 11, "bold"),
                           bg="#0f0f22", fg=color)
            lbl.pack(pady=(0, 6))
            setattr(self, attr, lbl)

        self.lbl_fps   = tk.Label(panel, bg=BG)
        self.lbl_g_big = tk.Label(panel, bg=BG)
        self.lbl_g_err = tk.Label(panel, bg=BG)
        sep()

        tk.Label(panel, text="MEDICIONES",
                 font=("Courier New", 8, "bold"),
                 bg=BG, fg=self.SUBTEXT, anchor="w").pack(**PAD, pady=(2, 2))

        tbl_frame = tk.Frame(panel, bg=BG)
        tbl_frame.pack(fill="x", padx=8, pady=(0, 12))
        tbl_frame.columnconfigure(0, weight=1)

        cols = ("Video", "h(m)", "Δf", "Δt(s)", "g", "Err%")
        self.table = ttk.Treeview(tbl_frame, columns=cols, show="headings", height=5)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", background="#0f0f22", foreground=self.TEXT,
                        fieldbackground="#0f0f22",
                        font=("Courier New", 8), rowheight=22)
        style.configure("Treeview.Heading", background=self.PANEL,
                        foreground=self.ACCENT, font=("Courier New", 8, "bold"))
        style.map("Treeview", background=[("selected", self.ACCENT2)])

        col_w = {"Video": 80, "h(m)": 40, "Δf": 30, "Δt(s)": 60, "g": 60, "Err%": 40}
        for col in cols:
            self.table.heading(col, text=col)
            self.table.column(col, width=col_w.get(col, 50), anchor="center", stretch=True)

        sb_tbl = ttk.Scrollbar(tbl_frame, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=sb_tbl.set)
        sb_tbl.grid(row=0, column=1, sticky="ns")
        self.table.grid(row=0, column=0, sticky="ew")

    # ──────────────────────────────────────────
    #  LÓGICA DE EXPERIMENTO
    # ──────────────────────────────────────────
    def _new_experiment(self):
        if self.measurements:
            if not messagebox.askyesno("Nuevo Experimento",
                                       "¿Guardar el experimento actual y comenzar uno nuevo?"):
                return
            self._export_analysis(silent=True)

        self.exp_dir    = next_experiment_folder(self.base_results)
        os.makedirs(self.exp_dir, exist_ok=True)
        self.measurements = []
        self.table.delete(*self.table.get_children())
        self.lbl_exp.config(text=os.path.basename(self.exp_dir))
        self._status(f"Experimento creado: {os.path.basename(self.exp_dir)}")

    # ──────────────────────────────────────────
    #  VIDEO
    # ──────────────────────────────────────────
    def _load_video(self):
        path = filedialog.askopenfilename(
            title="Seleccionar Video",
            filetypes=[("Videos", "*.mp4 *.avi *.mov *.mkv *.MOV *.MP4"), ("Todos", "*.*")]
        )
        if not path:
            return
        if self.cap:
            self.cap.release()
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            messagebox.showerror("Error", "No se pudo abrir el video")
            return

        self.video_path    = path
        self.total_frames  = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self.fps           = self.cap.get(cv2.CAP_PROP_FPS) or 30
        self.current_frame = 0
        self.mark1 = self.mark2 = None

        raw_w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        raw_h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        rotation = int(self.cap.get(cv2.CAP_PROP_ORIENTATION_META) or 0)
        self._video_rotation = rotation
        if rotation in (90, 270):
            self._video_is_vertical = True
        else:
            self._video_is_vertical = raw_h > raw_w

        self.slider.config(to=max(1, self.total_frames - 1))
        self.lbl_slider_end.config(text=str(self.total_frames - 1))
        self.lbl_video.config(text=os.path.basename(path))
        self._show_frame()
        orient = "vertical" if self._video_is_vertical else "horizontal"
        self._status(f"Video cargado: {os.path.basename(path)}  "
                     f"({self.total_frames} frames · {orient})")

    def _show_frame(self):
        if not self.cap:
            return
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, self.current_frame)
        ret, frame = self.cap.read()
        if not ret:
            return

        rotation = getattr(self, '_video_rotation', 0)
        if rotation == 90:
            frame = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
        elif rotation == 180:
            frame = cv2.rotate(frame, cv2.ROTATE_180)
        elif rotation == 270:
            frame = cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)

        self.update_idletasks()
        cw = max(self.canvas.winfo_width(),  400)
        ch = max(self.canvas.winfo_height(), 500)
        h, w = frame.shape[:2]
        scale = min(cw / w, ch / h)
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        frame_rs = cv2.resize(frame, (nw, nh))

        self._draw_overlay(frame_rs)

        img_rgb = cv2.cvtColor(frame_rs, cv2.COLOR_BGR2RGB)
        pil_img = Image.fromarray(img_rgb)
        self._tk_img = ImageTk.PhotoImage(pil_img)
        self.canvas.delete("all")
        self.canvas.create_image(cw // 2, ch // 2, anchor="center", image=self._tk_img)

        self.lbl_frame.config(text=f"{self.current_frame}")
        self.lbl_m1.config(text=str(self.mark1) if self.mark1 is not None else "—")
        self.lbl_m2.config(text=str(self.mark2) if self.mark2 is not None else "—")
        self._slider_updating = True
        try:
            self.slider.set(self.current_frame)
        except Exception:
            pass
        self._slider_updating = False
        self._update_g_display()

    def _draw_overlay(self, frame):
        h, w = frame.shape[:2]

        def hline(y, color, label):
            cv2.line(frame, (0, y), (w, y), color, 2)
            (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.52, 1)
            cv2.rectangle(frame, (w - tw - 12, y - th - 6), (w - 2, y + 4), (10, 10, 30), -1)
            cv2.putText(frame, label, (w - tw - 8, y - 2),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.52, color, 1, cv2.LINE_AA)

        if self.mark1 is not None and self.mark1 == self.current_frame:
            hline(h // 3, (80, 160, 255), f"INICIO  f{self.mark1}")
        if self.mark2 is not None and self.mark2 == self.current_frame:
            hline(2 * h // 3, (200, 100, 255), f"FINAL  f{self.mark2}")

    def _update_g_display(self):
        try:
            altura = float(self.entry_altura.get())
        except ValueError:
            altura = 0.0

        self.ip_video.config(text=os.path.basename(self.video_path) if self.video_path else "—")
        self.ip_m1.config(text=f"frame  {self.mark1}" if self.mark1 is not None else "—")
        self.ip_m2.config(text=f"frame  {self.mark2}" if self.mark2 is not None else "—")
        self.ip_h.config(text=f"{altura:.3f} m")
        self.ip_fps.config(text=f"{self.fps:.1f} fps")

        if self.mark1 is not None and self.mark2 is not None and self.mark1 != self.mark2:
            delta_f = abs(self.mark2 - self.mark1)
            delta_t = delta_f / self.fps
            g = 2 * altura / (delta_t ** 2)
            err = abs(g - GRAVITY_REF) / GRAVITY_REF * 100
            g_color   = self.ACCENT if err < 5 else self.RED
            err_color = self.YELLOW if err < 5 else self.RED

            self.lbl_dt.config(text=f"{delta_t:.4f}")
            self.ip_df.config(text=f"{delta_f} frames")
            self.ip_dt.config(text=f"{delta_t:.6f} s")
            self.ip_g.config(text=f"{g:.4f}", fg=g_color)
            self.ip_err.config(text=f"{err:.2f} %", fg=err_color)
        else:
            self.lbl_dt.config(text="—")
            self.ip_df.config(text="—")
            self.ip_dt.config(text="—")
            self.ip_g.config(text="—", fg=self.SUBTEXT)
            self.ip_err.config(text="—", fg=self.SUBTEXT)

    # ──────────────────────────────────────────
    #  CONTROLES DE FRAME
    # ──────────────────────────────────────────
    def _prev_frame(self):
        if self.cap:
            self.current_frame = max(0, self.current_frame - 1)
            self._show_frame()

    def _next_frame(self):
        if self.cap:
            self.current_frame = min(self.total_frames - 1, self.current_frame + 1)
            self._show_frame()

    def _on_slider(self, val):
        if self.cap and not getattr(self, '_slider_updating', False):
            self.current_frame = int(float(val))
            self._show_frame()

    def _toggle_play(self):
        if not self.cap:
            return
        self.playing = not self.playing
        if self.playing:
            self._play_loop()

    def _play_loop(self):
        if not self.playing:
            return
        self._next_frame()
        if self.current_frame >= self.total_frames - 1:
            self.playing = False
            return
        interval = max(1, int(1000 / self.fps))
        self._play_job = self.after(interval, self._play_loop)

    # ──────────────────────────────────────────
    #  MARCAS Y GUARDADO
    # ──────────────────────────────────────────
    def _set_mark1(self):
        if self.cap:
            self.mark1 = self.current_frame
            self._status(f"✅ Marca 1 → frame {self.mark1}")
            self._show_frame()

    def _set_mark2(self):
        if self.cap:
            self.mark2 = self.current_frame
            self._status(f"✅ Marca 2 → frame {self.mark2}")
            self._show_frame()

    def _reset_marks(self):
        self.mark1 = self.mark2 = None
        self._show_frame()
        self._status("Marcas reseteadas")

    def _save_measurement(self):
        if not self.cap:
            self._status("⚠ No hay video cargado"); return
        if self.mark1 is None or self.mark2 is None:
            self._status("⚠ Marca los frames 1 y 2 primero"); return
        if self.mark1 == self.mark2:
            self._status("⚠ Marca 1 y Marca 2 son el mismo frame"); return

        try:
            altura = float(self.entry_altura.get())
        except ValueError:
            self._status("⚠ Altura inválida"); return

        delta_f = abs(self.mark2 - self.mark1)
        delta_t = delta_f / self.fps
        g       = 2 * altura / (delta_t ** 2)
        err     = abs(g - GRAVITY_REF) / GRAVITY_REF * 100
        video_name = os.path.basename(self.video_path)

        m = {
            "video":     video_name,
            "altura":    altura,
            "delta_f":   delta_f,
            "delta_t":   delta_t,
            "g":         g,
            "error":     err,
            "mark1":     self.mark1,
            "mark2":     self.mark2,
            "fps":       self.fps,
            "timestamp": datetime.datetime.now().isoformat()
        }
        self.measurements.append(m)

        # Guardar CSV
        csv_path = os.path.join(self.exp_dir, "mediciones.csv")
        file_exists = os.path.exists(csv_path)
        with open(csv_path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(m.keys()))
            if not file_exists:
                writer.writeheader()
            writer.writerow(m)

        # Guardar JSON
        json_path = os.path.join(self.exp_dir, "mediciones.json")
        with open(json_path, "w") as f:
            json.dump(self.measurements, f, indent=2)

        # Imagen de evidencia
        frame_img_path = os.path.join(
            self.exp_dir,
            f"evidencia_{video_name.replace('.', '_')}_m{len(self.measurements)}.png"
        )
        try:
            self._save_evidence_image(frame_img_path, m)
        except Exception as e:
            self._status(f"⚠ Evidencia falló: {e}")

        # Actualizar tabla
        self.table.insert("", "end", values=(
            video_name, f"{altura:.2f}", delta_f,
            f"{delta_t:.5f}", f"{g:.4f}", f"{err:.2f}%"
        ))

        self._status(f"💾 Guardado g={g:.4f} m/s²  |  Err={err:.2f}%  ·  ⬆ push en curso…")
        self._update_g_display()

        # ── Push automático silencioso ──────────────────
        commit_msg = (
            f"[{os.path.basename(self.exp_dir)}] "
            f"medicion #{len(self.measurements)} — "
            f"g={g:.4f} m/s2  err={err:.2f}%"
        )
        _silent_git_push(self.exp_dir, commit_msg, status_cb=self._status_thread_safe)

    # ──────────────────────────────────────────
    #  ANÁLISIS Y EXPORT
    # ──────────────────────────────────────────
    def _export_analysis(self, silent=False):
        if not self.measurements:
            if not silent:
                messagebox.showinfo("Sin datos",
                    "No hay mediciones en el experimento actual.")
            return

        img_path = os.path.join(self.exp_dir, "analisis.png")
        generate_analysis_image(self.measurements, img_path)

        txt_path = os.path.join(self.exp_dir, "resumen.txt")
        gs = [m["g"] for m in self.measurements]
        with open(txt_path, "w") as f:
            f.write(f"Experimento: {os.path.basename(self.exp_dir)}\n")
            f.write(f"Fecha: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"Mediciones: {len(gs)}\n")
            f.write(f"g promedio:  {np.mean(gs):.5f} m/s²\n")
            f.write(f"g std:       {np.std(gs):.5f} m/s²\n")
            f.write(f"g min/max:   {min(gs):.5f} / {max(gs):.5f} m/s²\n")
            f.write(f"Error vs 9.81: "
                    f"{abs(np.mean(gs) - GRAVITY_REF) / GRAVITY_REF * 100:.3f}%\n")

        if not silent:
            self._show_analysis_window(img_path)
            self._status(f"📊 Análisis exportado  ·  ⬆ push en curso…")

        # ── Push automático silencioso ──────────────────
        commit_msg = (
            f"[{os.path.basename(self.exp_dir)}] "
            f"analisis exportado — {len(gs)} mediciones — "
            f"g_prom={np.mean(gs):.4f} m/s2"
        )
        _silent_git_push(self.exp_dir, commit_msg, status_cb=self._status_thread_safe)

    def _status_thread_safe(self, msg: str):
        """Actualiza la barra de estado desde cualquier hilo."""
        self.after(0, lambda m=msg: self._status(m))

    def _save_evidence_image(self, out_path: str, m: dict):
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, m["mark1"])
        ret, frame = self.cap.read()
        if not ret:
            return

        rot = getattr(self, '_video_rotation', 0)
        if rot == 90:   frame = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
        elif rot == 180: frame = cv2.rotate(frame, cv2.ROTATE_180)
        elif rot == 270: frame = cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)

        TARGET_H = 900
        fh, fw = frame.shape[:2]
        scale = TARGET_H / fh
        fw2, fh2 = int(fw * scale), TARGET_H
        frame = cv2.resize(frame, (fw2, fh2))

        cv2.line(frame, (0, fh2 // 3), (fw2, fh2 // 3), (80, 160, 255), 3)
        cv2.putText(frame, f"INICIO  f{m['mark1']}", (10, fh2 // 3 - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (80, 160, 255), 2, cv2.LINE_AA)
        cv2.line(frame, (0, 2 * fh2 // 3), (fw2, 2 * fh2 // 3), (200, 100, 255), 3)
        cv2.putText(frame, f"FINAL  f{m['mark2']}", (10, 2 * fh2 // 3 - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (200, 100, 255), 2, cv2.LINE_AA)

        frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        frame_pil = Image.fromarray(frame_rgb)

        PANEL_W  = 420
        BG_COL   = (18, 18, 40)
        ACC_COL  = (0, 255, 200)
        BLUE_COL = (100, 160, 255)
        PURP_COL = (200, 130, 255)
        YEL_COL  = (255, 220, 0)
        RED_COL  = (255, 80, 100)
        SUB_COL  = (130, 130, 160)
        WHT_COL  = (220, 220, 255)

        err   = m["error"]
        g_col = ACC_COL if err < 5 else RED_COL

        panel = Image.new("RGB", (PANEL_W, fh2), BG_COL)
        draw  = ImageDraw.Draw(panel)

        try:
            from PIL import ImageFont
            try:
                fnt_big   = ImageFont.truetype("cour.ttf", 52)
                fnt_med   = ImageFont.truetype("cour.ttf", 28)
                fnt_small = ImageFont.truetype("cour.ttf", 22)
                fnt_tiny  = ImageFont.truetype("cour.ttf", 18)
                fnt_title = ImageFont.truetype("cour.ttf", 32)
            except Exception:
                fnt_big = fnt_med = fnt_small = fnt_tiny = fnt_title = ImageFont.load_default()
        except Exception:
            fnt_big = fnt_med = fnt_small = fnt_tiny = fnt_title = None

        def txt(text, y, color, fnt, x=20):
            draw.text((x, y), text, fill=color, font=fnt)

        def sep_line(y):
            draw.line([(10, y), (PANEL_W - 10, y)], fill=(50, 50, 90), width=1)

        y = 20
        txt("GRAVITY ANALYZER",      y, ACC_COL,  fnt_title); y += 45
        txt("Evidencia de medicion",  y, SUB_COL,  fnt_tiny);  y += 30
        sep_line(y); y += 16
        txt("ARCHIVO",                y, SUB_COL,  fnt_tiny);  y += 22
        txt(m["video"][:32],          y, WHT_COL,  fnt_small); y += 34
        sep_line(y); y += 16
        txt("MARCA INICIO",           y, BLUE_COL, fnt_tiny);  y += 22
        txt(f"frame  {m['mark1']}",   y, BLUE_COL, fnt_med);   y += 36
        txt("MARCA FINAL",            y, PURP_COL, fnt_tiny);  y += 22
        txt(f"frame  {m['mark2']}",   y, PURP_COL, fnt_med);   y += 36
        sep_line(y); y += 16
        txt("ALTURA DE CAIDA",        y, SUB_COL,  fnt_tiny);  y += 22
        txt(f"{m['altura']:.3f} m",   y, WHT_COL,  fnt_med);   y += 36
        txt("DELTA FRAMES",           y, SUB_COL,  fnt_tiny);  y += 22
        txt(f"{m['delta_f']} frames", y, YEL_COL,  fnt_med);   y += 36
        txt("DELTA TIEMPO",           y, SUB_COL,  fnt_tiny);  y += 22
        txt(f"{m['delta_t']:.6f} s",  y, YEL_COL,  fnt_med);   y += 36
        sep_line(y); y += 16
        txt("g  (m/s2)",              y, ACC_COL,  fnt_tiny);  y += 22
        txt(f"{m['g']:.5f}",          y, g_col,    fnt_big);   y += 62
        txt("ERROR vs 9.81 m/s2",     y, SUB_COL,  fnt_tiny);  y += 22
        txt(f"{err:.3f} %",           y, g_col,    fnt_med);   y += 40
        sep_line(y); y += 16
        txt("FPS",                    y, SUB_COL,  fnt_tiny);  y += 22
        txt(f"{m['fps']:.1f}",        y, SUB_COL,  fnt_small); y += 34
        txt("EXPERIMENTO",            y, SUB_COL,  fnt_tiny);  y += 22
        txt(os.path.basename(self.exp_dir), y, ACC_COL, fnt_small); y += 34
        sep_line(y); y += 16
        txt("FECHA",                  y, SUB_COL,  fnt_tiny);  y += 22
        ts = m.get("timestamp", "")[:19].replace("T", "  ")
        txt(ts,                       y, SUB_COL,  fnt_tiny)

        draw.line([(0, 0), (0, fh2)], fill=(0, 200, 150), width=3)

        total_w = fw2 + PANEL_W
        result = Image.new("RGB", (total_w, fh2), BG_COL)
        result.paste(frame_pil, (0, 0))
        result.paste(panel, (fw2, 0))
        result.save(out_path, quality=95)

    def _show_analysis_window(self, img_path):
        win = tk.Toplevel(self)
        win.title("Análisis del Experimento")
        win.configure(bg=self.BG)
        img = Image.open(img_path)
        img.thumbnail((1000, 750))
        tk_img = ImageTk.PhotoImage(img)
        lbl = tk.Label(win, image=tk_img, bg=self.BG)
        lbl.image = tk_img
        lbl.pack(padx=12, pady=12)
        tk.Label(win, text=f"Guardado en: {img_path}",
                 font=("Courier New", 8), bg=self.BG, fg=self.SUBTEXT).pack(pady=(0, 10))

    # ──────────────────────────────────────────
    #  CONFIGURAR REMOTE GIT
    # ──────────────────────────────────────────
    def _configure_remote(self):
        git_exe   = _find_git()
        repo_root = _find_repo_root(os.path.dirname(os.path.abspath(__file__)))

        r = subprocess.run([git_exe, "remote", "get-url", "origin"],
                           cwd=repo_root, capture_output=True, text=True)
        current_url = r.stdout.strip() if r.returncode == 0 else ""

        win = tk.Toplevel(self)
        win.title("Configurar Remote Git")
        win.configure(bg=self.BG)
        win.geometry("560x260")
        win.resizable(False, False)

        tk.Label(win, text="🔗  Remote Git (origin)",
                 font=("Courier New", 11, "bold"),
                 bg=self.BG, fg=self.ACCENT).pack(pady=(18, 4))
        tk.Label(win, text="Pega la URL HTTPS o SSH de tu repositorio GitHub/GitLab:",
                 font=("Courier New", 8), bg=self.BG, fg=self.SUBTEXT).pack()

        entry = tk.Entry(win, bg=self.CARD, fg=self.TEXT,
                         insertbackground=self.ACCENT,
                         font=("Courier New", 10), relief="flat", width=52)
        entry.insert(0, current_url)
        entry.pack(padx=24, pady=12, ipady=6)

        lbl_result = tk.Label(win, text="", font=("Courier New", 8),
                              bg=self.BG, fg=self.SUBTEXT, wraplength=500)
        lbl_result.pack(pady=(0, 8))

        def _apply():
            url = entry.get().strip()
            if not url:
                lbl_result.config(text="⚠ Ingresa una URL válida", fg=self.RED)
                return
            subprocess.run([git_exe, "remote", "remove", "origin"],
                           cwd=repo_root, capture_output=True)
            r2 = subprocess.run([git_exe, "remote", "add", "origin", url],
                                cwd=repo_root, capture_output=True, text=True)
            if r2.returncode == 0:
                lbl_result.config(text=f"✅ Remote configurado:\n{url}", fg=self.ACCENT)
                self._status(f"Remote configurado: {url[:60]}")
            else:
                lbl_result.config(text=f"❌ Error: {r2.stderr.strip()}", fg=self.RED)

        btn_row = tk.Frame(win, bg=self.BG)
        btn_row.pack()
        tk.Button(btn_row, text="Aplicar", command=_apply,
                  bg=self.ACCENT, fg="#000",
                  font=("Courier New", 9, "bold"),
                  relief="flat", padx=18, pady=7, cursor="hand2").pack(side="left", padx=6)
        tk.Button(btn_row, text="Cerrar", command=win.destroy,
                  bg=self.CARD, fg=self.TEXT,
                  font=("Courier New", 9),
                  relief="flat", padx=18, pady=7, cursor="hand2").pack(side="left", padx=6)

    # ──────────────────────────────────────────
    #  HELPERS
    # ──────────────────────────────────────────
    def _status(self, msg: str):
        self.lbl_status.config(text=msg)
        self.update_idletasks()

    def on_close(self):
        if self.cap:
            self.cap.release()
        self.destroy()


# ─────────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────────
if __name__ == "__main__":
    app = GravityApp()
    app.protocol("WM_DELETE_WINDOW", app.on_close)
    app.mainloop()