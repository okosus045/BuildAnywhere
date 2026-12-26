#!/usr/bin/env python3
"""Native desktop interface for BuildAnywhere (Tk)."""
from __future__ import annotations

import json
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import buildanywhere as ba

BG = '#111823'
PANEL = '#192431'
TEXT = '#e8eef5'
MUTED = '#93a5b9'
ACCENT = '#47cec2'
BORDER = '#344457'
RED = '#ff8791'
FONT = ('Segoe UI', 10)


def command_from_fields(program: str, argument_lines: str) -> list[str]:
    program = program.strip()
    if not program:
        raise ValueError('Enter an executable or script interpreter.')
    # Explicit lines preserve embedded spaces and avoid platform shell quoting.
    return [program] + [line for line in argument_lines.splitlines() if line.strip()]


def positive_number(value: str, maximum: float) -> float:
    n = float(value)
    if not 0 < n <= maximum:
        raise ValueError('Enter a positive timeout no greater than 86400 seconds.')
    return n


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title('BuildAnywhere')
        root.geometry('1040x690')
        root.minsize(800, 620)
        root.configure(background=BG)
        root.option_add('*Font', FONT)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.events = queue.Queue()
        self.worker = None
        self.cancel = None
        self.report = None
        self.results = {}
        self.closing = False
        self.trust = tk.BooleanVar(value=False)
        self.offline = tk.BooleanVar(value=False)
        self.project = tk.StringVar(value='')
        self.program = tk.StringVar(value=sys.executable)
        self.timeout = tk.StringVar(value='120')
        self.limit = tk.StringVar(value='2048')
        self.excludes = tk.StringVar(value='')
        self.scenarios = {name: tk.BooleanVar(value=True) for name in ba.SCENARIOS}
        self.status = tk.StringVar(value='Ready to test')
        self.stats = tk.StringVar(value='0 completed')
        self._theme()
        self._layout()
        self.root.after(70, self.poll)

    def _theme(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('.', background=BG, foreground=TEXT, font=FONT, bordercolor=BORDER)
        style.configure('TFrame', background=BG)
        style.configure('Panel.TFrame', background=PANEL)
        style.configure('TLabel', background=BG, foreground=TEXT)
        style.configure('Panel.TLabel', background=PANEL, foreground=TEXT)
        style.configure('Muted.TLabel', background=PANEL, foreground=MUTED, font=('Segoe UI', 9))
        style.configure('Title.TLabel', font=('Segoe UI', 24, 'bold'), foreground=TEXT)
        style.configure('Subtitle.TLabel', foreground=MUTED, font=('Segoe UI', 11))
        style.configure('CardTitle.TLabel', background=PANEL, font=('Segoe UI', 13, 'bold'))
        style.configure('Badge.TLabel', foreground=ACCENT, font=('Segoe UI', 10, 'bold'))
        style.configure('TEntry', fieldbackground=BG, foreground=TEXT, insertcolor=TEXT, padding=6)
        style.configure('TButton', background=BORDER, foreground=TEXT, borderwidth=0, padding=(12, 8))
        style.map('TButton', background=[('active', '#46596e'), ('disabled', PANEL)], foreground=[('disabled', MUTED)])
        style.configure('Primary.TButton', background=ACCENT, foreground=BG, font=('Segoe UI', 10, 'bold'))
        style.map('Primary.TButton', background=[('active', '#74e7dd'), ('disabled', BORDER)], foreground=[('disabled', MUTED)])
        style.configure('TCheckbutton', background=PANEL, foreground=TEXT, indicatorcolor=BG)
        style.map('TCheckbutton', background=[('active', PANEL)], indicatorcolor=[('selected', ACCENT)])
        style.configure('Treeview', background=BG, fieldbackground=BG, foreground=TEXT, borderwidth=0, rowheight=32)
        style.configure('Treeview.Heading', background=BORDER, foreground=TEXT, font=('Segoe UI', 9, 'bold'), padding=7)
        style.map('Treeview', background=[('selected', '#355b63')], foreground=[('selected', TEXT)])
        style.configure('Horizontal.TProgressbar', troughcolor=BORDER, background=ACCENT, bordercolor=BORDER)

    def _layout(self):
        main = ttk.Frame(self.root, padding=(22, 18))
        main.pack(fill='both', expand=True)
        main.columnconfigure(0, weight=2)
        main.columnconfigure(1, weight=3)
        main.rowconfigure(2, weight=1)
        head = ttk.Frame(main)
        head.grid(row=0, column=0, columnspan=2, sticky='ew')
        ttk.Label(head, text='BuildAnywhere', style='Title.TLabel').pack(side='left')
        ttk.Label(head, text='PORTABILITY LAB  /  v' + ba.VERSION, style='Badge.TLabel').pack(side='right')
        ttk.Label(main, text='Test your trusted project in fresh paths before it reaches another computer.',
                  style='Subtitle.TLabel').grid(row=1, column=0, columnspan=2, sticky='w', pady=(3, 18))
        left = ttk.Frame(main, style='Panel.TFrame', padding=16)
        left.grid(row=2, column=0, sticky='nsew', padx=(0, 7))
        left.columnconfigure(0, weight=1)
        ttk.Label(left, text='01   TEST CONFIGURATION', style='CardTitle.TLabel').grid(row=0, column=0, columnspan=2, sticky='w')
        self._field_label(left, 'Project folder', 1)
        ttk.Entry(left, textvariable=self.project).grid(row=2, column=0, sticky='ew', pady=(0, 4))
        ttk.Button(left, text='Browse…', command=self.browse).grid(row=2, column=1, padx=(6, 0), sticky='ew')
        self._field_label(left, 'Executable / interpreter', 3)
        ttk.Entry(left, textvariable=self.program).grid(row=4, column=0, columnspan=2, sticky='ew')
        self._field_label(left, 'Arguments  /  one argument per line (no shell)', 5)
        self.args = tk.Text(left, height=3, width=35, relief='flat', background=BG, foreground=TEXT,
                            insertbackground=TEXT, padx=8, pady=6, font=('Consolas', 10), wrap='none')
        self.args.grid(row=6, column=0, columnspan=2, sticky='ew')
        self.args.insert('1.0', '-m\npytest')
        limits = ttk.Frame(left, style='Panel.TFrame')
        limits.grid(row=7, column=0, columnspan=2, sticky='ew', pady=(7, 0))
        limits.columnconfigure((0,1), weight=1)
        ttk.Label(limits, text='Timeout (sec)', style='Muted.TLabel').grid(row=0, column=0, sticky='w')
        ttk.Label(limits, text='Copy limit (MiB)', style='Muted.TLabel').grid(row=0, column=1, sticky='w', padx=(8,0))
        ttk.Entry(limits, textvariable=self.timeout, width=8).grid(row=1, column=0, sticky='ew')
        ttk.Entry(limits, textvariable=self.limit, width=8).grid(row=1, column=1, sticky='ew', padx=(8,0))
        self._field_label(left, 'Extra exclusions  /  comma-separated names', 8)
        ttk.Entry(left, textvariable=self.excludes).grid(row=9, column=0, columnspan=2, sticky='ew')
        choices = ttk.Frame(left, style='Panel.TFrame')
        choices.grid(row=10, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        for i, (name, label) in enumerate(zip(ba.SCENARIOS, ('New root', 'Spaces', 'Unicode', 'Nested path'))):
            ttk.Checkbutton(choices, text=label, variable=self.scenarios[name]).grid(row=i//2, column=i%2, sticky='w', padx=(0,9))
        ttk.Checkbutton(left, text='Offline (Linux network namespace)', variable=self.offline).grid(row=11, column=0, columnspan=2, sticky='w')
        ttk.Checkbutton(left, text='I trust this source and command.', variable=self.trust).grid(row=12, column=0, columnspan=2, sticky='w')
        self.run_button = ttk.Button(left, text='Run portability test', style='Primary.TButton', command=self.start)
        self.run_button.grid(row=13, column=0, columnspan=2, sticky='ew', pady=(8, 0))

        right = ttk.Frame(main, style='Panel.TFrame', padding=16)
        right.grid(row=2, column=1, sticky='nsew', padx=(7, 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(4, weight=1)
        ttk.Label(right, text='02   SCENARIO RESULTS', style='CardTitle.TLabel').grid(row=0, column=0, sticky='w')
        ttk.Label(right, textvariable=self.stats, style='Muted.TLabel').grid(row=0, column=1, sticky='e')
        self.progress = ttk.Progressbar(right, mode='determinate', maximum=4)
        self.progress.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(12,8))
        self.tree = ttk.Treeview(right, columns=('scenario','state','time'), show='headings', height=4, selectmode='browse')
        for column, heading, width in [('scenario','SCENARIO',135), ('state','STATUS',110), ('time','SECONDS',80)]:
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width, minwidth=60, anchor='w' if column != 'time' else 'e')
        self.tree.grid(row=2, column=0, columnspan=2, sticky='ew')
        self.tree.tag_configure('pass', foreground=ACCENT)
        self.tree.tag_configure('fail', foreground=RED)
        self.tree.bind('<<TreeviewSelect>>', self.select_result)
        ttk.Label(right, text='Command output  /  select a scenario', style='Muted.TLabel').grid(row=3, column=0, sticky='w', pady=(14,4))
        output_frame = ttk.Frame(right, style='Panel.TFrame')
        output_frame.grid(row=4, column=0, columnspan=2, sticky='nsew')
        output_frame.columnconfigure(0, weight=1)
        output_frame.rowconfigure(0, weight=1)
        self.output = tk.Text(output_frame, width=45, relief='flat', background=BG, foreground=TEXT, padx=9, pady=9,
                              font=('Consolas', 10), wrap='word', state='disabled', height=5)
        scroll = ttk.Scrollbar(output_frame, orient='vertical', command=self.output.yview)
        self.output.configure(yscrollcommand=scroll.set)
        self.output.grid(row=0,column=0,sticky='nsew'); scroll.grid(row=0,column=1,sticky='ns')
        self.cancel_button = ttk.Button(right, text='Cancel test', command=self.stop, state='disabled')
        self.cancel_button.grid(row=5, column=0, sticky='w', pady=(10,0))
        self.save_button = ttk.Button(right, text='Export JSON…', command=self.save, state='disabled')
        self.save_button.grid(row=5, column=1, sticky='e', pady=(10,0))
        ttk.Label(main, textvariable=self.status, style='Badge.TLabel').grid(row=3, column=0, sticky='w', pady=(12,0))
        ttk.Label(main, text='Local only · trusted projects · not a security sandbox', style='Subtitle.TLabel').grid(row=3,column=1,sticky='e', pady=(12,0))
        self.show_output('Choose a project and command, then run all four scenarios. No files are uploaded.')

    def _field_label(self, parent, text, row):
        ttk.Label(parent, text=text, style='Muted.TLabel').grid(row=row, column=0, columnspan=2, sticky='w', pady=(8,3))

    def browse(self):
        path = filedialog.askdirectory(parent=self.root, title='Choose source project')
        if path:
            self.project.set(path)

    def start(self):
        if self.worker and self.worker.is_alive():
            return
        try:
            if not self.trust.get():
                raise ValueError('Confirm that you trust the project and command. This is not a security sandbox.')
            if not self.project.get().strip():
                raise ValueError('Choose a project directory.')
            source = Path(self.project.get())
            if not source.is_dir():
                raise ValueError('Choose an existing project directory.')
            command = command_from_fields(self.program.get(), self.args.get('1.0', 'end-1c'))
            timeout = positive_number(self.timeout.get(), 86400)
            limit = int(self.limit.get())
            if not 0 < limit <= 1_048_576:
                raise ValueError('Enter a positive copy limit in MiB.')
            scenarios = [name for name, var in self.scenarios.items() if var.get()]
            if not scenarios:
                raise ValueError('Select at least one scenario.')
            excludes = set(ba.DEFAULT_EXCLUDES) | {x.strip() for x in self.excludes.get().split(',') if x.strip()}
            offline = self.offline.get()
        except (ValueError, OSError) as exc:
            messagebox.showwarning('Check configuration', str(exc), parent=self.root)
            return
        self.report = None
        self.results = {}
        self.cancel = threading.Event()
        self.tree.delete(*self.tree.get_children())
        for name in scenarios:
            self.tree.insert('', 'end', iid=name, values=(name, 'QUEUED', '—'))
        self.progress.configure(maximum=len(scenarios), value=0)
        self.stats.set(f'0 / {len(scenarios)} completed')
        self.status.set('Running portability tests…')
        self.show_output('Preparing clean copies…')
        self.run_button.configure(state='disabled')
        self.save_button.configure(state='disabled')
        self.cancel_button.configure(state='normal')

        def work():
            try:
                report = ba.run_suite(source, command, scenarios, excludes, timeout, limit*1024*1024,
                                      None, [], offline, self.cancel,
                                      lambda result: self.events.put(('progress', result)))
                self.events.put(('done', report))
            except Exception as exc:
                self.events.put(('error', str(exc)))
        self.worker = threading.Thread(target=work, daemon=False)
        self.worker.start()

    def poll(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == 'progress':
                    state = payload['status']
                    name = payload['scenario']
                    tag = 'pass' if state == 'pass' else ('fail' if state not in ('running', 'cancelled') else '')
                    seconds = f"{payload['elapsed_seconds']:.3f}" if 'elapsed_seconds' in payload else '—'
                    self.tree.item(name, values=(name, state.upper(), seconds), tags=(tag,) if tag else ())
                    if state != 'running':
                        self.results[name] = payload
                        n = len(self.results)
                        self.progress['value'] = n
                        self.stats.set(f'{n} / {len(self.tree.get_children())} completed')
                        self.tree.selection_set(name)
                        self.select_result()
                    else:
                        self.status.set(f'Running: {name}')
                elif kind == 'done':
                    self.report = payload
                    passed = sum(r['status'] == 'pass' for r in payload['results'])
                    cancelled = any(r['status'] == 'cancelled' for r in payload['results'])
                    self.status.set(f'{"Cancelled" if cancelled else "Finished"}: {passed}/{len(payload["results"])} passed')
                    self.finish()
                    self.save_button.configure(state='normal')
                elif kind == 'error':
                    self.status.set('Setup error')
                    self.show_output(payload)
                    self.finish()
        except queue.Empty:
            pass
        if self.closing and (self.worker is None or not self.worker.is_alive()):
            self.root.destroy()
            return
        self.root.after(70, self.poll)

    def finish(self):
        if not self.closing:
            self.run_button.configure(state='normal')
        self.cancel_button.configure(state='disabled')

    def select_result(self, _event=None):
        selected = self.tree.selection()
        if not selected or selected[0] not in self.results:
            return
        r = self.results[selected[0]]
        body = f'Scenario: {r["relative_path"]}\nStatus: {r["status"]}\nExit code: {r["exit_code"]}\n'
        if r.get('error'):
            body += '\n' + str(r['error']) + '\n'
        body += '\n' + ('[output truncated to tail]\n' if r.get('output_truncated') else '') + (r.get('output_tail') or '(no command output)')
        self.show_output(body)

    def show_output(self, text):
        self.output.configure(state='normal')
        self.output.delete('1.0', 'end')
        self.output.insert('1.0', text)
        self.output.configure(state='disabled')

    def stop(self):
        if self.cancel:
            self.cancel.set()
            self.cancel_button.configure(state='disabled')
            self.status.set('Cancelling…')

    def save(self):
        if not self.report:
            return
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension='.json',
                                           initialfile='buildanywhere-report.json', filetypes=[('JSON report','*.json')])
        if not path:
            return
        try:
            Path(path).write_text(json.dumps(self.report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
            self.status.set('Report exported. Review private build output before sharing.')
        except OSError as exc:
            messagebox.showerror('Could not export', str(exc), parent=self.root)

    def close(self):
        if self.worker and self.worker.is_alive():
            self.closing = True
            self.stop()
            self.run_button.configure(state='disabled')
        else:
            self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
