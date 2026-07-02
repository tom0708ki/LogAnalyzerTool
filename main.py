from __future__ import annotations

import queue
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, List

import pandas as pd
import tkinter as tk
from tkinter import filedialog, ttk


SUPPORTED_EXTENSIONS = {".txt", ".log", ".csv"}
PREVIEW_LINE_LIMIT = 150
PREVIEW_CHAR_LIMIT = 320
MAX_SEARCH_RESULTS = 50000
LOG_LEVELS = ("ERROR", "WARNING", "INFO", "DEBUG", "CRITICAL")

TIMESTAMP_PATTERNS = [
    re.compile(r"(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d{1,6})?)"),
    re.compile(r"(?P<ts>\d{4}/\d{2}/\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d{1,6})?)"),
    re.compile(r"(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2})"),
    re.compile(r"(?P<ts>\d{4}/\d{2}/\d{2}[ T]\d{2}:\d{2})"),
    re.compile(r"(?P<ts>\d{2}:\d{2}:\d{2})"),
]

TIMESTAMP_FORMATS = [
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y/%m/%d %H:%M:%S.%f",
    "%Y/%m/%dT%H:%M:%S.%f",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%dT%H:%M",
    "%H:%M:%S",
]

LEVEL_PATTERN = re.compile(
    r"\b(ERROR|ERR|WARNING|WARN|INFO|DEBUG|TRACE|CRITICAL|FATAL)\b",
    re.IGNORECASE,
)


@dataclass
class SearchHit:
    file_name: str
    line_number: int
    level: str
    timestamp: str
    matched_keywords: str
    content: str


@dataclass
class AnalysisResult:
    file_count: int = 0
    line_count: int = 0
    searched_keywords: list[str] = field(default_factory=list)
    keyword_counts: Counter[str] = field(default_factory=Counter)
    level_counts: Counter[str] = field(default_factory=Counter)
    time_buckets: Counter[str] = field(default_factory=Counter)
    search_hits: List[SearchHit] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    truncated_search_results: bool = False

    def summary_dataframe(self) -> pd.DataFrame:
        rows = [
            {"category": "FILES", "name": "Selected Files", "count": self.file_count},
            {"category": "LINES", "name": "Processed Lines", "count": self.line_count},
        ]
        for level in LOG_LEVELS:
            rows.append(
                {
                    "category": "LEVEL",
                    "name": level,
                    "count": int(self.level_counts.get(level, 0)),
                }
            )
        for keyword in self.searched_keywords:
            rows.append(
                {
                    "category": "KEYWORD",
                    "name": keyword,
                    "count": int(self.keyword_counts.get(keyword, 0)),
                }
            )
        for keyword, count in self.keyword_counts.most_common():
            if keyword in self.searched_keywords:
                continue
            rows.append({"category": "KEYWORD", "name": keyword, "count": int(count)})
        return pd.DataFrame(rows)

    def time_dataframe(self) -> pd.DataFrame:
        rows = [
            {"time_bucket": bucket, "count": int(count)}
            for bucket, count in sorted(self.time_buckets.items())
        ]
        return pd.DataFrame(rows)

    def search_dataframe(self) -> pd.DataFrame:
        rows = [
            {
                "file_name": hit.file_name,
                "line_number": hit.line_number,
                "level": hit.level,
                "timestamp": hit.timestamp,
                "matched_keywords": hit.matched_keywords,
                "content": hit.content,
            }
            for hit in self.search_hits
        ]
        return pd.DataFrame(rows)


class LogAnalyzer:
    def __init__(self, logger: Callable[[str], None] | None = None) -> None:
        self.logger = logger or (lambda message: None)

    def analyze(self, files: Iterable[Path], keywords: list[str]) -> AnalysisResult:
        result = AnalysisResult()
        normalized_keywords = [keyword for keyword in keywords if keyword]
        result.searched_keywords = list(normalized_keywords)
        keyword_patterns = {
            keyword: re.compile(re.escape(keyword), re.IGNORECASE)
            for keyword in normalized_keywords
        }

        file_list = [Path(file_path) for file_path in files]
        result.file_count = len(file_list)
        self.logger(f"解析開始: {result.file_count} ファイル")

        for file_path in file_list:
            try:
                self._analyze_file(file_path, keyword_patterns, result)
            except Exception as exc:  # pragma: no cover - GUI-friendly error path
                error_message = f"{file_path.name}: 読み込み失敗 ({exc})"
                result.errors.append(error_message)
                self.logger(error_message)

        if result.truncated_search_results:
            self.logger(
                f"検索結果が {MAX_SEARCH_RESULTS:,} 行を超えたため、表示用の保存を打ち切りました。"
            )

        self.logger("解析完了")
        return result

    def preview_file(self, file_path: Path) -> str:
        suffix = file_path.suffix.lower()
        if suffix == ".csv":
            return self._preview_csv(file_path)
        return self._preview_text(file_path)

    def _analyze_file(
        self,
        file_path: Path,
        keyword_patterns: dict[str, re.Pattern[str]],
        result: AnalysisResult,
    ) -> None:
        if not file_path.exists():
            raise FileNotFoundError("ファイルが見つかりません")

        self.logger(f"解析中: {file_path.name}")
        file_line_count = 0
        with self._open_text_file(file_path) as handle:
            for line_number, raw_line in enumerate(handle, start=1):
                line = raw_line.rstrip("\n\r")
                result.line_count += 1
                file_line_count += 1
                self._collect_level(line, result)
                self._collect_time_bucket(line, result)
                self._collect_keywords(file_path, line_number, line, keyword_patterns, result)

        self.logger(f"完了: {file_path.name} ({file_line_count:,} 行処理)")

    def _collect_level(self, line: str, result: AnalysisResult) -> None:
        match = LEVEL_PATTERN.search(line)
        if not match:
            return

        raw_level = match.group(1).upper()
        level_aliases = {
            "ERR": "ERROR",
            "WARN": "WARNING",
            "TRACE": "DEBUG",
            "FATAL": "CRITICAL",
        }
        normalized_level = level_aliases.get(raw_level, raw_level)
        result.level_counts[normalized_level] += 1

    def _collect_time_bucket(self, line: str, result: AnalysisResult) -> None:
        parsed = self._extract_datetime(line)
        if not parsed:
            return
        result.time_buckets[parsed] += 1

    def _collect_keywords(
        self,
        file_path: Path,
        line_number: int,
        line: str,
        keyword_patterns: dict[str, re.Pattern[str]],
        result: AnalysisResult,
    ) -> None:
        if not keyword_patterns:
            return

        matched_keywords: list[str] = []
        for keyword, pattern in keyword_patterns.items():
            count = len(pattern.findall(line))
            if count:
                result.keyword_counts[keyword] += count
                matched_keywords.append(keyword)

        if not matched_keywords:
            return

        if len(result.search_hits) < MAX_SEARCH_RESULTS:
            result.search_hits.append(
                SearchHit(
                    file_name=file_path.name,
                    line_number=line_number,
                    level=self._detect_level_value(line),
                    timestamp=self._extract_timestamp_text(line),
                    matched_keywords=", ".join(matched_keywords),
                    content=line[:1000],
                )
            )
        else:
            result.truncated_search_results = True

    def _preview_text(self, file_path: Path) -> str:
        preview_lines: list[str] = []
        with self._open_text_file(file_path) as handle:
            for index, raw_line in enumerate(handle, start=1):
                if index > PREVIEW_LINE_LIMIT:
                    preview_lines.append("... preview truncated ...")
                    break
                line = raw_line.rstrip("\n\r")
                if len(line) > PREVIEW_CHAR_LIMIT:
                    line = f"{line[:PREVIEW_CHAR_LIMIT]}..."
                preview_lines.append(f"{index:>5}: {line}")

        if not preview_lines:
            return "(empty file)"
        return "\n".join(preview_lines)

    def _preview_csv(self, file_path: Path) -> str:
        encodings = ("utf-8-sig", "utf-8", "cp932", "shift_jis", "latin-1")
        last_error: Exception | None = None
        for encoding in encodings:
            try:
                dataframe = pd.read_csv(file_path, dtype=str, encoding=encoding, nrows=30)
                return dataframe.fillna("").to_string(index=False)
            except Exception as exc:  # pragma: no cover - fallback path
                last_error = exc

        raise ValueError(f"CSVプレビュー失敗: {last_error}")

    def _open_text_file(self, file_path: Path):
        encodings = ("utf-8-sig", "utf-8", "cp932", "shift_jis", "latin-1")
        last_error: Exception | None = None
        for encoding in encodings:
            try:
                return file_path.open("r", encoding=encoding, errors="replace")
            except Exception as exc:  # pragma: no cover - fallback path
                last_error = exc
        raise ValueError(f"テキスト読み込み失敗: {last_error}")

    def _extract_datetime(self, line: str) -> str | None:
        timestamp_text = self._extract_timestamp_text(line)
        if not timestamp_text:
            return None

        normalized = timestamp_text.replace(",", ".").replace("T", " ")
        for fmt in TIMESTAMP_FORMATS:
            try:
                parsed = datetime.strptime(normalized, fmt)
                if fmt == "%H:%M:%S":
                    return f"TIME {parsed.strftime('%H:00')}"
                return parsed.strftime("%Y-%m-%d %H:00")
            except ValueError:
                continue
        return timestamp_text

    def _extract_timestamp_text(self, line: str) -> str:
        for pattern in TIMESTAMP_PATTERNS:
            match = pattern.search(line)
            if match:
                return match.group("ts")
        return ""

    def _detect_level_value(self, line: str) -> str:
        match = LEVEL_PATTERN.search(line)
        if not match:
            return ""

        value = match.group(1).upper()
        replacements = {
            "ERR": "ERROR",
            "WARN": "WARNING",
            "TRACE": "DEBUG",
            "FATAL": "CRITICAL",
        }
        return replacements.get(value, value)


class LogAnalyzerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Log Analyzer Tool")
        self.root.geometry("1400x900")
        self.root.minsize(1100, 720)

        self.analyzer = LogAnalyzer(logger=self._queue_log_message)
        self.selected_files: list[Path] = []
        self.analysis_result = AnalysisResult()
        self.message_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.worker_thread: threading.Thread | None = None

        self._build_style()
        self._build_layout()
        self.root.after(150, self._poll_queue)

    def _build_style(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Treeview", rowheight=24)
        style.configure("Header.TLabel", font=("Segoe UI", 12, "bold"))
        style.configure("Error.TLabel", foreground="#b00020")

    def _build_layout(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)
        self.root.rowconfigure(2, weight=1)

        control_frame = ttk.Frame(self.root, padding=12)
        control_frame.grid(row=0, column=0, sticky="ew")
        control_frame.columnconfigure(1, weight=1)

        ttk.Button(control_frame, text="ファイル選択", command=self.select_files).grid(
            row=0, column=0, padx=(0, 8), pady=4, sticky="w"
        )
        ttk.Button(control_frame, text="選択解除", command=self.clear_files).grid(
            row=0, column=1, padx=(0, 8), pady=4, sticky="w"
        )
        ttk.Button(control_frame, text="解析実行", command=self.start_analysis).grid(
            row=0, column=2, padx=(0, 8), pady=4, sticky="w"
        )
        ttk.Button(control_frame, text="CSV保存", command=self.export_csv).grid(
            row=0, column=3, padx=(0, 8), pady=4, sticky="w"
        )
        ttk.Button(control_frame, text="Excel保存", command=self.export_excel).grid(
            row=0, column=4, padx=(0, 8), pady=4, sticky="w"
        )
        ttk.Button(control_frame, text="TXTレポート保存", command=self.export_txt).grid(
            row=0, column=5, padx=(0, 8), pady=4, sticky="w"
        )

        ttk.Label(control_frame, text="キーワード（カンマ / 改行区切り）").grid(
            row=1, column=0, padx=(0, 8), pady=(8, 4), sticky="w"
        )
        self.keyword_text = tk.Text(control_frame, height=3, width=60, wrap="word")
        self.keyword_text.grid(row=1, column=1, columnspan=5, sticky="ew", pady=(8, 4))

        self.file_count_var = tk.StringVar(value="選択ファイル: 0")
        ttk.Label(control_frame, textvariable=self.file_count_var).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )

        self.error_var = tk.StringVar(value="")
        ttk.Label(control_frame, textvariable=self.error_var, style="Error.TLabel").grid(
            row=2, column=3, columnspan=3, sticky="e", pady=(8, 0)
        )

        top_split = ttk.Panedwindow(self.root, orient="horizontal")
        top_split.grid(row=1, column=0, sticky="nsew", padx=12)

        files_frame = ttk.Labelframe(top_split, text="選択ファイル", padding=8)
        preview_frame = ttk.Labelframe(top_split, text="プレビュー", padding=8)
        top_split.add(files_frame, weight=1)
        top_split.add(preview_frame, weight=3)

        files_frame.columnconfigure(0, weight=1)
        files_frame.rowconfigure(0, weight=1)
        preview_frame.columnconfigure(0, weight=1)
        preview_frame.rowconfigure(0, weight=1)

        self.file_listbox = tk.Listbox(files_frame, exportselection=False)
        self.file_listbox.grid(row=0, column=0, sticky="nsew")
        self.file_listbox.bind("<<ListboxSelect>>", self.on_file_selected)

        file_scrollbar = ttk.Scrollbar(files_frame, orient="vertical", command=self.file_listbox.yview)
        file_scrollbar.grid(row=0, column=1, sticky="ns")
        self.file_listbox.configure(yscrollcommand=file_scrollbar.set)

        self.preview_text = tk.Text(preview_frame, wrap="none")
        self.preview_text.grid(row=0, column=0, sticky="nsew")
        preview_y = ttk.Scrollbar(preview_frame, orient="vertical", command=self.preview_text.yview)
        preview_y.grid(row=0, column=1, sticky="ns")
        preview_x = ttk.Scrollbar(preview_frame, orient="horizontal", command=self.preview_text.xview)
        preview_x.grid(row=1, column=0, sticky="ew")
        self.preview_text.configure(yscrollcommand=preview_y.set, xscrollcommand=preview_x.set)

        bottom_split = ttk.Panedwindow(self.root, orient="vertical")
        bottom_split.grid(row=2, column=0, sticky="nsew", padx=12, pady=(8, 12))

        results_frame = ttk.Labelframe(bottom_split, text="集計結果", padding=8)
        log_frame = ttk.Labelframe(bottom_split, text="処理ログ", padding=8)
        bottom_split.add(results_frame, weight=4)
        bottom_split.add(log_frame, weight=1)

        results_frame.columnconfigure(0, weight=1)
        results_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)

        self.result_notebook = ttk.Notebook(results_frame)
        self.result_notebook.grid(row=0, column=0, sticky="nsew")

        self.summary_tree = self._create_treeview(
            self.result_notebook,
            columns=("category", "name", "count"),
            headings=("区分", "項目", "件数"),
        )
        self.time_tree = self._create_treeview(
            self.result_notebook,
            columns=("time_bucket", "count"),
            headings=("時間帯", "件数"),
        )
        self.search_tree = self._create_treeview(
            self.result_notebook,
            columns=("file_name", "line_number", "level", "timestamp", "matched_keywords", "content"),
            headings=("ファイル", "行番号", "レベル", "時刻", "キーワード", "内容"),
        )

        self.result_notebook.add(self.summary_tree.master, text="サマリー")
        self.result_notebook.add(self.time_tree.master, text="時間別集計")
        self.result_notebook.add(self.search_tree.master, text="検索結果")

        self.log_text = tk.Text(log_frame, height=8, wrap="word")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        log_scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        log_scrollbar.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=log_scrollbar.set)

        self.status_var = tk.StringVar(value="待機中")
        ttk.Label(self.root, textvariable=self.status_var, padding=(12, 0, 12, 12)).grid(
            row=3, column=0, sticky="ew"
        )

    def _create_treeview(
        self,
        parent: ttk.Notebook,
        columns: tuple[str, ...],
        headings: tuple[str, ...],
    ) -> ttk.Treeview:
        frame = ttk.Frame(parent)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        tree = ttk.Treeview(frame, columns=columns, show="headings")
        tree.grid(row=0, column=0, sticky="nsew")

        for column, heading in zip(columns, headings):
            tree.heading(column, text=heading)
            width = 140
            if column == "content":
                width = 700
            elif column in {"name", "matched_keywords"}:
                width = 220
            elif column == "file_name":
                width = 200
            tree.column(column, width=width, anchor="w")

        scrollbar_y = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        scrollbar_y.grid(row=0, column=1, sticky="ns")
        scrollbar_x = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        scrollbar_x.grid(row=1, column=0, sticky="ew")
        tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)
        return tree

    def select_files(self) -> None:
        file_paths = filedialog.askopenfilenames(
            title="ログまたはCSVを選択",
            filetypes=[
                ("Log / Text / CSV", "*.txt *.log *.csv"),
                ("Text", "*.txt"),
                ("Log", "*.log"),
                ("CSV", "*.csv"),
                ("All Files", "*.*"),
            ],
        )
        if not file_paths:
            return

        new_files: list[Path] = []
        for path_text in file_paths:
            path = Path(path_text)
            if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                self._set_error(f"非対応拡張子を除外: {path.name}")
                continue
            if path not in self.selected_files and path not in new_files:
                new_files.append(path)

        self.selected_files.extend(new_files)
        self._refresh_file_list()
        if new_files:
            self.file_listbox.selection_clear(0, tk.END)
            last_index = len(self.selected_files) - 1
            self.file_listbox.selection_set(last_index)
            self.file_listbox.activate(last_index)
            self.on_file_selected()

    def clear_files(self) -> None:
        self.selected_files.clear()
        self._refresh_file_list()
        self.preview_text.delete("1.0", tk.END)
        self._clear_results()
        self._clear_error()
        self.status_var.set("選択を解除しました")
        self._append_log("ファイル選択を解除")

    def on_file_selected(self, _event: object | None = None) -> None:
        if not self.file_listbox.curselection():
            return

        index = self.file_listbox.curselection()[0]
        file_path = self.selected_files[index]
        try:
            preview = self.analyzer.preview_file(file_path)
        except Exception as exc:
            preview = f"プレビュー失敗: {exc}"
            self._set_error(preview)

        self.preview_text.delete("1.0", tk.END)
        self.preview_text.insert(tk.END, preview)
        self.status_var.set(f"プレビュー表示: {file_path.name}")

    def start_analysis(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            self._set_error("解析中です。完了を待ってください。")
            return
        if not self.selected_files:
            self._set_error("先にファイルを選択してください。")
            return

        keywords = self._parse_keywords(self.keyword_text.get("1.0", tk.END))
        self._clear_error()
        self._append_log("解析ジョブを開始")
        self.status_var.set("解析中...")

        self.worker_thread = threading.Thread(
            target=self._run_analysis,
            args=(list(self.selected_files), keywords),
            daemon=True,
        )
        self.worker_thread.start()

    def _run_analysis(self, files: list[Path], keywords: list[str]) -> None:
        try:
            result = self.analyzer.analyze(files, keywords)
            self.message_queue.put(("complete", result))
        except Exception as exc:  # pragma: no cover - GUI-friendly error path
            self.message_queue.put(("error", f"解析処理失敗: {exc}"))

    def _poll_queue(self) -> None:
        while True:
            try:
                message_type, payload = self.message_queue.get_nowait()
            except queue.Empty:
                break

            if message_type == "log":
                self._append_log(str(payload))
            elif message_type == "error":
                self._set_error(str(payload))
                self.status_var.set("エラー発生")
            elif message_type == "complete":
                self.analysis_result = payload  # type: ignore[assignment]
                self._show_analysis_result(self.analysis_result)
                self.status_var.set("解析完了")
                if self.analysis_result.errors:
                    self._set_error("一部ファイルで読み込みエラーがあります。処理ログを確認してください。")
                else:
                    self._clear_error()
        self.root.after(150, self._poll_queue)

    def _show_analysis_result(self, result: AnalysisResult) -> None:
        self._fill_treeview(self.summary_tree, result.summary_dataframe())
        self._fill_treeview(self.time_tree, result.time_dataframe())
        self._fill_treeview(self.search_tree, result.search_dataframe())

        if result.search_hits:
            self.result_notebook.select(2)
        else:
            self.result_notebook.select(0)

        summary_message = (
            f"解析完了: {result.file_count} ファイル / {result.line_count:,} 行 / "
            f"検索一致 {len(result.search_hits):,} 行"
        )
        self._append_log(summary_message)

    def _fill_treeview(self, tree: ttk.Treeview, dataframe: pd.DataFrame) -> None:
        tree.delete(*tree.get_children())
        if dataframe.empty:
            return

        for row in dataframe.fillna("").itertuples(index=False):
            values = [str(value) for value in row]
            tree.insert("", tk.END, values=values)

    def _clear_results(self) -> None:
        for tree in (self.summary_tree, self.time_tree, self.search_tree):
            tree.delete(*tree.get_children())
        self.analysis_result = AnalysisResult()

    def export_csv(self) -> None:
        if self.analysis_result.file_count == 0:
            self._set_error("先に解析を実行してください。")
            return

        save_path = filedialog.asksaveasfilename(
            title="CSV保存",
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
            initialfile="analysis_results.csv",
        )
        if not save_path:
            return

        base_path = Path(save_path)
        summary_path = base_path.with_name(f"{base_path.stem}_summary.csv")
        time_path = base_path.with_name(f"{base_path.stem}_time.csv")
        search_path = base_path.with_name(f"{base_path.stem}_search.csv")

        self.analysis_result.summary_dataframe().to_csv(summary_path, index=False, encoding="utf-8-sig")
        self.analysis_result.time_dataframe().to_csv(time_path, index=False, encoding="utf-8-sig")
        self.analysis_result.search_dataframe().to_csv(search_path, index=False, encoding="utf-8-sig")

        self._append_log(
            f"CSV保存完了: {summary_path.name}, {time_path.name}, {search_path.name}"
        )
        self.status_var.set("CSV保存完了")
        self._clear_error()

    def export_excel(self) -> None:
        if self.analysis_result.file_count == 0:
            self._set_error("先に解析を実行してください。")
            return

        save_path = filedialog.asksaveasfilename(
            title="Excel保存",
            defaultextension=".xlsx",
            filetypes=[("Excel", "*.xlsx")],
            initialfile="analysis_results.xlsx",
        )
        if not save_path:
            return

        with pd.ExcelWriter(save_path, engine="openpyxl") as writer:
            self.analysis_result.summary_dataframe().to_excel(writer, sheet_name="summary", index=False)
            self.analysis_result.time_dataframe().to_excel(writer, sheet_name="time_summary", index=False)
            self.analysis_result.search_dataframe().to_excel(writer, sheet_name="search_results", index=False)

        self._append_log(f"Excel保存完了: {Path(save_path).name}")
        self.status_var.set("Excel保存完了")
        self._clear_error()

    def export_txt(self) -> None:
        if self.analysis_result.file_count == 0:
            self._set_error("先に解析を実行してください。")
            return

        save_path = filedialog.asksaveasfilename(
            title="TXTレポート保存",
            defaultextension=".txt",
            filetypes=[("Text", "*.txt")],
            initialfile="analysis_report.txt",
        )
        if not save_path:
            return

        summary_df = self.analysis_result.summary_dataframe()
        time_df = self.analysis_result.time_dataframe()
        search_df = self.analysis_result.search_dataframe()

        lines = [
            "Log Analyzer Tool Report",
            "=" * 60,
            "",
            "[Summary]",
            summary_df.to_string(index=False) if not summary_df.empty else "No summary data.",
            "",
            "[Time Summary]",
            time_df.to_string(index=False) if not time_df.empty else "No time data.",
            "",
            "[Search Results]",
            search_df.to_string(index=False) if not search_df.empty else "No search hits.",
            "",
            "[Errors]",
            "\n".join(self.analysis_result.errors) if self.analysis_result.errors else "No errors.",
        ]

        Path(save_path).write_text("\n".join(lines), encoding="utf-8")
        self._append_log(f"TXT保存完了: {Path(save_path).name}")
        self.status_var.set("TXT保存完了")
        self._clear_error()

    def _parse_keywords(self, raw_text: str) -> list[str]:
        parts = re.split(r"[\n,;]+", raw_text)
        keywords = []
        seen: set[str] = set()
        for part in parts:
            keyword = part.strip()
            if keyword and keyword.lower() not in seen:
                keywords.append(keyword)
                seen.add(keyword.lower())
        return keywords

    def _refresh_file_list(self) -> None:
        self.file_listbox.delete(0, tk.END)
        for file_path in self.selected_files:
            self.file_listbox.insert(tk.END, str(file_path))
        self.file_count_var.set(f"選択ファイル: {len(self.selected_files)}")

    def _queue_log_message(self, message: str) -> None:
        self.message_queue.put(("log", message))

    def _append_log(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_text.insert(tk.END, f"[{timestamp}] {message}\n")
        self.log_text.see(tk.END)

    def _set_error(self, message: str) -> None:
        self.error_var.set(message)
        self._append_log(f"ERROR: {message}")

    def _clear_error(self) -> None:
        self.error_var.set("")


def main() -> None:
    root = tk.Tk()
    app = LogAnalyzerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
