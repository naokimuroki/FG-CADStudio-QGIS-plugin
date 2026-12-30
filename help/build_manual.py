# -*- coding: utf-8 -*-
"""
操作マニュアルの HTML を作る（開発用。プラグインの動作には使いません）

    python3 build_manual.py            # manual.md → manual.html

Markdown の変換に python-markdown（pip install markdown）を使います。
manual.md は GitHub で公開する Markdown の素材にもなります。
"""
import os
import re
import sys

import markdown

HERE = os.path.dirname(os.path.abspath(__file__))

CSS = """
:root { --deep:#43A28C; --mid:#6ABC6E; --light:#BEDFC2; --cream:#FFFDF6; --yellow:#FFFCDA; --text:#1e3a2f; --sub:#4a7c65; }
* { box-sizing: border-box; }
@font-face { font-family:"Noto Sans JP"; font-weight:400; src: local("Noto Sans JP"), url("../fonts/NotoSansJP-Regular.ttf") format("truetype"); }
@font-face { font-family:"Noto Sans JP"; font-weight:700; src: local("Noto Sans JP Bold"), url("../fonts/NotoSansJP-Bold.ttf") format("truetype"); }
body { margin:0; font-family:"Noto Sans JP","Hiragino Sans","Yu Gothic UI","Meiryo",sans-serif; color:var(--text);
       background:var(--cream); line-height:1.75; font-size:15px; }
header { background:var(--deep); color:#fff; padding:14px 24px; position:sticky; top:0; z-index:2; }
header h1 { margin:0; font-size:20px; }
header .ver { font-size:13px; opacity:.85; }
.wrap { display:flex; max-width:1240px; margin:0 auto; }
nav { width:290px; flex:none; position:sticky; top:58px; align-self:flex-start; max-height:calc(100vh - 58px);
      overflow:auto; padding:16px 10px 40px 16px; border-right:1px solid var(--light); font-size:13.5px; }
nav ul { list-style:none; padding-left:12px; margin:0; }
nav > div > ul { padding-left:0; }
nav li { margin:2px 0; }
nav a { color:var(--sub); text-decoration:none; }
nav a:hover { color:var(--deep); text-decoration:underline; }
main { flex:1; min-width:0; padding:8px 36px 80px; }
main h1 { display:none; }
h2 { color:var(--deep); border-bottom:2px solid var(--light); padding-bottom:4px; margin-top:42px; }
h3 { color:var(--text); border-left:5px solid var(--mid); padding-left:8px; margin-top:28px; }
table { border-collapse:collapse; margin:10px 0 16px; width:100%; background:#fff; }
th { background:var(--deep); color:#fff; font-weight:600; text-align:left; }
th, td { border:1px solid var(--light); padding:6px 9px; vertical-align:top; }
tr:nth-child(even) td { background:var(--yellow); }
code { background:#eef6ef; border:1px solid var(--light); border-radius:4px; padding:0 4px; font-size:13.5px; }
blockquote { margin:12px 0; padding:8px 14px; background:var(--yellow); border-left:5px solid var(--mid); border-radius:4px; }
blockquote p { margin:4px 0; }
hr { border:none; border-top:1px dashed var(--light); margin:30px 0; }
a { color:var(--deep); }
main img { display:block; max-width:100%; height:auto; margin:14px 0 4px; border:1px solid var(--light);
           border-radius:6px; box-shadow:0 2px 8px rgba(30,58,47,.12); background:#fff; }
p.cap { margin:0 0 18px; font-size:13px; color:var(--sub); }
@media (max-width: 900px) { nav { display:none; } main { padding:8px 16px 60px; } }
@media print { header, nav { display:none; } main { padding:0; } }
"""


def build(src=os.path.join(HERE, "manual.md"), dst=os.path.join(HERE, "manual.html")):
    with open(src, encoding="utf-8") as fp:
        text = fp.read()
    m = re.search(r"対応版：\*\*(v[\d.]+)\*\*", text)
    ver = m.group(1) if m else ""
    md = markdown.Markdown(extensions=["tables", "toc", "fenced_code", "sane_lists"],
                           extension_configs={"toc": {"toc_depth": "2-3", "permalink": False}})
    body = md.convert(text)
    toc = md.toc
    html = """<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FG CAD Studio 操作マニュアル</title>
<style>%s</style></head>
<body>
<header><h1>FG CAD Studio 操作マニュアル</h1><div class="ver">%s 対応</div></header>
<div class="wrap"><nav>%s</nav><main>%s</main></div>
</body></html>
""" % (CSS, ver, toc, body)
    with open(dst, "w", encoding="utf-8") as fp:
        fp.write(html)
    return dst


if __name__ == "__main__":
    print(build(*sys.argv[1:]))
