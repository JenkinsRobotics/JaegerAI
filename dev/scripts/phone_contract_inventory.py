#!/usr/bin/env python3
import argparse, ast, json, os, sys, tempfile
NEEDLES = ("/api/", "/login", "/auth/", "/webapp/")
ADD = {"add_get", "add_post", "add_put", "add_delete", "add_patch", "add_head",
       "add_options", "add_view", "add_route"}
FAPI = {"get", "post", "put", "delete", "patch", "head", "options", "trace",
        "api_route", "websocket", "route"}
RPC_D = {"method", "_room_method", "_session_method", "_profile_handler", "_projects_handler", "_projects_method", "_pet_method", "rpc", "rpc_method", "jsonrpc", "jsonrpc_method", "rpcmethod",
         "api_method", "json_rpc"}
SETS = {"PHONE_METHODS", "CHAT_READS"}
SKIP_DIR = {".git", "__pycache__", ".mypy_cache", ".tox", "tests", "test", ".venv", "venv"}
NOTE = "Inventory is static AST coverage only; it is not working functionality."

def http_ok(s):
    return isinstance(s, str) and s.startswith("/") and any(n in s for n in NEEDLES)

def rpc_ok(s):
    if not isinstance(s, str) or not s or any(c.isspace() or c in "/\\" for c in s):
        return False
    body = s.replace(".", "").replace("_", "").replace("-", "")
    return "." in s and body.isalnum()

def lit(n):
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None

def lits(n):
    s = lit(n)
    if s is not None:
        return [s]
    if isinstance(n, (ast.List, ast.Tuple, ast.Set)):
        o = []
        for e in n.elts:
            o.extend(lits(e))
        return o
    if isinstance(n, ast.Dict):
        o = []
        for k in n.keys:
            if k is not None:
                o.extend(lits(k))
        return o
    return []

def is_method(n):
    return (isinstance(n, ast.Name) and n.id == "method") or (
        isinstance(n, ast.Attribute) and n.attr == "method")

def is_rpath(n):
    return isinstance(n, ast.Attribute) and n.attr == "path"

def call_name(n):
    f = n.func if isinstance(n, ast.Call) else n
    if isinstance(f, ast.Attribute):
        return f.attr
    if isinstance(f, ast.Name):
        return f.id
    return None

def tgt_name(t):
    if isinstance(t, ast.Name):
        return t.id
    if isinstance(t, ast.Attribute):
        return t.attr
    return None

class Inv(ast.NodeVisitor):
    def __init__(self, rel):
        self.rel = rel
        self.http_c, self.rpc_c, self.http_fp, self.rpc_fp = [], [], [], []
        self._ah, self._ar = [], []

    def rec(self, b, line, ident, via):
        b.append({"file": self.rel, "line": line, "id": ident, "via": via})

    def visit_Constant(self, n):
        v = n.value
        if isinstance(v, str):
            if http_ok(v):
                self._ah.append((n.lineno, v))
            elif rpc_ok(v):
                self._ar.append((n.lineno, v))

    def visit_Call(self, n):
        name = call_name(n)
        if name in ADD:
            args = list(n.args)
            if name == "add_route" and args:
                args = args[1:]
            if args:
                s = lit(args[0])
                if http_ok(s):
                    self.rec(self.http_c, n.lineno, s, name)
            for k in n.keywords:
                if k.arg in ("path", "url", "uri"):
                    s = lit(k.value)
                    if http_ok(s):
                        self.rec(self.http_c, n.lineno, s, name)
        self.generic_visit(n)

    def visit_FunctionDef(self, n):
        self._deco(n)
        self.generic_visit(n)

    visit_AsyncFunctionDef = visit_FunctionDef

    def _deco(self, n):
        for d in n.decorator_list:
            if not isinstance(d, ast.Call):
                continue
            name = call_name(d)
            line = d.lineno
            if name in FAPI:
                s = lit(d.args[0]) if d.args else None
                for k in d.keywords:
                    if k.arg == "path":
                        s = lit(k.value)
                if http_ok(s):
                    self.rec(self.http_c, line, s, "fastapi." + name)
            if name in RPC_D or (name and "rpc" in name.lower()):
                for a in d.args:
                    s = lit(a)
                    if s and not s.startswith("/"):
                        self.rec(self.rpc_c, line, s, "deco." + name)
                        break

    def visit_Assign(self, n):
        if n.targets:
            self._bind(n.targets[0], n.value, n.lineno)
        self.generic_visit(n)

    def visit_AnnAssign(self, n):
        self._bind(n.target, n.value, n.lineno)
        self.generic_visit(n)

    def _bind(self, t, v, line):
        nm = tgt_name(t)
        if not nm or v is None:
            return
        hit = nm in SETS or nm.endswith("METHODS") or nm.endswith("READS") or (
            "REGISTRY" in nm or nm.endswith("RPC"))
        if not hit:
            return
        via = nm if nm in SETS else "registry." + nm
        for s in lits(v):
            if s and not s.startswith("/"):
                self.rec(self.rpc_c, line, s, via)

    def visit_Compare(self, n):
        left = n.left
        for op, r in zip(n.ops, n.comparators):
            if isinstance(op, ast.Eq):
                for a, b in ((left, r), (r, left)):
                    s = lit(b)
                    if is_rpath(a) and http_ok(s):
                        self.rec(self.http_c, n.lineno, s, "request.path==")
                    if is_method(a) and s and not s.startswith("/"):
                        self.rec(self.rpc_c, n.lineno, s, "method==")
            if isinstance(op, ast.In) and is_method(left):
                for s in lits(r):
                    if s and not s.startswith("/"):
                        self.rec(self.rpc_c, n.lineno, s, "method in")
            left = r
        self.generic_visit(n)

    def finalize(self):
        ch, cr = {x["id"] for x in self.http_c}, {x["id"] for x in self.rpc_c}
        for line, s in self._ah:
            if s not in ch:
                self.rec(self.http_fp, line, s, "unconfirmed_str")
        for line, s in self._ar:
            if s not in cr:
                self.rec(self.rpc_fp, line, s, "unconfirmed_str")

def sort_items(xs):
    return sorted(xs, key=lambda x: (x["file"], x["line"], x["id"], x["via"]))

def iter_py(root):
    root = os.path.abspath(root)
    for dp, dns, fns in os.walk(root, followlinks=False):
        dns[:] = [d for d in dns if d not in SKIP_DIR and not d.startswith(".")
                  and not os.path.islink(os.path.join(dp, d))]
        for fn in fns:
            if not fn.endswith(".py"):
                continue
            p = os.path.join(dp, fn)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            yield p, os.path.relpath(p, root).replace("\\", "/")

def scan(root):
    h_c, r_c, h_fp, r_fp = [], [], [], []
    for p, rel in iter_py(root):
        try:
            src = open(p, "r", encoding="utf-8", errors="replace").read()
            tree = ast.parse(src, filename=rel)
        except (OSError, SyntaxError, ValueError):
            continue
        v = Inv(rel)
        v.visit(tree)
        v.finalize()
        h_c += v.http_c; r_c += v.rpc_c; h_fp += v.http_fp; r_fp += v.rpc_fp
    return {"http_paths": {"confirmed": sort_items(h_c),
                           "likely_false_positives": sort_items(h_fp)},
            "rpc_methods": {"confirmed": sort_items(r_c),
                            "likely_false_positives": sort_items(r_fp)}}

def ids(block, key):
    return {x["id"] for x in block[key]["confirmed"]}

def report(ref_root, cand_root):
    ref, cand = scan(ref_root), scan(cand_root)
    gaps = {
        "http_paths": sorted(ids(ref, "http_paths") - ids(cand, "http_paths")),
        "rpc_methods": sorted(ids(ref, "rpc_methods") - ids(cand, "rpc_methods")),
    }
    def cnt(b):
        return {"confirmed": len(b["confirmed"]),
                "likely_false_positives": len(b["likely_false_positives"]),
                "unique_ids": len({x["id"] for x in b["confirmed"]})}
    return {"note": NOTE, "reference": ref, "candidate": cand,
            "reference_only_gaps": gaps,
            "summary": {"reference": {"http_paths": cnt(ref["http_paths"]),
                                      "rpc_methods": cnt(ref["rpc_methods"])},
                        "candidate": {"http_paths": cnt(cand["http_paths"]),
                                      "rpc_methods": cnt(cand["rpc_methods"])},
                        "reference_only_gap_counts": {k: len(v) for k, v in gaps.items()}}}

SAMPLE = (
    "from aiohttp import web\napp=web.Application()\n"
    "app.router.add_get('/api/v1/x', h)\n"
    "app.router.add_route('POST', '/auth/token', h)\n"
    "@app.get('/webapp/home')\n@app.post('/login')\nasync def h():\n"
    "    if request.path == '/api/ping':\n        pass\n"
    "PHONE_METHODS={'phone.get','phone.set'}\nCHAT_READS={'chat.read'}\n"
    "@rpc_method('account.info')\ndef f():\n    pass\n"
    "METHOD_REGISTRY={'foo.bar': f}\n"
    "if method == 'session.start':\n    pass\n"
    "if method in {'chat.send'}:\n    pass\n"
    "z='/api/orphan'\nq='lone.method'\n"
)

def self_test():
    td = tempfile.TemporaryDirectory()
    ref, cand = os.path.join(td.name, "r"), os.path.join(td.name, "c")
    os.makedirs(ref); os.makedirs(cand)
    open(os.path.join(ref, "a.py"), "w", encoding="utf-8").write(SAMPLE)
    open(os.path.join(cand, "a.py"), "w", encoding="utf-8").write(
        SAMPLE.replace("'phone.get',", "").replace("@app.post('/login')\n", ""))
    out = report(ref, cand)
    rh = ids(out["reference"], "http_paths")
    rr = ids(out["reference"], "rpc_methods")
    want_h = {"/api/v1/x", "/auth/token", "/webapp/home", "/login", "/api/ping"}
    want_r = {"phone.get", "phone.set", "chat.read", "account.info", "foo.bar",
              "session.start", "chat.send"}
    fp_h = {x["id"] for x in out["reference"]["http_paths"]["likely_false_positives"]}
    fp_r = {x["id"] for x in out["reference"]["rpc_methods"]["likely_false_positives"]}
    ok = (want_h <= rh and want_r <= rr and "/api/orphan" in fp_h and
          "lone.method" in fp_r and "/login" in out["reference_only_gaps"]["http_paths"]
          and "phone.get" in out["reference_only_gaps"]["rpc_methods"]
          and "/api/orphan" not in rh)
    td.cleanup()
    if not ok:
        sys.stderr.write("self-test failed %s\n" % json.dumps(out["summary"]))
    return ok

def main():
    p = argparse.ArgumentParser(description=NOTE)
    p.add_argument("reference", nargs="?")
    p.add_argument("candidate", nargs="?")
    p.add_argument("--json", dest="json_path")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    if a.self_test:
        sys.exit(0 if self_test() else 1)
    if not a.reference or not a.candidate or not a.json_path:
        p.error("reference, candidate, and --json are required")
    out = report(a.reference, a.candidate)
    with open(a.json_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, sort_keys=True)
        f.write("\n")
    s = out["summary"]
    sys.stdout.write(
        "ref http=%s rpc=%s | cand http=%s rpc=%s | gaps http=%s rpc=%s | %s\n" % (
            s["reference"]["http_paths"]["confirmed"],
            s["reference"]["rpc_methods"]["confirmed"],
            s["candidate"]["http_paths"]["confirmed"],
            s["candidate"]["rpc_methods"]["confirmed"],
            s["reference_only_gap_counts"]["http_paths"],
            s["reference_only_gap_counts"]["rpc_methods"], NOTE))

if __name__ == "__main__":
    main()
