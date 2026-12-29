# -*- coding: utf-8 -*-
"""静态 bug 扫描：常见错误模式 + 未定义名（粗粒度）"""
import ast, os, sys, json, builtins, collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP = ("dist", "build", "_dev", "__pycache__", ".venv", "tests")

def files():
    out = []
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d not in SKIP]
        for f in fn:
            if f.endswith(".py"):
                out.append(os.path.join(dp, f))
    return out

BUILTINS = set(dir(builtins))

class Collector(ast.NodeVisitor):
    def __init__(self):
        self.defined = set()
    def visit_FunctionDef(self, node):
        self.defined.add(node.name)
        for a in node.args.args + node.args.kwonlyargs + node.args.posonlyargs:
            self.defined.add(a.arg)
        if node.args.vararg: self.defined.add(node.args.vararg.arg)
        if node.args.kwarg: self.defined.add(node.args.kwarg.arg)
        self.generic_visit(node)
    visit_AsyncFunctionDef = visit_FunctionDef
    def visit_ClassDef(self, node):
        self.defined.add(node.name)
        self.generic_visit(node)
    def visit_Name(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.defined.add(node.id)
        self.generic_visit(node)
    def visit_Lambda(self, node):
        for a in node.args.args: self.defined.add(a.arg)
        self.generic_visit(node)
    def visit_ExceptHandler(self, node):
        if node.name: self.defined.add(node.name)
        self.generic_visit(node)
    def visit_comprehension(self, node):
        self.generic_visit(node)
    def visit_Import(self, node):
        for a in node.names:
            self.defined.add((a.asname or a.name.split(".")[0]))
    def visit_ImportFrom(self, node):
        for a in node.names:
            self.defined.add(a.asname or a.name)
    def visit_Global(self, node):
        self.defined.update(node.names)
    def visit_Nonlocal(self, node):
        self.defined.update(node.names)
    def visit_For(self, node):
        self.defined.add("__x")
        t = node.target
        for n in ast.walk(t):
            if isinstance(n, ast.Name): self.defined.add(n.id)
        self.generic_visit(node)
    visit_AsyncFor = visit_For
    def visit_With(self, node):
        for it in node.items:
            if it.optional_vars is not None:
                for n in ast.walk(it.optional_vars):
                    if isinstance(n, ast.Name): self.defined.add(n.id)
        self.generic_visit(node)
    visit_AsyncWith = visit_With
    def visit_NamedExpr(self, node):
        if isinstance(node.target, ast.Name): self.defined.add(node.target.id)
        self.generic_visit(node)

report = collections.defaultdict(list)

for path in files():
    rel = os.path.relpath(path, ROOT)
    src = open(path, encoding="utf-8", errors="replace").read()
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        report[rel].append(f"SyntaxError line {e.lineno}: {e.msg}")
        continue

    c = Collector(); c.visit(tree)
    defs = c.defined | BUILTINS | {"__file__", "__name__", "__doc__", "self", "cls", "_"}

    for node in ast.walk(tree):
        L = getattr(node, "lineno", 0)
        # 裸 except / 静默吞异常
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                report[rel].append(f"L{L}: 裸 except")
            if not node.body or all(isinstance(b, ast.Pass) for b in node.body):
                report[rel].append(f"L{L}: except 直接 pass（静默吞掉异常）")
        # 可变默认参数
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in list(node.args.defaults) + [x for x in node.args.kw_defaults if x]:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    report[rel].append(f"L{L}: {node.name}() 可变默认参数")
        # open() 未用 with
        if isinstance(node, ast.Call):
            fn = node.func
            # 只看裸 open()：Image.open / webbrowser.open / archive.open 是别的方法，不该报
            if isinstance(fn, ast.Name) and fn.id == "open":
                modes = "r"
                if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                    modes = str(node.args[1].value)
                # 传了 encoding= 关键字、或第 4 个位置参数（open(file, mode, buffering, encoding)）
                has_enc = any(k.arg == "encoding" for k in node.keywords) or len(node.args) > 3
                if "b" not in modes and not has_enc:
                    report[rel].append(f"L{L}: open() 未指定 encoding（中文 Windows 会按 GBK 读）")
            # is 比较字面量：只有 None / True / False / Ellipsis 用 is 才是对的
        if isinstance(node, ast.Compare):
            for op, comp in zip(node.ops, node.comparators):
                if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(comp, ast.Constant):
                    v = comp.value
                    if not (v is None or v is True or v is False or v is Ellipsis):
                        report[rel].append(f"L{L}: 用 is 比较字面量 {v!r}（只应对 None/True/False 用 is）")
        # 重复 dict key
        if isinstance(node, ast.Dict):
            seen = {}
            for k in node.keys:
                if isinstance(k, ast.Constant):
                    if k.value in seen:
                        report[rel].append(f"L{L}: dict 重复 key {k.value!r}")
                    seen[k.value] = 1
        # 可疑未定义名（排除已知的模块内定义）
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in defs and not node.id.startswith("__"):
                report[rel].append(f"L{L}: 可能未定义 {node.id}")

# 去重
out = {}
for k, v in report.items():
    seen = []
    for x in v:
        if x not in seen:
            seen.append(x)
    out[k] = seen

print(json.dumps(out, ensure_ascii=False, indent=1))
