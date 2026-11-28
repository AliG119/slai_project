"""Native desktop workbench. Only the Python standard library is required."""
from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable


BG = "#f3f5f4"
CARD = "#ffffff"
INK = "#192f3b"
MUTED = "#64757b"
NAVY = "#142c38"
TEAL = "#087f78"
LINE = "#dbe4e3"
GOLD = "#a56b15"
RED = "#ad4141"
FONT = "Microsoft YaHei UI"

DECISIONS = {
    "APPROVED": ("同意退款", TEAL),
    "WAITING_RETURN": ("等待退货", "#286c9b"),
    "NEED_EVIDENCE": ("需要补证", GOLD),
    "REJECTED": ("驳回申请", RED),
    "MANUAL_REVIEW": ("转人工复核", GOLD),
    "WARRANTY_REPLACEMENT": ("质保换新 / 补发", "#6160a0"),
}
REASONS = {"七天无理由": "no_reason", "质量问题": "quality", "缺件 / 漏发": "missing"}
REQUEST_TYPES = {"退货退款": "return_refund", "仅退款": "refund_only"}


def pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def decision_label(code: str) -> str:
    return DECISIONS.get(code, (code or "尚未判定", MUTED))[0]


class AgentApp:
    """Desktop UI over the service API; the Tk thread never waits on a model."""

    def __init__(self, service: Any, root: tk.Tk | None = None):
        self.service = service
        self.root = root or tk.Tk()
        self.root.title("SLAI · 小店售后决策工作台")
        width = min(1380, self.root.winfo_screenwidth() - 48)
        height = min(930, self.root.winfo_screenheight() - 80)
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(min(1120, width), min(760, height))
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.current_result: dict | None = None
        self.records: list[dict] = []
        self.record_map: dict[str, dict] = {}
        self.review_map: dict[str, dict] = {}
        self.request_ids: dict[str, str] = {}
        self.action_buttons: list[ttk.Button] = []
        self.data = self.service.bootstrap()
        self.orders: dict[str, dict] = {}
        self.buyers: dict[str, dict] = {}
        self.scenarios: dict[str, dict] = {}
        self.sku_labels: dict[str, str] = {}
        self._styles()
        self._build()
        self._reload(self.data)
        self.root.after(120, self._poll)

    def _styles(self) -> None:
        self.root.option_add("*Font", (FONT, 10))
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 10))
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TLabel", background=BG, foreground=INK, font=(FONT, 10))
        style.configure("Card.TLabel", background=CARD)
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=(FONT, 9))
        style.configure("Section.TLabel", background=CARD, foreground=INK, font=(FONT, 12, "bold"))
        style.configure("TButton", padding=(12, 7), font=(FONT, 10), background="#edf2f1", foreground=INK, borderwidth=0)
        style.map("TButton", background=[("active", "#dbe8e6"), ("disabled", "#edf0ef")], foreground=[("disabled", "#8e9b9d")])
        style.configure("Primary.TButton", foreground="white", background=TEAL, padding=(15, 10), font=(FONT, 10, "bold"))
        style.map("Primary.TButton", background=[("active", "#06655f"), ("disabled", "#a4bebb")], foreground=[("disabled", "white")])
        style.configure("Danger.TButton", foreground=RED)
        style.configure("TEntry", fieldbackground="white", bordercolor=LINE, padding=6)
        style.configure("TCombobox", fieldbackground="white", background="#f2f6f5", bordercolor=LINE, padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", "white")], foreground=[("readonly", INK)])
        style.configure("TCheckbutton", background=CARD, foreground=INK, padding=(0, 5))
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background="#e7eeec", foreground=MUTED, padding=(18, 10), borderwidth=0)
        style.map("TNotebook.Tab", background=[("selected", CARD)], foreground=[("selected", TEAL)])
        style.configure("Treeview", font=(FONT, 10), rowheight=34, background=CARD, fieldbackground=CARD, foreground=INK, bordercolor=LINE)
        style.configure("Treeview.Heading", font=(FONT, 10, "bold"), background="#e9efed", foreground=INK, padding=8)
        style.map("Treeview", background=[("selected", "#d9efea")], foreground=[("selected", INK)])
        style.configure("Horizontal.TProgressbar", troughcolor="#e7eeec", background=TEAL, borderwidth=0, thickness=3)

    def _build(self) -> None:
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)
        self.sidebar = tk.Frame(self.root, bg=NAVY, width=195)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        tk.Label(self.sidebar, text="SLAI", font=("Segoe UI", 28, "bold"), bg=NAVY, fg="white", anchor="w").pack(fill="x", padx=25, pady=(29, 0))
        tk.Label(self.sidebar, text="小店售后决策助手", font=(FONT, 11), bg=NAVY, fg="#9cc5c2", anchor="w").pack(fill="x", padx=25, pady=(3, 33))
        self.nav_buttons: list[tk.Button] = []
        for index, label in enumerate(("01   售后工作台", "02   人工复核", "03   处理记录", "04   店铺规则")):
            button = tk.Button(self.sidebar, text=label, font=(FONT, 11), relief="flat", bd=0, anchor="w", padx=24, pady=15, cursor="hand2", bg=NAVY, fg="#bdd0d7", activebackground="#234551", activeforeground="white", command=lambda i=index: self._navigate(i))
            button.pack(fill="x", pady=2)
            self.nav_buttons.append(button)
        bottom = tk.Frame(self.sidebar, bg=NAVY)
        bottom.pack(side="bottom", fill="x", padx=20, pady=24)
        tk.Label(bottom, text="本地模拟订单系统", font=(FONT, 9, "bold"), bg=NAVY, fg="#b6d9d4", anchor="w").pack(fill="x")
        tk.Label(bottom, text="演示数据 · 不触发真实打款\n规则判定 · 全过程可追溯", font=(FONT, 9), bg=NAVY, fg="#91acb8", anchor="w", justify="left", pady=10).pack(fill="x")
        tk.Button(bottom, text="导入 JSON 数据", bg="#24444f", fg="white", activebackground="#315761", activeforeground="white", relief="flat", pady=9, cursor="hand2", command=self._import).pack(fill="x", pady=(10, 8))
        tk.Button(bottom, text="重置演示状态", bg=NAVY, fg="#a3bbc4", activebackground="#24444f", activeforeground="white", relief="flat", pady=7, cursor="hand2", command=self._reset).pack(fill="x")
        content = ttk.Frame(self.root, padding=(22, 20, 22, 10))
        content.grid(row=0, column=1, sticky="nsew")
        content.columnconfigure(0, weight=1)
        content.rowconfigure(1, weight=1)
        header = ttk.Frame(content)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="每一笔售后，都有据可依", font=(FONT, 21, "bold")).grid(row=0, column=0, sticky="w")
        self.mode_var = tk.StringVar()
        ttk.Label(header, textvariable=self.mode_var, foreground=MUTED, font=(FONT, 9)).grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Button(header, text="导出当前结果", command=self._export).grid(row=0, column=1, rowspan=2, padx=(10, 0))
        self.notebook = ttk.Notebook(content)
        self.notebook.grid(row=1, column=0, sticky="nsew")
        self.notebook.bind("<<NotebookTabChanged>>", self._nav_changed)
        self.work = ttk.Frame(self.notebook, style="Card.TFrame", padding=16)
        self.manager = ttk.Frame(self.notebook, style="Card.TFrame", padding=18)
        self.history_tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=18)
        self.policy_tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=18)
        for frame, label in ((self.work, "售后工作台"), (self.manager, "人工复核"), (self.history_tab, "处理记录"), (self.policy_tab, "店铺规则")):
            self.notebook.add(frame, text=label)
        self._build_work()
        self._build_manager()
        self._build_history()
        self._build_policy()
        footer = ttk.Frame(content)
        footer.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        footer.columnconfigure(0, weight=1)
        self.status_var = tk.StringVar(value="就绪 · 选择示例或修改申请，然后执行判定")
        ttk.Label(footer, textvariable=self.status_var, foreground=MUTED, font=(FONT, 9)).grid(row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(footer, mode="indeterminate", length=120)
        self.progress.grid(row=0, column=1)
        self._navigate(0)

    def _build_work(self) -> None:
        self.work.columnconfigure(0, weight=1)
        self.work.rowconfigure(2, weight=1)
        scenario_row = ttk.Frame(self.work, style="Card.TFrame")
        scenario_row.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        scenario_row.columnconfigure(1, weight=1)
        ttk.Label(scenario_row, text="演示场景", style="Section.TLabel").grid(row=0, column=0, padx=(0, 14))
        self.scenario_var = tk.StringVar()
        self.scenario_combo = ttk.Combobox(scenario_row, textvariable=self.scenario_var, state="readonly")
        self.scenario_combo.grid(row=0, column=1, sticky="ew")
        self.scenario_combo.bind("<<ComboboxSelected>>", lambda _: self._load_scenario())
        ttk.Button(scenario_row, text="重新载入场景", command=self._load_scenario).grid(row=0, column=2, padx=(10, 0))
        self.scenario_note = tk.StringVar()
        ttk.Label(self.work, textvariable=self.scenario_note, style="Muted.TLabel", wraplength=940).grid(row=1, column=0, sticky="w", pady=(2, 15))
        columns = ttk.Frame(self.work, style="Card.TFrame")
        columns.grid(row=2, column=0, sticky="nsew")
        columns.columnconfigure(1, weight=1)
        columns.rowconfigure(0, weight=1)
        form_shell = ttk.Frame(columns, style="Card.TFrame", width=365)
        form_shell.grid(row=0, column=0, sticky="nsew", padx=(0, 18))
        form_shell.columnconfigure(0, weight=1)
        form_shell.rowconfigure(0, weight=1)
        form_shell.grid_propagate(False)
        self.form_canvas = tk.Canvas(form_shell, bg=CARD, highlightthickness=0, width=345)
        self.form_canvas.grid(row=0, column=0, sticky="nsew")
        form_scroll = ttk.Scrollbar(form_shell, orient="vertical", command=self.form_canvas.yview)
        form_scroll.grid(row=0, column=1, sticky="ns")
        self.form_canvas.configure(yscrollcommand=form_scroll.set)
        form = ttk.Frame(self.form_canvas, style="Card.TFrame", padding=(0, 0, 7, 6))
        form_window = self.form_canvas.create_window((0, 0), window=form, anchor="nw")
        form.bind("<Configure>", lambda _: self.form_canvas.configure(scrollregion=self.form_canvas.bbox("all")))
        self.form_canvas.bind("<Configure>", lambda event: self.form_canvas.itemconfigure(form_window, width=event.width))
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="售后申请", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 9))
        self.order_var, self.item_var = tk.StringVar(), tk.StringVar()
        self.quantity_var = tk.StringVar(value="1")
        self.date_var = tk.StringVar(value=date.today().isoformat())
        self.reason_var = tk.StringVar(value="七天无理由")
        self.type_var = tk.StringVar(value="退货退款")
        self.amount_var = tk.StringVar()
        self.evidence_var = tk.BooleanVar(value=False)
        self.received_var = tk.BooleanVar(value=False)
        ttk.Label(form, text="订单编号", style="Muted.TLabel").grid(row=1, column=0, columnspan=2, sticky="w")
        self.order_combo = ttk.Combobox(form, textvariable=self.order_var, state="readonly", width=31)
        self.order_combo.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(3, 9))
        self.order_combo.bind("<<ComboboxSelected>>", lambda _: self._order_changed())
        ttk.Label(form, text="申请商品", style="Muted.TLabel").grid(row=3, column=0, columnspan=2, sticky="w")
        self.item_combo = ttk.Combobox(form, textvariable=self.item_var, state="readonly", width=31)
        self.item_combo.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(3, 9))
        self.item_combo.bind("<<ComboboxSelected>>", lambda _: self._show_order())
        ttk.Label(form, text="数量", style="Muted.TLabel").grid(row=5, column=0, sticky="w")
        ttk.Label(form, text="申请日期  YYYY-MM-DD", style="Muted.TLabel").grid(row=5, column=1, sticky="w", padx=(10, 0))
        ttk.Entry(form, textvariable=self.quantity_var, width=10).grid(row=6, column=0, sticky="ew", pady=(3, 9))
        ttk.Entry(form, textvariable=self.date_var, width=19).grid(row=6, column=1, sticky="ew", padx=(10, 0), pady=(3, 9))
        ttk.Label(form, text="售后原因", style="Muted.TLabel").grid(row=7, column=0, sticky="w")
        ttk.Label(form, text="申请类型", style="Muted.TLabel").grid(row=7, column=1, sticky="w", padx=(10, 0))
        ttk.Combobox(form, textvariable=self.reason_var, values=list(REASONS), state="readonly", width=13).grid(row=8, column=0, sticky="ew", pady=(3, 9))
        ttk.Combobox(form, textvariable=self.type_var, values=list(REQUEST_TYPES), state="readonly", width=14).grid(row=8, column=1, sticky="ew", padx=(10, 0), pady=(3, 9))
        ttk.Label(form, text="买家期望退款金额（留空则按规则核算）", style="Muted.TLabel").grid(row=9, column=0, columnspan=2, sticky="w")
        ttk.Entry(form, textvariable=self.amount_var).grid(row=10, column=0, columnspan=2, sticky="ew", pady=(3, 7))
        ttk.Checkbutton(form, text="已提供有效凭证（模拟核验结果）", variable=self.evidence_var).grid(row=11, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(form, text="退回商品已验收入库", variable=self.received_var).grid(row=12, column=0, columnspan=2, sticky="w")
        ttk.Label(form, text="买家说明 / 补充信息", style="Muted.TLabel").grid(row=13, column=0, columnspan=2, sticky="w", pady=(7, 3))
        self.message = tk.Text(form, height=3, width=30, wrap="word", bg="#f7f9f8", fg=INK, relief="solid", bd=1, highlightthickness=0, padx=8, pady=7, font=(FONT, 10))
        self.message.grid(row=14, column=0, columnspan=2, sticky="ew")
        run = ttk.Button(form, text="执行判定  →", style="Primary.TButton", command=self._process)
        run.grid(row=15, column=0, columnspan=2, sticky="ew", pady=(15, 7))
        supplement = ttk.Button(form, text="补证后重新判定", command=self._supplement)
        supplement.grid(row=16, column=0, columnspan=2, sticky="ew")
        new_claim = ttk.Button(form, text="新建同类申请", command=self._new_identical_request)
        new_claim.grid(row=17, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        self.action_buttons.extend((run, supplement, new_claim))
        ttk.Label(form, text="相同内容重试复用申请编号，防止重复退款。\n需处理下一件商品，请新建同类申请。\n所有金额均由确定性计算工具核算。", style="Muted.TLabel", justify="left").grid(row=18, column=0, columnspan=2, sticky="w", pady=(10, 0))
        def bind_wheel(widget):
            if not isinstance(widget, (tk.Text, ttk.Combobox)):
                widget.bind("<MouseWheel>", self._scroll_form)
            for child in widget.winfo_children():
                bind_wheel(child)
        bind_wheel(form)
        self.form_canvas.bind("<MouseWheel>", self._scroll_form)
        result_area = ttk.Frame(columns, style="Card.TFrame")
        result_area.grid(row=0, column=1, sticky="nsew")
        result_area.columnconfigure(0, weight=1)
        result_area.rowconfigure(1, weight=1)
        summary = tk.Frame(result_area, bg="#edf6f2", padx=17, pady=15)
        summary.grid(row=0, column=0, sticky="ew", pady=(0, 13))
        summary.columnconfigure(0, weight=1)
        self.decision_var = tk.StringVar(value="等待售后申请")
        self.amount_title_var = tk.StringVar(value="规则核算金额")
        self.refund_var = tk.StringVar(value="¥ —")
        self.decision_label = tk.Label(summary, textvariable=self.decision_var, font=(FONT, 17, "bold"), fg=TEAL, bg="#edf6f2", anchor="w")
        self.decision_label.grid(row=0, column=0, sticky="w")
        tk.Label(summary, textvariable=self.amount_title_var, fg=MUTED, bg="#edf6f2", font=(FONT, 9)).grid(row=0, column=1, sticky="e")
        tk.Label(summary, textvariable=self.refund_var, fg=INK, bg="#edf6f2", font=("Segoe UI", 23, "bold")).grid(row=1, column=1, sticky="e")
        self.case_var = tk.StringVar(value="读取数据 → 规则推理 → 工具调用 → 状态写入")
        tk.Label(summary, textvariable=self.case_var, fg=MUTED, bg="#edf6f2", font=(FONT, 9), anchor="w", wraplength=360, justify="left").grid(row=1, column=0, sticky="w", padx=(0, 10))
        self.result_tabs = ttk.Notebook(result_area)
        self.result_tabs.grid(row=1, column=0, sticky="nsew")
        self.result_text = self._text_tab(self.result_tabs, "判定结果")
        self.order_text = self._text_tab(self.result_tabs, "订单与买家")
        self.trace_text = self._text_tab(self.result_tabs, "工具调用")
        self.state_text = self._text_tab(self.result_tabs, "状态变化")
        self._set_text(self.result_text, "选择左上角演示场景，即可载入完整申请。\n\n执行判定后，这里会展示处理建议、退款金额、引用规则和下一步操作。\n\n也可以修改数量、日期、售后原因或收货状态，现场验证不同分支。")
        self.result_tabs.select(0)

    def _text_tab(self, notebook: ttk.Notebook, label: str) -> tk.Text:
        frame = ttk.Frame(notebook, style="Card.TFrame")
        notebook.add(frame, text=label)
        return self._text_area(frame)

    def _text_area(self, parent: tk.Widget, height: int | None = None) -> tk.Text:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        options = {"height": height} if height else {}
        text = tk.Text(parent, wrap="word", relief="flat", bd=0, padx=16, pady=15, bg=CARD, fg=INK, font=(FONT, 10), spacing1=3, spacing3=6, state="disabled", **options)
        text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=text.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        text.configure(yscrollcommand=scrollbar.set)
        text.tag_configure("heading", font=(FONT, 11, "bold"), foreground=TEAL, spacing1=12, spacing3=6)
        text.tag_configure("muted", foreground=MUTED)
        return text

    @staticmethod
    def _set_text(widget: tk.Text, value: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("end", value)
        widget.configure(state="disabled")
        widget.yview_moveto(0)

    def _build_manager(self) -> None:
        self.manager.columnconfigure(0, weight=1)
        self.manager.rowconfigure(2, weight=1)
        ttk.Label(self.manager, text="人工复核队列", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(self.manager, text="风险信号只触发复核；复核通过后仍需满足证据、退货验收与金额上限。", style="Muted.TLabel").grid(row=1, column=0, sticky="w", pady=(8, 14))
        pane = ttk.Panedwindow(self.manager, orient="vertical")
        pane.grid(row=2, column=0, sticky="nsew")
        tree_frame = ttk.Frame(pane, style="Card.TFrame")
        self.review_tree = self._tree(tree_frame, (("case", "申请编号", 200), ("order", "订单", 110), ("amount", "核算金额", 90), ("reason", "复核原因", 430)))
        pane.add(tree_frame, weight=1)
        detail = ttk.Frame(pane, style="Card.TFrame")
        self.review_detail = self._text_area(detail, height=8)
        pane.add(detail, weight=2)
        self.review_tree.bind("<<TreeviewSelect>>", self._select_review)
        actions = ttk.Frame(self.manager, style="Card.TFrame")
        actions.grid(row=3, column=0, sticky="ew", pady=(13, 0))
        actions.columnconfigure(1, weight=1)
        ttk.Label(actions, text="复核备注", style="Card.TLabel").grid(row=0, column=0, padx=(0, 10))
        self.review_note_var = tk.StringVar()
        ttk.Entry(actions, textvariable=self.review_note_var).grid(row=0, column=1, sticky="ew", padx=(0, 10))
        approve = ttk.Button(actions, text="复核通过", style="Primary.TButton", command=lambda: self._review("approve"))
        approve.grid(row=0, column=2, padx=(0, 8))
        reject = ttk.Button(actions, text="复核驳回", style="Danger.TButton", command=lambda: self._review("reject"))
        reject.grid(row=0, column=3)
        self.action_buttons.extend((approve, reject))
        self._set_text(self.review_detail, "暂无待复核申请。\n\n运行“高风险买家”等示例后，可在这里填写备注并处理。")

    def _build_history(self) -> None:
        self.history_tab.columnconfigure(0, weight=1)
        self.history_tab.rowconfigure(2, weight=1)
        top = ttk.Frame(self.history_tab, style="Card.TFrame")
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        ttk.Label(top, text="处理记录与审计留痕", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(top, text="刷新记录", command=self._refresh_history).grid(row=0, column=1)
        self.history_count_var = tk.StringVar(value="尚无处理记录")
        ttk.Label(self.history_tab, textvariable=self.history_count_var, style="Muted.TLabel").grid(row=1, column=0, sticky="w", pady=(8, 14))
        pane = ttk.Panedwindow(self.history_tab, orient="vertical")
        pane.grid(row=2, column=0, sticky="nsew")
        tree_frame = ttk.Frame(pane, style="Card.TFrame")
        self.history_tree = self._tree(tree_frame, (("case", "申请编号", 220), ("order", "订单", 120), ("decision", "处理结论", 150), ("refund", "核算金额", 110), ("time", "处理时间", 220)))
        pane.add(tree_frame, weight=1)
        detail = ttk.Frame(pane, style="Card.TFrame")
        self.history_detail = self._text_area(detail, height=9)
        pane.add(detail, weight=2)
        self.history_tree.bind("<<TreeviewSelect>>", self._select_history)
        self.history_tree.bind("<Double-1>", self._open_history)
        self._set_text(self.history_detail, "选择一条记录查看完整的输入、结果与工具调用过程。\n双击记录可回到工作台查看。")

    def _tree(self, parent: ttk.Frame, columns: tuple) -> ttk.Treeview:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        tree = ttk.Treeview(parent, columns=[c[0] for c in columns], show="headings", selectmode="browse")
        for key, label, width in columns:
            tree.heading(key, text=label)
            tree.column(key, width=width, minwidth=65, stretch=True)
        tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=scrollbar.set)
        return tree

    def _build_policy(self) -> None:
        self.policy_tab.columnconfigure(0, weight=1)
        self.policy_tab.rowconfigure(2, weight=1)
        ttk.Label(self.policy_tab, text="店铺售后与风控规则", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(self.policy_tab, text="本项目使用可配置的演示业务规则；退款计算、风险判断和状态写入均保留依据。", style="Muted.TLabel").grid(row=1, column=0, sticky="w", pady=(8, 14))
        area = ttk.Frame(self.policy_tab, style="Card.TFrame")
        area.grid(row=2, column=0, sticky="nsew")
        self.policy_text = self._text_area(area)

    def _navigate(self, index: int) -> None:
        self.notebook.select(index)
        self._highlight_nav(index)

    def _nav_changed(self, _event=None) -> None:
        self._highlight_nav(self.notebook.index("current"))

    def _highlight_nav(self, index: int) -> None:
        for number, button in enumerate(self.nav_buttons):
            button.configure(bg="#234b55" if number == index else NAVY, fg="white" if number == index else "#bdd0d7")

    def _reload(self, data: dict | None = None) -> None:
        self.data = data if data is not None else self.service.bootstrap()
        self.orders = {item["id"]: item for item in self.data.get("orders", [])}
        self.buyers = {item["id"]: item for item in self.data.get("buyers", [])}
        self.scenarios = {f"{item.get('id', '')}  {item['title']}": item for item in self.data.get("scenarios", [])}
        self.order_combo.configure(values=list(self.orders))
        self.scenario_combo.configure(values=list(self.scenarios))
        mode = self.data.get("mode", "offline")
        self.mode_var.set(f"{'本地规则模式 · 无需 API Key' if mode == 'offline' else '大模型工具调用模式'}    /    Python 3.10    /    模拟订单系统")
        policy = self.data.get("policy", {})
        rules = self._rules()
        policy_lines = ["演示业务规则", "", str(policy.get("description", "所有金额通过确定性代码核算，处理过程可回溯。")), ""]
        for rule in rules:
            policy_lines.extend([f"{rule.get('id', '')}  ·  {rule.get('title', '')}", str(rule.get("text", rule.get("description", ""))), ""])
        policy_lines.extend(["完整配置", pretty(policy)])
        self._set_text(self.policy_text, "\n".join(policy_lines))
        if self.scenarios:
            self.scenario_var.set(next(iter(self.scenarios)))
            self._load_scenario()
        elif self.orders:
            self.order_var.set(next(iter(self.orders)))
            self._order_changed()
        self._refresh_history()

    def _rules(self, policy: dict | None = None) -> list[dict]:
        rules = (policy if policy is not None else self.data.get("policy", {})).get("rules", [])
        if isinstance(rules, dict):
            return [dict(value, id=key) if isinstance(value, dict) else {"id": key, "text": value} for key, value in rules.items()]
        return rules

    def _load_scenario(self) -> None:
        scenario = self.scenarios.get(self.scenario_var.get())
        if not scenario:
            return
        self.scenario_note.set(scenario.get("description", "可修改申请字段，验证业务规则。"))
        self._fill_request(scenario.get("request", {}))
        self._clear_result()
        self.status_var.set("场景已载入 · 可修改字段后执行判定")

    def _clear_result(self) -> None:
        self.current_result = None
        self.decision_var.set("等待售后申请")
        self.decision_label.configure(fg=TEAL)
        self.refund_var.set("¥ —")
        self.amount_title_var.set("规则核算金额")
        self.case_var.set("读取数据 → 规则推理 → 工具调用 → 状态写入")
        self._set_text(self.result_text, "场景已载入，点击“执行判定”查看本次处理结果。\n\n可修改数量、日期、售后原因或收货状态，验证不同业务分支。\n\n历史处理结论可在“处理记录”中查看。")
        self._set_text(self.trace_text, "执行判定后展示本次工具调用轨迹。")
        self._set_text(self.state_text, "执行判定后展示处理前后的模拟订单状态。")
        self.result_tabs.select(0)

    def _fill_request(self, request: dict) -> None:
        self.order_var.set(request.get("order_id", next(iter(self.orders), "")))
        self._order_changed()
        sku = request.get("sku")
        for label, value in self.sku_labels.items():
            if value == sku:
                self.item_var.set(label)
                break
        self.quantity_var.set(str(request.get("quantity", 1)))
        self.date_var.set(request.get("as_of", date.today().isoformat()))
        self.reason_var.set(next((key for key, value in REASONS.items() if value == request.get("reason")), "七天无理由"))
        self.type_var.set(next((key for key, value in REQUEST_TYPES.items() if value == request.get("request_type")), "退货退款"))
        self.amount_var.set(str(request["requested_amount"]) if request.get("requested_amount") is not None else "")
        self.evidence_var.set(bool(request.get("evidence", False)))
        self.received_var.set(bool(request.get("return_received", False)))
        self.message.delete("1.0", "end")
        self.message.insert("1.0", request.get("message", ""))
        self._show_order()

    def _order_changed(self) -> None:
        order = self.orders.get(self.order_var.get(), {})
        self.sku_labels = {f"{item.get('name', item['sku'])}  ·  {item['sku']}": item["sku"] for item in order.get("items", [])}
        self.item_combo.configure(values=list(self.sku_labels))
        self.item_var.set(next(iter(self.sku_labels), ""))
        self._show_order()

    def _show_order(self) -> None:
        order = self.orders.get(self.order_var.get(), {})
        buyer = self.buyers.get(order.get("buyer_id", ""), {})
        state = self.data.get("states", {}).get(order.get("id", ""), {})
        lines = ["订单详情", pretty(order), "", "买家近期记录", pretty(buyer), "", "当前模拟订单状态", pretty(state)]
        self._set_text(self.order_text, "\n".join(lines))

    def _scroll_form(self, event) -> str:
        self.form_canvas.yview_scroll(int(-event.delta / 120), "units")
        return "break"

    def _request(self) -> dict:
        try:
            quantity = int(self.quantity_var.get())
        except ValueError:
            raise ValueError("申请数量必须是正整数。") from None
        if quantity <= 0:
            raise ValueError("申请数量必须大于 0。")
        if self.order_var.get() not in self.orders or self.item_var.get() not in self.sku_labels:
            raise ValueError("请选择有效订单和商品。")
        try:
            date.fromisoformat(self.date_var.get().strip())
        except ValueError:
            raise ValueError("申请日期请使用 YYYY-MM-DD 格式。") from None
        return {
            "order_id": self.order_var.get(),
            "sku": self.sku_labels[self.item_var.get()],
            "quantity": quantity,
            "reason": REASONS[self.reason_var.get()],
            "request_type": REQUEST_TYPES[self.type_var.get()],
            "requested_amount": self.amount_var.get().strip() or None,
            "as_of": self.date_var.get().strip(),
            "evidence": self.evidence_var.get(),
            "return_received": self.received_var.get(),
            "message": self.message.get("1.0", "end-1c").strip(),
        }

    def _process(self) -> None:
        if self.busy:
            return
        try:
            request = self._request()
        except (ValueError, KeyError) as exc:
            messagebox.showerror("请检查申请", str(exc), parent=self.root)
            return
        fingerprint = self._request_fingerprint(request)
        request_id = self.request_ids.setdefault(fingerprint, str(uuid.uuid4()))
        self._async(lambda: self.service.process(request, request_id=request_id), self._processed, "正在读取订单、核验规则并写入模拟状态…")

    @staticmethod
    def _request_fingerprint(request: dict) -> str:
        return json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def _new_identical_request(self) -> None:
        if self.busy:
            return
        try:
            request = self._request()
        except (ValueError, KeyError) as exc:
            messagebox.showerror("请检查申请", str(exc), parent=self.root)
            return
        if not messagebox.askyesno("新建同类申请", "这会为当前内容生成新的申请编号，并可能退还下一件商品。\n\n若只是重试当前申请，请使用“执行判定”。\n\n确认创建新的同类申请并执行判定吗？", parent=self.root):
            return
        self.request_ids[self._request_fingerprint(request)] = str(uuid.uuid4())
        self._process()

    def _supplement(self) -> None:
        self.evidence_var.set(True)
        self._process()

    def _processed(self, result: dict) -> None:
        order_id = result.get("request", {}).get("order_id")
        if order_id:
            self.data.setdefault("states", {})[order_id] = result.get("after", {})
        self._show_result(result)
        self._show_order()
        self._refresh_history()
        self.status_var.set(f"处理完成 · {decision_label(result.get('decision', ''))} · 状态与依据已保存")

    def _show_result(self, result: dict) -> None:
        self.current_result = result
        code = result.get("decision", "")
        label, color = DECISIONS.get(code, (code or "已处理", MUTED))
        self.decision_var.set(label)
        self.decision_label.configure(fg=color)
        calculation = result.get("calculation") or {}
        self.refund_var.set(f"¥ {calculation.get('refund_amount', '0.00')}")
        self.amount_title_var.set("本次模拟退款" if code == "APPROVED" else "核算预览 · 暂不打款")
        self.case_var.set(f"申请 {result.get('case_id', '—')}\n{code}")
        lines = ["处理结论", result.get("reason", "—"), "", "下一步操作", result.get("next_action", "—"), "", "风险信号"]
        lines.append("\n".join(f"• {flag}" for flag in result.get("risk_flags", [])) or "未命中复核风险阈值。")
        lines.extend(["", "核验申请", pretty(result.get("request", {})), "", "退款核算明细", pretty(calculation), "", "引用规则"])
        policy = result.get("policy_snapshot")
        if not isinstance(policy, dict):
            policy = next((entry["result"] for entry in result.get("trace", []) if entry.get("tool") == "get_policy" and isinstance(entry.get("result"), dict)), None)
        if isinstance(policy, dict):
            lines.append(f"规则版本：{policy.get('version', result.get('policy_version', '—'))}")
            rules_by_id = {rule.get("id"): rule for rule in self._rules(policy)}
        else:
            lines.append("该历史记录未保存规则文本快照，仅展示当时引用编号。")
            rules_by_id = {}
        for rule_id in result.get("rule_ids", []):
            rule = rules_by_id.get(rule_id, {})
            lines.extend([f"{rule_id}  {rule.get('title', '')}", str(rule.get("text", rule.get("description", ""))), ""])
        if not result.get("rule_ids"):
            lines.append("无规则引用。")
        if result.get("model_note"):
            lines.extend(["", "运行模式", str(result["model_note"])])
        explanation = result.get("model_explanation", result.get("assistant_message"))
        if explanation:
            lines.extend(["", "智能体说明", str(explanation)])
        self._set_text(self.result_text, "\n".join(lines))
        trace_lines = []
        for number, entry in enumerate(result.get("trace", []), 1):
            trace_lines.extend([f"{number:02d}  {entry.get('tool', entry.get('name', '工具调用'))}", "输入", pretty(entry.get("arguments", {})), "输出", pretty(entry.get("result", entry.get("output", {}))), ""])
        self._set_text(self.trace_text, "\n".join(trace_lines) or "当前记录没有工具调用轨迹。")
        self._set_text(self.state_text, "处理前\n" + pretty(result.get("before", {})) + "\n\n处理后\n" + pretty(result.get("after", {})) + "\n\n只有最终获批的模拟退款才会计入已退金额。")
        self.result_tabs.select(0)

    def _refresh_history(self) -> None:
        if self.busy:
            self.status_var.set("申请正在处理中，完成后会自动刷新记录。")
            return
        try:
            self.records = self.service.history()
        except Exception as exc:
            self.status_var.set(f"读取处理记录失败：{exc}")
            return
        self.history_tree.delete(*self.history_tree.get_children())
        self.review_tree.delete(*self.review_tree.get_children())
        self.record_map.clear()
        self.review_map.clear()
        for index, record in enumerate(self.records):
            row_id = f"record-{index}"
            self.record_map[row_id] = record
            request = record.get("request", {})
            amount = (record.get("calculation") or {}).get("refund_amount", "0.00")
            created_at = record.get("created_at", record.get("timestamp", "—"))
            try:
                created_at = datetime.fromisoformat(created_at).astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
            except (TypeError, ValueError):
                pass
            label = decision_label(record.get("decision", "")) + (" · 已复核" if record.get("review") else "")
            self.history_tree.insert("", "end", iid=row_id, values=(record.get("case_id", "—"), request.get("order_id", record.get("order_id", "—")), label, f"¥ {amount}", created_at))
            if record.get("decision") == "MANUAL_REVIEW" and not record.get("review"):
                self.review_map[row_id] = record
                self.review_tree.insert("", "end", iid=row_id, values=(record.get("case_id", "—"), request.get("order_id", "—"), f"¥ {amount}", record.get("reason", "—")))
        self.history_count_var.set(f"共 {len(self.records)} 条处理记录 · {len(self.review_map)} 条待人工复核 · 双击记录可查看判定")
        if not self.review_map:
            self._set_text(self.review_detail, "暂无待人工复核申请。\n\n运行高风险场景后，可在这里填写复核备注并处理。")

    def _select_history(self, _event=None) -> None:
        selection = self.history_tree.selection()
        if selection and selection[0] in self.record_map:
            record = self.record_map[selection[0]]
            self.current_result = record
            self._set_text(self.history_detail, pretty(record))

    def _open_history(self, _event=None) -> None:
        selection = self.history_tree.selection()
        if selection and selection[0] in self.record_map:
            result = self.record_map[selection[0]]
            self._fill_request(result.get("request", {}))
            self._show_result(result)
            self._navigate(0)

    def _select_review(self, _event=None) -> None:
        selection = self.review_tree.selection()
        if selection and selection[0] in self.review_map:
            result = self.review_map[selection[0]]
            self.current_result = result
            self._set_text(self.review_detail, "复核依据\n" + result.get("reason", "") + "\n\n申请与风险信号\n" + pretty({"request": result.get("request", {}), "risk_flags": result.get("risk_flags", []), "calculation": result.get("calculation", {}), "rule_ids": result.get("rule_ids", [])}))

    def _review(self, action: str) -> None:
        if self.busy:
            return
        selection = self.review_tree.selection()
        if not selection or selection[0] not in self.review_map:
            messagebox.showinfo("选择申请", "请先选择一条待复核申请。", parent=self.root)
            return
        note = self.review_note_var.get().strip()
        if not note:
            messagebox.showinfo("填写备注", "请填写复核依据或处理备注，便于审计追溯。", parent=self.root)
            return
        case_id = self.review_map[selection[0]]["case_id"]
        self._async(lambda: self.service.review(case_id, action, note), self._reviewed, "正在复核并更新模拟订单状态…")

    def _reviewed(self, result: dict) -> None:
        self.review_note_var.set("")
        self._processed(result)
        self._navigate(0)

    def _import(self) -> None:
        if self.busy:
            return
        path = filedialog.askopenfilename(parent=self.root, title="导入订单、买家与场景 JSON", filetypes=[("JSON 数据", "*.json"), ("所有文件", "*.*")])
        if path:
            if not messagebox.askyesno("替换业务数据", "导入将替换全部本地订单、买家和演示场景，同时清空处理历史、复核记录及已退金额。\n\n如需保留当前结果，请先导出。确认继续导入吗？", parent=self.root):
                return
            def operation():
                self.service.import_dataset(path)
                return self.service.bootstrap()
            self._async(operation, self._imported, "正在校验并导入业务数据…")

    def _imported(self, data: dict) -> None:
        self.request_ids.clear()
        self._reload(data)
        self.current_result = None
        self.decision_var.set("数据已导入")
        self.refund_var.set("¥ —")
        self.case_var.set("请选择申请并执行判定")
        self._set_text(self.result_text, "业务数据已导入。\n\n选择订单或演示场景，然后执行判定。")
        self._set_text(self.trace_text, "")
        self._set_text(self.state_text, "")
        self.status_var.set("数据导入完成 · 可在工作台选择订单进行验证")
        self._navigate(0)

    def _reset(self) -> None:
        if self.busy:
            return
        if not messagebox.askyesno("重置演示状态", "将清空本地处理记录和已退金额，并恢复内置示例数据。是否继续？", parent=self.root):
            return
        def operation():
            self.service.reset_demo()
            return self.service.bootstrap()
        self._async(operation, self._reset_done, "正在恢复演示数据…")

    def _reset_done(self, data: dict) -> None:
        self._imported(data)
        self.decision_var.set("等待售后申请")
        self.status_var.set("演示数据和处理状态已重置")

    def _export(self) -> None:
        if self.current_result is None:
            messagebox.showinfo("暂无结果", "请先执行判定或在处理记录中选择一条记录。", parent=self.root)
            return
        filename = str(self.current_result.get("case_id", "decision")) + ".json"
        path = filedialog.asksaveasfilename(parent=self.root, title="导出完整处理结果", defaultextension=".json", initialfile=filename, filetypes=[("JSON 结果", "*.json")])
        if path:
            try:
                Path(path).write_text(pretty(self.current_result) + "\n", encoding="utf-8")
            except OSError as exc:
                messagebox.showerror("导出失败", str(exc), parent=self.root)
                return
            self.status_var.set(f"结果已导出：{path}")

    def _async(self, operation: Callable, callback: Callable, status: str) -> None:
        if self.busy:
            return
        self.busy = True
        for button in self.action_buttons:
            button.configure(state="disabled")
        self.status_var.set(status)
        self.progress.start(15)
        def run():
            try:
                self.events.put((True, callback, operation()))
            except Exception as exc:
                self.events.put((False, callback, exc))
        threading.Thread(target=run, name="slai-service", daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                success, callback, value = self.events.get_nowait()
                self.busy = False
                self.progress.stop()
                for button in self.action_buttons:
                    button.configure(state="normal")
                if success:
                    try:
                        callback(value)
                    except Exception as exc:
                        self.status_var.set(f"显示结果失败：{exc}")
                        messagebox.showerror("显示结果失败", str(exc), parent=self.root)
                else:
                    self.status_var.set(f"处理失败：{value}")
                    messagebox.showerror("处理失败", str(value), parent=self.root)
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    def close(self) -> None:
        if self.busy and not messagebox.askyesno("正在处理申请", "当前申请仍在处理中。确定关闭工作台吗？", parent=self.root):
            return
        self.root.destroy()


def main(service: Any, smoke_test: bool = False) -> None:
    app = AgentApp(service)
    if smoke_test:
        app.root.after(500, app.root.destroy)
    app.root.mainloop()
