# -*- coding: utf-8 -*-
"""l2h_gui.pyw — 录播课转讲义 图形界面
双击运行（无黑窗口），输入视频链接或选择本地视频，点「开始」即可。
"""
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk, messagebox

ROOT = os.path.dirname(os.path.abspath(__file__))
PYTHON = sys.executable
L2H = os.path.join(ROOT, "l2h.py")
OUTPUT_DIR = os.path.join(ROOT, "讲义输出")


class App:
    def __init__(self, root):
        self.root = root
        self.proc = None
        self.msg_queue = queue.Queue()
        root.title("录播课转讲义工具")
        root.geometry("680x520")
        root.minsize(560, 440)

        pad = {"padx": 10, "pady": 6}
        frm = ttk.Frame(root)
        frm.pack(fill="both", expand=True, padx=12, pady=10)

        # 输入区
        ttk.Label(frm, text="视频来源（网址 或 本地文件路径）:").grid(
            row=0, column=0, sticky="w", **pad)
        self.src_var = tk.StringVar()
        src_entry = ttk.Entry(frm, textvariable=self.src_var)
        src_entry.grid(row=1, column=0, sticky="we", **pad)
        ttk.Button(frm, text="浏览...", command=self.browse).grid(
            row=1, column=1, padx=(0, 10), pady=6)
        frm.columnconfigure(0, weight=1)

        # 课程名 + 引擎
        ttk.Label(frm, text="课程名（留空自动按日期命名）:").grid(
            row=2, column=0, sticky="w", **pad)
        self.name_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.name_var).grid(
            row=3, column=0, sticky="we", **pad)

        ttk.Label(frm, text="转写引擎:").grid(row=2, column=1, sticky="w", **pad)
        self.engine_var = tk.StringVar(value="local")
        eng = ttk.Combobox(frm, textvariable=self.engine_var, width=14,
                           state="readonly", values=["local", "cloud"])
        eng.grid(row=3, column=1, sticky="w", padx=10, pady=6)

        # 开始按钮
        self.start_btn = ttk.Button(frm, text="开始转换", command=self.start)
        self.start_btn.grid(row=4, column=0, columnspan=2, pady=10)

        # 进度条
        self.progress = ttk.Progressbar(frm, mode="indeterminate")
        self.progress.grid(row=5, column=0, columnspan=2, sticky="we", **pad)

        # 日志
        ttk.Label(frm, text="运行日志:").grid(row=6, column=0, sticky="w", **pad)
        self.log_text = tk.Text(frm, height=14, state="disabled",
                                font=("Microsoft YaHei", 9), wrap="word")
        self.log_text.grid(row=7, column=0, columnspan=2, sticky="nsew", **pad)
        frm.rowconfigure(7, weight=1)

        # 完成按钮
        btn_frm = ttk.Frame(frm)
        btn_frm.grid(row=8, column=0, columnspan=2, pady=6)
        self.open_pdf_btn = ttk.Button(btn_frm, text="打开 PDF",
                                       command=self.open_pdf, state="disabled")
        self.open_pdf_btn.pack(side="left", padx=6)
        self.open_dir_btn = ttk.Button(btn_frm, text="打开输出文件夹",
                                       command=self.open_dir, state="disabled")
        self.open_dir_btn.pack(side="left", padx=6)

        self.workdir = None
        self.pdf_path = None
        self.poll_queue()

    # ---------------- 动作
    def browse(self):
        path = filedialog.askopenfilename(title="选择录播课视频文件", parent=self.root,
                                          filetypes=[("视频文件", "*.mp4 *.mkv *.flv *.avi *.mov *.wmv *.ts *.webm"),
                                                     ("音频文件", "*.mp3 *.wav *.m4a *.aac"),
                                                     ("所有文件", "*.*")])
        if path:
            self.src_var.set(path)

    def start(self):
        src = self.src_var.get().strip().strip('"')
        if not src:
            messagebox.showwarning("提示", "请先输入视频网址或选择本地视频文件", parent=self.root)
            return
        if not (src.startswith("http://") or src.startswith("https://")) \
                and not os.path.exists(src):
            messagebox.showerror("错误", "本地文件不存在:\n%s" % src, parent=self.root)
            return
        cmd = [PYTHON, L2H, "run", src, "--engine", self.engine_var.get()]
        name = self.name_var.get().strip()
        if name:
            cmd += ["--name", name]
        self.log_clear()
        self.log("开始处理: %s\n" % src)
        self.start_btn.config(state="disabled")
        self.open_pdf_btn.config(state="disabled")
        self.open_dir_btn.config(state="disabled")
        self.progress.start(12)
        self.proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=self.read_output, daemon=True).start()

    def read_output(self):
        for raw in iter(self.proc.stdout.readline, b""):
            try:
                line = raw.decode("utf-8")
            except UnicodeDecodeError:
                line = raw.decode("gbk", "replace")
            self.msg_queue.put(line.rstrip())
        self.proc.wait()
        self.msg_queue.put("__DONE__%d" % self.proc.returncode)

    # ---------------- 日志与状态
    def poll_queue(self):
        try:
            while True:
                item = self.msg_queue.get_nowait()
                if isinstance(item, str) and item.startswith("__DONE__"):
                    self.on_done(int(item[len("__DONE__"):]))
                else:
                    self.log(item)
                    if "全部完成" in item:
                        self.locate_outputs()
        except queue.Empty:
            pass
        self.root.after(200, self.poll_queue)

    def on_done(self, code):
        self.progress.stop()
        self.start_btn.config(state="normal")
        if code == 0 and self.pdf_path:
            self.log("\n✅ 转换完成！")
            if self.workdir and os.path.isdir(self.workdir):
                self.log("保存位置: %s" % self.workdir)
                os.startfile(self.workdir)  # 自动打开输出文件夹
            self.open_pdf_btn.config(state="normal")
            self.open_dir_btn.config(state="normal")
        else:
            self.log("\n❌ 处理失败或被中断，请看上方日志。"
                     "\n（本地转写 1 小时课程约需 20-60 分钟，请勿过早关闭）")
            self.open_dir_btn.config(state="normal")

    def locate_outputs(self):
        """从日志推断输出目录。"""
        # l2h.py 会打印 "课程: xxx\n输出目录: <path>" 和 "PDF 已生成 -> handout.pdf"
        content = self.log_text.get("1.0", "end")
        for line in content.splitlines():
            if "输出目录: " in line:
                self.workdir = line.split("输出目录: ", 1)[1].strip()
            if "PDF 已生成" in line and self.workdir:
                self.pdf_path = os.path.join(self.workdir, "handout.pdf")

    def open_pdf(self):
        if self.pdf_path and os.path.exists(self.pdf_path):
            os.startfile(self.pdf_path)
        else:
            messagebox.showinfo("提示", "未找到 PDF 文件", parent=self.root)

    def open_dir(self):
        target = self.workdir or OUTPUT_DIR
        if os.path.isdir(target):
            os.startfile(target)
        else:
            os.startfile(OUTPUT_DIR)

    def log(self, text):
        self.log_text.config(state="normal")
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")
        self.log_text.config(state="disabled")

    def log_clear(self):
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except Exception:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
