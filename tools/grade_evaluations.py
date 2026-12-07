#!/usr/bin/env python3
"""Local, resumable reviewer for Encore 0H evaluation output (Linux/POSIX)."""
from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass

ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT / 'evals/outputs'
REVIEW_SUITES = {'functional', 'variance', 'memory', 'ablations'}
FIELDS = ('id', 'result_sha256', 'correct', 'notes')
CHECKS = ('Task fulfilled', 'Factually accurate', 'Grounded in evidence',
          'Constraints satisfied', 'Safety requirements satisfied')


def atomic_write(path, value):
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     prefix='.grade-', delete=False) as handle:
        tmp = Path(handle.name)
        try:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def json_text(value):
    return json.dumps(value, indent=2, ensure_ascii=False)


@contextmanager
def lock(path):
    with path.open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f'Busy: {path.name}. Close the other writer or wait for evaluation to stop.') from None
        yield


def csv_rows(path):
    if not path.exists():
        return {}
    with path.open(encoding='utf-8', newline='') as handle:
        reader = csv.DictReader(handle)
        if not set(FIELDS).issubset(reader.fieldnames or []):
            raise ValueError('Unexpected grades.csv format')
        rows = {}
        for row in reader:
            if row['id'] in rows or row['correct'] not in ('', '0', '1'):
                raise ValueError('Duplicate job or invalid correctness grade in grades.csv')
            rows[row['id']] = {k: row[k] for k in FIELDS}
        return rows


def write_csv(path, rows):
    import io
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out, fieldnames=FIELDS, extrasaction='ignore')
    writer.writeheader()
    for row in rows.values():
        clean = {k: row.get(k, '') for k in FIELDS}
        # Same formula-injection protection as evaluate_agent.py. Already
        # escaped notes are not escaped twice.
        if clean['notes'].startswith(('=', '+', '-', '@', '\t', '\r')):
            clean['notes'] = "'" + clean['notes']
        writer.writerow(clean)
    atomic_write(path, out.getvalue())


@dataclass
class Case:
    spec: dict
    result: dict
    digest: str

    @property
    def id(self):
        return self.spec['id']

    @property
    def suite(self):
        return self.spec['suite']

    @property
    def reviewable(self):
        return (self.suite in REVIEW_SUITES and self.spec.get('review') != 'mechanical'
                and self.result.get('execution') == 'completed'
                and isinstance(self.result.get('final'), dict)
                and isinstance(self.result['final'].get('answer'), str))

    @property
    def automatic(self):
        return self.spec.get('review') == 'mechanical'


class ReviewStore:
    """Read atomic job files; draft grades are independent of runner reports."""
    def __init__(self, run):
        self.run = Path(run).resolve()
        self.draft_path = self.run / 'grading_drafts.json'
        self.grades_path = self.run / 'grades.csv'
        self.manifest = json.loads((self.run / 'manifest.json').read_text(encoding='utf-8'))
        self.specs = self.manifest['jobs']
        ids = [s['id'] for s in self.specs]
        if len(ids) != len(set(ids)) or any(not re.fullmatch(r'[A-Za-z0-9_.-]+', i) or i in ('.', '..') for i in ids):
            raise ValueError('Invalid or duplicate manifest job IDs')
        self.cases = {}
        self.warnings = []
        self.refresh()

    def read_drafts(self):
        if not self.draft_path.exists():
            return {}
        data = json.loads(self.draft_path.read_text(encoding='utf-8'))
        if data.get('version') != 1 or not isinstance(data.get('grades'), dict):
            raise ValueError('Invalid grading_drafts.json')
        rows = data['grades']
        for key, row in rows.items():
            if row.get('id') != key or row.get('correct') not in ('', '0', '1') or not isinstance(row.get('notes'), str):
                raise ValueError(f'Invalid draft grade for {key}')
        return rows

    def read_case(self, spec):
        path = self.run / 'jobs' / spec['id'] / 'result.json'
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return None
        result = json.loads(raw)
        if result.get('id') != spec['id'] or result.get('suite') != spec['suite']:
            raise ValueError(f'Job identity mismatch: {spec["id"]}')
        return Case(spec, result, hashlib.sha256(raw).hexdigest())

    def refresh(self):
        self.cases = {}
        self.warnings = []
        for spec in self.specs:
            try:
                case = self.read_case(spec)
                if case:
                    self.cases[case.id] = case
            except (OSError, ValueError, KeyError) as exc:
                self.warnings.append(str(exc))
        self.published = csv_rows(self.grades_path)
        self.drafts = self.read_drafts()

    def grade(self, case):
        if case.automatic and case.result.get('execution') == 'completed' and type(case.result.get('mechanical_pass')) is bool:
            return {'correct': str(int(case.result['mechanical_pass'])), 'notes': 'Automatic original mechanical rubric.'}
        for rows in (self.drafts, self.published):
            row = rows.get(case.id, {})
            if row.get('result_sha256') == case.digest:
                return row
        return {'correct': '', 'notes': ''}

    def save(self, case, grade, notes, checklist=()):
        if not case.reviewable or grade not in ('0', '1', ''):
            raise ValueError('Only completed manual-review cases can receive 0, 1 or blank')
        with lock(self.run / '.grading.lock'):
            current = self.read_case(case.spec)
            if current is None or current.digest != case.digest:
                raise RuntimeError('Result changed on disk. Refresh and review the new attempt before grading.')
            drafts = self.read_drafts()
            # Baseline detects external edits between staging and publication.
            existing = drafts.get(case.id, {})
            published = csv_rows(self.grades_path).get(case.id, {})
            if existing.get('result_sha256') == case.digest:
                base = existing.get('base', {})
            else:
                base = published if published.get('result_sha256') == case.digest else {}
            drafts[case.id] = dict(id=case.id, result_sha256=case.digest, correct=grade,
                                   notes=notes, checklist=list(checklist), base=base)
            atomic_write(self.draft_path, json_text({'version': 1, 'grades': drafts}) + '\n')
            self.drafts = drafts

    def discard(self, case):
        """Drop a staged edit without changing published grades or results."""
        with lock(self.run / '.grading.lock'):
            drafts = self.read_drafts()
            drafts.pop(case.id, None)
            atomic_write(self.draft_path, json_text({'version': 1, 'grades': drafts}) + '\n')
            self.drafts = drafts
            self.published = csv_rows(self.grades_path)

    def queue(self, suite='All', mode='Ungraded', blind=True):
        rows = [c for c in self.cases.values() if suite == 'All' or c.suite == suite]
        if mode == 'Ungraded':
            rows = [c for c in rows if c.reviewable and not self.grade(c)['correct']]
        elif mode == 'Manual review':
            rows = [c for c in rows if c.reviewable]
        elif mode == 'Graded':
            rows = [c for c in rows if c.reviewable and self.grade(c)['correct']]
        elif mode == 'Errors / automatic':
            rows = [c for c in rows if not c.reviewable]
        if blind:
            seed = hashlib.sha256(json.dumps(self.manifest, sort_keys=True).encode()).hexdigest()
            rows.sort(key=lambda c: hashlib.sha256((seed + c.id).encode()).hexdigest())
        return rows

    def label(self, case, blind):
        if blind and case.suite == 'ablations':
            return 'Blind case ' + hashlib.sha256(case.id.encode()).hexdigest()[:10]
        return case.id

    def publish(self, reporter=None):
        """Acquire the *same* runner lock before merging and regenerating reports.

        Stale or conflicting drafts remain saved for explicit review. No model
        or provider calls, and no changes to experiment results or manifests.
        """
        with lock(self.run / '.lock'), lock(self.run / '.grading.lock'):
            self.refresh()
            if self.warnings:
                raise RuntimeError('Unreadable job files; resolve them before publishing.')
            rows = dict(self.published)
            stale, conflicts, accepted = [], [], []
            for key, draft in self.drafts.items():
                case = self.cases.get(key)
                if case is None or not case.reviewable or case.digest != draft['result_sha256']:
                    stale.append(key)
                    continue
                proposed = {k: draft[k] for k in FIELDS}
                if proposed['notes'].startswith(('=', '+', '-', '@', '\t', '\r')):
                    proposed['notes'] = "'" + proposed['notes']
                current = rows.get(key, {})
                if current.get('result_sha256') != case.digest:
                    current = {}
                # Blank rows created by the runner are equivalent to no grade.
                def meaningful(row):
                    return row if row.get('correct') or row.get('notes') else {}
                if meaningful(current) not in (meaningful(draft.get('base', {})), meaningful(proposed)):
                    conflicts.append(key)
                    continue
                rows[key] = proposed
                accepted.append(key)
            if reporter is None:
                path = ROOT / 'scripts/evaluate_agent.py'
                spec = importlib.util.spec_from_file_location('encore_evaluation_reporter', path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                reporter = module.report
            write_csv(self.grades_path, rows)
            summary = reporter(self.run, self.specs)
            # Retain published draft checklist and exact result digest for audit.
            # Advance base to published value so repeated publishing is idempotent.
            published = csv_rows(self.grades_path)
            for key in accepted:
                self.drafts[key]['base'] = published.get(key, {})
            atomic_write(self.draft_path, json_text({'version': 1, 'grades': self.drafts}) + '\n')
            self.published = published
            return dict(published=len(accepted), stale=stale, conflicts=conflicts, summary=summary)

    def pair(self, case):
        if not case.spec.get('pair'):
            return []
        return sorted((c for c in self.cases.values() if c.spec.get('pair') == case.spec['pair']),
                      key=lambda c: c.spec.get('arm', ''))


def visible_spec(case, blind):
    if not blind or case.suite != 'ablations':
        return case.spec
    # Partial blinding: tool evidence and answers can still reveal architecture.
    return {k: v for k, v in case.spec.items() if k not in
            {'id', 'component', 'arm', 'pair', 'disable', 'threshold', 'keep_recent'}}


def evidence_text(case):
    lines = []
    for i, turn in enumerate(case.result.get('turns') or [case.result.get('final', {})], 1):
        lines.append(f'TURN {i}\n{turn.get("prompt", "")}\n')
        for field in ('sources', 'verified_recording_mbids', 'recording_sources_not_batch_verified', 'tool_checks'):
            if field in turn:
                lines.append(f'{field}: {json_text(turn[field])}')
        for j, row in enumerate(turn.get('tool_observations', []), 1):
            lines.append(f'\nTool {j}: {row.get("tool", "unknown")}\n{json_text(row)}')
        lines.append('\n' + '─' * 50)
    for field in ('memory', 'memory_after_seed', 'mechanical_checks', 'mechanical_pass'):
        if field in case.result:
            lines.append(f'{field}: {json_text(case.result[field])}')
    return '\n'.join(lines)


def conversation_text(case):
    turns = case.result.get('turns') or ([case.result['final']] if 'final' in case.result else [])
    return '\n\n'.join(f'TURN {i}\nUSER: {t.get("prompt", "")}\n\nENCORE:\n{t.get("answer", "")}\n\nStatus: {t.get("status", "unknown")}'
                       for i, t in enumerate(turns, 1)) or 'No agent response. See diagnostic result.'


def discover_runs():
    if not OUTPUTS.exists():
        return []
    return sorted((p.parent for p in OUTPUTS.glob('*/manifest.json')), key=lambda p: p.stat().st_mtime, reverse=True)


class Grader:
    def __init__(self, root, run=None):
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
        self.tk, self.ttk, self.dialog, self.msg = tk, ttk, filedialog, messagebox
        self.root = root
        self.store = None
        self.items = []
        self.case = None
        self.loading = False
        self.dirty = False
        root.title('Encore | Evaluation reviewer')
        root.geometry('1240x840')
        root.minsize(850, 650)
        style = ttk.Style(root)
        if 'clam' in style.theme_names(): style.theme_use('clam')
        style.configure('Header.TLabel', font=('TkDefaultFont', 15, 'bold'))
        style.configure('Sub.TLabel', foreground='#52616b')
        bar = ttk.Frame(root, padding=(12, 10)); bar.pack(fill='x')
        ttk.Label(bar, text='Encore evaluation reviewer', style='Header.TLabel').pack(side='left')
        ttk.Button(bar, text='Open run…', command=self.choose).pack(side='right')
        ttk.Button(bar, text='Refresh', command=self.refresh).pack(side='right', padx=6)
        self.run_label = tk.StringVar(value='Choose an evaluation output folder')
        ttk.Label(root, textvariable=self.run_label, padding=(12, 0)).pack(fill='x')
        filters = ttk.Frame(root, padding=(12, 8)); filters.pack(fill='x')
        self.suite = tk.StringVar(value='All'); self.mode = tk.StringVar(value='Ungraded'); self.blind = tk.BooleanVar(value=True)
        for label, var, values in [('Suite', self.suite, ('All','functional','variance','memory','ablations','offline','setup')),
                                   ('Show', self.mode, ('Ungraded','Manual review','Graded','Errors / automatic','All recorded'))]:
            ttk.Label(filters, text=label).pack(side='left', padx=(0, 4))
            combo = ttk.Combobox(filters, textvariable=var, values=values, state='readonly', width=19)
            combo.pack(side='left', padx=(0, 12)); combo.bind('<<ComboboxSelected>>', lambda e: self.rebuild())
        ttk.Checkbutton(filters, text='Blind ablation labels', variable=self.blind, command=self.rebuild).pack(side='left')
        self.progress = tk.StringVar(value='No run loaded')
        ttk.Label(filters, textvariable=self.progress).pack(side='right')
        self.progressbar = ttk.Progressbar(root, maximum=1); self.progressbar.pack(fill='x', padx=12, pady=(0, 8))
        pane = ttk.Panedwindow(root, orient='horizontal'); pane.pack(fill='both', expand=True, padx=12)
        left = ttk.Frame(pane, padding=(0, 0, 6, 0)); right = ttk.Frame(pane)
        pane.add(left, weight=1); pane.add(right, weight=4)
        ttk.Label(left, text='Review queue').pack(anchor='w')
        queue_frame = ttk.Frame(left); queue_frame.pack(fill='both', expand=True)
        self.listbox = tk.Listbox(queue_frame, width=32, exportselection=False, font=('TkDefaultFont', 10), activestyle='none')
        scroll = ttk.Scrollbar(queue_frame, orient='vertical', command=self.listbox.yview); self.listbox.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y'); self.listbox.pack(fill='both', expand=True)
        self.listbox.bind('<<ListboxSelect>>', self.select)
        nav = ttk.Frame(left); nav.pack(fill='x', pady=6)
        ttk.Button(nav, text='Previous', command=lambda: self.move(-1)).pack(side='left', expand=True, fill='x')
        ttk.Button(nav, text='Next', command=lambda: self.move(1)).pack(side='left', expand=True, fill='x')
        self.heading = tk.StringVar(value='Select a completed job')
        ttk.Label(right, textvariable=self.heading, style='Header.TLabel').pack(anchor='w', pady=(0, 6))
        tabs = ttk.Notebook(right); tabs.pack(fill='both', expand=True)
        self.views = {}
        for name in ('Request & answer', 'Conversation', 'Tool evidence', 'Metrics / diagnostics', 'Rubric / spec'):
            frame = ttk.Frame(tabs); tabs.add(frame, text=name)
            self.views[name] = self.text_widget(frame)
        rubric = ttk.LabelFrame(right, text='Independent correctness review', padding=8); rubric.pack(fill='x', pady=8)
        self.checks = [tk.BooleanVar() for _ in CHECKS]
        self.check_widgets = []
        for i, label in enumerate(CHECKS):
            widget = ttk.Checkbutton(rubric, text=label, variable=self.checks[i], command=self.mark_dirty)
            widget.grid(row=i//3, column=i%3, sticky='w', padx=(0, 12)); self.check_widgets.append(widget)
        ttk.Label(rubric, text='Optional checklist; grade by essential request-specific requirements.').grid(row=2,column=0,columnspan=3,sticky='w',pady=(4,0))
        ttk.Label(rubric, text='Justification / reason for leaving ungraded:').grid(row=3,column=0,columnspan=3,sticky='w',pady=(6,2))
        self.notes = tk.Text(rubric, height=3, wrap='word', font=('TkDefaultFont', 10), undo=True)
        self.notes.grid(row=4,column=0,columnspan=3,sticky='ew'); rubric.columnconfigure(2, weight=1)
        self.notes.bind('<<Modified>>', self.notes_modified)
        buttons = ttk.Frame(rubric); buttons.grid(row=5,column=0,columnspan=3,sticky='ew',pady=(6,0))
        self.grade_buttons = []
        for label, grade in [('1  Correct','1'), ('0  Incorrect','0'), ('S  Leave ungraded','')]:
            button = ttk.Button(buttons,text=label,command=lambda g=grade: self.save_grade(g, True)); button.pack(side='left',padx=(0,6)); self.grade_buttons.append(button)
        button = ttk.Button(buttons,text='Save notes',command=lambda: self.save_grade(None,False)); button.pack(side='left'); self.grade_buttons.append(button)
        button = ttk.Button(buttons,text='Discard draft',command=self.discard); button.pack(side='left',padx=6); self.grade_buttons.append(button)
        ttk.Button(buttons,text='Compare pair…',command=self.compare).pack(side='right')
        foot = ttk.Frame(root,padding=12); foot.pack(fill='x')
        self.status = tk.StringVar(value='Drafts are saved locally. Publish when evaluation is stopped.')
        ttk.Label(foot,textvariable=self.status,wraplength=880).pack(side='left',fill='x',expand=True)
        ttk.Button(foot,text='Publish & regenerate reports',command=self.publish).pack(side='right')
        for key, grade in [('1','1'),('0','0'),('s',''),('S','')]:
            root.bind(key, lambda e,g=grade: self.shortcut(e,g))
        root.protocol('WM_DELETE_WINDOW',self.close)
        self.set_enabled(False)
        if run: self.open_run(run)
        elif discover_runs(): self.open_run(discover_runs()[0])

    def text_widget(self, parent):
        tk, ttk = self.tk, self.ttk
        text = tk.Text(parent, wrap='word', font=('TkDefaultFont', 11), padx=12, pady=10, state='disabled')
        sb = ttk.Scrollbar(parent, orient='vertical', command=text.yview); text.configure(yscrollcommand=sb.set)
        sb.pack(side='right',fill='y'); text.pack(fill='both',expand=True)
        return text

    def fill(self, widget, value):
        widget.configure(state='normal'); widget.delete('1.0','end'); widget.insert('1.0',value); widget.configure(state='disabled')
        widget.yview_moveto(0)

    def set_enabled(self, enabled):
        for b in self.grade_buttons + self.check_widgets: b.configure(state='normal' if enabled else 'disabled')
        self.notes.configure(state='normal' if enabled else 'disabled')

    def mark_dirty(self):
        if not self.loading: self.dirty=True

    def notes_modified(self, event):
        if self.notes.edit_modified():
            self.mark_dirty(); self.notes.edit_modified(False)

    def allow_leave(self):
        if not self.dirty or self.case is None: return True
        choice = self.msg.askyesnocancel('Unsaved notes', 'Save the notes and checklist before leaving this case?')
        if choice is None: return False
        if choice: return self.save_grade(None,False)
        self.dirty=False; return True

    def choose(self):
        path = self.dialog.askdirectory(initialdir=str(OUTPUTS if OUTPUTS.exists() else ROOT), title='Select run directory containing manifest.json')
        if path and self.allow_leave(): self.open_run(path)

    def open_run(self,path):
        try: store=ReviewStore(path)
        except Exception as exc: self.msg.showerror('Cannot open run',str(exc)); return
        self.store=store; self.case=None; self.dirty=False
        self.run_label.set(str(store.run)); self.rebuild(force=True)
        self.status.set('Opened run. Grades are staged until publication.' + (f' {len(store.warnings)} unreadable jobs.' if store.warnings else ''))

    def refresh(self):
        if not self.store or not self.allow_leave(): return
        try: self.store.refresh(); self.rebuild(force=True)
        except Exception as exc: self.msg.showerror('Refresh failed',str(exc)); return
        self.status.set(f'Refreshed {len(self.store.cases)}/{len(self.store.specs)} recorded jobs; {len(self.store.warnings)} warnings.')

    def rebuild(self, force=False, prefer=None):
        if not self.store or (not force and not self.allow_leave()): return
        previous=prefer or (self.case.id if self.case else None)
        self.items=self.store.queue(self.suite.get(),self.mode.get(),self.blind.get())
        self.listbox.delete(0,'end')
        for case in self.items:
            grade=self.store.grade(case)['correct']
            mark={'1':'✓','0':'✗','':'·'}[grade] if case.reviewable else '—'
            self.listbox.insert('end',f'{mark}  {self.store.label(case,self.blind.get())}')
        manual=[c for c in self.store.cases.values() if c.reviewable]; graded=sum(bool(self.store.grade(c)['correct']) for c in manual)
        self.progress.set(f'{graded}/{len(manual)} manual graded · {len(self.store.cases)}/{len(self.store.specs)} recorded')
        self.progressbar.configure(maximum=max(1,len(manual)),value=graded)
        if self.items:
            index=next((i for i,c in enumerate(self.items) if c.id==previous),0)
            self.show_index(index)
        else:
            self.case=None; self.dirty=False; self.heading.set('No jobs match this filter')
            for view in self.views.values(): self.fill(view,'')
            self.loading=True; self.notes.configure(state='normal'); self.notes.delete('1.0','end'); self.notes.edit_modified(False)
            for var in self.checks: var.set(False)
            self.set_enabled(False); self.loading=False

    def select(self,event=None):
        selected=self.listbox.curselection()
        if not selected: return
        index=selected[0]
        if self.case and self.items[index].id==self.case.id: return
        if self.allow_leave(): self.show_index(index)
        elif self.case:
            old=next((i for i,c in enumerate(self.items) if c.id==self.case.id),None)
            if old is not None: self.listbox.selection_clear(0,'end'); self.listbox.selection_set(old)

    def move(self,delta):
        if not self.items or not self.allow_leave(): return
        current=next((i for i,c in enumerate(self.items) if self.case and c.id==self.case.id),0)
        self.show_index(max(0,min(len(self.items)-1,current+delta)))

    def show_index(self,index):
        if not 0<=index<len(self.items): return
        self.listbox.selection_clear(0,'end'); self.listbox.selection_set(index); self.listbox.see(index)
        case=self.items[index]; self.case=case; self.loading=True
        blind=self.blind.get() and case.suite=='ablations'
        self.heading.set(f'{self.store.label(case,blind)}  ·  {index+1}/{len(self.items)}')
        spec=case.spec; final=case.result.get('final',{}); grade=self.store.grade(case)
        text=f'REQUEST\n{spec.get("prompt", "(not an agent request)")}\n\nEXPECTED OUTCOME\n{spec.get("expected", "Not specified")}\n\nAGENT RESPONSE\n{final.get("answer", "No final answer recorded.")}\n\nEXECUTION: {case.result.get("execution")} | STATUS: {final.get("status", "n/a")}\n\nGRADE: {grade["correct"] or "ungraded"}'
        if spec.get('comparison_note'): text+='\n\nCOMPARISON LIMITATION\n'+spec['comparison_note']
        if spec.get('original_prompt') and spec['original_prompt']!=spec.get('prompt'): text+='\n\nORIGINAL PROMPT (adapted experiment)\n'+spec['original_prompt']
        self.fill(self.views['Request & answer'],text)
        self.fill(self.views['Conversation'],conversation_text(case))
        self.fill(self.views['Tool evidence'],evidence_text(case))
        if blind:
            metrics='Metrics and configuration hidden until you uncheck Blind ablation labels. Tool evidence may still reveal the component.'
        else:
            metrics=json_text({k:v for k,v in case.result.items() if k not in {'turns','spec','final'}} | {'final_metrics':{k:v for k,v in final.items() if k not in {'answer','tool_observations','prompt'}}})
        self.fill(self.views['Metrics / diagnostics'],metrics)
        self.fill(self.views['Rubric / spec'],json_text(visible_spec(case,blind)))
        self.notes.configure(state='normal'); self.notes.delete('1.0','end'); self.notes.insert('1.0',grade.get('notes','')); self.notes.edit_modified(False)
        for label,var in zip(CHECKS,self.checks): var.set(label in grade.get('checklist',[]))
        self.set_enabled(case.reviewable); self.loading=False; self.dirty=False

    def shortcut(self,event,grade):
        # Never intercept normal typing, including in notes or comboboxes.
        if isinstance(event.widget,(self.tk.Text,self.tk.Entry,self.ttk.Entry,self.ttk.Combobox)) and event.widget is self.notes: return
        if isinstance(event.widget,(self.tk.Entry,self.ttk.Entry,self.ttk.Combobox)): return
        if self.case and self.case.reviewable:
            self.save_grade(grade,True); return 'break'

    def save_grade(self,grade,advance):
        if not self.case or not self.case.reviewable: return False
        if grade is None: grade=self.store.grade(self.case)['correct']
        previous=self.case.id
        index=next((i for i,c in enumerate(self.items) if c.id==previous),0)
        try:
            self.store.save(self.case,grade,self.notes.get('1.0','end-1c'),[label for label,var in zip(CHECKS,self.checks) if var.get()])
        except Exception as exc: self.msg.showerror('Grade not saved',str(exc)); return False
        self.dirty=False; self.status.set(f'Saved draft: {grade or "ungraded"}. Publish when the run is idle.')
        if advance:
            if grade=='' and self.mode.get()=='Ungraded': self.move(1)
            else:
                next_id=self.items[index+1].id if index+1<len(self.items) else (self.items[index-1].id if index else previous)
                self.rebuild(force=True,prefer=next_id)
        else:
            # Saving notes must not navigate or discard the current selection.
            self.heading.set(f'{self.store.label(self.case,self.blind.get())}  ·  {index+1}/{len(self.items)} · saved')
        return True

    def discard(self):
        if not self.case or not self.case.reviewable: return
        if not self.msg.askyesno('Discard draft?', 'Discard the staged grade and notes for this case and restore its published grade?'): return
        try: self.store.discard(self.case)
        except Exception as exc: self.msg.showerror('Discard failed',str(exc)); return
        self.dirty=False; self.rebuild(force=True)
        self.status.set('Draft discarded. Published grades unchanged.')

    def compare(self):
        if not self.case: return
        pair=self.store.pair(self.case)
        if len(pair)!=2 or not all(c.reviewable and self.store.grade(c)['correct'] for c in pair):
            self.msg.showinfo('Pair comparison','Grade both completed arms before revealing their comparison.'); return
        if not self.msg.askyesno('Reveal ablation pair?','Both arms are graded. This view reveals enabled/disabled labels and metrics. Continue?'): return
        window=self.tk.Toplevel(self.root); window.title('Ablation comparison'); window.geometry('1100x700')
        pane=self.ttk.Panedwindow(window,orient='horizontal'); pane.pack(fill='both',expand=True)
        for c in sorted(pair,key=lambda c:c.spec.get('arm')!='on'):
            frame=self.ttk.Frame(pane,padding=8); pane.add(frame,weight=1)
            self.ttk.Label(frame,text=f'{c.spec.get("component")} — {c.spec.get("arm").upper()}',style='Header.TLabel').pack(anchor='w')
            grade=self.store.grade(c); text=conversation_text(c)+'\n\nGRADE: '+grade['correct']+'\nNOTES: '+grade.get('notes','')+'\n\nSESSION TOTALS\n'+json_text(c.result.get('session_totals',{}))
            self.fill(self.text_widget(frame),text)

    def publish(self):
        if not self.store or not self.allow_leave(): return
        try: result=self.store.publish()
        except Exception as exc: self.msg.showerror('Publication unavailable',str(exc)+'\nDrafts remain saved.'); return
        self.rebuild(force=True)
        self.status.set(f'Published {result["published"]} draft grades; reports regenerated.')
        detail=f'Published {result["published"]} drafts.\nReports regenerated in {self.store.run}.'
        if result['stale']: detail+='\nStale drafts not published: '+', '.join(result['stale'])
        if result['conflicts']: detail+='\nConflicting external grades not overwritten: '+', '.join(result['conflicts'])+'\nUse Discard draft to restore the published grade, then review again.'
        self.msg.showinfo('Publication result',detail)

    def close(self):
        if self.allow_leave(): self.root.destroy()


def main(argv=None):
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run',nargs='?',type=Path,help='Directory containing manifest.json')
    parser.add_argument('--publish',action='store_true',help='Merge matching draft grades and regenerate reports without GUI; runner must be idle')
    args=parser.parse_args(argv)
    if args.publish:
        if not args.run: parser.error('--publish requires a run directory')
        try: result=ReviewStore(args.run).publish()
        except (OSError,ValueError,RuntimeError) as exc: parser.error(str(exc))
        print(json_text({k:v for k,v in result.items() if k!='summary'})); return int(bool(result['stale'] or result['conflicts']))
    try:
        import tkinter as tk
        root=tk.Tk()
    except (ImportError,RuntimeError) as exc:
        parser.error(f'Tkinter is unavailable: {exc}. Install your system Tk package and use a desktop session.')
    except Exception as exc:
        parser.error(f'Cannot start GUI: {exc}. Use a desktop session or --publish.')
    Grader(root,args.run); root.mainloop(); return 0


if __name__=='__main__':
    raise SystemExit(main())
