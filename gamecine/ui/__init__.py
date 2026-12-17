"""Writes <session>/report.html: the pipeline and the cut's tagged shots, as one page."""
import json
import os

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "template.html")


def write(session_dir):
    cut = json.load(open(os.path.join(session_dir, "cut.json")))
    data = json.dumps(cut, ensure_ascii=False).replace("</", "<\\/")
    html = open(TEMPLATE, encoding="utf-8").read().replace("/*CUT_JSON*/null", data)
    out = os.path.join(session_dir, "report.html")
    open(out, "w", encoding="utf-8").write(html)
    return out
